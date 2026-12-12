"""Import structural metadata from the supplied PayPal Postman v2.1 collection."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from paypal_agent.adapters.invoice_contracts import reviewed_contract
from paypal_agent.adapters.merchant_reads import REVIEWED_PATHS


def requests(items, parents=(), auth="unspecified"):
    for item in items:
        source = (*parents, item["name"])
        inherited = item.get("auth", {}).get("type", auth) if item.get("auth") else auth
        if "item" in item:
            yield from requests(item["item"], source, inherited)
        else:
            request = item["request"]
            yield source, request, (request.get("auth") or {}).get("type", inherited)


def import_collection(data):
    if data["info"]["schema"].split("/")[-2:] != ["v2.1.0", "collection.json"]:
        raise ValueError("Expected a Postman v2.1 collection")
    operations = {}
    count = 0
    for source, request, auth in requests(data["item"], auth=(data.get("auth") or {}).get("type", "unspecified")):
        count += 1
        url = request["url"]
        if not isinstance(url, dict) or url.get("host") != ["{{base_url}}"]:
            raise ValueError(f"Unsupported URL template for {source}")
        method = request["method"]
        path = "/" + "/".join(url["path"])
        key = (method, path)
        if key not in operations:
            slug = re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_")
            operations[key] = {
                "name": f"paypal.{method.lower()}.{slug}", "method": method,
                "path": path, "path_parameters": re.findall(r"/:([^/]+)", path),
                "review_status": "pending", "executable": False, "sources": [],
            }
        body = request.get("body") or {}
        operations[key]["sources"].append({
            "location": list(source), "auth_type": auth,
            "query_parameters": [q["key"] for q in url.get("query", []) if q.get("key")],
            "header_names": [h["key"] for h in request.get("header", []) if h.get("key")],
            "body_mode": body.get("mode"),
            "variable_references": sorted(set(re.findall(r"\{\{([\w.-]+)\}\}", json.dumps(request)))),
        })
    catalog = [operations[key] for key in sorted(operations)]
    reviewed = 0
    workflow_steps = 0
    for operation in catalog:
        contract = reviewed_contract(operation["method"], operation["path"], operation["name"])
        if contract:
            operation.update(review_status="reviewed_for_discovery", contract=contract,
                             executable=True, adapters=["fixture", "paypal_sandbox_read"])
            reviewed += 1
        elif operation["method"] == "GET" and operation["path"] in REVIEWED_PATHS:
            operation.update(review_status="reviewed_chat_read", executable=True, adapters=["fixture","paypal_sandbox_read"])
            reviewed += 1
        elif operation["method"] == "POST" and operation["path"] in (
                "/v2/invoicing/invoices", "/v2/invoicing/invoices/:invoice_id/send"):
            operation.update(review_status="approval_workflow_only", executable=True,
                             adapters=["paypal_sandbox_create_and_send"])
            workflow_steps += 1
    if len({op["name"] for op in catalog}) != len(catalog):
        raise ValueError("Generated tool identifiers collide")
    return catalog, {"request_entries": count, "unique_method_paths": len(catalog),
                     "pending_review": len(catalog) - reviewed - workflow_steps,
                     "reviewed_for_discovery": reviewed, "approval_workflow_only": workflow_steps,
                     "executable": reviewed + workflow_steps,
                     "repeated_operations": [op["name"] for op in catalog if len(op["sources"]) > 1]}


def response_shapes(items):
    """Export status and field names only; saved values may contain credentials or personal data."""
    shapes = {}
    for item in items:
        if "item" in item:
            shapes.update(response_shapes(item["item"]))
            continue
        req = item["request"]
        path = "/".join(req["url"]["path"])
        slug = re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_")
        name = f"paypal.{req['method'].lower()}.{slug}"
        responses = [r for r in item.get("response", []) if isinstance(r.get("code"), int)]
        if not responses:
            shapes[name] = {"status":"unrecorded", "fields":[]}
            continue
        saved = next((r for r in responses if 200 <= r["code"] < 300), responses[0])
        try:
            body = json.loads(saved.get("body") or "null")
        except ValueError:
            body = None
        try:
            request_body = json.loads((req.get("body") or {}).get("raw") or "{}")
        except ValueError:
            request_body = {}
        shapes[name] = {"status":saved["code"], "fields":sorted(body) if isinstance(body,dict) else [],
                        "body_fields":sorted(request_body) if isinstance(request_body,dict) else []}
    return shapes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=Path)
    parser.add_argument("--output", type=Path, default=Path("catalog"))
    args = parser.parse_args()
    raw = args.collection.read_bytes()
    operations, report = import_collection(json.loads(raw))
    version = hashlib.sha256(raw).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, payload in [
        ("paypal_tools.json", {"source_sha256": version, "operations": operations}),
        ("import_report.json", {"source_sha256": version, **report}),
        ("response_shapes.json", response_shapes(json.loads(raw)["item"])),
    ]:
        (args.output / filename).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
