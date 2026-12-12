"""Run one model-backed interview request over stdin/stdout."""
import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from paypal_agent.adapters.invoices import Fixtures
from paypal_agent.observability import tracing
from paypal_agent.orchestration.model_workflow import build_graph
from paypal_agent.ai.models import Models


def main():
    load_dotenv(".env", override=False)
    question = json.load(sys.stdin)["question"]
    operations = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    graph = build_graph(Models(), operations, Fixtures())
    final, entries, path = tracing.run_traced(
        graph, {"question": question}, run_name="live-ui",
        metadata={"interface": "ui", "mode": "Live run"})
    print(json.dumps({"question": question, "result": final.get("result", {}), "trace": entries,
                      "retrieved": final.get("passages", []), "mode": "Live run",
                      "traceId": Path(path).stem if path else None, "tracePath": path,
                      "langsmith": tracing.langsmith_enabled()}))


if __name__ == "__main__":
    main()
