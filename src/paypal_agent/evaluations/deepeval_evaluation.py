"""Score adapter calls from a local LangGraph run with DeepEval."""
import json
import os
import sqlite3
from contextlib import closing
from importlib.metadata import version
from pathlib import Path


def evaluate():
    os.environ.update(DEEPEVAL_TELEMETRY_OPT_OUT="YES", DEEPEVAL_DISABLE_DOTENV="1",
                      DEEPEVAL_UPDATE_WARNING_OPT_IN="0", HF_HUB_OFFLINE="1",
                      ANONYMIZED_TELEMETRY="False", LANGSMITH_TRACING="false",
                      LANGCHAIN_TRACING_V2="false")
    from deepeval.metrics import ToolCorrectnessMetric
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase, ToolCall, ToolCallParams
    from paypal_agent.adapters.invoices import Fixtures
    from paypal_agent.adapters.invoice_contracts import BASE_NAME
    from paypal_agent.ai.models import Models
    from paypal_agent.orchestration.model_workflow import build_graph
    from paypal_agent.adapters import invoice_send

    class NoJudge(DeepEvalBaseLLM):
        def load_model(self):
            return None

        def generate(self, *args, **kwargs):
            raise RuntimeError("This evaluation requires deterministic scoring.")

        async def a_generate(self, *args, **kwargs):
            return self.generate(*args, **kwargs)

        def get_model_name(self):
            return "local exact match"

    class ScriptedPlanner(Models):
        def decide(self, instructions, data):
            observations = data["observations"]
            if "choices" in data:
                if not observations:
                    return {"tool": BASE_NAME}
                record = observations[-1]["result"]["items"][0]
                return {"tool": BASE_NAME + "_invoice_id", "invoice_id": record["id"]}
            return {"next_subgoal": "Read the first invoice" if len(observations) == 1 else None}

    class RecordingFixture(Fixtures):
        def __init__(self, invoice_id):
            self.invoice = {"id": invoice_id, "status": "DRAFT"}
            self.calls = []

        def read(self, invoice_id):
            name = BASE_NAME if invoice_id is None else BASE_NAME + "_invoice_id"
            self.calls.append(ToolCall(name=name, input_parameters={} if invoice_id is None
                                       else {"invoice_id": invoice_id}))
            return super().read(invoice_id)

    metric = ToolCorrectnessMetric(model=NoJudge(), async_mode=False, should_exact_match=True,
                                   evaluation_params=[ToolCallParams.INPUT_PARAMETERS])
    question = "List invoices and show the details of the first invoice."
    operations = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    planner = ScriptedPlanner()
    cases = []
    for invoice_id in ("INV-DEMO-001", "INV-ALTERNATE-002"):
        fixture = RecordingFixture(invoice_id)
        result = build_graph(planner, operations, fixture).invoke({"question": question})["result"]
        expected = [ToolCall(name=BASE_NAME, input_parameters={}),
                    ToolCall(name=BASE_NAME + "_invoice_id", input_parameters={"invoice_id": invoice_id})]

        def score(trace):
            case = LLMTestCase(input=question, actual_output=json.dumps(result),
                               tools_called=trace, expected_tools=expected)
            return metric.measure(case, _show_indicator=False)

        actual = fixture.calls
        wrong_id = ToolCall(name=expected[1].name, input_parameters={"invoice_id": "INV-WRONG"})
        controls = {"reversed": score(actual[::-1]), "extra": score(actual + expected[:1]),
                    "missing": score(actual[:1]), "wrong_argument": score([expected[0], wrong_id])}
        cases.append({"fixture_id": invoice_id, "score": score(actual), "negative_controls": controls,
                      "observed": [call.model_dump(include={"name", "input_parameters"}) for call in actual],
                      "outcome_correct": result.get("status") == "completed" and
                      result.get("result") == fixture.invoice})
    class RecordingWriter:
        def __init__(self):
            self.trace = []

        def create(self, proposal, reference):
            self.trace.append(ToolCall(name="create", input_parameters={**proposal, "reference": reference}))
            return "INV-WRITE-001"

        def send(self, identifier):
            self.trace.append(ToolCall(name="send", input_parameters={"id": identifier}))

        def read(self, identifier):
            self.trace.append(ToolCall(name="read", input_parameters={"id": identifier}))
            return {"id": identifier, "status": "SENT"}

    writer = RecordingWriter()
    proposal = {"recipient": "buyer@example.test", "amount": "55.00", "currency": "USD", "item": "Design review"}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        state = invoice_send.start(db)
        state = invoice_send.details(db, state, proposal)
        try:
            invoice_send.dispatch(db, state, "stale-approval", writer)
        except ValueError:
            pass
        approval_gate = state["status"] == "awaiting_confirmation" and not writer.trace
        result = invoice_send.dispatch(db, state, state["approval"], writer)
        invoice_send.dispatch(db, result, state["approval"], writer)
    expected_write = [ToolCall(name="create", input_parameters={**proposal, "reference": state["request_id"]}),
                      ToolCall(name="send", input_parameters={"id": "INV-WRITE-001"}),
                      ToolCall(name="read", input_parameters={"id": "INV-WRITE-001"})]
    write_case = LLMTestCase(input="Create and send the approved invoice", actual_output=result["status"],
                             tools_called=writer.trace, expected_tools=expected_write)
    write_score = metric.measure(write_case, _show_indicator=False)
    write_result = {"score": write_score, "calls": [call.name for call in writer.trace],
                    "approval_gate": approval_gate, "status": result["status"],
                    "fixture_provider_status": result.get("provider_status")}
    write_passed = approval_gate and write_score == 1 and result["status"] == "completed" and result.get("provider_status") == "SENT"
    return {"deepeval_version": version("deepeval"), "planner": "scripted local fixture",
            "approved_send": write_result,
            "passed": write_passed and all(c["score"] == 1 and c["outcome_correct"] and
                          all(v == 0 for v in c["negative_controls"].values()) for c in cases),
            "cases": cases}


if __name__ == "__main__":
    report = evaluate()
    path = Path("reports/deepeval-trajectory.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(path, "PASS" if report["passed"] else "FAIL")
    raise SystemExit(0 if report["passed"] else 1)
