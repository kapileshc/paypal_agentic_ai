import json
from pathlib import Path
import unittest
from unittest.mock import patch

from paypal_agent.catalog.catalog_replay import bindings
from paypal_agent.adapters.merchant_reads import merchant_capabilities
from paypal_agent.adapters.sales_report import summarize


class InterviewDemoTests(unittest.TestCase):
    def test_every_operation_has_an_offline_rehearsal(self):
        ops=json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
        tools=bindings(ops)
        self.assertEqual({t.tool.name for t in tools},{"replay."+o["name"] for o in ops})
        for tool in tools:
            reply=tool.handle({}, "rehearse", {})
            self.assertIn("Saved example: HTTP",reply["message"])
            self.assertNotIn("unrecorded",reply["message"])

    def test_disputes_and_cross_family_details(self):
        demo={b.tool.name:b for b in merchant_capabilities("demo")}
        disputes=demo["paypal.get.v1_customer_disputes"]
        first=disputes.handle({"buyer_reference":"user_123"},"Disputes for user_123?",{})
        rec=first["records"][0]
        detail=demo["paypal.get.v1_customer_disputes_dispute_id"].handle({"dispute_id":rec["dispute_id"]},"",{})
        self.assertIn("reason",detail["records"][0])
        self.assertEqual(disputes.handle({"buyer_reference":"user_other"},"Disputes for user_other?",{})["records"],[])
        live={b.tool.name:b for b in merchant_capabilities("sandbox")}
        self.assertEqual(live[disputes.tool.name].handle({"buyer_reference":"user_123"},"user_123",{})["status"],"needs_clarification")

    def test_report_pages_and_currency_separation(self):
        def txn(value,currency,code="T0007",status="S"):
            return {"transaction_info":{"transaction_amount":{"value":value,"currency_code":currency},
                    "transaction_event_code":code,"transaction_status":status}}
        rows=[txn("20.00","USD"),txn("5.55","EUR"),txn("-1.00","USD"),txn("9.00","USD","T0001"),txn("4","USD",status="P")]
        self.assertEqual(summarize(rows),(2,{"USD":"20.00","EUR":"5.55"}))
        report=next(b for b in merchant_capabilities("sandbox") if b.tool.name.endswith("reporting_transactions"))
        with patch("paypal_agent.adapters.sales_report.sandbox_token",return_value="test"), patch("paypal_agent.adapters.sales_report.sandbox_get",
                   side_effect=[{"total_pages":2,"transaction_details":rows[:1]},
                                {"total_pages":2,"transaction_details":rows[1:]}]) as get:
            result=report.handle({"month":"2024-02"},"February 2024 sales",{})
        self.assertIn("20.00 USD",result["message"])
        self.assertEqual(get.call_args.args[2]["end_date"],"2024-02-29T23:59:59Z")
        self.assertEqual(get.call_args.args[2]["page"],2)
