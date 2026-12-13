"""HTTP integration tests for the local single-process service."""
from base64 import b64encode
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
    from paypal_agent.interfaces.server import create_app
except ImportError:
    create_app = None


@unittest.skipUnless(create_app, "Requires the service and AI optional dependencies")
class ServiceTests(unittest.TestCase):
    def setUp(self):
        project = Path.cwd()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for directory in ("catalog", "reports"):
            shutil.copytree(project / directory, root / directory)
        static = root / "ui" / "dist"
        assets = static / "assets"
        assets.mkdir(parents=True)
        (static / "index.html").write_text("<title>Assignment service test</title>", encoding="utf-8")
        (assets / "app.js").write_text("console.log('Assignment')", encoding="utf-8")
        os.chdir(root)
        self.addCleanup(os.chdir, project)
        settings = patch.dict(os.environ, {"VECTOR_BACKEND": "qdrant", "QDRANT_URL": "",
                                           "PAYPAL_TRACE": "off", "LANGSMITH_TRACING": "false",
                                           "LANGCHAIN_TRACING_V2": "false", "RELAY_LANGFUSE": "0"})
        settings.start()
        self.addCleanup(settings.stop)
        self.models = []
        self.client = self.enterContext(TestClient(
            create_app(model_factory=self.model_factory), base_url="http://127.0.0.1:8000"))

    def model_factory(self):
        class Model:
            embedding_model = "service-test"
            dimensions = 2

            def embed(self, texts):
                return [[1., 0.] for _ in texts]

            def decide(self, instructions, data):
                if "choices" not in data:
                    return {"next_subgoal": None}
                if "$50" in data["request"]:
                    return {"tool": "invoice.prepare", "arguments": {"amount": "50"}}
                return {"tool": "paypal.get.v2_invoicing_invoices_invoice_id",
                        "arguments": {"invoice_id": "INV-DEMO-001"}}

        model = Model()
        self.models.append(model)
        return model

    def test_static_assets_workspace_and_workflow_routes(self):
        self.assertIn("Assignment service test", self.client.get("/").text)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        data = self.client.get("/api/workspace").json()
        self.assertEqual(data["catalog"]["unique_method_paths"], 114)
        question = {"question": "What is the status of invoice INV-DEMO-001?"}
        workbench = self.client.post("/api/run", json=question)
        self.assertEqual(workbench.json()["result"]["result"]["status"], "DRAFT")
        routing = self.client.post("/api/routing", json={**question, "size": 114})
        self.assertEqual(routing.json()["size"], 114)
        self.assertIn("shortlist", routing.json()["scoped"])
        self.assertEqual(len(self.models), 1)

    def test_invoice_resumes_across_http_requests(self):
        def send(question, previous=None):
            previous = previous or {}
            response = self.client.post("/api/chat", json={"question": question,
                                        "requestId": previous.get("requestId"),
                                        "approval": previous.get("approval")})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        draft = send("Send a $50 invoice")
        self.assertEqual(draft["status"], "awaiting_input")
        for detail in ("buyer@example.test", "USD", "Design review"):
            draft = send(detail, draft)
        self.assertEqual(draft["status"], "awaiting_confirmation")
        sent = send("Yes, send it", draft)
        self.assertEqual(sent["providerStatus"], "SENT")
        self.assertEqual(send("Yes, send it", draft)["invoiceId"], sent["invoiceId"])

    def test_ingestion_and_invalid_requests(self):
        args = {"action": "knowledge_upload", "filename": "guide.md",
                "content": b64encode(b"# Guide\nTesting service ingestion.").decode()}
        upload = self.client.post("/api/ingest", json=args)
        self.assertEqual(upload.json()["passages"], 1)
        docs = self.client.post("/api/ingest", json={"action": "knowledge_list"})
        self.assertEqual(docs.json()["documents"][0]["filename"], "guide.md")
        collection = {
            "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "item": [{"name": "List invoices", "request": {"method": "GET",
                      "url": {"host": ["{{base_url}}"], "path": ["v2", "invoicing", "invoices"]}}}],
        }
        preview = self.client.post("/api/ingest", json={"action": "analyze", "collection": collection}).json()
        self.assertEqual(preview["report"]["unique_method_paths"], 1)
        payload = {"action": "apply", "token": preview["token"]}
        self.assertTrue(self.client.post("/api/ingest", json=payload).json()["applied"])
        payload["action"] = "index"
        self.assertEqual(self.client.post("/api/ingest", json=payload).json()["count"], 1)
        self.assertEqual(self.client.post("/api/chat", json=[]).status_code, 400)
        self.assertEqual(self.client.post("/api/chat", json={"question": "x" * 4096}).status_code, 413)
        self.assertEqual(self.client.post("/api/ingest", json=args,
                                        headers={"Origin": "http://other.test"}).status_code, 403)
        self.assertEqual(self.client.post("/api/unknown", json={}).status_code, 404)
