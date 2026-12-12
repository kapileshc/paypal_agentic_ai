"""Gross successful incoming merchant payments for one UTC calendar month."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from paypal_agent.adapters.merchant_reads import SALES_PATH, provider_error, sandbox_get
from paypal_agent.adapters.sandbox_auth import sandbox_token

# Selected merchant payment channels from the PayPal transaction event code reference.
SALE_CODES = {"T0002","T0003","T0004","T0005","T0006","T0007","T0010","T0011","T0012","T0018"}


def summarize(rows):
    totals = defaultdict(Decimal)
    count = 0
    for row in rows:
        info = row["transaction_info"]
        if info["transaction_status"] != "S" or info["transaction_event_code"] not in SALE_CODES:
            continue
        money = info["transaction_amount"]
        value = Decimal(money["value"])
        if not value.is_finite():
            raise ValueError("Invalid amount")
        if value > 0:
            totals[money["currency_code"]] += value
            count += 1
    return count, {currency:format(total,"f") for currency,total in sorted(totals.items())}


def sales_capability(mode):
    from paypal_agent.orchestration.model_workflow import Capability
    from paypal_agent.catalog.registry import Tool

    def sales(args, question, available):
        month = args["month"]
        source = "PayPal sandbox" if mode == "sandbox" else "Local fixture"
        if month == "previous":
            start = (datetime.now(timezone.utc).date().replace(day=1)-timedelta(days=1)).replace(day=1)
        else:
            start = date.fromisoformat(month+"-01")
        end = start.replace(day=monthrange(start.year,start.month)[1])
        try:
            if mode == "demo":
                rows = [{"transaction_info":{"transaction_event_code":code,"transaction_status":"S",
                         "transaction_amount":{"value":value,"currency_code":currency}}}
                        for code,value,currency in [("T0006","20.00","USD"),("T0007","35.00","USD"),
                                                    ("T0002","10.00","EUR"),("T1107","-5.00","USD")]]
            else:
                token = sandbox_token()
                rows = []
                params = {"start_date":f"{start}T00:00:00Z","end_date":f"{end}T23:59:59Z","page_size":100,
                          "fields":"transaction_info","balance_affecting_records_only":"Y"}
                for page in range(1,101):
                    result = sandbox_get(SALES_PATH,token,{**params,"page":page})
                    rows.extend(result["transaction_details"])
                    if page >= int(result["total_pages"]):
                        break
                else:
                    raise ValueError("Report exceeds pagination budget")
            count, totals = summarize(rows)
        except (OSError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
            return {"status":"failed", "source":source, "message":provider_error(exc)}
        amounts = ", ".join(f"{v} {k}" for k,v in totals.items()) or "zero qualifying receipts"
        return {"status":"completed","source":source, "message": f"{start:%Y-%m} UTC: {amounts} "
                f"across {count} successful incoming payments in the supported sales channels. Gross before fees and refunds."}
    return Capability(Tool("paypal.get.v1_reporting_transactions",
                      "Calculate monthly sales volume, gross merchant receipts by currency for last month or YYYY-MM",
                      frozenset({"reports:read"})),
                      {"type":"object","properties":{"month":{"type":"string","pattern":"^(previous|[12][0-9]{3}-(0[1-9]|1[0-2]))$",
                       "description":"previous for last calendar month, or the requested YYYY-MM"}},
                       "required":["month"],"additionalProperties":False},sales,finish_turn=True)
