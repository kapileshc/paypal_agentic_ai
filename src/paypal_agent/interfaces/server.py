"""Single-process local HTTP service for the built React UI and Assignment workflows."""
from asyncio import Lock
from contextlib import asynccontextmanager
from functools import partial
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from paypal_agent.ai.models import Models
from paypal_agent.discovery import routing_lab
from paypal_agent.interfaces import chat, ingest, ui_run


LOGGER = logging.getLogger(__name__)
REQUEST_LIMIT = 4_096
INGEST_LIMIT = 25_000_000
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def api_response(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def api_error(message, status):
    return api_response({"error": message}, status)


class InvalidRequest(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


async def read_payload(request, limit):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise InvalidRequest("Expected JSON.", 415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise InvalidRequest("Request too long.", 413)
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (UnicodeError, ValueError, RecursionError):
        raise InvalidRequest("Malformed JSON.") from None
    if not isinstance(payload, dict):
        raise InvalidRequest("Expected a JSON object.")
    return payload


def same_origin(request):
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        source = urlsplit(origin)
        return (source.scheme in {"http", "https"} and not source.path and not source.query and
                not source.fragment and not source.username and source.hostname == request.url.hostname and
                (source.port or (443 if source.scheme == "https" else 80)) ==
                (request.url.port or (443 if request.url.scheme == "https" else 80)) and
                source.scheme == request.url.scheme)
    except ValueError:
        return False


def read_workspace():
    files = {"catalog": "catalog/import_report.json", "report": "reports/agent-evaluation.json",
             "routing": "reports/catalog-routing.json"}
    return {key: json.loads(Path(path).read_bytes()) for key, path in files.items()}


def create_app(*, model_factory=Models, static_dir=Path("ui/dist")):
    @asynccontextmanager
    async def lifespan(app):
        load_dotenv(Path(".env"), override=False)
        app.state.model = model_factory()
        app.state.workflow_lock = Lock()
        yield

    app = FastAPI(title="Assignment", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_only(request, call_next):
        if request.url.hostname not in LOOPBACK_HOSTS:
            return api_error("Assignment requires a localhost address.", 403)
        if not same_origin(request):
            return api_error("Origin mismatch.", 403)
        return await call_next(request)

    @app.get("/api/health")
    async def health():
        return api_response({"status": "ok"})

    @app.get("/api/workspace")
    async def workspace():
        async with app.state.workflow_lock:
            try:
                return api_response(await run_in_threadpool(read_workspace))
            except (OSError, ValueError):
                return api_error("Workspace data is unavailable.", 503)

    @app.post("/api/{action}")
    async def execute(action: str, request: Request):
        model = app.state.model
        handlers = {
            "chat": partial(chat.handle_request, planner=partial(chat.plan_turn, model=model)),
            "ingest": partial(ingest.handle_request, model=model),
            "routing": partial(routing_lab.compare_request, model=model),
            "run": lambda payload: ui_run.handle_request(payload["question"], model=model),
        }
        if action not in handlers:
            return api_error("Unknown endpoint.", 404)
        try:
            payload = await read_payload(request, INGEST_LIMIT if action == "ingest" else REQUEST_LIMIT)
            if action != "ingest":
                question = payload.get("question")
                if not isinstance(question, str) or not question.strip() or len(question) > 1500:
                    raise InvalidRequest("Enter a question of up to 1500 characters.")
            elif "directory" in payload:
                raise InvalidRequest("The service manages index storage paths.")
            if action == "chat":
                for key in ("requestId", "approval"):
                    if payload.get(key) is not None and not isinstance(payload[key], str):
                        raise InvalidRequest(f"{key} must be a string or null.")
            async with app.state.workflow_lock:
                return api_response(await run_in_threadpool(handlers[action], payload))
        except InvalidRequest as error:
            return api_error(str(error), error.status)
        except ValueError as error:
            return api_error(str(error), 400)
        except Exception as error:
            LOGGER.error("Assignment %s workflow failed (%s)", action, type(error).__name__)
            return api_error("Workflow failed. Check the configured providers and local workspace.", 502)

    if (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    else:
        @app.get("/")
        async def ui_missing():
            return api_error("Build the UI with npm.cmd --prefix ui run build, then restart Assignment.", 503)
    return app


def main():
    import uvicorn

    if not Path("catalog/paypal_tools.json").is_file():
        raise SystemExit("Start Assignment from the project root.")
    uvicorn.run(create_app(), host="127.0.0.1", port=8000, proxy_headers=False)


if __name__ == "__main__":
    main()
