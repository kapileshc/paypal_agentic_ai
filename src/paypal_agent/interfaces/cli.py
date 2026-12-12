"""Local single-operator CLI for invoice reads, document lookup and request history."""
import argparse
from contextlib import closing
import json
import os
import re
from pathlib import Path
import sqlite3
from uuid import uuid4

from paypal_agent.adapters.invoices import Fixtures, Sandbox, invoice_path
from paypal_agent.adapters.invoice_contracts import BASE_NAME, READ_SCOPE
from paypal_agent.catalog.registry import terms
from paypal_agent.orchestration.workflow import run
from paypal_agent.adapters import invoice_send
from paypal_agent.adapters.sandbox_auth import sandbox_token


def passage_search(query):
    hits = []
    for path in (Path("README.md"), Path("Datazetic_PayPal_Agentic_AI_Phase_Wise_Architecture.md")):
        section = path.stem
        for line_no, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = raw.strip()
            if line.startswith("#"):
                section = line.lstrip("# ")
            elif line and not line.startswith(("`", "|", "<")):
                overlap = terms(query) & terms(line)
                if overlap:
                    hits.append((len(overlap), {"source": f"{path}:{line_no}", "section": section,
                                                 "passage": line[:800]}))
    hits.sort(key=lambda hit: -hit[0])
    return [hit[1] for hit in hits[:3]]


def execute_lookup(query, sandbox, use_model=False):
    adapter = Sandbox(sandbox_token()) if sandbox else Fixtures()
    catalog = json.loads(Path("catalog/paypal_tools.json").read_bytes())
    if use_model:
        from paypal_agent.orchestration.model_workflow import model_lookup
        return model_lookup(query, catalog["operations"], adapter)
    return run(query, catalog["operations"], frozenset({READ_SCOPE}), adapter)


def stored_summary(output):
    return json.dumps({k: v for k, v in output.items() if k not in ("result", "message")})


def resume_lookup(db, request_id, invoice_id):
    # Serialize competing answers in this single-operator CLI. A crash rolls back
    # the pending update. Repeating the sandbox GET is safe for this read workflow.
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT summary FROM requests WHERE id=?", (request_id,)).fetchone()
    if row is None:
        return {"request_id": request_id, "status": "unknown_request"}
    previous = json.loads(row[0])
    if previous["status"] != "awaiting_input":
        return {**previous, "message": "This request is no longer waiting for input."}
    if (previous.get("selected") != BASE_NAME + "_invoice_id"
            or previous.get("source") not in (Sandbox.source, Fixtures.source)):
        return {**previous, "message": "Unrecognized pending lookup."}
    try:
        invoice_path(invoice_id)
        output = execute_lookup(f"invoice status {invoice_id}", previous["source"] == Sandbox.source)
    except ValueError as error:
        return {**previous, "message": str(error)}
    output["request_id"] = request_id
    db.execute("UPDATE requests SET summary=? WHERE id=?", (stored_summary(output), request_id))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=".local/requests.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask")
    ask.add_argument("query")
    ask.add_argument("--sandbox", action="store_true")
    ask.add_argument("--llm", action="store_true", help="Use the model planner for invoice reads or knowledge questions")
    resume = commands.add_parser("resume", help="Answer a pending invoice lookup")
    resume.add_argument("request_id")
    resume.add_argument("invoice_id")
    status = commands.add_parser("status")
    status.add_argument("request_id", nargs="?")
    knowledge = commands.add_parser("docs")
    knowledge.add_argument("query")
    knowledge.add_argument("--rag", action="store_true", help="Generate a cited answer using vector retrieval")
    edit = commands.add_parser("details", help="Complete the sandbox invoice proposal")
    edit.add_argument("request_id")
    for field in invoice_send.FIELDS:
        edit.add_argument("--" + field)
    confirm = commands.add_parser("confirm", help="Approve creating and sending the displayed sandbox invoice")
    confirm.add_argument("request_id")
    confirm.add_argument("approval")
    check = commands.add_parser("verify", help="Read back the sandbox invoice status")
    check.add_argument("request_id")
    args = parser.parse_args()
    if getattr(args, "llm", False) or getattr(args, "rag", False):
        try:
            from dotenv import load_dotenv
            from paypal_agent.orchestration import model_workflow
        except ImportError as error:
            parser.error(f'Install the AI extra with python -m pip install -e ".[ai]" ({error.name}).')
        load_dotenv(Path(".env"), override=False)
        if not os.getenv("GROQ_API_KEY"):
            parser.error("Set GROQ_API_KEY locally for the model-backed workflow.")
    if args.command == "docs":
        if args.rag:
            from paypal_agent.orchestration.model_workflow import rag_lookup
            output = rag_lookup(args.query)
        else:
            output = passage_search(args.query)
        print(json.dumps(output, indent=2))
        return
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db, timeout=20)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        if args.command == "status":
            if args.request_id:
                row = db.execute("SELECT summary FROM requests WHERE id=?", (args.request_id,)).fetchone()
            else:
                row = db.execute("SELECT summary FROM requests ORDER BY rowid DESC LIMIT 1").fetchone()
            output = json.loads(row[0]) if row else {"status": "unknown_request"}
        elif args.command == "resume":
            output = resume_lookup(db, args.request_id, args.invoice_id)
        elif args.command in ("details", "confirm", "verify"):
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT summary FROM requests WHERE id=?", (args.request_id,)).fetchone()
            state = json.loads(row[0]) if row else {}
            if state.get("action") != "create_and_send_invoice":
                output = {"status": "unknown_invoice_request"}
            else:
                try:
                    if args.command == "details":
                        output = invoice_send.details(db, state, {k: getattr(args, k) for k in invoice_send.FIELDS})
                    elif args.command == "confirm" and state["status"] != "awaiting_confirmation":
                        output = state
                    else:
                        adapter = invoice_send.InvoiceWriter(sandbox_token())
                        if args.command == "verify":
                            output = invoice_send.verify(db, state, adapter)
                        else:
                            output = invoice_send.dispatch(db, state, args.approval, adapter)
                except ValueError as error:
                    output = {**state, "message": str(error)}
        elif re.fullmatch(r"send (?:an? )?invoice(?: for \$?[0-9]+(?:\.\d{1,2})?)?", args.query.strip(), re.I):
            output = invoice_send.start(db)
            amount = re.search(r"[0-9]+(?:\.\d{1,2})?$", args.query.strip())
            if amount:
                try:
                    output = invoice_send.details(db, output, {"amount": amount.group()})
                except ValueError as error:
                    output["message"] = str(error)
        else:
            output = execute_lookup(args.query, args.sandbox, args.llm)
            output["request_id"] = uuid4().hex
            db.execute("INSERT INTO requests VALUES (?, ?)", (output["request_id"], stored_summary(output)))
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
