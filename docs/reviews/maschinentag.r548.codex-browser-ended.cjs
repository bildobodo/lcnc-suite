// R548 mechanism probe: independent page and local MJPEG server, no app/gateway.
const http = require('node:http');
const fs = require('node:fs');
const {chromium, firefox} = require('/home/cnc/lcnc-suite-sl/lcnc-webui/node_modules/playwright');
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  const sockets = new Set();
  const streams = [];
  let jpeg;
  const server = http.createServer((req,res) => {
    if (!req.url.startsWith('/stream')) {
      res.writeHead(200,{'Content-Type':'text/html','Cache-Control':'no-store'});
      res.end('<!doctype html><img id="feed"><script>window.events=[];for(const k of ["load","error"])feed.addEventListener(k,()=>events.push({kind:k,t:performance.now(),width:feed.naturalWidth}));</script>');
      return;
    }
    const entry = {path:req.url, sent:0, completed:0, ended:false}; streams.push(entry);
    res.writeHead(200,{'Content-Type':'multipart/x-mixed-replace; boundary=frame','Cache-Control':'no-store'});
    res.flushHeaders();
    const frame = () => {
      if(res.destroyed) return;
      const length = req.url.includes('length=1') ? `Content-Length: ${jpeg.length}\r\n` : '';
      const part=Buffer.concat([Buffer.from(`--frame\r\nContent-Type: image/jpeg\r\n${length}\r\n`),jpeg,Buffer.from('\r\n')]);
      entry.sent++; res.write(part,()=>entry.completed++); if(entry.sent===4) res.end();
    };
    frame(); const timer=setInterval(frame,125);
    res.on('close',()=>{entry.ended=true; clearInterval(timer);});
  });
  server.on('connection',s=>{sockets.add(s);s.on('close',()=>sockets.delete(s));});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const url=`http://127.0.0.1:${server.address().port}`;
  const rows=[];
  try {
    for(const kind of ['chromium','firefox']) {
      const opts = kind==='firefox' ? {channel:'moz-firefox',executablePath:'/home/cnc/.cache/lcnc-suite/firefox/160.0-linux-aarch64/firefox/firefox',env:Object.fromEntries(Object.entries(process.env).filter(([k])=>!['DISPLAY','WAYLAND_DISPLAY'].includes(k)))} : {};
      const browser=await ({chromium,firefox}[kind]).launch({headless:true,...opts});
      try {
        for(const length of [true]) {
          const page=await browser.newPage();
          await page.goto(url);
          const data=await page.evaluate(()=>{const c=document.createElement('canvas');c.width=c.height=32;const ctx=c.getContext('2d');ctx.fillStyle='#c03010';ctx.fillRect(0,0,32,32);return c.toDataURL('image/jpeg');});
          jpeg=Buffer.from(data.split(',')[1],'base64');
          await page.evaluate(src=>document.querySelector('#feed').src=src, `${url}/stream?length=${length?1:0}&browser=${kind}`);
          await sleep(3500);
          const observed=await page.evaluate(()=>({events,complete:feed.complete,width:feed.naturalWidth, nullAgeRestarts: null > 3}));
          const endedBeforeSrcRemove=streams.at(-1).ended;
          await page.evaluate(()=>feed.removeAttribute('src'));
          await sleep(500);
          rows.push({browser:kind,version:browser.version(),length,...observed,endedBeforeSrcRemove,server:{...streams.at(-1)}});
          await page.close();
        }
      } finally {await browser.close();}
    }
  } finally {for(const s of sockets)s.destroy(); await new Promise(r=>server.close(r));}
  fs.writeFileSync('/tmp/codex-r548-review/browser-ended.json',JSON.stringify({rows},null,2)+'\n');
  console.log(JSON.stringify(rows));
})().catch(e=>{console.error(e);process.exitCode=1;});
