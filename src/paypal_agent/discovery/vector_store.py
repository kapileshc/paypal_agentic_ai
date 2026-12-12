"""Vector-store abstraction so the index backend can be switched at runtime.

Callers use the ``VectorStore`` context-manager protocol (``count``, ``upsert``,
``query``). ``store_for`` is the single factory. The active backend is read from
``VECTOR_BACKEND`` or ``.local/vector-backend.json`` (written by the ingestion
UI), defaulting to Chroma. Qdrant runs in local embedded mode by default, or
against ``QDRANT_URL`` / ``QDRANT_API_KEY`` when those are set.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

BACKENDS = ("chroma", "qdrant")
CONFIG = Path(".local/vector-backend.json")


def active_backend() -> str:
    env = (os.getenv("VECTOR_BACKEND") or "").strip().lower()
    if env in BACKENDS:
        return env
    try:
        value = json.loads(CONFIG.read_text(encoding="utf-8")).get("backend")
        if value in BACKENDS:
            return value
    except (OSError, ValueError):
        pass
    return "chroma"


def set_backend(backend: str) -> str:
    backend = backend.strip().lower()
    if backend not in BACKENDS:
        raise ValueError(f"Unknown vector backend: {backend}")
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"backend": backend}) + "\n", encoding="utf-8")
    return backend


def backend_directory(directory) -> str:
    if os.getenv("QDRANT_URL"):
        return os.getenv("QDRANT_URL")
    path = Path(directory)
    return str(path.with_name(path.name + "-qdrant"))


def describe(directory, backend=None):
    backend = (backend or active_backend()).lower()
    return {"backend": backend,
            "directory": backend_directory(directory) if backend == "qdrant" else str(directory)}


class ChromaStore:
    def __init__(self, directory, collection):
        self.directory = str(directory)
        self.collection = collection
        self.db = None
        self.index = None

    def __enter__(self):
        import chromadb
        self.db = chromadb.PersistentClient(path=self.directory)
        self.index = self.db.get_or_create_collection(
            self.collection, embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}})
        return self

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.close()
        self.db = self.index = None

    def count(self):
        return self.index.count()

    def upsert(self, ids, embeddings, documents=None, metadatas=None):
        payload = {"ids": ids, "embeddings": embeddings}
        if documents is not None:
            payload["documents"] = documents
        if metadatas is not None:
            payload["metadatas"] = metadatas
        self.index.upsert(**payload)

    def query(self, embeddings, n_results, include=None):
        include = include or []
        result = self.index.query(query_embeddings=embeddings, n_results=n_results, include=include)
        return {
            "ids": result["ids"][0],
            "documents": result["documents"][0] if "documents" in include and result.get("documents") else [],
            "metadatas": result["metadatas"][0] if "metadatas" in include and result.get("metadatas") else [],
        }


class QdrantStore:
    def __init__(self, directory, collection):
        self.directory = backend_directory(directory)
        self.collection = collection
        self.client = None

    def __enter__(self):
        from qdrant_client import QdrantClient
        if os.getenv("QDRANT_URL"):
            self.client = QdrantClient(url=os.getenv("QDRANT_URL"),
                                       api_key=os.getenv("QDRANT_API_KEY") or None)
        else:
            Path(self.directory).mkdir(parents=True, exist_ok=True)
            self.client = QdrantClient(path=self.directory)
        return self

    def __exit__(self, *exc):
        if self.client is not None:
            self.client.close()
        self.client = None

    def _exists(self):
        return self.client.collection_exists(self.collection)

    def count(self):
        if not self._exists():
            return 0
        return self.client.count(collection_name=self.collection, exact=True).count

    def upsert(self, ids, embeddings, documents=None, metadatas=None):
        from qdrant_client.models import Distance, PointStruct, VectorParams
        if not self._exists():
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=VectorParams(size=len(embeddings[0]), distance=Distance.COSINE))
        points = []
        for position, external_id in enumerate(ids):
            payload = {"external_id": str(external_id), **(metadatas[position] if metadatas else {})}
            if documents is not None:
                payload["document"] = documents[position]
            points.append(PointStruct(
                id=str(uuid5(NAMESPACE_URL, str(external_id))),
                vector=embeddings[position], payload=payload))
        self.client.upsert(collection_name=self.collection, points=points)

    def query(self, embeddings, n_results, include=None):
        include = include or []
        if not self._exists():
            return {"ids": [], "documents": [], "metadatas": []}
        points = self.client.query_points(
            collection_name=self.collection, query=embeddings[0], limit=n_results,
            with_payload=True).points
        metadatas = []
        for point in points:
            payload = dict(point.payload or {})
            payload.pop("external_id", None)
            if "document" in payload:
                payload.pop("document")
            metadatas.append(payload)
        return {
            "ids": [str((point.payload or {}).get("external_id", point.id)) for point in points],
            "documents": [str((point.payload or {}).get("document", "")) for point in points]
            if "documents" in include else [],
            "metadatas": metadatas if "metadatas" in include else [],
        }


def store_for(directory, collection, backend=None):
    backend = (backend or active_backend()).lower()
    if backend == "qdrant":
        return QdrantStore(directory, collection)
    return ChromaStore(directory, collection)


def list_collections(directory, backend=None):
    backend = (backend or active_backend()).lower()
    if backend == "qdrant":
        path = backend_directory(directory)
        try:
            from qdrant_client import QdrantClient
            if os.getenv("QDRANT_URL"):
                client = QdrantClient(url=os.getenv("QDRANT_URL"),
                                      api_key=os.getenv("QDRANT_API_KEY") or None)
            else:
                if not Path(path).is_dir():
                    return []
                client = QdrantClient(path=path)
            try:
                return [{"name": c.name, "count": client.count(c.name, exact=True).count}
                        for c in client.get_collections().collections]
            finally:
                client.close()
        except Exception:
            return []
    if not Path(directory).is_dir():
        return []
    import chromadb
    db = chromadb.PersistentClient(path=str(directory))
    try:
        return [{"name": c.name, "count": c.count()} for c in db.list_collections()]
    finally:
        db.close()
