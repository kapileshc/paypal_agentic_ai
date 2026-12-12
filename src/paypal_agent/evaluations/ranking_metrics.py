"""Score saved tool shortlists locally with ir-measures."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path

from ir_measures import Qrel, R, RR, ScoredDoc, iter_calc, nDCG


METRICS = [R@1, R@5, RR@5, nDCG@5]
METHODS = ("keyword", "vector", "hybrid")


def score_group(cases, method):
    qrels, ranking, queries = [], [], {}
    for case in cases:
        query, target = case["query"], case["target"]
        if not query or not target or query in queries:
            raise ValueError("Each case requires a unique question and a target tool.")
        tools = case["rankings"][method]
        if not isinstance(tools, list) or len(set(tools)) != len(tools):
            raise ValueError(f"Invalid {method} ranking for {query}")
        qrels.append(Qrel(query, target, 1))
        ranking.extend(ScoredDoc(query, name, -float(pos)) for pos, name in enumerate(tools, 1))
        queries[query] = {"target": target, "top5": tools[:5], "metrics": {}}
    if not queries:
        raise ValueError("The evaluation requires at least one labeled query.")
    for item in iter_calc(METRICS, qrels, ranking):
        queries[item.query_id]["metrics"][str(item.measure)] = item.value
    means = {str(m): sum(row["metrics"][str(m)] for row in queries.values()) / len(queries)
             for m in METRICS}
    return {"means": means, "queries": queries}


def score(path):
    raw = path.read_bytes()
    groups = {}
    for run in json.loads(raw):
        size = str(run["size"])
        if size in groups or run["total"] != len(run["cases"]):
            raise ValueError("Duplicate catalog size or incomplete case list.")
        groups[size] = {method: score_group(run["cases"], method) for method in METHODS}
    if not groups:
        raise ValueError("No catalog sizes were evaluated.")
    return {"framework": "ir-measures", "version": version("ir-measures"),
            "input_sha256": hashlib.sha256(raw).hexdigest(), "groups": groups}


def regressions(current, baseline):
    groups = current["groups"]
    if groups.keys() != baseline["groups"].keys():
        raise ValueError("Baseline and candidate must cover the same catalog sizes.")
    losses = []
    for size, methods in groups.items():
        for method, result in methods.items():
            previous = baseline["groups"][size][method]
            labels = {q: row["target"] for q, row in result["queries"].items()}
            prior_labels = {q: row["target"] for q, row in previous["queries"].items()}
            if labels != prior_labels:
                raise ValueError("Query labels changed. Establish a new baseline.")
            for metric, value in result["means"].items():
                prior = previous["means"][metric]
                if value < prior - 1e-10:
                    losses.append({"size": size, "method": method, "metric": metric,
                                   "before": prior, "after": value})
    return losses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("reports/tool-retrieval.json"))
    parser.add_argument("--output", type=Path, default=Path("reports/ranking-metrics.json"))
    parser.add_argument("--baseline", type=Path, help="Exit 1 on a drop in any mean metric")
    args = parser.parse_args()
    if args.output.resolve() in [p.resolve() for p in (args.input, args.baseline) if p]:
        parser.error("Choose an output path distinct from the input and comparison baseline.")
    result = score(args.input)
    losses = regressions(result, json.loads(args.baseline.read_bytes())) if args.baseline else []
    result["regressions"] = losses
    for size, methods in result["groups"].items():
        for method, row in methods.items():
            formatted = "  ".join(f"{key}={value:.3f}" for key, value in row["means"].items())
            print(f"{size:>4}  {method:7}  {formatted}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if losses:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
