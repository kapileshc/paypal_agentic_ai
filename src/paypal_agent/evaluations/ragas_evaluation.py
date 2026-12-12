"""Offline Ragas scoring for the read-adapter traces captured by agent_evaluation."""
import argparse
import asyncio
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path

from paypal_agent.adapters.invoice_contracts import BASE_NAME


async def score(cases):
    os.environ["RAGAS_DO_NOT_TRACK"] = "true"
    from ragas.messages import AIMessage, HumanMessage, ToolCall
    from ragas.metrics.collections import ToolCallF1

    metric = ToolCallF1()
    rows = []
    for case in cases:
        if case["kind"] != "operation":
            continue
        # ObservedFixture.read(None) lists invoices; a literal ID requests one invoice.
        actual = [ToolCall(name=BASE_NAME if value is None else BASE_NAME + "_invoice_id",
                           args={} if value is None else {"invoice_id": value})
                  for value in case["observed_calls"]]
        expected = [ToolCall(name=case["expected_tool"],
                             args={} if value is None else {"invoice_id": value})
                    for value in case["expected_calls"]]
        row = {"question": case["question"], "expected": [c.model_dump() for c in expected],
               "observed": [c.model_dump() for c in actual],
               "status_correct": case["result"]["status"] == case["expected_status"]}
        if expected:
            messages = [HumanMessage(content=case["question"]), AIMessage(content="", tool_calls=actual)]
            outcome = await metric.ascore(user_input=messages, reference_tool_calls=expected)
            row["ragas_tool_call_f1"] = float(outcome.value)
        else:
            row["correctly_made_no_call"] = not actual
        rows.append(row)
    if not rows:
        raise ValueError("No recorded operation cases to score.")
    f1 = [r["ragas_tool_call_f1"] for r in rows if "ragas_tool_call_f1" in r]
    no_call = [r["correctly_made_no_call"] for r in rows if "correctly_made_no_call" in r]
    return {"ragas_version": version("ragas"), "calls_expected_cases": len(f1),
            "mean_tool_call_f1": sum(f1) / len(f1) if f1 else None,
            "no_call_cases": len(no_call), "correct_no_call_cases": sum(no_call), "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("reports/agent-evaluation.json"))
    parser.add_argument("--output", type=Path, default=Path("reports/ragas-operations.json"))
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("Choose separate input and output files.")
    raw = args.input.read_bytes()
    report = asyncio.run(score(json.loads(raw)["case_results"]))
    report["input_sha256"] = hashlib.sha256(raw).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))


if __name__ == "__main__":
    main()
