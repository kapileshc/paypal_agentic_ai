"""Local chat turns for invoice preparation, approval and provider readback."""
import json
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

from paypal_agent.adapters import invoice_send
from paypal_agent.adapters.sandbox_auth import sandbox_token
from paypal_agent.interfaces.cli import execute_lookup
from paypal_agent.adapters.invoice_contracts import BASE_NAME

PROMPTS = {"recipient": "Which email address should receive the invoice?",
           "amount": "What amount should I invoice?", "currency": "Which currency (USD, EUR or GBP)?",
           "item": "What item or service should appear on the invoice?"}


class DemoWriter:
    def create(self, proposal, reference):
        return "DEMO-" + reference[:12]

    def send(self, identifier):
        pass

    def read(self, identifier):
        return {"id": identifier, "status": "SENT"}


def is_confirmation(message):
    normalized = " ".join(message.casefold().strip().rstrip(".!?").replace(",", " ").split())
    return normalized in {"yes send it", "yes please send it", "send it", "send", "confirm", "yes"}


def describe(state):
    status = state["status"]
    if status == "draft_rejected":
        reason = ", ".join(state.get("provider_issues", [])) or "no detailed issue recorded"
        return (f"PayPal rejected the draft (HTTP 422, {reason}). Sending did not start. "
                "Reply 'review' to see the proposal again, 'change recipient to ...' to edit it, or 'cancel'.")
    if status == "awaiting_input":
        return PROMPTS[state["missing"][0]]
    if status == "awaiting_confirmation":
        p = state["proposal"]
        return (f"Review this invoice: {p['amount']} {p['currency']} to {p['recipient']} "
                f"for {p['item']}. Reply “Yes, send it” to approve, “cancel”, or “change amount to 75” to edit.")
    if status == "cancelled":
        return "Invoice request cancelled."
    return (f"Invoice {state.get('invoice_id', '(ID unavailable)')}. "
            f"Provider status: {state.get('provider_status', 'unconfirmed')}. "
            f"Workflow: {status}.") + (" Reply “check status” for a readback." if state.get("invoice_id") and status != "completed" else "")


def turn(db, data, *, planner=None):
    from paypal_agent.observability import tracing
    planner = planner or plan_turn
    if not data.get("requestId"):
        return _turn(db, data, planner)
    started_at = datetime.now(timezone.utc).isoformat()
    fields = {"interface":"chat", "request_id":data["requestId"]} if re.fullmatch(r"[a-f0-9]{32}", str(data["requestId"])) else {"interface":"chat"}
    with tracing.recording() as events:
        try:
            reply = _turn(db, data, planner)
            fields["outcome"] = reply.get("status")
        except Exception as exc:
            fields.update(outcome="error", error=type(exc).__name__)
            raise
        finally:
            trace_id, path = tracing.write_trace(events, "chat-followup", fields, started_at)
    if path:
        reply.update(traceId=trace_id, tracePath=path, steps=events)
    return reply


def _turn(db, data, planner):
    question = data["question"].strip()
    mode = data.get("mode", "demo")
    if mode not in ("demo", "sandbox", "replay"):
        raise ValueError("Unknown invoice mode.")
    request_id = data.get("requestId")
    if request_id:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT summary FROM requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise ValueError("This request is unavailable. Start a new conversation.")
        state = json.loads(row[0])
        if state.get("action") == "clarify":
            if state.get("status") != "needs_clarification":
                return {"message": "This clarification has already been handled.", "status": "completed"}
            if question.casefold() == "cancel":
                state.update(status="cancelled")
                invoice_send.save(db, state)
                return {"message": "Request cancelled.", "status": "cancelled"}
            reply = planner(db, state["question"] + "\nUser clarification: " + question, state["chat_mode"])
            state.update(status="completed")
            invoice_send.save(db, state)
            return reply
        if state.get("action") == "lookup":
            if state["status"] == "awaiting_input":
                if question.lower() == "cancel":
                    state.update(status="cancelled", message="Lookup cancelled.")
                elif re.fullmatch(r"[\w-]{1,128}", question, re.ASCII):
                    result = execute_lookup("invoice status " + question, state.get("chat_mode") == "sandbox")
                    record = result.get("result", {})
                    state.update(status=result["status"], tool=result.get("selected"),
                                 message=result.get("message") or f"Invoice {record.get('id')} is {record.get('status')}.")
                else:
                    state["message"] = "Which invoice ID should I look up?"
                invoice_send.save(db, state)
            return state
        mode = state["chat_mode"]
        if state["status"] == "reconciling" and invoice_send.rejected_create(state):
            state.update(status="draft_rejected", review_revision=state.get("review_revision", 0)+1)
            state.pop("approval", None)
            db.execute("UPDATE requests SET summary=? WHERE id=?", (json.dumps(state), request_id))
        text = question.lower().strip(" .!?")
        try:
            if text == "check connection" and mode == "sandbox":
                get_writer(mode)
                return {**chat_reply(state), "message": "Sandbox authentication succeeded. " + describe(state)}
            if text == "cancel" and state["status"] in ("awaiting_input", "awaiting_confirmation", "draft_rejected"):
                state.update(status="cancelled")
                invoice_send.save(db, state)
            elif text == "review" and state["status"] == "draft_rejected":
                state = invoice_send.details(db, state, {})
            elif is_confirmation(question):
                if state["status"] != "awaiting_confirmation":
                    return {**chat_reply(state), "message": describe(state)}
                if data.get("approval") != state["approval"]:
                    raise ValueError("The proposal changed. Review the current invoice before confirming.")
                writer = get_writer(mode)
                state = invoice_send.dispatch(db, state, data["approval"], writer)
            elif text == "check status" and state.get("invoice_id"):
                state = invoice_send.verify(db, state, get_writer(mode))
            elif edit := re.fullmatch(r"change (recipient|amount|currency|item) to (.+)", question, re.I):
                state = invoice_send.details(db, state, {edit[1].lower(): edit[2]})
            elif state["status"] == "awaiting_input":
                field = state["missing"][0]
                state = invoice_send.details(db, state, {field: question})
            message = describe(state)
        except ValueError as error:
            message = f"{error} {describe(state)}"
    else:
        return planner(db, question, mode)
    return {**chat_reply(state), "message": message}


