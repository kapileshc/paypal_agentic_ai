import React, {useState} from 'react'

export default function RoutingLab({report}) {
  const [size,setSize] = useState(114)
  const [service,setService] = useState('paypal')
  const [question,setQuestion] = useState('Which chargebacks are awaiting review?')
  const [result,setResult] = useState(null)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const current = report.find(row=>row.size===size)
  async function run(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const resp = await fetch('/api/routing',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({question,size,service})})
      const body = await resp.json()
      if(!resp.ok || body.error) throw Error(body.error || 'Routing comparison failed.')
      setResult(body)
    } catch(e) {setError(e.message)} finally {setBusy(false)}
  }
  return <section className="output"><form onSubmit={run}>
    <div className="lab-controls"><label>Catalog size<select disabled={busy} value={size} onChange={e=>{
      setSize(Number(e.target.value));setService('paypal');setResult(null)}}>
      {[114,500,1000].map(n=><option key={n}>{n}</option>)}</select></label>
    <label>Active service<select disabled={busy} value={service} onChange={e=>{setService(e.target.value);setResult(null)}}>
      {Array.from({length:Math.ceil(size/114)},(_,i)=>i?'service'+i:'paypal').map(s=><option key={s}>{s}</option>)}</select></label></div>
    <label htmlFor="route-query">Request</label><textarea id="route-query" disabled={busy} maxLength={1500} value={question}
      onChange={e=>{setQuestion(e.target.value);setResult(null)}}/>
    <button className="primary" disabled={busy||!question.trim()}>{busy?'Retrieving candidates…':'Compare routes'}</button>
  </form>{error&&<p role="alert" className="error">{error}</p>}
  {result&&<><p>Full catalog context: {result.full_bytes.toLocaleString()} bytes of operation metadata. Domain shortlist: {result.domains.join(', ')}.</p>
    <div className="lab-ranks">{[['flat','Full catalog search'],['scoped','Service search'],['hierarchy','Service + domain search']].map(([key,title])=>
      <section key={key}><h3>{title}</h3><small>{result[key].searched} operations ranked · {result[key].bytes.toLocaleString()} shortlist bytes ? {result[key].rank_ms} ms ranking</small>
      <ol>{result[key].shortlist.map(r=><li key={r.name}><strong>{r.description}</strong><br/><small>{r.service} · {r.method} {r.path}</small></li>)}</ol></section>)}</div></>}
  {current&&<><h2>Recorded retrieval results</h2><p>Expected operation in the first five choices, from {current.total} labeled service–request pairs. Ten distinct questions are reused across service replicas.</p>
    <div className="lab-ranks">{[['flat','Full catalog'],['scoped','Service only'],['hierarchy','Service + domain']].map(([key,label])=>
      <section key={key}><small>{label}</small><h3>{current.hits[key]} / {current.total}</h3></section>)}</div>
    <details><summary>Inspect missed routes</summary>{current.cases.filter(r=>!r.ranks.hierarchy).map(r=>
      <p key={r.target}>{r.question}<br/><code>{r.target}</code></p>)}</details></>}
  <p className="source">114 PayPal operations from Postman. Larger catalogs repeat the operations under synthetic service names. Comparisons use local BGE-M3 and lexical retrieval. No API call is executed.</p></section>
}
