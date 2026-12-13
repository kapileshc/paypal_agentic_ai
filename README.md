# Assignment | PayPal tool selection agent

Assignment is an interview demo for selecting and using PayPal APIs from natural-language requests. A React chat can look up invoices or collect invoice details, ask for approval, and report the result of a create → send → status readback workflow.

## Final architecture

| Component | Selected model |
| --- | --- |
| Embeddings | **Voyage 4** (`mongodb/voyage-4` via OpenRouter, 1,024 dimensions) |
| LLM | **GPT-5.4 Nano** (`openai/gpt-5.4-nano` via OpenRouter), selected for the final design |

Voyage 4 is configured in the local app and verified in the retrieval benchmark. The current planner and observer use Groq's `openai/gpt-oss-120b`. Wiring GPT-5.4 Nano into those steps and evaluating it remain implementation work. The earlier OpenRouter planner benchmark used GPT-5 Nano (`openai/gpt-5-nano`).

```mermaid
flowchart TD
    UI[React chat] --> API[FastAPI service]
    API --> Turn[Python chat handler]
    Turn -->|New request| D[Discover authorized tools]
    D <-->|Voyage 4 and keyword ranking| Index[(Qdrant tool index)]
    D --> P[Planner selects tool and proposes arguments]
    P -.-> LLM[GPT-5.4 Nano in the final design]
    P --> V[Python validates choice and arguments]
    V -->|Read| A[PayPal sandbox adapter or fixture]
    V -->|Documentation| K[Retrieve passages and generate cited answer]
    V -->|Prepare invoice| S[(SQLite request and approval state)]
    V -->|Clarification or unsupported| UI
    A --> O[Observe result]
    K --> O
    O -->|Another requested step| D
    O -->|Complete| UI
    S -->|Collect missing details and show review| UI
    Turn -->|Confirmed invoice| W[Validate approval and run invoice workflow]
    S --> W
    W --> PayPal[PayPal create, send and status readback]
    PayPal --> UI
```

- **Orchestration.** LangGraph implements a bounded ReAct-style discover → plan → act → observe loop. State holds the original request, current subgoal, shortlisted schemas, selected tool, observed results and known IDs. Duplicate-action checks and a three-observation limit bound the loop.
- **Tool retrieval.** Permission filtering precedes Voyage 4 vector search and keyword ranking. Reciprocal rank fusion combines both lists and retrieves up to ten tools. The planner receives the schemas that fit within 4,096 bytes. The chat inspector shows both counts. A separate document index retrieves passages for cited answers.
- **Intent and arguments.** The planner proposes a tool and arguments or asks for clarification. Python checks tool eligibility, arguments and record ID provenance before execution. The observer decides whether the user requested another step.
- **Invoice workflow.** SQLite persists the draft, approval and provider identifiers across turns. An edit invalidates the previous approval. The workflow creates and sends the invoice after confirmation and checks PayPal for `SENT`. Fixture and sandbox results are identified in the UI.
- **Storage and tracing.** Use Qdrant for the hosted vector index. Local installs can select embedded Qdrant, with ChromaDB as the default in a fresh checkout. JSONL traces and the UI show candidates, tool selection, timings and outcomes. Optional exporters support LangSmith and a local Langfuse instance.

## Interview project profile

**One-line summary.** Built a PayPal sandbox agent with React, Python and LangGraph that retrieves relevant API tools from a 114-operation catalog and runs a multi-turn invoice workflow with explicit approval and provider status verification.

**Resume bullets**

- Built a React and Python chat agent that scopes PayPal tools by permission and combines Voyage 4 vector search with keyword ranking before an LLM selects a tool.
- Implemented an approval-gated invoice workflow with persistent state, provider status readback and per-request traces for debugging.
- Evaluated tool retrieval, argument accuracy and action order with labeled queries, Ragas and DeepEval fixture runs.

### Interview demo

| Try this | What to show |
| --- | --- |
| In **Chat → Local simulation**, ask “Send a $50 invoice”. Supply the missing details, review the proposal and confirm. | The graph selected invoice preparation. SQLite retains the proposal and confirmation state. The final `SENT` in this mode comes from the fixture adapter. Use **PayPal sandbox** and a configured test merchant and recipient to demonstrate provider readback. |
| Ask “What was my total sales volume last month?” and “Is there an open dispute for user_123?” | The sales adapter totals receipts per currency. The dispute fixture supports `user_123`. The sandbox adapter asks for a PayPal transaction ID when given a buyer reference because the demo has no buyer-to-transaction directory. |
| Ask “How does invoice confirmation work?” and “What tools are available for invoices?” | Documentation RAG returns cited evidence. System search queries registered capabilities and can also report the last stored request status. |
| Open **Workbench** and inspect a recorded case. | Use Result, Evidence, and Trace to explain the outcome, supporting passages, and routing checks. The saved routing report covers 114, 500 and 1,000 operations. |

