import io
import json
import sqlite3
import unittest
from urllib.error import HTTPError
from unittest.mock import Mock, patch

from paypal_agent.adapters import invoice_send
from paypal_agent.interfaces.chat import turn


class DraftRecoveryTests(unittest.TestCase):
    def test_reject_review_and_confirm(self):
        for historical in (True, False):
            with self.subTest(historical=historical), sqlite3.connect(":memory:") as db:
                db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT)")
                state = invoice_send.start(db)
                state["chat_mode"] = "sandbox"
                state = invoice_send.details(db, state, dict(recipient="buyer@example.test", currency="USD", amount="50", item="Review"))
                initial_approval = state["approval"]
                writer = Mock()
                error = {"details":[{"issue":"DUPLICATE_INVOICE_NUMBER","value":"private"}],"debug_id":"abc123"}
                writer.create.side_effect = [HTTPError("",422,"",{},io.BytesIO(json.dumps(error).encode())), "INV-123"]
                writer.read.return_value = {"id":"INV-123","status":"SENT"}
                def ask(text, approval=None):
                    with db:
                        return turn(db,dict(question=text, requestId=state["request_id"], approval=approval))
                with patch("paypal_agent.interfaces.chat.get_writer",return_value=writer):
                    rejected = ask("send", initial_approval)
                    self.assertEqual(rejected["status"],"draft_rejected")
                    self.assertIn("DUPLICATE_INVOICE_NUMBER",rejected["message"])
                    writer.send.assert_not_called()
                    if historical:
                        old = json.loads(db.execute("SELECT summary FROM requests").fetchone()[0])
                        old.update(status="reconciling", approval=initial_approval)
                        old.pop("provider_issues")
                        invoice_send.save(db,old)
                    reviewed = ask("review")
                    self.assertEqual(reviewed["status"],"awaiting_confirmation")
                    self.assertNotEqual(reviewed["approval"],initial_approval)
                    ask("send",initial_approval)
                    self.assertEqual(writer.create.call_count,1)
                    self.assertEqual(ask("send",reviewed["approval"])["providerStatus"],"SENT")
                    writer.send.assert_called_once_with("INV-123")
