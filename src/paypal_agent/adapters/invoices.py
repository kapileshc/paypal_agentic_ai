"""Single-merchant, read-only invoice adapters."""
import json
import re
from decimal import Decimal
from functools import cached_property
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


def invoice_path(invoice_id=None):
    path = "/v2/invoicing/invoices"
    if invoice_id is None:
        return path
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", invoice_id):
        raise ValueError("Use an invoice ID containing letters, digits, hyphens or underscores.")
    return f"{path}/{invoice_id}"


class Fixtures:
    source = "local fixture"
    invoice = {"id": "INV-DEMO-001", "status": "DRAFT"}

    def search_amount(self, amount, currency):
        matches = [dict(self.invoice)] if Decimal(amount) == 50 and currency == "USD" else []
        return {"items": matches, "page": 1}

    def read(self, invoice_id):
        invoice_path(invoice_id)
        if invoice_id is None:
            return {"items": [self.invoice], "page": 1}
        if invoice_id != self.invoice["id"]:
            raise ValueError("Invoice absent from the fixture.")
        return dict(self.invoice)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Sandbox:
    source = "PayPal sandbox"

    def __init__(self, token):
        if not token:
            raise ValueError("Set PAYPAL_SANDBOX_ACCESS_TOKEN for this merchant.")
        self._token = token

    @cached_property
    def token(self):
        return self._token() if callable(self._token) else self._token

    def read(self, invoice_id):
        path = invoice_path(invoice_id)
        if invoice_id is None:
            path += "?" + urlencode({"page": 1, "page_size": 20})
        request = Request("https://api-m.sandbox.paypal.com" + path,
                          headers={"Authorization": "Bearer " + self.token})
        return self._records(request, invoice_id)

    def search_amount(self, amount, currency):
        money = {"currency_code": currency, "value": amount}
        body = {"currency_code": currency, "total_amount_range": {"lower_amount": money, "upper_amount": money}}
        request = Request("https://api-m.sandbox.paypal.com/v2/invoicing/search-invoices?page=1&page_size=20",
                          data=json.dumps(body).encode(), headers={"Content-Type": "application/json",
                          "Authorization": "Bearer " + self.token})
        return self._records(request, None, expected_money=money)

    def _records(self, request, invoice_id, expected_money=None):
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            payload = response.read(2_000_001)
        if len(payload) > 2_000_000:
            raise ValueError("Sandbox response exceeded the size limit.")
        data = json.loads(payload)
        def summary(item):
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("id", "status")):
                raise ValueError("Sandbox response lacks invoice ID or status.")
            return {"id": item["id"], "status": item["status"]}
        if invoice_id is None:
            if isinstance(data, dict) and data.get("total_items") == 0:
                return {"items": [], "page": 1}
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("Expected a list of invoices.")
            items = data["items"]
            if expected_money:
                matches = []
                for item in items:
                    total = item.get("amount") or {}
                    value = str(total.get("value", ""))
                    if not re.fullmatch(r"\d+(?:\.\d+)?", value) or not total.get("currency_code"):
                        raise ValueError("PayPal did not return verifiable invoice totals.")
                    if total["currency_code"] == expected_money["currency_code"] and Decimal(value) == Decimal(expected_money["value"]):
                        matches.append(summary(item))
                return {"items": matches, "page": 1, "page_full": len(items) == 20}
            return {"items": [summary(item) for item in items], "page": 1}
        result = summary(data)
        if result["id"] != invoice_id:
            raise ValueError("Sandbox returned a different invoice ID.")
        return result
