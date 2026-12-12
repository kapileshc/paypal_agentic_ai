import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from paypal_agent.adapters import invoice_send
from paypal_agent.interfaces.chat import turn
from paypal_agent.observability import tracing
from paypal_agent.observability.langfuse_export import export


class TraceCoverage(unittest.TestCase):
    def test_rejection_span_is_correlated_without_payloads(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(":memory:") as db, patch.dict(
                os.environ, PAYPAL_TRACE="on", PAYPAL_TRACE_DIR=folder, RELAY_LANGFUSE="0"):
            db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY,summary TEXT)")
            state = invoice_send.start(db)
            state.update(chat_mode="demo")
            invoice_send.details(db, state, dict(recipient="private@example.test", amount="321", currency="USD", item="private-description"))
            error = HTTPError("",422,"",{},io.BytesIO(b'{}'))
            with patch("paypal_agent.interfaces.chat.DemoWriter.create",side_effect=error):
                answer = turn(db, {"requestId":state["request_id"],"question":"yes", "approval":state["approval"]})
            raw = Path(answer["tracePath"]).read_text()
            records = [json.loads(s) for s in raw.splitlines()]
            self.assertEqual(records[0]["metadata"]["request_id"],state["request_id"])
            self.assertEqual(records[0]["metadata"]["outcome"],"draft_rejected")
            self.assertEqual([e["node"] for e in answer["steps"]],["invoice.approval","invoice.create"])
            self.assertEqual(answer["steps"][-1]["http_status"],422)
            for secret in ("private@example.test","private-description",state["approval"]):
                self.assertNotIn(secret,raw)
            with patch("dotenv.dotenv_values",return_value={"LANGFUSE_INIT_PROJECT_PUBLIC_KEY":"test",
                        "LANGFUSE_INIT_PROJECT_SECRET_KEY":"test"}), patch("paypal_agent.observability.langfuse_export.HTTPConnection") as conn:
                conn.return_value.getresponse.return_value.status = 200
                result = export(answer["traceId"],records[0],answer["steps"],records[-1]["finished_at"])
                self.assertEqual(result,"accepted")
                method,url,body,headers=conn.return_value.request.call_args.args
                self.assertEqual((method,url),("POST","/api/public/otel/v1/traces"))
                spans=json.loads(body)["resourceSpans"][0]["scopeSpans"][0]["spans"]
                self.assertEqual(spans[-1]["parentSpanId"],spans[0]["spanId"])
                self.assertEqual(spans[-1]["status"]["code"],2)

    def test_node_summary_excludes_user_content(self):
        entry = tracing.summarize_node("plan", {"subgoal":"private@example.test", "proposal":{
            "tool":"invoice.prepare","arguments":{"recipient":"private@example.test"}}})
        self.assertEqual(entry["selected"],"invoice.prepare")
        self.assertNotIn("private@example.test",json.dumps(entry))
