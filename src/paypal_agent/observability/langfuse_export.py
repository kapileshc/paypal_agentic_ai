"""Send allowlisted trace metadata to the loopback Langfuse OTLP/HTTP endpoint."""
from base64 import b64encode
from datetime import datetime
from http.client import HTTPConnection
import json
from pathlib import Path
from uuid import uuid4


def attributes(values):
    result = []
    for key, value in values.items():
        if isinstance(value, str):
            typed = {"stringValue":value}
        elif isinstance(value, int):
            typed = {"intValue":str(value)}
        else:
            continue
        result.append({"key":key, "value":typed})
    return result


def export(trace_id, header, entries, finished):
    from dotenv import dotenv_values
    cfg = dotenv_values(Path(".local/langfuse/langfuse.env"))
    auth = b64encode((cfg["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"]+":"+cfg["LANGFUSE_INIT_PROJECT_SECRET_KEY"]).encode()).decode()
    start = int(datetime.fromisoformat(header["started_at"]).timestamp()*1e9)
    end = int(datetime.fromisoformat(finished).timestamp()*1e9)
    root = uuid4().hex[:16]
    meta = header["metadata"]
    session = {"session.id":meta.get("request_id")}
    spans = [{"traceId":trace_id,"spanId":root,"name":header["run_name"],"startTimeUnixNano":str(start),
              "endTimeUnixNano":str(end),"attributes":attributes({**session,"relay.outcome":meta.get("outcome")}),
              "status":{"code":2 if meta.get("outcome") in {"error","failed","draft_rejected","reconciling"} else 1}}]
    for entry in entries:
        finish = entry.get("end_ns",end)
        begin = max(start,finish-int(entry.get("duration_ms",0)*1e6))
        fields = {**session,"relay.status":entry.get("status"), "relay.tool":entry.get("selected"),
                  "http.response.status_code":entry.get("http_status"),"relay.eligible":entry.get("eligible"),
                  "relay.candidates":",".join(entry.get("candidates",[])), "gen_ai.request.model":entry.get("model"),
                  "gen_ai.usage.input_tokens":entry.get("input_tokens"),"gen_ai.usage.output_tokens":entry.get("output_tokens")}
        if entry["node"]=="groq.generation":
            fields["langfuse.observation.type"]="generation"
        spans.append({"traceId":trace_id,"spanId":uuid4().hex[:16],"parentSpanId":root,"name":entry["node"],
                      "startTimeUnixNano":str(begin),"endTimeUnixNano":str(finish),"attributes":attributes(fields),
                      "status":{"code":2 if entry.get("status") in {"error","failed"} else 1}})
    body = {"resourceSpans":[{"resource":{"attributes":attributes({"service.name":"paypal-agent"})},
             "scopeSpans":[{"scope":{"name":"relay.agent"},"spans":spans}]}]}
    conn = HTTPConnection("127.0.0.1",3035,timeout=2)
    try:
        conn.request("POST","/api/public/otel/v1/traces",json.dumps(body),
                     {"Authorization":"Basic "+auth,"Content-Type":"application/json","x-langfuse-ingestion-version":"4"})
        response = conn.getresponse()
        return "accepted" if 200 <= response.status < 300 else f"http_{response.status}"
    finally:
        conn.close()