### Design decisions and trade-offs

- **LangGraph.** Explicit nodes and conditional edges make it possible to validate arguments before executing, trace each step and bound loops. The cost is maintaining the graph state and transitions. The invoice approval workflow persists separately so a chat turn can end while waiting for a human.
- **Scalable discovery.** Permission filtering and a small shortlist cap the amount of tool context sent to the model. Retrieval misses are now a distinct failure mode. Evaluate shortlist Recall@5 and final tool and argument accuracy independently. At larger scale, assign service and permission metadata when registering each capability, partition retrieval on that metadata and evaluate ambiguous requests across service boundaries.
- **Execution coverage.** The shipped catalog contains 114 operations with saved rehearsal shapes, 15 reviewed reads and two approval-only operations. To make a new endpoint callable, version its reviewed input contract, attach an allowlisted adapter, enforce account and resource permissions, and test the response and failure cases. For writes, add explicit approval and a reconciliation path for uncertain provider outcomes.
- **State and recovery.** SQLite persists pending workflow state for a single local operator. The browser transcript uses tab-scoped session storage. A shared deployment needs per-user ownership and durable database state so requests and approvals survive instance replacement.

| Code | Responsibility |
| --- | --- |
| `ui/` and `src/paypal_agent/interfaces/` | React chat, ingestion, Workbench and the FastAPI service |
| `src/paypal_agent/orchestration/` | Graph state, conditional routing, validation and chat capabilities |
| `src/paypal_agent/catalog/` and `src/paypal_agent/discovery/` | Postman ingestion, capability registry, ranking and vector storage |
| `src/paypal_agent/ai/` and `src/paypal_agent/adapters/` | Embeddings, LLM clients, documentation retrieval and PayPal integration |
| `src/paypal_agent/observability/`, `tests/` and `reports/` | Tracing, regression tests and saved evaluation results |

## Evaluation evidence

| Saved report | What it measured |
| --- | --- |
| [Catalog routing](reports/catalog-routing.json) | Scoped retrieval found the expected operation in 9/10, 44/49 and 80/89 cases at 114, 500 and 1,000 operations. The larger catalogs include synthetic replicas. |
| [Ranking metrics](reports/ranking-metrics.json) | A separate small paraphrase benchmark recorded hybrid Recall@5 of 0.33 at 500 and 1,000 operations. This is a different query set and ranking experiment from the routing lab. |
| [Ragas operation checks](reports/ragas-operations.json) | Mean tool-call F1 of 1.0 on three expected-call cases, with both no-call cases handled correctly. |
| [DeepEval trajectory checks](reports/deepeval-trajectory.json) | A scripted fixture scored 1.0 for the approved create → send → read sequence. Reordered, extra, missing and wrong-argument actions scored 0. |

The Voyage 4 retrieval run ranked the expected tool first in 12 of 13 cases and in the top ten for all 13. A separate GPT-5 Nano planner run with offline embeddings and simulated PayPal execution passed 11 of 13 cases. GPT-5.4 Nano has not been scored on this set.

## Run Assignment as one service

From the project root in PowerShell, install the service and AI dependencies and build React:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[service]"
npm.cmd --prefix ui ci
npm.cmd --prefix ui run build
```

Start the service and open `http://127.0.0.1:8000`:

```powershell
.venv/Scripts/python.exe -m paypal_agent.interfaces.server
```

FastAPI serves `ui/dist` and handles Chat, Ingestion, Routing Lab, and Workbench requests in the same long-running Python process. It loads `.env` at startup, reuses the configured model instance, and persists draft and approval state in `.local/chat.sqlite3`. The service processes workflows one at a time to share the embedded vector stores and catalog files safely. `GET /api/health` checks whether the server responds. Press Ctrl+C to stop it. Rebuild React after changing UI code.

`npm.cmd --prefix ui run dev` is the separate development option with hot reload and per-request Python workers. The FastAPI service binds to localhost for the single-operator demo. Shared deployment still needs authentication, per-user state and durable storage.

## Run from the project root

Python 3.11+ is sufficient for the offline demo. In PowerShell:

```powershell
$env:PYTHONPATH = 'src'
python -m unittest discover -s tests -v
$pending = python -m paypal_agent.interfaces.cli ask "invoice status" | ConvertFrom-Json
$pending.message
python -m paypal_agent.interfaces.cli resume $pending.request_id INV-DEMO-001
python -m paypal_agent.interfaces.cli status $pending.request_id
python -m paypal_agent.interfaces.cli docs "reconciliation"
python -m paypal_agent.evaluations.evaluation
```

