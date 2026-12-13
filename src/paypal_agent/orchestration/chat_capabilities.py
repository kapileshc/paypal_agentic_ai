"""Trusted chat capabilities. Preparing an invoice stores a proposal locally."""
import json
import re

from paypal_agent.adapters import invoice_send
from paypal_agent.adapters.invoice_contracts import READ_SCOPE
from paypal_agent.orchestration.model_workflow import Capability
from paypal_agent.catalog.registry import Tool, terms

from paypal_agent.adapters.merchant_reads import SCOPES, merchant_capabilities

CHAT_SCOPES = SCOPES | frozenset({READ_SCOPE, "knowledge:read", "system:read", "invoice:prepare"})


def chat_capabilities(db, mode):
    def prepare(args, question, available):
        values = {}
        for key, value in args.items():
            value = str(value)
            # Only prefill literal details in the user's request. Missing fields are collected in chat.
            if re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", question, re.I):
                values[key] = value
        with db:
            state = invoice_send.start(db)
            state.update(chat_mode=mode, source="Local simulation" if mode == "demo" else "PayPal sandbox")
            state = invoice_send.details(db, state, values)
        return {"status": state["status"], "conversation": state}

    def system_search(args, question, available):
        if args["target"] == "history":
            row = db.execute("SELECT summary FROM requests ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                last = json.loads(row[0])
                message = f"Your last request ({last.get('selected') or last.get('action', 'lookup')}) is {last['status'].replace('_', ' ')}."
                if last.get("provider_status"):
                    message += f" Provider status: {last['provider_status']}."
            else:
                message = "There are no earlier requests in this chat database."
        else:
            query = terms(args.get("query", ""))
            matches = sorted(available.values(), key=lambda t: t.name)
            if query:
                matches = [t for t in matches if any(
                    word.rstrip("s") in (t.name + " " + t.description).lower() for word in query)]
            message = "\n".join(f"{t.name} - {t.description}" for t in matches[:20]) or "No matching available tools."
        return {"status": "completed", "source": "Local system search", "message": message}

    invoice_fields = {field: {"type": "string", "minLength": 1, "maxLength": 254}
                      for field in invoice_send.FIELDS}
    invoice_fields["amount"]["type"] = ["string", "number"]
    return [
        *merchant_capabilities(mode),
        Capability(Tool("invoice.prepare", "Prepare a new invoice to bill or charge a customer, collect details and request approval.",
                        frozenset({"invoice:prepare"})),
                   {"type": "object", "properties": invoice_fields, "additionalProperties": False},
                   prepare, finish_turn=True),
        Capability(Tool("system.search", "Find available tools or check the last request status in local history.",
                        frozenset({"system:read"})),
                   {"type": "object", "properties": {"target": {"enum": ["capabilities", "history"]},
                    "query": {"type": "string", "description": "Optional capability topic such as invoice", "maxLength": 100}},
                    "required": ["target"], "additionalProperties": False}, system_search, finish_turn=True)
    ]
