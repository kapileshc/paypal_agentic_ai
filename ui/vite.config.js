import {defineConfig} from 'vite'
import {readFile} from 'node:fs/promises'
import {spawn} from 'node:child_process'
import {resolve, dirname} from 'node:path'
import {fileURLToPath} from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
function api(server) {
  server.middlewares.use('/api', async (req, res) => {
    const reply = (status, body) => {
      res.writeHead(status, {'Content-Type':'application/json', 'Cache-Control':'no-store'})
      res.end(JSON.stringify(body))
    }
    try {
      if (req.method === 'GET' && req.url === '/workspace') {
        const read = async path => JSON.parse(await readFile(resolve(root,path),'utf8'))
        return reply(200,{report:await read('reports/agent-evaluation.json'),catalog:await read('catalog/import_report.json'),routing:await read('reports/catalog-routing.json')})
      }
      if (req.method !== 'POST' || !['/run','/chat','/routing','/ingest'].includes(req.url)) return reply(404,{error:'Unknown endpoint'})
      if (req.url === '/chat' && !['127.0.0.1','localhost','[::1]'].includes(new URL('http://'+req.headers.host).hostname)) return reply(403,{error:'Local access only'})
      if (req.headers.origin && new URL(req.headers.origin).host !== req.headers.host) return reply(403,{error:'Origin mismatch'})
      if (!req.headers['content-type']?.startsWith('application/json')) return reply(415,{error:'Expected JSON'})
      const limit = req.url === '/ingest' ? 25000000 : 4096
      let data = ''
      for await (const chunk of req) {
        data += chunk
        if (data.length > limit) return reply(413,{error:'Request too long'})
      }
      const payload = JSON.parse(data)
      if (req.url !== '/ingest') {
        const {question} = payload
        if (typeof question !== 'string' || !question.trim() || question.length > 1500) return reply(400,{error:'Enter a question of up to 1500 characters'})
      }
      const exe = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
      const moduleName = req.url === '/chat' ? 'paypal_agent.interfaces.chat' : req.url === '/routing' ? 'paypal_agent.discovery.routing_lab' : req.url === '/ingest' ? 'paypal_agent.interfaces.ingest' : 'paypal_agent.interfaces.ui_run'
      const child = spawn(resolve(root,exe), ['-B','-m',moduleName], {cwd:root,windowsHide:true,
        env:{...process.env,PYTHONPATH:resolve(root,'src'),PYTHONIOENCODING:'utf-8',OMP_NUM_THREADS:'4'}})
      child.stderr.resume()
      child.stdin.on('error',()=>{})
      let output = ''
      child.stdout.on('data',chunk=>{output += chunk})
      const timer = setTimeout(()=>child.kill(),req.url === '/ingest' ? 600000 : 180000)
      child.on('error',()=>{clearTimeout(timer);reply(503,{error:'Project Python environment unavailable.'})})
      child.on('close',code=>{
        clearTimeout(timer)
        if(res.writableEnded)return
        try {
          if (code !== 0) throw Error()
          reply(200,JSON.parse(output))
        } catch {reply(502,{error:'Workflow failed. Check the server connection, AI dependencies and Groq configuration.'})}
      })
      child.stdin.end(JSON.stringify(payload))
    } catch {reply(400,{error:'Unable to read workspace data or request.'})}
  })
}
export default defineConfig({plugins:[{name:'local-agent-api',configureServer:api,configurePreviewServer:api}],
  server:{host:'127.0.0.1',port:5173,strictPort:true}, preview:{host:'127.0.0.1',port:4173}})