For the chat UI, create the project-root `.venv`, install the AI extra and launch Vite:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[ai]"
npm.cmd --prefix ui ci
npm.cmd --prefix ui run dev
```

Open `http://localhost:5173`. Vite serves the UI and local API routes and launches Python from `.venv` on each backend request. Set `GROQ_API_KEY` in the local `.env` for model-backed chat and `VECTOR_BACKEND=qdrant` to select Qdrant.

The default fixture contains one draft invoice. Local request summaries are stored in `.local/requests.sqlite3`. The CLI assumes one trusted local operator and one merchant per database. Use the global `--db PATH` option to select another database. For opt-in sandbox reads, supply a merchant-scoped token through `PAYPAL_SANDBOX_ACCESS_TOKEN` and append `--sandbox` to the ask command. The list operation retrieves the first page of up to 20 invoices. The CLI uses its own fixed read scope for this local demo.

## Rebuild the catalog

The generated catalog is included. To rebuild it, supply your own local Postman collection export.

```powershell
python -m paypal_agent.catalog.ingestion "PayPal APIs.postman_collection.json"
python -m paypal_agent.interfaces.demo --catalog catalog/paypal_tools.json --query "invoice status"
```

The included import report groups 116 request entries into 114 method-and-path operations. It records 15 operations reviewed for discovery, two restricted to the approval workflow and 97 pending review. The catalog also supports rehearsals with saved response shapes.

## Ingest a collection from the UI

Start the UI and open **Ingestion**. Upload a Postman v2.1 collection to run the deterministic importer, preview the added/removed/changed operations, optionally request LLM suggestions, then apply the catalog and build the vector index. Groq is the default enrichment provider.

```powershell
cd ui
npm run dev
```

Suggestions are stored as `suggested` metadata and never change review state or execution flags. Applying writes `catalog/paypal_tools.json`, `catalog/import_report.json` and `catalog/response_shapes.json` after copying the previous files to `.local/ingest/backups/`.

To use OpenRouter for ingestion suggestions, set these values in the project-root `.env` and enable suggestions in the Ingestion screen:

```dotenv
INGEST_ENRICHMENT_PROVIDER=openrouter
OPENROUTER_API_KEY=<your-key>
OPENROUTER_INGEST_MODEL=openai/gpt-5-nano
```

Enrichment sends operation names, methods, paths and source folder names to the configured provider. Chat planning and the embedding provider are configured independently.

When you build the full catalog index in Qdrant, each point contains a vector and a payload. The indexed text in the payload includes the operation name, description and tags. For pending operations, the description and tags can come from enrichment. The payload also carries method, path, review status and executable metadata. Suggested input fields are kept in the catalog JSON. Chat uses a separate permission-scoped tool index over reviewed capabilities.

Indexes use ChromaDB or Qdrant, selectable in the **Ingestion** page. The choice is persisted to `.local/vector-backend.json` and applies to catalog indexing and the runtime tool/knowledge indexes. Qdrant runs embedded locally under `.local/*-qdrant`; set `QDRANT_URL` (and optional `QDRANT_API_KEY`) to use a Qdrant server instead. `src/paypal_agent/discovery/vector_store.py` holds the shared interface.

## Create and send a sandbox invoice

Use one local operator, one sandbox merchant and one database. Set `PAYPAL_SANDBOX_CLIENT_ID` and `PAYPAL_SANDBOX_CLIENT_SECRET` in the local environment or `.env` so the app can obtain a token, or set `PAYPAL_SANDBOX_ACCESS_TOKEN` directly. The workflow accepts a single line item in USD, EUR or GBP. Review the proposal before issuing the confirmation command. The database stores the recipient and invoice details for that request.

```powershell
$request = python -m paypal_agent.interfaces.cli ask 'send an invoice for $50' | ConvertFrom-Json
$proposal = python -m paypal_agent.interfaces.cli details $request.request_id --recipient $env:PAYPAL_TEST_RECIPIENT --currency USD --item 'Test service' | ConvertFrom-Json
$proposal | ConvertTo-Json -Depth 4
```

After checking the recipient, amount, currency, and item, approve that exact proposal:

```powershell
python -m paypal_agent.interfaces.cli confirm $request.request_id $proposal.approval
python -m paypal_agent.interfaces.cli status $request.request_id
```

An edit changes the confirmation code. Completion requires a status readback of SENT. A send timeout or pending readback can be checked using `python -m paypal_agent.interfaces.cli verify REQUEST_ID`. This performs only a read. If creation is interrupted before the provider ID is recorded, investigate the merchant's sandbox invoices using the request ID as the invoice reference before taking further action.

## Document retrieval evaluation

The existing eight-question document retrieval benchmark uses evidence anchors from the original local architecture notes. Run `python -m paypal_agent.evaluations.document_evaluation` with that file present to compare first-place and top-three retrieval against its original corpus. For a README-only checkout, use questions and evidence labels from this README.

