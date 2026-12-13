import React, {useEffect, useState} from 'react'
import {AlertTriangle, Check, Database, FileJson, RefreshCw, Sparkles, Upload} from 'lucide-react'

async function call(action, body = {}) {
  const response = await fetch('/api/ingest', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action, ...body})})
  const result = await response.json()
  if (!response.ok || result.error) throw Error(result.error || 'Ingestion request failed.')
  return result
}

function Names({label, items}) {
  if (!items?.length) return null
  return <details><summary>{label} ({items.length})</summary>
    <ul className="ingest-list">{items.slice(0, 50).map(name => <li key={name}><code>{name}</code></li>)}</ul></details>
}

function encodeDocument(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(Error('Could not read the selected document.'))
    reader.readAsDataURL(file)
  })
}

function KnowledgeBase() {
  const [file, setFile] = useState(null)
  const [documents, setDocuments] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    call('knowledge_list').then(result => setDocuments(result.documents))
      .catch(failure => setError(failure.message))
  }, [])

  async function upload(event) {
    event.preventDefault()
    if (!file || busy) return
    if (file.size > 10 * 1024 * 1024) {
      setError('Document uploads must be 10 MiB or smaller.')
      return
    }
    setBusy(true)
    setNotice('')
    setError('')
    try {
      const content = await encodeDocument(file)
      const result = await call('knowledge_upload', {filename: file.name, content})
      setNotice(result.alreadySaved
        ? `${result.filename} is already in the knowledge base.`
        : `${result.filename} saved with ${result.passages} searchable passages. The first documentation question builds the updated index.`)
      const next = await call('knowledge_list')
      setDocuments(next.documents)
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(false)
    }
  }

  return <section className="output">
    <div className="outhead"><div className="sect"><Upload size={19}/><h2>Knowledge base</h2></div></div>
    <p className="source">Add a guide for cited documentation answers in Chat. Markdown, UTF-8 text, and text-based PDFs up to 10 MiB.</p>
    <form className="ingest-form" onSubmit={upload}>
      <label htmlFor="knowledge-file">Document file</label>
      <input id="knowledge-file" type="file" accept=".md,.txt,.pdf" disabled={busy}
        onChange={event => {setFile(event.target.files?.[0] || null); setError(''); setNotice('')}}/>
      <button className="primary" disabled={!file || busy}>{busy ? 'Saving…' : 'Add document'} <Upload size={16}/></button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="ingest-ok" role="status">{notice}</p>}
    {documents.length > 0 && <ul className="ingest-list">{documents.map(document =>
      <li key={document.id}>{document.filename} <small className="source">· {document.passages} passages</small></li>)}</ul>}
  </section>
}

