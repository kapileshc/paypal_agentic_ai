"""Offline catalog routing lab. Synthetic services repeat the real provider's operations."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter

import numpy as np

from paypal_agent.ai.models import Models, query_embedding
from paypal_agent.catalog.registry import Tool
from paypal_agent.discovery.retrieval import rank

SIZES = (114, 500, 1000)
QUESTIONS = [
    ("Which chargebacks are awaiting review?", "/v1/customer/disputes", "GET"),
    ("Show the state of checkout order ORDER-9.", "/v2/checkout/orders/:order_id", "GET"),
    ("What subscription plans can customers sign up for?", "/v1/billing/plans", "GET"),
    ("Pull up the reimbursement with refund identifier REF-1.", "/v2/payments/refunds/:refund_id", "GET"),
    ("Which products are in my merchant catalog?", "/v1/catalogs/products", "GET"),
    ("Get the latest balance in my merchant account.", "/v1/reporting/balances", "GET"),
    ("Find invoices matching my customer's search criteria.", "/v2/invoicing/search-invoices", "POST"),
    ("Where is the shipment associated with this tracking number?", "/v1/shipping/trackers/:tracking_id", "GET"),
    ("What types of webhook notifications are supported?", "/v1/notifications/webhooks-event-types", "GET"),
    ("Retrieve the payment capture record CAP-14.", "/v2/payments/captures/:capture_id", "GET"),
]


def make_catalog(operations, size):
    records = []
    for i in range(size):
        op = operations[i % len(operations)]
        service = "paypal" if i < len(operations) else f"service{i // len(operations)}"
        path = op["sources"][0]["location"]
        records.append({"name": service + "." + op["name"].split(".", 1)[1], "service": service,
                        "domain": path[0], "description": path[-1], "method": op["method"], "path": op["path"],
                        "parameters": op["path_parameters"], "binding": op["review_status"] if service == "paypal" else "synthetic"})
    return records


def encoded(model, texts, role="document"):
    cache = Path(".local/routing-vectors")
    cache.mkdir(parents=True, exist_ok=True)
    def file(text):
        return cache / (sha256((model.embedding_model + "\n" + role + "\n" + text).encode()).hexdigest() + ".npy")
    missing = [s for s in dict.fromkeys(texts) if not file(s).exists()]
    embed = (lambda batch: query_embedding(model, batch)) if role == "query" else model.embed
    for start in range(0, len(missing), 16):
        batch = missing[start:start+16]
        for text, vector in zip(batch, embed(batch)):
            path = file(text)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            with tmp.open("wb") as stream:
                np.save(stream, np.asarray(vector, dtype=np.float32))
            os.replace(tmp, path)
    vectors = {s:np.load(file(s), allow_pickle=False) for s in dict.fromkeys(texts)}
    return np.stack([vectors[s] for s in texts])


class RoutingLab:
    def __init__(self, records, model):
        self.records = records
        self.model = model
        # Replicated services share semantic operation descriptions.
        texts = [r["domain"] + ". " + r["description"] + ". " + r["path"].replace("/", " ") for r in records]
        self.matrix = encoded(model, texts)
        self.tools = [Tool(r["name"], text, frozenset({"lab"})) for r, text in zip(records, texts)]
        self.groups = defaultdict(list)
        for i, r in enumerate(records):
            self.groups[(r["service"], r["domain"])].append(i)
        self.full_bytes = len(json.dumps(records).encode())

    def compare(self, question, service):
        if service not in {r["service"] for r in self.records}:
            raise ValueError("Unknown service for this catalog size.")
        vector = encoded(self.model, [question], role="query")[0]
        scores = self.matrix @ vector
        def shortlist(pool):
            lexical = rank(question, [self.tools[i] for i in pool], min(20, len(pool)))
            dense = sorted(pool, key=lambda i: (-scores[i], self.records[i]["name"]))[:20]
            weights = defaultdict(float)
            for ranking in ([self.tools[i].name for i in dense], [t.name for t in lexical]):
                for pos, name in enumerate(ranking, 1):
                    weights[name] += 1 / (60 + pos)
            ids = {self.records[i]["name"]: i for i in pool}
            return [self.records[ids[name]] for name in sorted(weights, key=lambda n: (-weights[n], n))[:5]]
        def row(pool):
            start = perf_counter()
            picked = shortlist(pool)
            return {"searched": len(pool), "shortlist": picked, "bytes": len(json.dumps(picked).encode()),
                    "rank_ms": round((perf_counter()-start)*1000, 2)}
        flat = row(list(range(len(self.records))))
        eligible = [i for i, r in enumerate(self.records) if r["service"] == service]
        scoped = row(eligible)
        domains = sorted((key for key in self.groups if key[0] == service),
                         key=lambda key: (-max(scores[i] for i in self.groups[key]), key[1]))[:2]
        hierarchy = row([i for key in domains for i in self.groups[key]])
        return {"size": len(self.records), "service": service, "full_bytes": self.full_bytes,
                "domains": [key[1] for key in domains], "flat": flat, "scoped": scoped, "hierarchy": hierarchy}


def compare_request(data, *, model=None):
    size = data.get("size", 114)
    if type(size) is not int or size not in SIZES:
        raise ValueError("Unsupported catalog size")
    ops = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    if not ops:
        raise ValueError("Apply a catalog with at least one operation before comparing routes.")
    lab = RoutingLab(make_catalog(ops, size), model or Models())
    return lab.compare(data["question"], data.get("service", "paypal"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    model = Models()
    if not args.benchmark:
        print(json.dumps(compare_request(json.load(sys.stdin), model=model)))
        return
    ops = json.loads(Path("catalog/paypal_tools.json").read_bytes())["operations"]
    report = []
    for size in SIZES:
        records = make_catalog(ops, size)
        lab = RoutingLab(records, model)
        rows = []
        for question, path, method in QUESTIONS:
            # Every represented service with this operation is a distinct labeled case.
            for target in (r for r in records if r["method"] == method and r["path"] == path):
                result = lab.compare(question, target["service"])
                positions = {}
                for key in ("flat","scoped","hierarchy"):
                    names = [r["name"] for r in result[key]["shortlist"]]
                    positions[key] = names.index(target["name"])+1 if target["name"] in names else None
                rows.append({"question": question, "target": target["name"], "ranks":positions})
        hits = {key:sum(bool(r["ranks"][key]) for r in rows) for key in positions}
        report.append({"size":size,"total":len(rows),"hits":hits,"full_bytes":lab.full_bytes,"cases":rows})
        print(size, hits, len(rows), flush=True)
    Path("reports/catalog-routing.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
