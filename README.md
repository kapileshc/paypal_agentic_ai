# PayPal tool selection agent

Relay is a local interview demo for selecting tools from a growing API catalog. Chat uses LangGraph, Groq, BGE-M3 and Chroma. The Routing lab lets an interviewer type a new request and compare three local retrieval strategies at 114, 500 and 1,000 operations. The larger catalogs use synthetic service replicas.

Install the frontend dependencies with `npm --prefix ui ci` and start the React UI with `npm --prefix ui run dev`. The catalog contains 114 distinct PayPal operations. All support planning rehearsals with saved response shapes; 17 have reviewed sandbox bindings.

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

The default fixture contains one draft invoice. Local request summaries are stored in `.local/requests.sqlite3`. The CLI assumes one trusted local operator and one merchant per database. Use the global `--db PATH` option to select another database. For opt-in sandbox reads, supply a merchant-scoped token through `PAYPAL_SANDBOX_ACCESS_TOKEN` and append `--sandbox` to the ask command. The list operation retrieves the first page of up to 20 invoices. The CLI uses its own fixed read scope for this local demo.

## Rebuild the catalog

The generated catalog is included. To rebuild it, supply your own local Postman collection export.

```powershell
python -m paypal_agent.catalog.ingestion "PayPal APIs.postman_collection.json"
python -m paypal_agent.interfaces.demo --catalog catalog/paypal_tools.json --query "invoice status"
```

The importer groups 116 request entries into 114 method-and-path operations. Two reviewed invoice reads have application input schemas and adapter bindings. Two additional POST operations are bound exclusively to the approved invoice-send workflow. The other 110 entries await review. The CLI binds its two reviewed reads directly to the selected adapter.

## Ingest a collection from the UI

Start the UI and open **Ingestion**. Upload a Postman v2.1 collection to run the deterministic importer, preview the added/removed/changed operations, optionally request Groq suggestions, then apply the catalog and build the vector index.

```powershell
cd ui
npm run dev
```

Suggestions are stored as `suggested` metadata and never change review state or execution flags. Applying writes `catalog/paypal_tools.json`, `catalog/import_report.json` and `catalog/response_shapes.json` after copying the previous files to `.local/ingest/backups/`.

Indexes use ChromaDB or Qdrant, selectable in the **Ingestion** page. The choice is persisted to `.local/vector-backend.json` and applies to catalog indexing and the runtime tool/knowledge indexes. Qdrant runs embedded locally under `.local/*-qdrant`; set `QDRANT_URL` (and optional `QDRANT_API_KEY`) to use a Qdrant server instead. `src/paypal_agent/discovery/vector_store.py` holds the shared interface.

## Create and send a sandbox invoice

Use one local operator, one sandbox merchant and one database. Set the sandbox merchant's access token locally in `PAYPAL_SANDBOX_ACCESS_TOKEN`. The workflow accepts a single line item in USD, EUR or GBP. Review the proposal before issuing the confirmation command. The database stores the recipient and invoice details for that request.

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

Run `python -m paypal_agent.evaluations.document_evaluation` to measure how often an expected evidence passage ranks first or within the first three results on eight labeled project questions. The benchmark uses the same retrieval function as the docs command. Answers are extracted passages with source locations. Generated-answer correctness and faithfulness are unmeasured.

## Model-backed workflow

Install the AI extra with `python -m pip install -e ".[ai]"` in a Python 3.11+ virtual environment. Run commands from the project root. BAAI/bge-m3 produces 1024-dimensional dense embeddings locally. The first run loads the model from Hugging Face or an existing model directory supplied in `BGE_M3_PATH`. The local ChromaDB index is stored under `.local/knowledge` and keyed by corpus content and embedding configuration. The corpus consists of this README and the phase-wise architecture document, including its planned features.

LangGraph retrieves authorized tool schemas using keyword and BGE-M3 vector search, plans a read or document lookup, and observes each completed action before deciding whether another subgoal needs retrieval. The action limit is three. Tool vectors are stored separately under `.local/tool-index`. The knowledge path retrieves up to three passages with cosine similarity, then passes the question and passages to Groq for a cited answer. Set `GROQ_API_KEY` in the process environment for model-backed commands. The default Groq model ID is `openai/gpt-oss-120b`; override it with `GROQ_MODEL`. The local retrieval evaluation works without a Groq key.

```powershell
python -m paypal_agent.interfaces.cli docs --rag "How does the system handle an uncertain payment outcome?"
python -m paypal_agent.interfaces.cli ask --llm "Look up the status of INV-DEMO-001"
python -m paypal_agent.evaluations.document_evaluation --vector
```

The explicit sandbox write and confirmation commands continue to use their persisted SQLite workflow. Model requests receive the read choices or retrieved passages. The caller supplies PayPal credentials only to the sandbox adapter.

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
