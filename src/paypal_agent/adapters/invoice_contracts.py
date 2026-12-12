"""Reviewed, discovery-only input contracts for the first two PayPal reads."""
from copy import deepcopy

from paypal_agent.catalog.registry import Registry, Tool


BASE_PATH = "/v2/invoicing/invoices"
BASE_NAME = "paypal.get.v2_invoicing_invoices"
SEARCH_NAME = "paypal.post.v2_invoicing_search_invoices"
SEARCH_PATH = "/v2/invoicing/search-invoices"
READ_SCOPE = "invoices:read"
PROVIDER_SCOPE = "https://uri.paypal.com/services/invoicing/invoices/read"
DOCS = "https://developer.paypal.com/api/invoicing/v2/"

# Application input contracts expose a subset of PayPal's optional fields.
READS = {
    SEARCH_PATH: (SEARCH_NAME, "Find existing invoices by exact total amount and currency",
                  "invoices-search", {"amount": {"type": "string"}, "currency": {"type": "string"}},
                  ["amount", "currency"]),
    BASE_PATH: (
        BASE_NAME, "List merchant invoices by page", "invoices-list",
        {
            "page": {"type": "integer", "minimum": 1, "maximum": 1000},
            "page_size": {"type": "integer", "minimum": 1, "maximum": 100},
            "total_required": {"type": "boolean"},
        },
        [],
    ),
    BASE_PATH + "/:invoice_id": (
        BASE_NAME + "_invoice_id", "Get invoice status and details by invoice ID",
        "invoices-get", {"invoice_id": {"type": "string", "minLength": 1}},
        ["invoice_id"],
    ),
}


def reviewed_contract(method, path, name):
    entry = READS.get(path)
    if method != ("POST" if path == SEARCH_PATH else "GET") or entry is None or entry[0] != name:
        return None
    _, description, reference, properties, required = entry
    return {
        "description": description,
        "required_scopes": [READ_SCOPE],
        "provider_scope": PROVIDER_SCOPE,
        "reference": DOCS + reference,
        "mutates": False,
        "input_schema": {
            "type": "object", "properties": deepcopy(properties),
            "required": list(required), "additionalProperties": False,
        },
    }


def discovery_registry(operations):
    registry = Registry()
    for operation in operations:
        contract = reviewed_contract(operation["method"], operation["path"], operation["name"])
        if contract:
            registry.register(Tool(operation["name"], contract["description"],
                                   frozenset(contract["required_scopes"])))
    return registry
