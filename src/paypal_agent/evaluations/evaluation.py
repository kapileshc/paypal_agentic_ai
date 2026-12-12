"""Deterministic retrieval smoke benchmark using imported descriptions and scale fixtures."""
import json
from pathlib import Path

from paypal_agent.adapters.invoice_contracts import BASE_NAME, READ_SCOPE, discovery_registry
from paypal_agent.catalog.registry import Tool


CASES = [
    ("list merchant invoices", BASE_NAME),
    ("page of invoices", BASE_NAME),
    ("invoice details by id", BASE_NAME + "_invoice_id"),
    ("invoice status", BASE_NAME + "_invoice_id"),
]


def main():
    operations = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    distractors = [op for op in operations if op["review_status"] == "pending"]
    scopes = frozenset({READ_SCOPE})
    for size in (50, 100, 500, 1000):
        registry = discovery_registry(operations)
        for index in range(size - 2):
            op = distractors[index % len(distractors)]
            description = op["sources"][0]["location"][-1]
            registry.register(Tool(f"fixture.{index}.{op['name']}", description, scopes))
        for search in (registry.search, registry.ranked_search):
            hits = sum(any(tool.name == target for tool in search(query, scopes, limit=5))
                       for query, target in CASES)
            print(f"{size:4} tools  {search.__name__:14}  recall@5 {hits}/{len(CASES)}")


if __name__ == "__main__":
    main()
