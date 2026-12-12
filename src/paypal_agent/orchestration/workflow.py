"""Offline planner for a fixed set of supported invoice-read intents."""
import re

from paypal_agent.adapters.invoice_contracts import BASE_NAME, READ_SCOPE, discovery_registry


def run(query, operations, scopes, adapter):
    if READ_SCOPE not in scopes:
        return {"status": "denied"}
    query = query.strip()
    if re.fullmatch(r"(?:please )?(?:list|show)(?: my| all)? invoices[?.!]?", query, re.I):
        name, invoice_id, search = BASE_NAME, None, "list invoices page"
    else:
        match = re.fullmatch(
            r"(?:what is the |what's the |show |get )?(?:status of invoice|invoice status|invoice details)"
            r"(?: (?:for )?([A-Za-z0-9_-]+))?[?.!]?", query, re.I)
        if not match:
            return {"status": "unsupported"}
        invoice_id = match.group(1)
        name, search = BASE_NAME + "_invoice_id", "invoice status details"
    registry = discovery_registry(operations)
    candidates = registry.ranked_search(search, scopes)
    trace = {"candidates": [tool.name for tool in candidates], "source": adapter.source}
    if name not in trace["candidates"]:
        return {**trace, "status": "unsupported"}
    trace["selected"] = name
    if name != BASE_NAME and invoice_id is None:
        return {**trace, "status": "awaiting_input", "message": "Which invoice ID should I look up?"}
    try:
        result = adapter.read(invoice_id)
    except (OSError, ValueError) as error:
        return {**trace, "status": "failed", "error": type(error).__name__,
                "message": str(error) if isinstance(error, ValueError) else "Sandbox request failed."}
    return {**trace, "status": "completed", "result": result}
