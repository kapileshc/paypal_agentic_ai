"""Build a content-addressed vector index for an imported tool catalog."""
from hashlib import sha256
import json
import time

from paypal_agent.catalog.enrichment import description_for
from paypal_agent.discovery.vector_store import active_backend, describe, list_collections, store_for


DEFAULT_DIRECTORY = ".local/catalog-index"


def records(operations):
    indexed = []
    for operation in operations:
        suggested = operation.get("suggested") or {}
        contract = operation.get("contract") or {}
        description = description_for(operation)
        tags = [tag for tag in suggested.get("tags", []) if isinstance(tag, str)]
        text = " ".join([operation["name"], description, *tags])
        indexed.append({
            "id": operation["name"],
            "text": text,
            "metadata": {
                "name": operation["name"],
                "method": operation.get("method", ""),
                "path": operation.get("path", "")[:500],
                "review_status": operation.get("review_status", ""),
                "executable": bool(operation.get("executable")),
                "family": str(contract.get("family") or suggested.get("family") or ""),
                "tags": ",".join(tags)[:200],
            },
        })
    return indexed


def build(operations, model, directory=DEFAULT_DIRECTORY, backend=None):
    started = time.time()
    backend = (backend or active_backend()).lower()
    indexed = records(operations)
    signature = json.dumps([model.embedding_model, model.dimensions,
                            [(r["id"], r["text"]) for r in indexed]], sort_keys=True)
    collection = "catalog_" + sha256(signature.encode()).hexdigest()[:24]
    with store_for(str(directory), collection, backend=backend) as store:
        if store.count() != len(indexed):
            for offset in range(0, len(indexed), 32):
                batch = indexed[offset:offset + 32]
                store.upsert(
                    ids=[r["id"] for r in batch],
                    embeddings=model.embed([r["text"] for r in batch]),
                    documents=[r["text"] for r in batch],
                    metadatas=[r["metadata"] for r in batch])
        count = store.count()
    location = describe(directory, backend)
    return {"backend": backend, "collection": collection, "count": count,
            "dimensions": model.dimensions, "encoder": model.embedding_model,
            "directory": location["directory"], "operations": len(operations),
            "elapsedMs": round((time.time() - started) * 1000)}


def status(directory=DEFAULT_DIRECTORY, backend=None):
    backend = (backend or active_backend()).lower()
    location = describe(directory, backend)
    collections = list_collections(directory, backend)
    return {"exists": bool(collections), "backend": backend,
            "directory": location["directory"], "collections": collections}
