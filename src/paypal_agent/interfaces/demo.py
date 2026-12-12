"""Run with python -m paypal_agent.interfaces.demo after installation."""
import argparse
import json
from pathlib import Path

from paypal_agent.adapters.invoice_contracts import discovery_registry
from paypal_agent.catalog.registry import Registry, Tool


def synthetic_registry():
    registry = Registry()
    # Synthetic capability metadata: not verified PayPal endpoint definitions.
    for tool in [
        Tool("demo.invoice.create", "Create an invoice for a customer", frozenset({"invoices:write"}), True),
        Tool("demo.invoice.list", "List invoices and inspect invoice status", frozenset({"invoices:read"})),
        Tool("demo.dispute.list", "List open customer disputes", frozenset({"disputes:read"})),
        Tool("knowledge.search", "Search documentation and knowledge base for RAG", frozenset({"knowledge:read"})),
        Tool("system.search", "Search available tools and request status", frozenset({"system:read"})),
    ]:
        registry.register(tool)
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, help="Search reviewed imported operations")
    parser.add_argument("--query", default="invoice status")
    args = parser.parse_args()
    if args.catalog:
        catalog = json.loads(args.catalog.read_bytes())
        registry = discovery_registry(catalog["operations"])
    else:
        registry = synthetic_registry()
    scopes = frozenset({"invoices:read", "system:read"})
    for tool in registry.search(args.query, scopes):
        print(tool.name, "-", tool.description)


if __name__ == "__main__":
    main()
