"""Embeddings and Groq-hosted language generation.

Embedding provider is configurable so the same index code can run a local
encoder or a hosted API:

    EMBEDDING_PROVIDER=local|openrouter|voyage|openai|openai_compatible
    EMBEDDING_MODEL=...
    EMBEDDING_DIMENSIONS=...
    OPENROUTER_API_KEY / VOYAGE_API_KEY / OPENAI_API_KEY / EMBEDDING_API_KEY

``embed`` produces document vectors; ``embed_query`` applies the provider's
query role (instruction prefix or input_type). ``query_embedding`` falls back to
``embed`` for simple test doubles.
"""
from functools import cached_property
from hashlib import sha256
from math import sqrt
import json
import os
from pathlib import Path

import requests
from groq import Groq
from paypal_agent.observability.tracing import operation

DEFAULT_LOCAL_MODEL = "BAAI/bge-m3"
DEFAULT_LOCAL_DIMENSIONS = 1024
DEFAULT_QWEN_MODEL = "qwen/qwen3-embedding-8b"
DEFAULT_VOYAGE_MODEL = "voyage-4-large"
DEFAULT_QUERY_INSTRUCTION = "Given a user request, retrieve the PayPal API operation that fulfills it"
CACHE = Path(".local/embed-cache")


def _normalize(vector):
    norm = sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def query_embedding(model, texts):
    method = getattr(type(model), "embed_query", None)
    return method(model, texts) if callable(method) else model.embed(texts)


class Models:
    def __init__(self, provider=None, model=None, dimensions=None):
        self.provider = (provider or os.getenv("EMBEDDING_PROVIDER") or "local").strip().lower()
        self.embedding_model = model or os.getenv("EMBEDDING_MODEL") or self._default_model()
        self.dimensions = int(dimensions or os.getenv("EMBEDDING_DIMENSIONS") or self._default_dimensions())
        self.query_instruction = os.getenv("EMBEDDING_QUERY_INSTRUCTION", DEFAULT_QUERY_INSTRUCTION)

    def _default_model(self):
        return {"openrouter": DEFAULT_QWEN_MODEL, "voyage": DEFAULT_VOYAGE_MODEL}.get(
            self.provider, DEFAULT_LOCAL_MODEL)

    def _default_dimensions(self):
        if self.provider == "openrouter":
            return 4096 if "qwen3-embedding-8b" in self.embedding_model.lower() else 1024
        if self.provider in ("voyage", "openai_compatible"):
            return 1024
        if self.provider == "openai":
            return 3072
        return DEFAULT_LOCAL_DIMENSIONS

    @cached_property
    def encoder(self):
        from sentence_transformers import SentenceTransformer
        model_path = self.embedding_model
        if "bge-m3" in self.embedding_model.lower():
            local_dir = Path(".local/models/bge-m3")
            bundled = local_dir if any((local_dir / f).exists() for f in
                                       ("model.safetensors", "pytorch_model.bin")) else None
            model_path = os.getenv("BGE_M3_PATH") or bundled or self.embedding_model
        return SentenceTransformer(str(model_path), cache_folder=".local/models",
                                   trust_remote_code=bool(os.getenv("EMBEDDING_TRUST_REMOTE_CODE")))

    @cached_property
    def client(self):
        if not os.getenv("GROQ_API_KEY"):
            raise ValueError("Set GROQ_API_KEY locally for generation and planning.")
        return Groq(timeout=45, max_retries=1)

    def decide(self, instructions, data):
        with operation("groq.generation") as event:
            response = self.client.chat.completions.create(
                model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
                response_format={"type": "json_object"}, temperature=0,
                messages=[{"role": "system", "content": instructions},
                          {"role": "user", "content": json.dumps(data)}])
            event["model"] = response.model
            if response.usage:
                event.update(input_tokens=response.usage.prompt_tokens, output_tokens=response.usage.completion_tokens)
        value = json.loads(response.choices[0].message.content or "{}")
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object from Groq.")
        return value

    def embed(self, texts):
        return self._embed(texts, "document")

    def embed_query(self, texts):
        return self._embed(texts, "query")

    def _prepare(self, texts, role):
        if role == "query" and self.query_instruction and "qwen3-embedding" in self.embedding_model.lower():
            return [f"Instruct: {self.query_instruction}\nQuery: {text}" for text in texts]
        return list(texts)

    def _embed(self, texts, role):
        texts = list(texts)
        if not texts:
            return []
        if self.provider == "local":
            vectors = self.encoder.encode(self._prepare(texts, role), normalize_embeddings=True,
                                          batch_size=4, show_progress_bar=False).tolist()
            return [_normalize(vector) for vector in vectors]
        prepared = self._prepare(texts, role)
        keys = [sha256(text.encode()).hexdigest() for text in prepared]
        cache = self._load_cache(role)
        missing = [index for index, key in enumerate(keys) if key not in cache]
        for start in range(0, len(missing), 32):
            batch = missing[start:start + 32]
            vectors = self._request([prepared[index] for index in batch], role)
            for position, vector in zip(batch, vectors, strict=True):
                cache[keys[position]] = _normalize(vector)
        if missing:
            self._save_cache(role, cache)
        return [cache[key] for key in keys]

    def _cache_file(self, role):
        slug = self.embedding_model.replace("/", "_").replace(":", "_")
        return CACHE / f"{self.provider}_{slug}_{role}_{self.dimensions}.json"

    def _load_cache(self, role):
        try:
            return json.loads(self._cache_file(role).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cache(self, role, cache):
        CACHE.mkdir(parents=True, exist_ok=True)
        self._cache_file(role).write_text(json.dumps(cache), encoding="utf-8")

    def _request(self, texts, role):
        if self.provider == "openrouter":
            url = "https://openrouter.ai/api/v1/embeddings"
            key = os.getenv("OPENROUTER_API_KEY")
            payload = {"model": self.embedding_model, "input": texts}
        elif self.provider == "voyage":
            url = "https://api.voyageai.com/v1/embeddings"
            key = os.getenv("VOYAGE_API_KEY")
            payload = {"model": self.embedding_model, "input": texts,
                       "input_type": "query" if role == "query" else "document",
                       "output_dimension": self.dimensions}
        elif self.provider == "openai":
            url = "https://api.openai.com/v1/embeddings"
            key = os.getenv("OPENAI_API_KEY")
            payload = {"model": self.embedding_model, "input": texts, "dimensions": self.dimensions}
        elif self.provider == "openai_compatible":
            url = os.getenv("EMBEDDING_BASE_URL")
            key = os.getenv("EMBEDDING_API_KEY")
            payload = {"model": self.embedding_model, "input": texts}
        else:
            raise ValueError(f"Unknown embedding provider: {self.provider}")
        if not key:
            raise RuntimeError(f"Missing API key for {self.provider}")
        if not url:
            raise RuntimeError("Set EMBEDDING_BASE_URL for openai_compatible")
        response = requests.post(url, timeout=90,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                 json=payload)
        if response.status_code >= 400:
            raise RuntimeError(f"{self.provider} embedding failed ({response.status_code}): {response.text[:200]}")
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors = [item["embedding"] for item in data]
        if len(vectors) != len(texts):
            raise RuntimeError(f"{self.provider} returned {len(vectors)} vectors for {len(texts)} inputs")
        if len(vectors[0]) != self.dimensions:
            raise RuntimeError(f"{self.provider} returned {len(vectors[0])} dims, expected {self.dimensions}")
        return vectors
