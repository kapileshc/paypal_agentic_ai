import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from paypal_agent.adapters.invoices import Fixtures
from paypal_agent.adapters.invoice_contracts import BASE_NAME, READ_SCOPE
from paypal_agent.catalog.registry import Tool
try:
    from paypal_agent.orchestration.model_workflow import build_graph
    from paypal_agent.discovery.tool_index import ToolIndex, shortlist
except ModuleNotFoundError:
    build_graph = None


@unittest.skipUnless(build_graph, "Requires the ai optional dependencies")
class RetrievalLoopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = folder.name
        self.model = Mock(embedding_model="test", dimensions=2)
        self.model.embed.side_effect = lambda texts: [[1., 0.] for _ in texts]
        self.ops = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]

    def execute(self, decisions, scopes=frozenset({READ_SCOPE})):
        self.model.decide.side_effect = decisions
        with patch("paypal_agent.orchestration.model_workflow.ToolIndex",
                   side_effect=lambda *args: ToolIndex(*args, directory=self.directory)):
            graph = build_graph(self.model, self.ops, Fixtures(), scopes=scopes)
            return graph.invoke({"question": "List invoices then show the first one's details"})

    def test_retrieves_again_using_observed_id(self):
        final = self.execute([{"tool": BASE_NAME}, {"next_subgoal": "Read the first invoice"},
                              {"tool": BASE_NAME + "_invoice_id", "invoice_id": "INV-DEMO-001"},
                              {"next_subgoal": None}])
        self.assertEqual(final["result"]["result"]["status"], "DRAFT")
        self.assertEqual(len(final["observations"]), 2)
        self.assertEqual(len([call for call in self.model.embed.call_args_list if len(call.args[0]) == 1]), 2)

    def test_duplicate_action_stops_before_second_read(self):
        state = self.execute([{"tool": BASE_NAME}, {"next_subgoal": "Get more invoices"}, {"tool": BASE_NAME}])
        self.assertEqual(state["result"]["status"], "repeated_action")

    def test_step_limit_is_reported_without_a_fourth_action(self):
        decisions = [{"tool": BASE_NAME}, {"next_subgoal": "Read the returned invoice"},
                     {"tool": BASE_NAME + "_invoice_id", "invoice_id": "INV-DEMO-001"},
                     {"next_subgoal": "Check documentation"}, {"tool": "knowledge.search"},
                     {"answer": "A draft can be inspected.", "citations": [1]},
                     {"next_subgoal": "Continue"}]
        evidence = [{"section": "Guide", "source": "guide:1", "passage": "A draft can be inspected."}]
        with patch("paypal_agent.orchestration.model_workflow.search", return_value=evidence):
            state = self.execute(decisions, {READ_SCOPE, "knowledge:read"})
        self.assertEqual(state["result"]["status"], "step_limit")
        self.assertEqual(len(state["observations"]), 3)

    def test_scope_mask_and_context_limit(self):
        tools = [Tool("invoice.list", "List", frozenset({READ_SCOPE})),
                 Tool("invoice.private", "Private", frozenset({"other"})),
                 Tool("invoice.send", "Send", frozenset({READ_SCOPE}), True)]
        index = ToolIndex(tools, {READ_SCOPE}, self.model, self.directory)
        for ranking in index.rankings("invoice").values():
            self.assertEqual(ranking, ["invoice.list"])
        self.assertEqual(shortlist(["large", "small"], {"large": "x"*100, "small": 1}, 20), {"small": 1})

    def test_graph_retrieves_ten_and_bounds_planner_context(self):
        from paypal_agent.orchestration.model_workflow import Capability

        extensions = [
            Capability(Tool(f"lookup.{number}", "Lookup " + "record " * 105, frozenset({READ_SCOPE})),
                       {"type": "object"}, Mock())
            for number in range(12)
        ]
        with patch("paypal_agent.orchestration.model_workflow.ToolIndex",
                   side_effect=lambda *args: ToolIndex(*args, directory=self.directory)):
            graph = build_graph(self.model, [], Fixtures(), scopes={READ_SCOPE}, extensions=extensions)
            state = graph.invoke({"question": "Lookup record"}, interrupt_before=["plan"])
        self.assertEqual(len(state["retrieved"]), 10)
        self.assertLess(len(state["choices"]), len(state["retrieved"]))
        self.assertEqual(list(state["choices"]), state["retrieved"][:len(state["choices"])])
        self.assertLessEqual(len(json.dumps(state["choices"]).encode()), 4096)
        self.model.decide.assert_not_called()
