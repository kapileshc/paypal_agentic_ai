"""Explicitly approved, single-merchant sandbox invoice sends."""
import hashlib
import json
import re
from decimal import Decimal
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from uuid import uuid4

from paypal_agent.observability.tracing import operation
from paypal_agent.adapters.invoices import NoRedirect, Sandbox, invoice_path


class InvoiceWriter(Sandbox):
    def post(self, path, body, expected):
        request = Request("https://api-m.sandbox.paypal.com" + path,
                          data=json.dumps(body).encode(), method="POST",
                          headers={"Authorization": "Bearer " + self.token,
                                   "Content-Type": "application/json", "Prefer": "return=representation"})
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            if response.status not in expected:
                raise ValueError("Unexpected sandbox HTTP status")
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("Oversized sandbox response")
            data = json.loads(raw) if raw else {}
            if not isinstance(data, dict):
                raise ValueError("Expected a sandbox response object")
            return data

    def create(self, proposal, reference):
        money = {"value": proposal["amount"], "currency_code": proposal["currency"]}
        body = {"detail": {"currency_code": proposal["currency"], "reference": reference,
                           "invoice_number": "INV-" + reference[:21]},
                "primary_recipients": [{"billing_info": {"email_address": proposal["recipient"]}}],
                "items": [{"name": proposal["item"], "quantity": "1", "unit_amount": money}]}
        result = self.post(invoice_path(), body, {201})
        identifier = result.get("id")
        if not identifier and isinstance(result.get("href"), str):
            identifier = result["href"].rsplit("/", 1)[-1]
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("Missing created invoice ID")
        invoice_path(identifier)
        return identifier

    def send(self, identifier):
        self.post(invoice_path(identifier) + "/send", {"send_to_recipient": True}, {200, 202})


FIELDS = ("recipient", "amount", "currency", "item")


def save(db, state):
    db.execute("UPDATE requests SET summary=? WHERE id=?", (json.dumps(state), state["request_id"]))
    db.commit()
    return state


def start(db):
    state = {"request_id": uuid4().hex, "action": "create_and_send_invoice", "source": "PayPal sandbox",
             "status": "awaiting_input", "proposal": {}, "missing": list(FIELDS)}
    db.execute("INSERT INTO requests VALUES (?, ?)", (state["request_id"], json.dumps(state)))
    return state


def details(db, state, values):
    if state["status"] not in ("awaiting_input", "awaiting_confirmation", "draft_rejected"):
        return state
    proposal = dict(state["proposal"])
    for key, value in values.items():
        if value is None:
            continue
        value = value.strip()
        if key == "amount":
            if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,2})?", value) or Decimal(value) <= 0:
                raise ValueError("Enter a positive amount with up to two decimal places.")
            value = format(Decimal(value), ".2f")
        if key == "currency" and value.upper() not in {"USD", "EUR", "GBP"}:
            raise ValueError("Supported currencies are USD, EUR and GBP.")
        if key == "recipient" and (len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value)):
            raise ValueError("Enter a sandbox recipient email.")
        if key == "item" and not (1 <= len(value) <= 200):
            raise ValueError("Enter an item name of 1 to 200 characters.")
        proposal[key] = value.upper() if key == "currency" else value
    state.update(proposal=proposal, missing=[k for k in FIELDS if k not in proposal])
    if not state["missing"]:
        state.update(status="awaiting_confirmation", approval=hashlib.sha256(
            json.dumps([state["request_id"], proposal, state.get("review_revision", 0)], sort_keys=True).encode()).hexdigest()[:16])
    return save(db, state)


def rejected_create(state):
    return (state.get("failed_step") == "creating" and state.get("http_status") == 422
            and not state.get("invoice_id"))


def record_error(state, error):
    state.update(http_status=error.code)
    try:
        payload = json.loads(error.read(16384))
    except (ValueError, OSError, HTTPException):
        return
    if not isinstance(payload, dict):
        return
    debug_id = payload.get("debug_id")
    if isinstance(debug_id, str) and re.fullmatch(r"[\w-]{1,64}", debug_id):
        state["provider_debug_id"] = debug_id
    details_list = payload.get("details")
    codes = [d.get("issue") for d in details_list if isinstance(d, dict)] if isinstance(details_list, list) else []
    state["provider_issues"] = [v for v in codes if isinstance(v,str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,100}",v)][:5]


def dispatch(db, state, approval, adapter):
    if state["status"] != "awaiting_confirmation":
        return state
    with operation("invoice.approval"):
        if approval != state["approval"]:
            raise ValueError("Confirmation does not match the current invoice proposal.")
    for key in ("failed_step", "http_status", "error", "provider_issues", "provider_debug_id"):
        state.pop(key, None)
    state.update(status="creating")
    save(db, state)  # Commit the claim before the first external effect.
    try:
        with operation("invoice.create"):
            state["invoice_id"] = adapter.create(state["proposal"], state["request_id"])
        state.update(status="sending")
        save(db, state)
        with operation("invoice.send"):
            adapter.send(state["invoice_id"])
    except (OSError, HTTPException, ValueError) as error:
        state.update(failed_step=state["status"], status="reconciling", error=type(error).__name__)
        if isinstance(error, HTTPError):
            record_error(state, error)
            if rejected_create(state):
                state.update(status="draft_rejected", review_revision=state.get("review_revision", 0)+1)
                state.pop("approval", None)
        return save(db, state)
    state.update(status="verifying")
    save(db, state)
    return verify(db, state, adapter)


def verify(db, state, adapter):
    # Serialize readback against other local verifiers. Never retry either POST.
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
        state = json.loads(db.execute("SELECT summary FROM requests WHERE id=?",
                                      (state["request_id"],)).fetchone()[0])
    if state["status"] not in ("verifying", "sending", "reconciling") or not state.get("invoice_id"):
        return state
    try:
        with operation("invoice.readback") as event:
            observed = adapter.read(state["invoice_id"])
            event["provider_status"] = observed["status"]
    except (OSError, HTTPException, ValueError) as error:
        state.update(status="reconciling", error=type(error).__name__)
    else:
        state["provider_status"] = observed["status"]
        state["status"] = "completed" if observed["status"] == "SENT" else "reconciling"
    return save(db, state)
