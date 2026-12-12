import json
from pathlib import Path
import unittest

from paypal_agent.catalog.ingestion import import_collection
from paypal_agent.adapters.merchant_reads import READS
from paypal_agent.adapters.invoice_contracts import BASE_NAME, discovery_registry


ROOT = Path(__file__).resolve().parents[1]


class ImportTests(unittest.TestCase):
    def test_supplied_collection_matches_catalog(self):
        data = json.loads((ROOT / "PayPal APIs.postman_collection.json").read_bytes())
        catalog, report = import_collection(data)
        saved = json.loads((ROOT / "catalog/paypal_tools.json").read_bytes())
        self.assertEqual(catalog, saved["operations"])
        self.assertEqual(report["request_entries"], 116)
        self.assertEqual(len(catalog), 114)
        self.assertEqual({op["name"] for op in catalog if op["executable"]},
                         {*(r.name for r in READS), "paypal.get.v1_reporting_transactions", BASE_NAME, BASE_NAME + "_invoice_id", "paypal.post.v2_invoicing_invoices",
                          "paypal.post.v2_invoicing_invoices_invoice_id_send", "paypal.post.v2_invoicing_search_invoices"})
        self.assertEqual(report["executable"], 17)
        self.assertEqual(report["pending_review"], 97)
        self.assertEqual(report["reviewed_for_discovery"], 15)
        registry = discovery_registry(catalog)
        self.assertEqual(registry.search("invoice status", frozenset()), [])
        matches = registry.search("invoice status", frozenset({"invoices:read"}))
        self.assertEqual(matches[0].name, BASE_NAME + "_invoice_id")

    def test_catalog_cannot_promote_unreviewed_method(self):
        operation = {"name": BASE_NAME, "path": "/v2/invoicing/invoices", "method": "POST",
                     "review_status": "reviewed_for_discovery", "executable": True}
        registry = discovery_registry([operation])
        self.assertEqual(registry.search("invoices", frozenset({"invoices:read"})), [])

    def test_values_and_scripts_are_excluded(self):
        request = {"method": "GET", "url": {"host": ["{{base_url}}"], "path": ["orders", ":id"]},
                   "header": [{"key": "Authorization", "value": "private-example"}]}
        data = {"info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
                "auth": {"type": "bearer"}, "item": [{"name": "Orders", "item": [
                    {"name": "Find order", "request": request, "event": [{"script": "private-example"}]}]}]}
        catalog, _ = import_collection(data)
        self.assertNotIn("private-example", json.dumps(catalog))
        self.assertEqual(catalog[0]["sources"][0]["auth_type"], "bearer")
        self.assertEqual(catalog[0]["path_parameters"], ["id"])
