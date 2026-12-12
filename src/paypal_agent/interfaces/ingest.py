"""Local ingestion service: analyze, apply, and index an uploaded collection.

The React UI posts JSON to the Vite server, which spawns this module with the
payload on stdin. Responses are always JSON on stdout so the UI can render
validation errors without a server crash.
"""
import json
import os
from pathlib import Path
import re
import shutil
import sys
from datetime import datetime, timezone
from uuid import uuid4

from dotenv import load_dotenv

from paypal_agent.catalog import indexer
from paypal_agent.catalog.enrichment import suggest
from paypal_agent.catalog.ingestion import import_collection, response_shapes
from paypal_agent.discovery.vector_store import BACKENDS, active_backend, set_backend

STAGING = Path(".local/ingest")
CATALOG = Path("catalog")
CATALOG_FILES = ("paypal_tools.json", "import_report.json", "response_shapes.json")
TOKEN = re.compile(r"^[a-f0-9]{16}$")


def counts(operations):
    tally = {}
    for operation in operations:
        tally[operation.get("review_status", "unknown")] = tally.get(operation.get("review_status", "unknown"), 0) + 1
    return {"operations": len(operations), "executable": sum(1 for op in operations if op.get("executable")),
            "by_status": tally}


def load_operations(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))["operations"]


def diff(old, new):
    previous = {op["name"]: op for op in old}
    current = {op["name"]: op for op in new}
    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    changed = sorted(name for name in set(current) & set(previous)
                     if (previous[name].get("method"), previous[name].get("path"),
                         previous[name].get("review_status"), previous[name].get("contract"))
                     != (current[name].get("method"), current[name].get("path"),
                         current[name].get("review_status"), current[name].get("contract")))
    return {"added": added, "removed": removed, "changed": changed,
            "counts": {"added": len(added), "removed": len(removed), "changed": len(changed)}}


def analyze(payload):
    collection = payload.get("collection")
    if isinstance(collection, str):
        raw = collection.encode()
        collection = json.loads(collection)
    else:
        raw = json.dumps(collection, sort_keys=True, separators=(",", ":")).encode()
    if not isinstance(collection, dict) or not isinstance(collection.get("item"), list):
        raise ValueError("Expected a Postman collection object with an 'item' array")
    operations, report = import_collection(collection)
    shapes = response_shapes(collection["item"])
    warnings = []
    suggestions = {}
    if payload.get("enrich"):
        if os.getenv("GROQ_API_KEY"):
            suggestions, warnings = suggest(operations, limit=int(payload.get("limit", 25)))
        else:
            warnings.append("GROQ_API_KEY is not set; skipped LLM suggestions.")
    token = uuid4().hex[:16]
    source_sha256 = __import__("hashlib").sha256(raw).hexdigest()
    output = STAGING / token
    output.mkdir(parents=True, exist_ok=True)
    payloads = {
        "paypal_tools.json": {"source_sha256": source_sha256, "operations": operations},
        "import_report.json": {"source_sha256": source_sha256, **report},
        "response_shapes.json": shapes,
        "enrichment.json": {"source_sha256": source_sha256, "suggestions": suggestions},
    }
    for filename, value in payloads.items():
        (output / filename).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    (output / "manifest.json").write_text(json.dumps({
        "token": token, "filename": payload.get("filename", "collection.json"),
        "created_at": datetime.now(timezone.utc).isoformat(), "enrich": bool(payload.get("enrich")),
        "source_sha256": source_sha256, "report": report, "warnings": warnings,
    }, indent=2) + "\n", encoding="utf-8")
    current = load_operations(CATALOG / "paypal_tools.json") if (CATALOG / "paypal_tools.json").exists() else []
    changes = diff(current, operations)
    return {
        "token": token, "outputDir": str(output), "filename": payload.get("filename"),
        "report": report, "counts": counts(operations), "diff": changes,
        "suggestions": [{"name": name, **value} for name, value in suggestions.items()],
        "enrichmentModel": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b") if payload.get("enrich") else None,
        "warnings": warnings, "responseShapes": len(shapes),
    }


def apply(payload):
    token = str(payload.get("token", ""))
    if not TOKEN.match(token):
        raise ValueError("Invalid ingestion token")
    staging = STAGING / token
    if not staging.is_dir():
        raise ValueError("Unknown ingestion token; analyze the collection again")
    backup = STAGING / "backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if CATALOG.is_dir():
        backup.mkdir(parents=True, exist_ok=True)
        for filename in CATALOG_FILES:
            if (CATALOG / filename).exists():
                shutil.copy2(CATALOG / filename, backup / filename)
    CATALOG.mkdir(parents=True, exist_ok=True)
    for filename in CATALOG_FILES:
        shutil.copy2(staging / filename, CATALOG / filename)
    operations = load_operations(CATALOG / "paypal_tools.json")
    return {"applied": True, "backup": str(backup), "token": token,
            "counts": counts(operations)}


def build_index(payload):
    token = str(payload.get("token", "") or "")
    backend = payload.get("backend") or active_backend()
    if payload.get("backend"):
        set_backend(backend)
    source = CATALOG / "paypal_tools.json"
    if token:
        if not TOKEN.match(token):
            raise ValueError("Invalid ingestion token")
        source = STAGING / token / "paypal_tools.json"
    if not source.exists():
        raise ValueError("No catalog found; analyze and apply a collection first")
    from paypal_agent.ai.models import Models
    operations = load_operations(source)
    result = indexer.build(operations, Models(), directory=payload.get("directory", indexer.DEFAULT_DIRECTORY),
                           backend=backend)
    return {"indexed": True, "source": str(source), **result}


def status(payload=None):
    backend = (payload or {}).get("backend") or active_backend()
    operations = load_operations(CATALOG / "paypal_tools.json") if (CATALOG / "paypal_tools.json").exists() else []
    return {"backend": backend, "backends": list(BACKENDS), "catalog": counts(operations),
            "index": indexer.status(backend=backend),
            "staged": sorted(path.name for path in STAGING.iterdir()
                             if path.is_dir() and TOKEN.match(path.name))[:20] if STAGING.is_dir() else []}


def switch_backend(payload):
    backend = set_backend(str(payload.get("backend", "")))
    return status({"backend": backend})


def main():
    load_dotenv(Path(".env"), override=False)
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        action = payload.get("action", "status")
        handlers = {"analyze": analyze, "apply": apply, "index": build_index,
                    "status": status, "switch": switch_backend}
        if action not in handlers:
            raise ValueError(f"Unknown action: {action}")
        result = handlers[action](payload)
    except Exception as error:
        print(json.dumps({"error": str(error), "error_type": type(error).__name__}))
        return
    print(json.dumps(result))


if __name__ == "__main__":
    main()
