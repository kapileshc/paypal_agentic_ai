import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    from paypal_agent.ai.knowledge import answer, search
    from paypal_agent.ai.models import Models
except ImportError:
    Models = None


@unittest.skipUnless(Models, "Requires the ai optional dependencies")
class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        from paypal_agent.discovery.tool_index import ToolIndex
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        scoped = patch("paypal_agent.orchestration.model_workflow.ToolIndex",
                       side_effect=lambda *args: ToolIndex(*args, directory=folder.name))
        scoped.start()
        self.addCleanup(scoped.stop)

    def test_persistent_vectors_and_cited_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "guide.md"
            source.write_text("# Guide\nInvoice confirmation is required.\n\nUse SQLite for records.")
            model = Mock(embedding_model="test", dimensions=2)
            model.embed.side_effect = lambda texts: [
                [1., 0.] if "confirmation" in text else [0., 1.] for text in texts]
            model.decide.return_value = {"answer": "Confirmation is required.", "citations": [1]}
            options = {"paths": [source], "directory": Path(folder) / "db"}
            result = answer("confirmation", model, **options)
            self.assertEqual(result["citations"][0]["source"], "guide.md:2")
            count = model.embed.call_count
            search("confirmation", model, **options)
            self.assertEqual(model.embed.call_count, count + 1)
            model.decide.return_value["citations"] = [99]
            with self.assertRaises(ValueError):
                answer("confirmation", model, **options)
            source.write_text("# Guide\nConfirmation now requires approval.")
            self.assertIn("approval", search("confirmation", model, **options)[0]["passage"])

    def test_uploaded_document_joins_the_default_vector_corpus(self):
        from paypal_agent.ai import knowledge_uploads

        model = Mock(embedding_model="upload-test", dimensions=2)
        model.embed.side_effect = lambda texts: [[1., 0.] for _ in texts]
        model.decide.return_value = {"answer": "The policy is 14 days.", "citations": [1]}
        data = {"filename": "returns.md", "content": base64.b64encode(
            b"# Returns\nThe return window is 14 days.").decode()}
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(knowledge_uploads, "UPLOADS", Path(folder) / "uploads"),
              patch("paypal_agent.ai.knowledge.SOURCES", ()),
              patch.dict("os.environ", {"VECTOR_BACKEND": "qdrant", "QDRANT_URL": "",
                                        "RESPONSE_GENERATION_PROVIDER": "groq"})):
            self.assertEqual(knowledge_uploads.upload(data)["passages"], 1)
            self.assertTrue(knowledge_uploads.upload(data)["alreadySaved"])
            self.assertEqual(len(knowledge_uploads.list_documents()), 1)
            result = answer("What is the return window?", model, directory=Path(folder) / "index")
            self.assertEqual(result["citations"][0]["source"], "returns.md:2")
            self.assertIn("14 days", result["citations"][0]["passage"])
            with self.assertRaisesRegex(ValueError, "valid document filename"):
                knowledge_uploads.upload({**data, "filename": "../returns.md"})

    def test_model_cannot_choose_writes_or_invent_ids(self):
        import json
        from paypal_agent.orchestration.model_workflow import model_lookup
        from paypal_agent.adapters.invoice_contracts import BASE_NAME
        from paypal_agent.adapters.invoices import Fixtures
        ops = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
        model = Mock(embedding_model="unit-test", dimensions=2)
        model.embed.side_effect = lambda texts: [[1., 0.] for _ in texts]
        model.decide.return_value = {"tool": "send"}
        self.assertEqual(model_lookup("send it", ops, Fixtures(), model)["status"], "unsupported")
        model.decide.return_value = {"tool": BASE_NAME + "_invoice_id", "invoice_id": "INV-DEMO-001"}
        with self.assertRaises(ValueError):
            model_lookup("check my invoice", ops, Fixtures(), model)
        self.assertEqual(model_lookup("check INV-DEMO-001", ops, Fixtures(), model)["result"]["status"], "DRAFT")

    def test_graph_routes_document_question_to_retrieval_then_generation(self):
        from paypal_agent.orchestration.model_workflow import build_graph
        evidence = {"source": "guide.md:2", "section": "Invoices", "passage": "Confirm before send."}
        model = Mock(embedding_model="unit-test", dimensions=2)
        model.embed.side_effect = lambda texts: [[1., 0.] for _ in texts]
        model.decide.side_effect = [{"tool": "knowledge.search", "invoice_id": None},
                                    {"answer": "Confirm before sending.", "citations": [1]}, {"next_subgoal": None}]
        with patch("paypal_agent.orchestration.model_workflow.search", return_value=[evidence]) as lookup:
            graph = build_graph(model, [], None)
            result = graph.invoke({"question": "How do confirmations work?"})["result"]
        lookup.assert_called_once_with("How do confirmations work?", model)
        self.assertEqual(result["selected"], "knowledge.search")
        self.assertEqual(result["citations"], [evidence])

    def test_openrouter_generates_document_answer_without_handling_planning(self):
        from paypal_agent.orchestration.model_workflow import build_graph

        evidence = {"source": "guide.md:2", "section": "Invoices", "passage": "Confirm before send."}
        model = Mock(embedding_model="unit-test", dimensions=2)
        model.embed.side_effect = lambda texts: [[1., 0.] for _ in texts]
        model.decide.side_effect = [{"tool": "knowledge.search"}, {"next_subgoal": None}]
        settings = {"RESPONSE_GENERATION_PROVIDER": "openrouter",
                    "OPENROUTER_API_KEY": "test-key", "OPENROUTER_RESPONSE_MODEL": "test/model"}
        with (patch.dict("os.environ", settings),
              patch("paypal_agent.orchestration.model_workflow.search", return_value=[evidence]),
              patch("paypal_agent.ai.openrouter.requests.post") as post):
            post.return_value.json.return_value = {"choices": [{"message": {
                "content": json.dumps({"answer": "Confirm before sending.", "citations": [1]})}}]}
            state = build_graph(model, [], None).invoke({"question": "How do confirmations work?"})

        self.assertEqual(state["result"]["answer"], "Confirm before sending.")
        self.assertEqual(state["result"]["citations"], [evidence])
        self.assertEqual(model.decide.call_count, 2)
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["json"]["model"], "test/model")
        self.assertIn(evidence["passage"], post.call_args.kwargs["json"]["messages"][1]["content"])
