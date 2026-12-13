"""Structured, local-first tracing for one agent request.

Every run writes a JSONL file under ``.local/traces`` (override with
``PAYPAL_TRACE_DIR``, disable with ``PAYPAL_TRACE=off``). When LangSmith is
configured through environment variables the same run is also exported there,
so the local record never depends on network access or an API key.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from time import perf_counter, time_ns
from uuid import uuid4

_SECRET_KEYS = ("authorization", "api_key", "apikey", "access_token",
                "refresh_token", "secret", "password", "bearer", "token")
_MAX_STRING = 500
_MAX_LIST = 50


def _redact(value):
    if isinstance(value, dict):
        return {key: ("***" if any(part in key.lower() for part in _SECRET_KEYS)
                      else _redact(item)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value[:_MAX_LIST]]
    if isinstance(value, str):
        if value.lower().startswith("bearer "):
            return "Bearer ***"
        return value if len(value) <= _MAX_STRING else value[:_MAX_STRING] + "...[truncated]"
    return value


def summarizing() -> bool:
    return os.getenv("PAYPAL_TRACE", "on").lower() not in ("0", "off", "false", "no")


def langsmith_enabled() -> bool:
    """True when LangSmith/LangChain tracing env vars are present."""
    key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    flag = os.getenv("LANGSMITH_TRACING") or os.getenv("LANGCHAIN_TRACING_V2")
    return bool(key) and str(flag).lower() in ("1", "true", "yes", "on")


_events = ContextVar("relay_trace_events", default=None)


@contextmanager
def recording():
    entries = []
    token = _events.set(entries)
    try:
        yield entries
    finally:
        _events.reset(token)


@contextmanager
def operation(name):
    fields = {}
    started = perf_counter()
    try:
        yield fields
    except Exception as exc:
        fields.update(status="error", error=type(exc).__name__)
        if isinstance(getattr(exc, "code", None), int):
            fields["http_status"] = exc.code
        raise
    finally:
        entries = _events.get()
        if entries is not None:
            entries.append({"event":"node", "node":name, "status":"ok",
                            "end_ns":time_ns(), "duration_ms":round((perf_counter()-started)*1000,3), **fields})


def summarize_node(name, output):
    """Reduce a node's returned state to small, redacted, inspectable fields."""
    output = output or {}
    result = output.get("result") if isinstance(output.get("result"), dict) else {}
    detail = {"node": name}
    if "eligible" in output:
        detail["eligible"] = output["eligible"]
    if "retrieved" in output:
        detail["retrieved"] = output["retrieved"]
    if output.get("choices"):
        detail["candidates"] = list(output["choices"])
    if output.get("route"):
        detail["route"] = output["route"]
    if output.get("proposal"):
        detail["selected"] = output["proposal"].get("tool")
    if output.get("passages") is not None:
        detail["passage_count"] = len(output["passages"])
    if result:
        detail["status"] = result.get("status")
        if result.get("selected"):
            detail["selected"] = result["selected"]
        if result.get("source"):
            detail["source"] = result["source"]
        provider = result.get("result", {}).get("status") if isinstance(result.get("result"), dict) else None
        if provider:
            detail["provider_status"] = provider
    else:
        detail.setdefault("status", "ok")
    return _redact(detail)


def node_event(name, started, output=None, error=None):
    """Build a UI-compatible entry for one graph node."""
    event = {"event": "node", "node": name, "end_ns":time_ns(),
             "duration_ms": round((perf_counter() - started) * 1000, 3)}
    if error is not None:
        event.update(status="error", error=type(error).__name__)
    else:
        event.update(summarize_node(name, output))
    entries = _events.get()
    if entries is not None:
        entries.append(event)
    return event


def _cumulative(entries, start_ns=None):
    """Keep the existing UI contract: elapsed_ms is cumulative from run start."""
    total = 0.0
    ordered = []
    for entry in entries:
        entry = dict(entry)
        total += entry.get("duration_ms", 0.0)
        entry["elapsed_ms"] = round((entry["end_ns"]-start_ns)/1e6,3) if start_ns and "end_ns" in entry else round(total, 3)
        ordered.append(entry)
    return ordered


def write_trace(entries, run_name="request", metadata=None, started_at=None):
    """Persist one run as JSONL. Returns (trace_id, path) or (trace_id, None)."""
    trace_id = uuid4().hex
    if not summarizing():
        return trace_id, None
    directory = Path(os.getenv("PAYPAL_TRACE_DIR", ".local/traces"))
    path = directory / f"{trace_id}.jsonl"
    header = {"event":"trace_start","trace_id":trace_id,"run_name":run_name,
              "metadata":_redact(metadata or {}),"langsmith":langsmith_enabled(),
              "started_at":started_at or datetime.now(timezone.utc).isoformat()}
    finished = datetime.now(timezone.utc).isoformat()
    exported = "disabled"
    if os.getenv("RELAY_LANGFUSE") == "1":
        try:
            from .langfuse_export import export
            exported = export(trace_id, header, entries, finished)
        except Exception:
            exported = "unavailable"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            for record in (header, *entries, {"event":"trace_end","trace_id":trace_id,
                                             "finished_at":finished,"langfuse":exported}):
                handle.write(json.dumps(record,default=str)+"\n")
    except OSError:
        return trace_id, None
    return trace_id, str(path)


def _guard_tracing():
    """Disable LangChain/LangSmith export when no API key is configured.

    ``LANGSMITH_TRACING=true`` without a key makes the SDK attempt uploads that
    fail with HTTP 401. Flip the flags off so a keyless demo stays quiet.
    """
    if os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY"):
        return
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        if str(os.getenv(name, "")).lower() in ("1", "true", "yes", "on"):
            os.environ[name] = "false"


def _graph_config(run_name, metadata):
    _guard_tracing()
    if not langsmith_enabled():
        return None
    return {"run_name": run_name,
            "metadata": {**(metadata or {}), "backend": "langsmith"}}


def flush_langsmith():
    """Flush buffered LangSmith runs before a short-lived process exits."""
    if not langsmith_enabled():
        return
    try:
        from langsmith import Client
        Client().flush()
    except Exception:  # noqa: BLE001 - tracing must never break a request
        pass


def run_traced(graph, inputs, *, run_name="request", metadata=None):
    """Invoke a compiled graph, capture its node trace, and persist it.

    Returns (final_state, entries, trace_path). Entries stay compatible with the
    React Trace tab (``node`` + cumulative ``elapsed_ms``).
    """
    started = perf_counter()
    started_at = datetime.now(timezone.utc).isoformat()
    error = None
    final = {}
    config = _graph_config(run_name, metadata)
    with recording() as captured:
        try:
            final = graph.invoke(inputs, config=config) if config else graph.invoke(inputs)
        except Exception as exc:
            error = exc
    entries = _cumulative(captured or final.get("trace", []), int(datetime.fromisoformat(started_at).timestamp()*1e9))
    if error is not None:
        entries.append({"event":"error","node":"graph","status":"error","error":type(error).__name__,
                        "elapsed_ms":round((perf_counter()-started)*1000,3)})
    result = final.get("result", {})
    attrs = dict(metadata or {}, outcome=result.get("status","error"))
    request_id = result.get("conversation", {}).get("request_id")
    if request_id:
        attrs["request_id"] = request_id
    _, path = write_trace(entries, run_name=run_name, metadata=attrs, started_at=started_at)
    flush_langsmith()
    if error is not None:
        raise error
    return final, entries, path
