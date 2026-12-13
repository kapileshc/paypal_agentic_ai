"""Permission-scoped dense and lexical search over capability descriptions."""
from hashlib import sha256
import json

from paypal_agent.ai.models import query_embedding
from paypal_agent.discovery.retrieval import rank
from paypal_agent.discovery.vector_store import store_for


class ToolIndex:
    def __init__(self, tools, scopes, model, directory=".local/tool-index"):
        self.tools = {t.name: t for t in tools if t.required_scopes <= scopes and not t.mutates}
        self.model = model
        self.directory = str(directory)
        records = sorted((n, t.description) for n, t in self.tools.items())
        signature = json.dumps([model.embedding_model, model.dimensions, records])
        self.collection = "tools_" + sha256(signature.encode()).hexdigest()[:24]

    def rankings(self, query, limit=10):
        if not query.strip() or not self.tools:
            return {"keyword": [], "vector": [], "hybrid": []}
        depth = min(max(20, limit), len(self.tools))
        lexical = [t.name for t in rank(query, self.tools.values(), depth)]
        with store_for(self.directory, self.collection) as store:
            if store.count() != len(self.tools):
                tools = list(self.tools.values())
                for start in range(0, len(tools), 32):
                    batch = tools[start:start + 32]
                    vectors = self.model.embed([t.name + " " + t.description for t in batch])
                    store.upsert(ids=[t.name for t in batch], embeddings=vectors)
            dense = store.query(query_embedding(self.model, [query]), n_results=depth)["ids"]
        scores = {}
        for ranking in (dense, lexical):
            for position, name in enumerate(ranking, 1):
                scores[name] = scores.get(name, 0) + 1 / (60 + position)
        fused = sorted(scores, key=lambda name: (-scores[name], name))
        return {"keyword": lexical[:limit], "vector": dense[:limit], "hybrid": fused[:limit]}


def shortlist(names, contracts, byte_budget=4096):
    """UTF-8 bytes conservatively bound the serialized schema context."""
    selected = {}
    for name in names:
        proposed = {**selected, name: contracts[name]}
        if len(json.dumps(proposed).encode()) <= byte_budget:
            selected = proposed
    return selected