def plan_turn(db, question, mode, *, model=None):
    from dotenv import load_dotenv
    from paypal_agent.adapters.invoices import Fixtures, Sandbox
    from paypal_agent.observability import tracing
    from paypal_agent.orchestration.chat_capabilities import CHAT_SCOPES, chat_capabilities
    from paypal_agent.orchestration.model_workflow import Models, build_graph

    if model is None:
        load_dotenv(Path(".env"), override=False)
        model = Models()
    operations = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    adapter = Sandbox(sandbox_token) if mode == "sandbox" else Fixtures()
    if mode == "replay":
        from paypal_agent.catalog.catalog_replay import bindings
        graph = build_graph(model, [], None, scopes=frozenset({"replay:read"}), extensions=bindings(operations))
    else:
        graph = build_graph(model, operations, adapter, scopes=CHAT_SCOPES, extensions=chat_capabilities(db, mode))
    final, trace_entries, trace_path = tracing.run_traced(
        graph, {"question": question}, run_name="chat",
        metadata={"interface": "chat", "mode": mode})
    result = final["result"]
    trace = {"planner": "Groq", "tool": result.get("selected"), "candidates": list(final["choices"]),
             "retrieved": final.get("retrieved", []),
             "routingSteps": final.get("routing_steps", []), "steps": trace_entries,
             "traceId": Path(trace_path).stem if trace_path else None, "tracePath": trace_path}
    if "conversation" in result:
        state = result["conversation"]
        return {**chat_reply(state), **trace, "message": describe(state)}
    source = result.get("source") or ("Project documentation" if result.get("selected") == "knowledge.search"
                                     else "Groq planner")
    payload = result.get("result", {})
    if payload.get("items") is not None:
        records = ", ".join(f"{item['id']} ({item['status']})" for item in payload["items"])
        total = result.get("amount_filter")
        if total:
            message = f"Invoices totaling {total}: {records}." if records else f"No invoices matched {total} on the returned page."
        else:
            message = records or "No invoices were returned."
        if payload.get("page_full") or len(payload["items"]) == 20:
            message += " Checked the first 20 results."
    elif payload.get("id"):
        message = f"Invoice {payload['id']} is {payload['status']}."
    else:
        message = result.get("answer") or result.get("message") or "I couldn't complete that request with the available tools."
    if result["status"] == "awaiting_input" and result.get("selected") == BASE_NAME + "_invoice_id":
        key = uuid4().hex
        state = {"request_id": key, "requestId": key, "action": "lookup", "source": source, "chat_mode": mode,
                 "status": "awaiting_input", "message": "Which invoice ID should I look up?"}
        db.execute("INSERT INTO requests VALUES (?, ?)", (key, json.dumps(state)))
        return {**state, **trace}
    key = uuid4().hex
    event = {"request_id": key, "status": result["status"], "selected": result.get("selected")}
    if result["status"] == "needs_clarification":
        event.update(action="clarify", question=question[:2000], chat_mode=mode)
        trace["requestId"] = key
    if result.get("selected") != "system.search":
        db.execute("INSERT INTO requests VALUES (?, ?)", (key, json.dumps(event)))
    return {**trace, "message": message, "source": source, "status": result["status"],
            "citations": result.get("citations", [])}


def chat_reply(state):
    return {"source": state["source"], "requestId": state["request_id"],
            "approval": state.get("approval"), "status": state["status"], "proposal": state["proposal"],
            "providerStatus": state.get("provider_status"), "invoiceId": state.get("invoice_id")}


def get_writer(mode):
    if mode == "demo":
        return DemoWriter()
    return invoice_send.InvoiceWriter(sandbox_token())


def handle_request(data, *, planner=None, path=Path(".local/chat.sqlite3")):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        return turn(db, data, planner=planner)


def main():
    from dotenv import load_dotenv
    load_dotenv(Path(".env"), override=False)
    try:
        result = handle_request(json.load(sys.stdin))
    except ValueError as error:
        result = {"error": str(error)}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
