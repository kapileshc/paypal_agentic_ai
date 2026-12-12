import React,{useEffect,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Activity,ArrowRight,ArrowUpRight,BookOpen,Box,Check,ChevronRight,CircleDot,Database,FileText,GitBranch,Layers3,Play,Radio,ReceiptText,Terminal,Workflow} from 'lucide-react'
import Chat from './Chat'
import RoutingLab from './RoutingLab'
import Ingest from './Ingest'
import './style.css'

const names={discover:'Retrieve tools',observe:'Observe result',plan:'Plan request',invoice:'Read invoice',retrieve:'Retrieve evidence',generate:'Generate answer'}
const icons={discover:Layers3,observe:CircleDot,plan:GitBranch,invoice:ReceiptText,retrieve:Database,generate:FileText}
function recorded(row){return {...row,mode:'Recorded evaluation'}}
function Diagram({rag,unsupported}){
 const nodes=unsupported?[[GitBranch,'Planner'],[Box,'Unsupported']]:rag?[[GitBranch,'Planner'],[Database,'Retriever'],[FileText,'Answer']]:[[GitBranch,'Planner'],[ReceiptText,'Invoice tool'],[Box,'Result']]
 return <div className="map"><div className="maptop"><span><Workflow size={15}/> WORKFLOW MAP</span><small>LANGGRAPH</small></div>
 <div className="diagram">{nodes.map(([Icon,label],i)=><React.Fragment key={label}>{i>0&&<div className="wire"><ChevronRight size={13}/></div>}<div className="node"><i><Icon size={23}/></i><span>{label}</span></div></React.Fragment>)}</div>
 <div className="mapfoot"><span className="led"/> {unsupported?'Unsupported request':rag?'Knowledge path':'Invoice path'}</div></div>
}
function App(){
 const [data,setData]=useState(null),[page,setPage]=useState('Chat'),[mode,setMode]=useState('Replay'),[question,setQuestion]=useState(''),[run,setRun]=useState(null),[busy,setBusy]=useState(false),[err,setErr]=useState(''),[tab,setTab]=useState('Result')
 useEffect(()=>{fetch('/api/workspace').then(r=>r.json()).then(d=>{if(!d.report)throw Error();setData(d);const row=d.report.case_results.find(x=>x.question.includes('INV-DEMO-001'));setQuestion(row.question);setRun(recorded(row))}).catch(()=>setErr('Could not load the project evaluation. Restart the local demo server.'))},[])
 const rows=data?.report.case_results||[], result=run?.result||{},rag=result.selected==='knowledge.search',citations=result.citations||[]
 function show(row){setQuestion(row.question);setMode('Replay');setRun(recorded(row));setPage('Workbench');setTab('Result');setErr('')}
 async function execute(){setErr('');setBusy(true);try{if(mode==='Replay'){const row=rows.find(x=>x.question===question);if(!row)throw Error('Select a recorded case.');setRun(recorded(row))}else{const resp=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question})});const body=await resp.json();if(!resp.ok)throw Error(body.error);setRun(body)}setTab('Result')}catch(e){setErr(e.message)}finally{setBusy(false)}}
 const summary=result.answer||result.message||(result.result?.id?`Invoice ${result.result.id} is ${result.result.status}.`:result.result?.items?`Returned ${result.result.items.length} invoice(s).`:result.status?.replaceAll('_',' '))
 return <><header><div className="brand"><b className="brandicon"><Activity/></b>Relay<span>/</span><small>PayPal Agent Lab</small></div><div className="local"><span className="led"/> Local workspace</div></header>
 <main><nav>{['Chat','Routing lab','Ingestion','Workbench','Evaluation'].map(p=><button className={page===p?'active':''} onClick={()=>setPage(p)} key={p}>{p==='Workbench'?<Terminal size={16}/>:p==='Ingestion'?<Database size={16}/>:<Layers3 size={16}/>} {p}</button>)}</nav>
 <h1>{page==='Routing lab'?'Routing lab':page==='Chat'?'Agent chat':page==='Ingestion'?'Catalog ingestion':page==='Workbench'?'Agent workbench':'Evaluation results'}<em>.</em></h1>
 <p className="sub">{page==='Routing lab'?'Compare tool selection as the catalog grows from 114 to 1,000 operations.':page==='Chat'?'Ask about tools, search documentation, or work with your PayPal account.':page==='Ingestion'?'Upload a Postman collection, enrich its metadata, then build the Chroma index.':page==='Workbench'?'Follow a request through planning, tool selection, and execution.':'Inspect the recorded questions, routing decisions, and supporting evidence.'}</p>
 {err&&<p role="alert" className="error">{err}</p>}
 {page==='Chat' && <Chat/>}
 {page==='Ingestion' && <Ingest/>}
 {data&&page==='Routing lab'&&<RoutingLab report={data.routing}/>}
 {data&&page!=='Chat'&&page!=='Routing lab'&&page!=='Ingestion'&&<><div className="metrics">{[[Layers3,'Catalog operations',data.catalog.unique_method_paths],[Workflow,'Executable operations',data.catalog.executable],[Check,'Correct routes',data.report.metrics.routing.passed+'/'+data.report.metrics.routing.total]].map(([Icon,label,value])=><div key={label}><i><Icon size={20}/></i><span>{label}</span><strong>{value}</strong></div>)}</div>
 {page==='Workbench'?<><section className="hero"><div className="composer"><div className="sect"><Terminal size={19}/><h2>Run a request</h2></div><div className="modes">{['Replay','Live'].map(m=><button disabled={busy} key={m} onClick={()=>{setMode(m);setErr('');if(m==='Replay'&&!rows.some(r=>r.question===question))setQuestion(rows[0].question)}} className={mode===m?'chosen':''}>{m==='Replay'?<Play size={13}/>:<Radio size={14}/>} {m==='Replay'?'Recorded cases':'Live agent'}</button>)}</div>
 <label htmlFor="query">{mode==='Replay'?'Evaluation case':'Your request'}</label>{mode==='Replay'?<select id="query" value={question} disabled={busy} onChange={e=>setQuestion(e.target.value)}>{rows.map(r=><option key={r.question}>{r.question}</option>)}</select>:<textarea id="query" maxLength={1500} disabled={busy} value={question} onChange={e=>setQuestion(e.target.value)}/>}
 <button className="primary" disabled={busy||!question.trim()} onClick={execute}>{busy?'Running workflow…':mode==='Replay'?'Inspect case':'Run live agent'} <ArrowRight size={16}/></button></div><Diagram rag={rag} unsupported={result.status==="unsupported"}/></section>
 {run&&<section className="output"><div className="outhead"><div className="sect"><CircleDot size={19}/><h2>Run inspector</h2></div><span className="badge">{run.mode}</span></div><p className="request">{run.question}</p>
 <div className="tabs">{['Result','Evidence','Trace'].map(t=><button className={tab===t?'sel':''} key={t} onClick={()=>setTab(t)}>{t}{t==='Evidence'&&<small>{citations.length}</small>}</button>)}</div>
 {tab==='Result'?<div className="answer"><span className="state">{result.status?.replaceAll('_',' ')}</span><p>{summary}</p>{result.source&&<p className="source">Data source ? {result.source}</p>}<code>{result.selected||'No tool selected'}</code>{result.result&&<details><summary>Response payload</summary><pre>{JSON.stringify(result.result,null,2)}</pre></details>}</div>:tab==='Evidence'?<div className="answer">{citations.length?citations.map(c=><article key={c.source}><b><BookOpen size={15}/> {c.section}</b><p>{c.passage}</p><code>{c.source}</code></article>):<p>This result has no document citations.</p>}</div>:<div className="answer">{run.traceId&&<p className="source">Trace {run.traceId}{run.tracePath?` · ${run.tracePath}`:''}</p>}{run.trace?run.trace.map((s,i)=>{const Icon=icons[s.node]||Activity;return <div className="step" key={i}><Icon size={16}/><div><b>{names[s.node]||s.node}</b>{s.status&&<span className="source"> {s.status}</span>}{s.selected&&<code>{s.selected}</code>}{s.candidates&&<p className="source">{s.subgoal}<br/>{s.candidates.join(" · ")}</p>}{s.route&&<p className="source">route: {s.route}</p>}{s.error&&<p className="source">{s.error}: {s.message}</p>}</div><span>{s.elapsed_ms} ms elapsed</span></div>}):<><p>Recorded evaluation checks</p>{Object.entries(run.checks||{}).map(([k,v])=><div className="step" key={k}><b>{k.replaceAll('_',' ')}</b><span>{v?'Passed':'Failed'}</span></div>)}</>}</div>}</section>}</>:<section className="output"><div className="outhead"><h2>Recorded cases</h2><span className="badge">{rows.length} cases</span></div>{rows.map(r=><button className="case" key={r.question} onClick={()=>show(r)}><span>{r.kind}</span><b>{r.question}</b><ArrowUpRight size={16}/></button>)}</section>}</>}
 </main></>
}
createRoot(document.getElementById('root')).render(<App/>)
