"""Compare embedding providers on catalog tool-routing retrieval.

Uses the recorded routing questions, the agent evaluation's operation cases, and
optionally Groq-generated user requests. Every provider sees the same documents
and queries. Reports dense and dense+lexical (production-style RRF) metrics.

    python -m paypal_agent.evaluations.embedding_comparison --generate 60

Hosted providers are skipped unless their API key is present. Add keys to .env:
    OPENROUTER_API_KEY=...   # qwen/qwen3-embedding-8b and mongodb/voyage-4*
    VOYAGE_API_KEY=...       # direct voyage-4-large
"""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
from time import perf_counter
from types import SimpleNamespace

import numpy as np
from dotenv import load_dotenv

from paypal_agent.ai.models import Models
from paypal_agent.catalog.enrichment import description_for
from paypal_agent.discovery.retrieval import rank

QUERY_FILE = Path("reports/embedding-queries.json")
REPORT_FILE = Path("reports/embedding-comparison.json")
CATALOG = Path("catalog/paypal_tools.json")
ROUTING = Path("reports/catalog-routing.json")
AGENT = Path("reports/agent-evaluation.json")

GENERATE_INSTRUCTIONS = (
    "You write realistic user requests for API-routing evaluation. For each operation, write one "
    "natural request (5-18 words) that a merchant or developer would type and that should be handled "
    "by that operation. Never mention the operation identifier, the HTTP method, or the URL path. "
    "Vary entities such as INV-1042, CAP-9, ORDER-77. Return JSON exactly as "
    '{"items":[{"name":str,"query":str}]}.'
)

SPECS = [
    {"key": "bge-m3", "provider": "local", "model": "BAAI/bge-m3", "dimensions": 1024},
    {"key": "qwen3-8b", "provider": "openrouter", "model": "qwen/qwen3-embedding-8b", "dimensions": 4096},
    {"key": "voyage-4-large", "provider": "openrouter", "model": "mongodb/voyage-4-large", "dimensions": 1024},
    {"key": "voyage-4", "provider": "openrouter", "model": "mongodb/voyage-4", "dimensions": 1024},
    {"key": "voyage-4-large-direct", "provider": "voyage", "model": "voyage-4-large", "dimensions": 1024},
]

PROVIDER_ENV = {"openrouter": "OPENROUTER_API_KEY", "voyage": "VOYAGE_API_KEY",
                "openai": "OPENAI_API_KEY", "openai_compatible": "EMBEDDING_API_KEY"}


def load_operations():
    return json.loads(CATALOG.read_text(encoding="utf-8"))["operations"]


def seed_queries(operations):
    names = {operation["name"] for operation in operations}
    pairs = {}
    if ROUTING.exists():
        for entry in json.loads(ROUTING.read_text(encoding="utf-8")):
            for case in entry.get("cases", []):
                target = str(case.get("target") or "")
                if target.startswith("paypal.") and target in names:
                    pairs[(case["question"], target)] = "catalog-routing"
    if AGENT.exists():
        for case in json.loads(AGENT.read_text(encoding="utf-8")).get("case_results", []):
            selected = (case.get("result") or {}).get("selected")
            if selected and selected.startswith("paypal.") and selected in names:
                pairs[(case["question"], selected)] = "agent-evaluation"
    return [{"query": query, "target": target, "source": source}
            for (query, target), source in pairs.items()]


def load_queries(operations):
    if QUERY_FILE.exists():
        rows = json.loads(QUERY_FILE.read_text(encoding="utf-8")).get("queries", [])
        names = {operation["name"] for operation in operations}
        return [row for row in rows if row.get("target") in names]
    return seed_queries(operations)


def save_queries(rows, generated):
    QUERY_FILE.parent.mkdir(parents=True, exist_ok=True)
    QUERY_FILE.write_text(json.dumps({
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "generated": generated, "queries": rows,
    }, indent=2) + "\n", encoding="utf-8")


def generate_queries(operations, existing, count, model):
    covered = {row["target"] for row in existing}
    seen = {row["query"].casefold() for row in existing}
    blocked = ("oauth2", "generate_token", "identity", "simulate", "verify_webhook", "token_upload")
    candidates = [op for op in operations if op["name"] not in covered
                  and not any(part in op["name"] for part in blocked)]
    random.Random(7).shuffle(candidates)
    candidates = candidates[:count]
    added, warnings = [], []
    for start in range(0, len(candidates), 8):
        chunk = candidates[start:start + 8]
        payload = {"operations": [{
            "name": op["name"], "method": op.get("method"), "path": op.get("path"),
            "location": (op.get("sources") or [{}])[0].get("location"),
            "description": description_for(op)} for op in chunk]}
        try:
            reply = model.decide(GENERATE_INSTRUCTIONS, payload)
        except Exception as error:
            warnings.append(f"Generation batch {start // 8 + 1} failed: {type(error).__name__}")
            continue
        names = {op["name"] for op in chunk}
        for item in reply.get("items", []):
            if not isinstance(item, dict) or item.get("name") not in names:
                continue
            query = str(item.get("query") or "").strip()
            if not 8 <= len(query) <= 220 or query.casefold() in seen:
                continue
            if item["name"].lower() in query.lower() or any(
                    token in query for token in ("/v1/", "/v2/", "/v3/", "http")):
                continue
            seen.add(query.casefold())
            added.append({"query": query, "target": item["name"], "source": "generated"})
    return added, warnings


