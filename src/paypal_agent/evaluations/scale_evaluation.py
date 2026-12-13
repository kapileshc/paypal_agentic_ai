"""Compare retrieval and bounded live tool selection on the same scale fixtures."""
import argparse
import json
from pathlib import Path

from dotenv import load_dotenv
from paypal_agent.adapters.invoice_contracts import BASE_NAME, READ_SCOPE
from paypal_agent.ai.models import Models
from paypal_agent.catalog.registry import Tool
from paypal_agent.discovery.tool_index import ToolIndex, shortlist

# Query wording is independent of indexed Postman request names.
CASES = [
    ("Browse my merchant billing records one page at a time", BASE_NAME),
    ("Pull up the invoice register", BASE_NAME),
    ("Has invoice INV-DEMO-001 been paid yet?", BASE_NAME + "_invoice_id"),
    ("Fetch the details for billing document INV-DEMO-001", BASE_NAME + "_invoice_id"),
    ("Read the engineering guide about payment timeouts", "knowledge.search"),
    ("Find supporting documentation about the project architecture", "knowledge.search"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Also ask Groq to choose from each hybrid shortlist")
    parser.add_argument("--output", type=Path, default=Path("reports/tool-retrieval.json"))
    args = parser.parse_args()
    load_dotenv(".env", override=False)
    from paypal_agent.orchestration.model_workflow import capabilities, plan_choice
    ops = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    real_tools, contracts = capabilities(ops)
    pending = [op for op in ops if op["review_status"] == "pending"]
    descriptions = dict(contracts)
    tools = list(real_tools)
    # Service namespaces simulate additional providers exposing similar operations.
    for i in range(1000 - len(tools)):
        op = pending[i % len(pending)]
        name = f"fixture.service{i // len(pending)}.{op['name']}"
        description = op["sources"][0]["location"][-1]
        tools.append(Tool(name, description, frozenset({"benchmark"})))
        descriptions[name] = {"description": description, "arguments": {}}
    model = Models()
    runs = []
    for size in (50, 100, 500, 1000):
        index = ToolIndex(tools[:size], {READ_SCOPE, "knowledge:read", "benchmark"}, model,
                          directory=".local/benchmark-tool-index")
        rows = []
        for question, target in CASES:
            rankings = index.rankings(question, limit=5)
            row = {"query": question, "target": target, "rankings": rankings}
            if args.live:
                choices = shortlist(rankings["hybrid"], descriptions)
                decision = plan_choice(model, question, question, choices, [])
                row["selection"] = decision.get("tool")
                row["selected_correctly"] = row["selection"] == target
                expected_id = "INV-DEMO-001" if target.endswith("_invoice_id") else None
                row["arguments_correct"] = row["selected_correctly"] and decision.get("invoice_id") == expected_id
            rows.append(row)
        metrics = {method: sum(r["target"] in r["rankings"][method] for r in rows)
                   for method in ("keyword", "vector", "hybrid")}
        if args.live:
            metrics.update(selection=sum(r["selected_correctly"] for r in rows),
                           selection_and_arguments=sum(r["arguments_correct"] for r in rows))
        runs.append({"size": size, "total": len(rows), "hits": metrics, "cases": rows})
        print(size, metrics, flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(runs, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
