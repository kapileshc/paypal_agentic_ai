"""Optional, human-reviewed metadata enrichment for imported operations.

Deterministic structural metadata comes from ``catalog.ingestion``. This module
only *suggests* human-readable descriptions, tags and likely input fields for
pending operations. Suggestions are stored under ``operation["suggested"]`` and
never change ``review_status``, ``executable`` or ``contract``; an operator must
apply and review them explicitly.
"""
from paypal_agent.ai.models import Models


INSTRUCTIONS = (
    "You enrich API operation metadata for retrieval. For each operation return a concise "
    "one-sentence description, up to five lowercase tags, and likely input field names. "
    "Base this only on the method, path and source location given. Never claim that the "
    "operation is executable or that it was reviewed. Return JSON exactly as "
    '{"suggestions":[{"name":str,"description":str,"tags":[str],"input_fields":[str]}]}.'
)


def humanize(operation):
    path = operation.get("path", "")
    words = [w for w in path.replace("{", " ").replace("}", " ").replace(":", " ").split("/") if w]
    return " ".join(words).replace("-", " ").replace("_", " ").strip().title() or path


def fallback_description(operation):
    source = (operation.get("sources") or [{}])[0].get("location")
    base = f"{operation.get('method', 'GET').upper()} {operation.get('path', '')}".strip()
    return f"{base} ({source})" if source and source != "root" else base


def description_for(operation):
    contract = operation.get("contract") or {}
    suggested = operation.get("suggested") or {}
    return (contract.get("description") or suggested.get("description")
            or fallback_description(operation))


def _clean(value, size=300):
    return str(value).strip()[:size]


def suggest(operations, model=None, limit=25, batch_size=8):
    """Return (suggestions_by_name, warnings). Never mutates review state."""
    candidates = [op for op in operations
                  if not op.get("contract") and op.get("review_status") == "pending"][:limit]
    if not candidates:
        return {}, []
    model = model or Models()
    suggestions, warnings = {}, []
    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start:start + batch_size]
        try:
            reply = model.decide(INSTRUCTIONS, {"operations": [
                {"name": op["name"], "method": op.get("method"), "path": op.get("path"),
                 "source": (op.get("sources") or [{}])[0].get("location")} for op in chunk]})
            items = reply.get("suggestions") if isinstance(reply, dict) else None
            if not isinstance(items, list):
                raise ValueError("Expected a suggestions array.")
        except Exception as error:  # keep ingestion usable when generation is unavailable
            warnings.append(f"Enrichment batch {start // batch_size + 1} failed: {type(error).__name__}")
            break
        names = {op["name"] for op in chunk}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str) or item["name"] not in names:
                continue
            description = item.get("description")
            description = _clean(description) if isinstance(description, str) else ""
            if not description:
                continue
            suggestions[item["name"]] = {
                "description": description,
                "tags": [tag.lower() for tag in clean_strings(item.get("tags"), 40, 5)],
                "input_fields": clean_strings(item.get("input_fields"), 60, 10),
            }
    for operation in operations:
        if operation["name"] in suggestions:
            operation["suggested"] = suggestions[operation["name"]]
    return suggestions, warnings


def clean_strings(values, length, limit):
    if not isinstance(values, list):
        return []
    return [_clean(value, length) for value in values if isinstance(value, str) and value.strip()][:limit]