export default function Ingest() {
  const [file, setFile] = useState(null)
  const [collection, setCollection] = useState(null)
  const [enrich, setEnrich] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [analysis, setAnalysis] = useState(null)
  const [index, setIndex] = useState(null)
  const [status, setStatus] = useState(null)
  const [backend, setBackend] = useState('chroma')

  async function refresh() {
    try {
      const next = await call('status')
      setStatus(next)
      setBackend(next.backend || 'chroma')
    } catch {}
  }
  useEffect(() => { refresh() }, [])

  async function switchBackend(event) {
    const next = event.target.value
    if (busy) return
    setBackend(next); setBusy('switch'); setError(''); setIndex(null)
    try {
      const result = await call('switch', {backend: next})
      setStatus(result)
    } catch (failure) { setError(failure.message); await refresh() }
    finally { setBusy('') }
  }

  async function choose(event) {
    const chosen = event.target.files?.[0]
    setError(''); setAnalysis(null); setIndex(null); setCollection(null); setFile(chosen || null)
    if (!chosen) return
    try {
      const parsed = JSON.parse(await chosen.text())
      if (!Array.isArray(parsed.item)) throw Error('This JSON has no "item" array; is it a Postman collection?')
      setCollection(parsed)
    } catch (failure) { setError(failure.message) }
  }

  async function analyze() {
    if (!collection || busy) return
    setBusy('analyze'); setError(''); setIndex(null)
    try { setAnalysis(await call('analyze', {filename: file?.name, collection, enrich})) }
    catch (failure) { setError(failure.message) }
    finally { setBusy('') }
  }

  async function applyCatalog() {
    if (!analysis || busy) return
    if (!window.confirm('Replace catalog/paypal_tools.json, import_report.json and response_shapes.json? A timestamped backup is written first.')) return
    setBusy('apply'); setError('')
    try {
      const applied = await call('apply', {token: analysis.token})
      setAnalysis({...analysis, applied})
      await refresh()
    } catch (failure) { setError(failure.message) }
    finally { setBusy('') }
  }

  async function buildIndex() {
    if (busy) return
    setBusy('index'); setError('')
    try { setIndex(await call('index', {token: analysis?.token, backend})) }
    catch (failure) { setError(failure.message) }
    finally { setBusy('') }
  }

  const report = analysis?.report
  const changes = analysis?.diff?.counts
  const catalog = status?.catalog
  const store = status?.index

  return <>
    <section className="hero ingest">
      <div className="composer">
        <div className="sect"><Upload size={19}/><h2>Upload collection</h2></div>
        <p className="source">Import a Postman v2.1 collection. Structural metadata, provenance and reviewed contracts are applied automatically; the current catalog is only replaced after you confirm.</p>
        <div className="ingest-form">
          <label htmlFor="collection">Collection file (.json)</label>
          <input id="collection" type="file" accept="application/json,.json" disabled={Boolean(busy)} onChange={choose}/>
          <label className="ingest-check"><input type="checkbox" checked={enrich} disabled={Boolean(busy)}
            onChange={event => setEnrich(event.target.checked)}/> Suggest descriptions and tags with an LLM (review only)</label>
          <button className="primary" disabled={!collection || Boolean(busy)} onClick={analyze}>
            {busy === 'analyze' ? 'Analyzing…' : 'Analyze collection'} <FileJson size={16}/></button>
        </div>
      </div>
      <aside className="output ingest-status">
        <div className="outhead"><div className="sect"><Database size={18}/><h2>Index status</h2></div>
          <button className="ingest-refresh" title="Refresh" disabled={Boolean(busy)} onClick={refresh}><RefreshCw size={15}/></button></div>
        <label htmlFor="backend">Vector backend</label>
        <select id="backend" value={backend} disabled={Boolean(busy)} onChange={switchBackend}>
          <option value="chroma">ChromaDB · local persistent</option>
          <option value="qdrant">Qdrant · embedded local</option>
        </select>
        <dl>
          <dt>Active backend</dt><dd>{status?.backend || backend}</dd>
          <dt>Catalog operations</dt><dd>{catalog?.operations ?? '—'}</dd>
          <dt>Executable</dt><dd>{catalog?.executable ?? '—'}</dd>
          <dt>Index directory</dt><dd>{store?.directory || '.local/catalog-index'}</dd>
        </dl>
        {store?.collections?.length ? <ul className="ingest-list">{store.collections.map(c =>
          <li key={c.name}><code>{c.name}</code> <span className="source">{c.count} vectors</span></li>)}</ul>
          : <p className="source">No catalog index built yet.</p>}
        {status?.staged?.length > 0 && <p className="source">Staged uploads: {status.staged.join(', ')}</p>}
      </aside>
    </section>

    {error && <p role="alert" className="error">{error}</p>}

    {analysis && <section className="output">
      <div className="outhead"><div className="sect"><Sparkles size={19}/><h2>Collection analyzed</h2></div>
        <span className="badge">token {analysis.token}</span></div>
      <p className="request">{analysis.filename || 'collection.json'} · {analysis.responseShapes} response shapes{analysis.enrichmentProvider ? ` · enrichment: ${[analysis.enrichmentProvider, analysis.enrichmentModel].filter(Boolean).join(' / ')}` : ''}</p>
      <div className="ingest-grid">
        {[['Request entries', report.request_entries], ['Unique operations', report.unique_method_paths],
          ['Executable', report.executable], ['Pending review', report.pending_review],
          ['Added vs catalog', changes.added], ['Removed vs catalog', changes.removed],
          ['Changed vs catalog', changes.changed], ['Suggestions', analysis.suggestions.length]]
          .map(([label, value]) => <div className="ingest-card" key={label}><span>{label}</span><strong>{value}</strong></div>)}
      </div>
      <div className="ingest-diff">
        <Names label="Added operations" items={analysis.diff.added}/>
        <Names label="Removed operations" items={analysis.diff.removed}/>
        <Names label="Changed operations" items={analysis.diff.changed}/>
      </div>
      {analysis.warnings?.length > 0 && <div className="ingest-warn"><AlertTriangle size={15}/><ul>
        {analysis.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul></div>}
      {analysis.suggestions.length > 0 && <details open><summary>Suggested metadata ({analysis.suggestions.length})</summary>
        <div className="ingest-suggestions">{analysis.suggestions.map(item =>
          <article key={item.name}><b>{item.name}</b><p>{item.description}</p>
            {item.tags?.length > 0 && <p className="source">tags: {item.tags.join(', ')}</p>}
            {item.input_fields?.length > 0 && <p className="source">fields: {item.input_fields.join(', ')}</p>}
          </article>)}</div></details>}
      {analysis.applied && <p className="ingest-ok"><Check size={15}/> Catalog replaced. Backup: <code>{analysis.applied.backup}</code></p>}
      <div className="ingest-actions">
        <button className="primary" disabled={Boolean(busy) || Boolean(analysis.applied)} onClick={applyCatalog}>
          {busy === 'apply' ? 'Applying…' : analysis.applied ? 'Applied' : 'Apply to catalog'} <Check size={16}/></button>
        <button className="primary" disabled={Boolean(busy)} onClick={buildIndex}>
          {busy === 'index' ? 'Embedding…' : 'Build index'} <Database size={16}/></button>
      </div>
    </section>}

    {index && <section className="output">
      <div className="outhead"><div className="sect"><Database size={19}/><h2>Index built</h2></div>
        <span className="badge">{index.backend}</span></div>
      <dl>
        <dt>Collection</dt><dd><code>{index.collection}</code></dd>
        <dt>Vectors</dt><dd>{index.count} / {index.operations} operations</dd>
        <dt>Dimensions</dt><dd>{index.dimensions}</dd>
        <dt>Encoder</dt><dd>{index.encoder}</dd>
        <dt>Directory</dt><dd>{index.directory}</dd>
        <dt>Elapsed</dt><dd>{index.elapsedMs} ms</dd>
      </dl>
      <p className="source">Indexed from {index.source}. Metadata stored per vector: method, path, review status, executable, family and tags.</p>
    </section>}
    <KnowledgeBase/>
  </>
}
