import React, {useEffect, useRef, useState} from 'react'
import {ArrowUpRight, MessageSquare} from 'lucide-react'

const empty = {messages: [], context: null, mode: 'demo'}
const storageKey = 'relay.invoice-chat.v1'
function restore() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey))
    if (!saved) return empty
    if (saved.mode !== 'demo' && saved.mode !== 'sandbox') {
      return {...saved, mode:'demo', context:null}
    }
    return saved
  }
  catch { return empty }
}

export default function Chat() {
  const [chat, setChat] = useState(restore)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const log = useRef(null)
  useEffect(() => {
    try { sessionStorage.setItem(storageKey, JSON.stringify(chat)) } catch {}
    if (log.current) log.current.scrollTop = log.current.scrollHeight
  }, [chat])
  const last = chat.context
  const pending = last?.requestId && !['completed','cancelled'].includes(last.status)
  async function send(text) {
    if (busy || !text.trim()) return
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/chat', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({question:text.trim(), mode:chat.mode,
          requestId:pending ? last.requestId : null, approval:pending ? last.approval : null})})
      const result = await response.json()
      if (!response.ok || result.error) throw Error(result.error || 'Could not complete the turn.')
      setChat(previous => ({...previous, context:result, messages:[...previous.messages,
        {role:'You', text:text.trim()}, {role:'Assignment', text:result.message, source:[result.planner,result.source].filter(Boolean).join(' · ')}]}))
      setDraft('')
    } catch (failure) { setError(failure.message) }
    finally { setBusy(false) }
  }
  return <div className="chat-grid"><section className="output chat-room">
    <div className="outhead"><div className="sect"><MessageSquare size={19}/><h2>Conversation</h2></div>
      <select aria-label="Invoice provider" disabled={busy || Boolean(pending)} value={chat.mode}
        onChange={event=>setChat({...chat, mode:event.target.value})}>
        <option value="demo">Local simulation</option><option value="sandbox">PayPal sandbox</option>
      </select></div>
    <div ref={log} role="log" aria-live="polite" className="chat-log">
      {!chat.messages.length && <p>What would you like help with?</p>}
      {chat.messages.map((message,index)=><div className={'bubble '+(message.role==='You'?'mine':'')} key={index}>
        <b>{message.role === 'You' ? 'You' : 'Assignment'}</b><p>{message.text}</p>{message.source && <small>{message.source}</small>}</div>)}
    </div>
    {!chat.messages.length && <div className="modes">{['Show my disputes','What were my sales last month?','Send a $50 invoice'].map(text=>
      <button key={text} disabled={busy} onClick={()=>send(text)}>{text}</button>)}</div>}
    {error && <p className="error" role="alert">{error}</p>}
    <form onSubmit={event=>{event.preventDefault();send(draft)}}>
      <label htmlFor="chat-message">Message</label>
      <textarea id="chat-message" value={draft} maxLength={1500} placeholder="Type a request or reply…"
        onChange={event=>setDraft(event.target.value)} onKeyDown={event=>{
          if(event.key==='Enter' && !event.shiftKey && !event.nativeEvent.isComposing){event.preventDefault();send(draft)}
        }}/>
      <button className="primary" disabled={busy || !draft.trim()}>{busy?'Working…':'Send message'} <ArrowUpRight size={16}/></button>
    </form></section>
    <aside className="output chat-inspector"><h2>Request details</h2>
      {last ? <><p>{last.status.replaceAll('_',' ')}</p><dl>
        {Object.entries({...last.proposal, provider:last.source, invoice:last.invoiceId,
          'provider status':last.providerStatus, tool:last.tool, request:last.requestId,
          trace:last.traceId, 'trace file':last.tracePath}).filter(([,value])=>value)
          .map(([key,value])=><React.Fragment key={key}><dt>{key}</dt><dd>{value}</dd></React.Fragment>)}
        </dl>
        {last.retrieved?.length > 0 && <details><summary>Tools retrieved ({last.retrieved.length})</summary>
          <ol>{last.retrieved.map(name=><li key={name}><code>{name}</code></li>)}</ol></details>}
        {last.candidates?.length > 0 && <details><summary>Tools sent to planner ({last.candidates.length})</summary>
          <ul>{last.candidates.map(name=><li key={name}><code>{name}</code></li>)}</ul></details>}
        {last.routingSteps?.length > 1 && <details open><summary>Routing steps</summary><ol>
          {last.routingSteps.map((step,i)=><li key={i}><p>{step.subgoal}</p><code>{step.selected || step.status}</code>
            <p className="source">{step.candidates.join(' · ')}</p></li>)}</ol></details>}
        {last.steps?.length > 0 && <details open><summary>Turn trace ({last.steps.length} steps)</summary><ol>
          {last.steps.map((step,i)=><li key={i}><code>{step.node}</code> {step.status}
            {step.http_status && <b> HTTP {step.http_status}</b>}{step.selected && <> · {step.selected}</>} <span className="source">{step.duration_ms ?? step.elapsed_ms} ms</span></li>)}</ol></details>}
        {last.citations?.length > 0 && <details><summary>Sources</summary>
          {last.citations.map((c,i)=><p key={i}>{c.section} ? {c.source}</p>)}</details>}
        </> : <p>Your selected tool and request details appear here.</p>}
    </aside></div>
}
