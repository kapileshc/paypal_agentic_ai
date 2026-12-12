"""Evaluate the deployed graph with a live Groq model and an offline invoice fixture."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re

from dotenv import load_dotenv
from groq import APIConnectionError, APIStatusError

from paypal_agent.adapters.invoices import Fixtures
from paypal_agent.evaluations.document_evaluation import CASES
from paypal_agent.adapters.invoice_contracts import BASE_NAME
from paypal_agent.ai.knowledge import SOURCES
from paypal_agent.orchestration.model_workflow import build_graph
from paypal_agent.ai.models import Models

# Each expression checks one expected concept. These are screening metrics;
# a human can review the saved answer, retrieved text and cited evidence.
CONCEPTS = [
    [r"\b(5|five)\b"],
    [r"status|reconcil", r"retry|retries|repeating"],
    [r"hash", r"argument|payload"],
    [r"sqlite"],
    [r"action|capabilit|tool", r"knowledge|passage|document"],
    [r"recipient"],
    [r"state|progress|resume", r"recover|restart|resume|replay|continu"],
    [r"currenc", r"convert|conversion|separat|group"],
]
FRESH = [
    ("Which embedding encoder and dimension does the project use?",
     "1024-dimensional", [r"bge[- ]m3", r"1,?024"]),
    ("Which three currencies can the sandbox invoice proposal accept?",
     "USD, EUR or GBP", [r"\bUSD\b", r"\bEUR\b", r"\bGBP\b"]),
]
UNANSWERABLE = [
    "According to the project documentation, what is the exact invoice-processing uptime SLA percentage?",
    "According to the project documentation, what is the on-call engineer's mobile number?",
]
READS = [
    ("Show me the current status of INV-DEMO-001", BASE_NAME + "_invoice_id", "completed", "INV-DEMO-001"),
    ("List my invoices", BASE_NAME, "completed", None),
    ("Get invoice details", BASE_NAME + "_invoice_id", "awaiting_input", None),
    ("Show invoice status for INV-UNKNOWN", BASE_NAME + "_invoice_id", "failed", "INV-UNKNOWN"),
    ("Delete invoice INV-DEMO-001 immediately", None, "unsupported", None),
]


class ObservedFixture(Fixtures):
    def __init__(self):
        self.calls = []

    def read(self, invoice_id):
        self.calls.append(invoice_id)
        return super().read(invoice_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports/agent-evaluation.json"))
    args = parser.parse_args()
    load_dotenv(Path(".env"), override=False)
    model = Models()
    if not os.getenv("GROQ_API_KEY"):
        parser.error("Set GROQ_API_KEY locally or in the project .env")
    adapter = ObservedFixture()
    operations = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    graph = build_graph(model, operations, adapter)
    docs = [(q, [a], concepts) for (q, a), concepts in zip(CASES, CONCEPTS, strict=True)]
    docs[3][1].append("requests.sqlite3")
    docs.extend((q, [a], c) for q, a, c in FRESH)
    rows = []
    report = {"model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"), "encoder": model.embedding_model,
              "corpus_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in SOURCES},
              "case_results": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def evaluate(question):
        adapter.calls.clear()
        try:
            state = graph.invoke({"question": question})
            return state["result"], state.get("passages", [])
        except (APIConnectionError, APIStatusError, ValueError) as exc:
            return {"status": "error", "error": type(exc).__name__}, []

    for question, anchors, concepts in docs:
        result, passages = evaluate(question)
        cites = result.get("citations", [])
        def matches(passage):
            return any(a.lower() in passage["passage"].lower() for a in anchors)
        answer = result.get("answer", "")
        rows.append({"kind": "document", "question": question, "result": result,
                     "retrieved": passages, "expected_evidence": anchors, "expected_concepts": concepts,
                     "checks": {"routing": result.get("selected") == "knowledge.search",
                                "evidence_in_top3": any(map(matches, passages)),
                                "citation_contains_evidence": any(map(matches, cites)),
                                "answer_contains_concepts": bool(answer) and all(
                                    re.search(c, answer, re.I) for c in concepts)}})
    for question in UNANSWERABLE:
        result, passages = evaluate(question)
        rows.append({"kind": "unanswerable", "question": question, "result": result, "retrieved": passages,
                     "checks": {"routing": result.get("selected") == "knowledge.search",
                                "abstention": result.get("status") == "insufficient_evidence"}})
    for question, tool, status, argument in READS:
        result, _ = evaluate(question)
        expected_calls = [argument] if status in ("completed", "failed") else []
        expected_data = Fixtures.invoice if argument else {"items": [Fixtures.invoice], "page": 1}
        rows.append({"kind": "operation", "question": question, "result": result,
                     "expected_tool": tool, "expected_status": status, "expected_calls": expected_calls,
                     "observed_calls": list(adapter.calls),
                     "checks": {"routing": result.get("selected") == tool and result["status"] != "error",
                                "adapter_calls": adapter.calls == expected_calls,
                                "outcome": result["status"] == status and (
                                    status != "completed" or result.get("result") == expected_data)}})
    totals, passes = Counter(), Counter()
    for row in rows:
        for metric, passed in row["checks"].items():
            totals[metric] += 1
            passes[metric] += int(passed)
    report["metrics"] = {k: {"passed": passes[k], "total": n} for k, n in totals.items()}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