## Model-backed workflow

### Add documents to the knowledge base

In **Ingestion → Knowledge base**, select a Markdown, UTF-8 text, or text-based PDF file and click **Add document**. The local app extracts searchable text and saves passages in `.local/knowledge-uploads/`. PDF citations include the page number. The upload limit is 10 MiB, with a 100-page limit for PDFs and a 400,000-character limit on extracted text. Scanned PDFs need OCR before upload.

Ask about the uploaded guide in **Chat** or use `docs --rag`. The next documentation search builds or reuses the knowledge index in the configured vector backend. Uploaded passages join the default project sources. A hosted embedding provider receives the passages it embeds, and the response provider receives the retrieved passages used for the answer.

Run commands from the project root in the virtual environment with the AI extra installed. Use the following `.env` settings for Voyage 4 and Qdrant:

```dotenv
VECTOR_BACKEND=qdrant
EMBEDDING_PROVIDER=openrouter
EMBEDDING_MODEL=mongodb/voyage-4
EMBEDDING_DIMENSIONS=1024
OPENROUTER_API_KEY=<your-key>
```

The knowledge index is keyed by corpus content and embedding configuration. It includes this README, uploaded documents and the original local architecture notes when available. BGE-M3 is available as the local embedding fallback when no hosted encoder is configured.

LangGraph retrieves authorized tool schemas using keyword search and the configured embeddings. It observes completed actions to decide whether another subgoal needs retrieval, with a limit of three observations. The knowledge path retrieves up to three passages with cosine similarity and sends the question and passages to the configured answer model. For the current Groq planner, set `GROQ_API_KEY`. The default is `openai/gpt-oss-120b`, configurable with `GROQ_MODEL`. Retrieval-only evaluation uses the embedding provider without calling the planner.

```powershell
python -m paypal_agent.interfaces.cli docs --rag "How does the system handle an uncertain payment outcome?"
python -m paypal_agent.interfaces.cli ask --llm "Look up the status of INV-DEMO-001"
python -m paypal_agent.evaluations.document_evaluation --vector
```

Groq is the default for generating cited answers from retrieved project documentation. To use OpenRouter for that generation step in Chat and `docs --rag`, set these values in the project-root `.env`:

```dotenv
RESPONSE_GENERATION_PROVIDER=openrouter
OPENROUTER_API_KEY=<your-key>
OPENROUTER_RESPONSE_MODEL=<OpenRouter model ID with JSON object support>
```

The response provider receives the question and retrieved passages. Groq handles tool planning and observation. Invoice reviews, confirmation prompts and provider statuses are rendered directly from workflow state and adapter results. The explicit sandbox write and confirmation commands use their persisted SQLite workflow.

## Traceability

Every model-backed request records its full flow — discovered candidates, the Groq decision and arguments, validation outcome, adapter/provider status, and each node's timing — as JSONL under `.local/traces/<trace_id>.jsonl`. The file is written without any account or network access. Chat responses and the live UI run include `traceId`, `tracePath` and a `steps` list; the React Trace tab and chat inspector display them.

LangSmith tracing switches on automatically when its environment variables are present, using LangGraph's native integration. In an agent-based workspace, address runs with the agent ID and environment; the project name is not used.

```powershell
$env:LANGSMITH_TRACING = 'true'
$env:LANGSMITH_API_KEY = '<your key>'
$env:LANGSMITH_ENDPOINT = 'https://api.smith.langchain.com'
$env:LANGSMITH_AGENT_ID = '<registered agent id>'
$env:LANGSMITH_AGENT_ENVIRONMENT = 'local'
```

Register the agent once (`langsmith agents create`) and use the returned stable ID. Remove `LANGSMITH_PROJECT`/`LANGCHAIN_PROJECT` in agent-based workspaces so traces are not routed to a legacy destination. The app flushes the tracer before each short-lived CLI/UI process exits so the final runs are exported.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PAYPAL_TRACE` | `on` | Set to `off` to disable file tracing (e.g. in CI). |
| `PAYPAL_TRACE_DIR` | `.local/traces` | Directory for per-request JSONL traces. |
| `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` | unset | Enable LangSmith export. |
| `LANGSMITH_API_KEY` / `LANGCHAIN_API_KEY` | unset | LangSmith credential. |
| `LANGSMITH_ENDPOINT` | US API URL | Region or self-hosted endpoint. |
| `LANGSMITH_AGENT_ID` | unset | Registered agent ID in an agent-based workspace. |
| `LANGSMITH_AGENT_ENVIRONMENT` | unset | `local`, `development`, `staging` or `production`. |
| `LANGSMITH_PROJECT` | unset | Project name; only for project-based workspaces. |

The local trace is the source of truth for an offline demo; LangSmith is an optional richer viewer. Secrets and bearer tokens are redacted before they are written.