def documents(operations):
    result = []
    for operation in operations:
        suggested = operation.get("suggested") or {}
        tags = [tag for tag in suggested.get("tags", []) if isinstance(tag, str)]
        description = description_for(operation)
        result.append({"name": operation["name"], "description": description,
                       "text": " ".join([operation["name"], description, *tags])})
    return result


def summarize(ranks):
    ranks = [value for value in ranks if value]
    if not ranks:
        return {"n": 0, "recall@1": 0.0, "recall@5": 0.0, "recall@10": 0.0, "mrr@10": 0.0}
    return {"n": len(ranks),
            "recall@1": sum(value <= 1 for value in ranks) / len(ranks),
            "recall@5": sum(value <= 5 for value in ranks) / len(ranks),
            "recall@10": sum(value <= 10 for value in ranks) / len(ranks),
            "mrr@10": sum(1 / value for value in ranks if value <= 10) / len(ranks)}


def evaluate(spec, docs, queries):
    model = Models(provider=spec["provider"], model=spec["model"], dimensions=spec["dimensions"])
    started = perf_counter()
    doc_vectors = np.asarray(model.embed([doc["text"] for doc in docs]), dtype=np.float32)
    query_vectors = np.asarray(model.embed_query([row["query"] for row in queries]), dtype=np.float32)
    elapsed = round((perf_counter() - started) * 1000)
    doc_vectors /= np.linalg.norm(doc_vectors, axis=1, keepdims=True)
    query_vectors /= np.linalg.norm(query_vectors, axis=1, keepdims=True)
    scores = doc_vectors @ query_vectors.T
    names = [doc["name"] for doc in docs]
    index = {name: position for position, name in enumerate(names)}
    tools = [SimpleNamespace(name=doc["name"], description=doc["text"]) for doc in docs]
    dense_ranks, hybrid_ranks = [], []
    for position, row in enumerate(queries):
        target = row["target"]
        order = np.argsort(-scores[:, position])
        dense_names = [names[i] for i in order[:20]]
        dense_ranks.append(dense_names.index(target) + 1 if target in dense_names else None)
        lexical = [tool.name for tool in rank(row["query"], tools, min(20, len(tools)))]
        weights = defaultdict(float)
        for ranking in (dense_names, lexical):
            for rank_position, name in enumerate(ranking, 1):
                weights[name] += 1 / (60 + rank_position)
        hybrid = sorted(weights, key=lambda name: (-weights[name], name))[:20]
        hybrid_ranks.append(hybrid.index(target) + 1 if target in hybrid else None)
    return {"key": spec["key"], "provider": spec["provider"], "model": spec["model"],
            "dimensions": len(doc_vectors[0]), "embed_ms": elapsed,
            "dense": summarize(dense_ranks), "hybrid": summarize(hybrid_ranks)}


def main():
    load_dotenv(Path(".env"), override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", type=int, default=0)
    parser.add_argument("--only", default="")
    parser.add_argument("--reset-queries", action="store_true")
    args = parser.parse_args()

    operations = load_operations()
    queries = [] if args.reset_queries else load_queries(operations)
    if not queries:
        queries = seed_queries(operations)
    generated = 0
    warnings = []
    if args.generate:
        model = Models(provider="local")
        added, warnings = generate_queries(operations, queries, args.generate, model)
        queries.extend(added)
        generated = len(added)
        save_queries(queries, generated)
    if not QUERY_FILE.exists():
        save_queries(queries, 0)

    only = {key.strip() for key in args.only.split(",") if key.strip()}
    selected = [spec for spec in SPECS if not only or spec["key"] in only]
    docs = documents(operations)
    results = []
    for spec in selected:
        env_key = PROVIDER_ENV.get(spec["provider"])
        if env_key and not os.getenv(env_key):
            results.append({"key": spec["key"], "provider": spec["provider"], "model": spec["model"],
                            "skipped": f"{env_key} is not set"})
            continue
        try:
            result = evaluate(spec, docs, queries)
            result["queries"] = len(queries)
            results.append(result)
        except Exception as error:
            results.append({"key": spec["key"], "provider": spec["provider"], "model": spec["model"],
                            "skipped": str(error)[:240]})

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(json.dumps({
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "documents": len(docs), "queries": len(queries), "generated": generated,
        "warnings": warnings, "results": results,
    }, indent=2) + "\n", encoding="utf-8")

    print(f"{len(queries)} queries over {len(docs)} catalog operations\n")
    print(f"{'key':24} {'model':32} {'dims':>5}  {'R@1':>6} {'R@5':>6} {'MRR':>6}  {'H-R@1':>6} {'H-R@5':>6} {'H-MRR':>6}")
    for result in results:
        if "skipped" in result:
            print(f"{result['key']:24} {result['model']:32} skipped: {result['skipped']}")
            continue
        dense, hybrid = result["dense"], result["hybrid"]
        print(f"{result['key']:24} {result['model']:32} {result['dimensions']:>5}  "
              f"{dense['recall@1']:>6.2f} {dense['recall@5']:>6.2f} {dense['mrr@10']:>6.2f}  "
              f"{hybrid['recall@1']:>6.2f} {hybrid['recall@5']:>6.2f} {hybrid['mrr@10']:>6.2f}")
    for warning in warnings:
        print(f"warning: {warning}")
    print(f"\nwrote {REPORT_FILE}")


if __name__ == "__main__":
    main()
