// Mirror GitHub Pages' project path locally, without an API proxy or SPA fallback.
const http = require('node:http')
const path = require('node:path')
const fs = require('node:fs')
const root = path.resolve(__dirname, '../dist-pages')
const types = { html:'text/html; charset=utf-8', css:'text/css', js:'text/javascript', json:'application/json', svg:'image/svg+xml', jpg:'image/jpeg', png:'image/png', ico:'image/x-icon', mp4:'video/mp4', woff:'font/woff', woff2:'font/woff2', ttf:'font/ttf' }
const base = '/EchoFrame/'
const port = Number(process.env.PORT || 4173)
http.createServer((req, res) => {
  const fail = code => { res.writeHead(code); res.end() }
  if (!['GET','HEAD'].includes(req.method)) return fail(405)
  const url = new URL(req.url, 'http://localhost')
  if (url.pathname === '/' || url.pathname === base.slice(0, -1)) {
    res.writeHead(302, { Location: base })
    return res.end()
  }
  if (!url.pathname.startsWith(base)) return fail(404)
  let file
  try { file = path.resolve(root, decodeURIComponent(url.pathname.slice(base.length)) || 'index.html') }
  catch { return fail(400) }
  if (!file.startsWith(root + path.sep)) return fail(404)
  fs.stat(file, (error, stat) => {
    if (error || !stat.isFile()) return fail(404)
    const range = /^bytes=(\d+)-(\d*)$/.exec(req.headers.range || '')
    const start = range ? Number(range[1]) : 0
    const end = Math.min(range && range[2] ? Number(range[2]) : Infinity, stat.size - 1)
    if (start > end) return fail(416)
    res.setHeader('Content-Type', types[path.extname(file).slice(1)] || 'application/octet-stream')
    res.setHeader('Content-Length', end - start + 1)
    res.setHeader('Cache-Control','no-cache')
    res.setHeader('Accept-Ranges','bytes')
    if (range) res.setHeader('Content-Range', 'bytes ' + start + '-' + end + '/' + stat.size)
    res.writeHead(range ? 206 : 200)
    if (req.method === 'HEAD') return res.end()
    const stream = fs.createReadStream(file, { start, end })
    res.on('close', () => stream.destroy())
    stream.on('error', () => res.destroy())
    stream.pipe(res)
  })
}).listen(port, '127.0.0.1', () => console.log('http://127.0.0.1:' + port + base))
