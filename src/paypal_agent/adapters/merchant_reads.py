"""Reviewed merchant reads. Each binding fixes its HTTP path and public response fields."""
from dataclasses import dataclass
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from paypal_agent.adapters.invoices import NoRedirect


@dataclass(frozen=True)
class Read:
    path: str
    description: str
    family: str
    fields: tuple
    fixture: tuple
    array: str = ""

    @property
    def name(self):
        return "paypal.get." + re.sub("[^a-z0-9]+", "_", self.path.lower()).strip("_")

    @property
    def parameter(self):
        return self.path.rsplit(":", 1)[1] if ":" in self.path else None


READS = [
    Read("/v1/customer/disputes", "List merchant disputes and their statuses on the first page", "disputes",
         ("dispute_id","status"), ("PP-D-DEMO","WAITING_FOR_SELLER_RESPONSE"), "items"),
    Read("/v1/customer/disputes/:dispute_id", "Inspect a buyer dispute or chargeback by dispute ID", "disputes",
         ("dispute_id","status","reason"), ("PP-D-DEMO","WAITING_FOR_SELLER_RESPONSE","MERCHANDISE_OR_SERVICE_NOT_RECEIVED")),
    Read("/v1/catalogs/products", "Browse the merchant product catalog, first page", "products",
         ("id","name"), ("PROD-DEMO","Design review"), "products"),
    Read("/v1/catalogs/products/:product_id", "Look up a catalog product by product ID", "products",
         ("id","name","type"), ("PROD-DEMO","Design review","SERVICE")),
    Read("/v1/billing/plans", "List recurring subscription billing plans on the first page", "subscriptions",
         ("id","name","status"), ("P-DEMO","Monthly support","ACTIVE"), "plans"),
    Read("/v1/billing/plans/:billing_plan_id", "Read one subscription billing plan by plan ID", "subscriptions",
         ("id","name","status"), ("P-DEMO","Monthly support","ACTIVE")),
    Read("/v1/billing/subscriptions/:subscription_id", "Check a customer's subscription by subscription ID", "subscriptions",
         ("id","status","plan_id"), ("I-DEMO","ACTIVE","P-DEMO")),
    Read("/v2/checkout/orders/:order_id", "Look up checkout order status by order ID", "orders",
         ("id","status","intent"), ("ORDER-DEMO","COMPLETED","CAPTURE")),
    Read("/v2/payments/authorizations/:authorization_id", "Check a payment authorization by authorization ID", "payments",
         ("id","status"), ("AUTH-DEMO","CREATED")),
    Read("/v2/payments/captures/:capture_id", "Check a captured payment by capture ID", "payments",
         ("id","status"), ("CAP-DEMO","COMPLETED")),
    Read("/v2/payments/refunds/:refund_id", "Track a payment refund by refund ID", "payments",
         ("id","status"), ("REF-DEMO","COMPLETED")),
]
SALES_PATH = "/v1/reporting/transactions"
REVIEWED_PATHS = {r.path for r in READS} | {SALES_PATH}
SCOPES = frozenset({r.family + ":read" for r in READS} | {"reports:read"})


def sandbox_get(path, token, params=None):
    url = "https://api-m.sandbox.paypal.com" + path
    if params:
        url += "?" + urlencode(params)
    req = Request(url, headers={"Authorization":"Bearer " + token})
    with build_opener(NoRedirect()).open(req, timeout=15) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Provider response exceeded the size limit.")
    return json.loads(raw)


def provider_error(exc):
    if isinstance(exc, HTTPError):
        return f"PayPal sandbox returned HTTP {exc.code}."
    if isinstance(exc, (URLError, TimeoutError)):
        return "The PayPal sandbox read could not complete."
    return "The requested data could not be verified."


def merchant_capabilities(mode):
    from paypal_agent.orchestration.model_workflow import Capability
    from paypal_agent.catalog.registry import Tool
    from paypal_agent.adapters.sandbox_auth import sandbox_token
    from paypal_agent.adapters.sales_report import sales_capability

    def bind(spec):
        param = spec.parameter
        props = {param: {"type":"string", "pattern":"^[A-Za-z0-9_-]{1,128}$"}} if param else {}
        dispute_list = spec.path == "/v1/customer/disputes"
        if dispute_list:
            props.update(buyer_reference={"type":"string","maxLength":128,"description":"User or buyer reference when requested"},
                         transaction_id={"type":"string","pattern":"^[A-Za-z0-9_-]{1,128}$"})
        schema = {"type":"object", "properties":props, "required":[param] if param else [], "additionalProperties":False}
        source = "PayPal sandbox" if mode == "sandbox" else "Local fixture"

        def execute(args, question, available):
            identifier = args.get(param)
            buyer = args.get("buyer_reference")
            transaction = args.get("transaction_id")
            if dispute_list and not buyer and not transaction:
                references = set(re.findall(r"\buser[_-][A-Za-z0-9_-]+\b", question, re.IGNORECASE))
                if len(references) == 1:
                    buyer = references.pop()
                elif references:
                    return {"status": "needs_clarification", "source": source,
                            "message": "Which buyer reference should I check?"}
            if dispute_list and any(str(v).casefold() not in question.casefold() for v in args.values()):
                return {"status":"needs_clarification","source":source,"message":"Which buyer or PayPal transaction ID should I check?"}
            if dispute_list and mode == "sandbox" and buyer and not transaction:
                return {"status":"needs_clarification","source":source,
                        "message":"I need the disputed PayPal transaction ID. This workspace has no buyer-to-transaction directory."}
            if mode == "demo":
                records = [] if identifier and identifier != spec.fixture[0] else [dict(zip(spec.fields,spec.fixture))]
                if dispute_list and ((buyer and buyer != "user_123") or (transaction and transaction != "TXN-DEMO")):
                    records = []
                if identifier and not records:
                    return {"status":"failed","message":"This ID is absent from the local fixture.","source":source}
            else:
                path = spec.path.replace(":" + param, identifier) if param else spec.path
                try:
                    payload = sandbox_get(path, sandbox_token(), {"disputed_transaction_id":transaction} if transaction else None)
                    rows = payload[spec.array] if spec.array else [payload]
                    if not isinstance(rows,list):
                        raise ValueError("Unexpected provider data")
                    records = []
                    for row in rows:
                        if not isinstance(row, dict) or not isinstance(row.get(spec.fields[0]), str):
                            raise ValueError("Missing record identifier")
                        records.append({field:row[field] for field in spec.fields if isinstance(row.get(field),str)})
                    if identifier and records[0][spec.fields[0]] != identifier:
                        raise ValueError("Unexpected identifier")
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    return {"status":"failed","source":source,"message":provider_error(exc)}
            msg = "\n".join(" · ".join(row.values()) for row in records) or "No records returned."
            prefix = "First page:\n" if spec.array else ""
            if dispute_list and transaction:
                prefix = f"Disputes for transaction {transaction}:\n"
            elif dispute_list and buyer:
                prefix = f"Disputes for {buyer}:\n"
            return {"source":source,"status":"completed","records":records,"message":prefix + msg}
        return Capability(Tool(spec.name,spec.description,frozenset({spec.family+":read"})),schema,execute,
                          identifier_fields=(param,) if param else ())
    return [*(bind(spec) for spec in READS), sales_capability(mode)]
