"""The browser console served by the API at ``/`` (Qt-free, one self-contained page, no external files).

The page itself holds no data and needs no token to load; it asks for the API token, keeps it in
``sessionStorage`` for the tab, and calls the same ``/v1`` API with a Bearer header. Every value coming from
the API is written with ``textContent``, never as HTML. The Content-Security-Policy allows only this page's own
inline script and style (by hash) and requests to the same origin.
"""
from __future__ import annotations

import base64
import hashlib

_STYLE = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2230;--mut:#5b6575;--line:#d9dde4;--acc:#1f6feb;--ok:#1a7f37;--bad:#c62828}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--ink:#e6e9ef;--mut:#9aa4b2;--line:#2c3340;--acc:#5b9dff;--ok:#4cc26a;--bad:#ff7b72}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,Segoe UI,sans-serif}
main{max-width:920px;margin:0 auto;padding:16px}h1{font-size:20px;margin:8px 0 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;margin:10px 0}
textarea,input{width:100%;font:inherit;color:inherit;background:transparent;border:1px solid var(--line);border-radius:8px;padding:8px}
button{font:inherit;color:inherit;background:transparent;border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer}
button.primary{background:var(--acc);border-color:var(--acc);color:#fff}button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row.end{justify-content:flex-end}.grow{flex:1 1 220px}
.item{border-top:1px solid var(--line);padding:10px 0}.item:first-child{border-top:0}
.title{font-weight:600;overflow-wrap:anywhere}.meta{color:var(--mut);font-size:13px;overflow-wrap:anywhere}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden;margin:6px 0}.bar>i{display:block;height:100%;background:var(--acc)}
.pill{font-size:12px;border:1px solid var(--line);border-radius:99px;padding:1px 8px;color:var(--mut)}
.Done{color:var(--ok)}.Failed{color:var(--bad)}.err{color:var(--bad)}.hidden{display:none}.gap{margin-top:8px}
"""

_SCRIPT = r"""
(function(){
'use strict';
var $=function(id){return document.getElementById(id)};
var token='';try{token=sessionStorage.getItem('mdu-token')||''}catch(e){}
try{var pm=/[#&]t=([\w\-]+)/.exec(location.hash);if(pm){token=pm[1];sessionStorage.setItem('mdu-token',token);history.replaceState(null,'',location.pathname)}}catch(e){}
var timer=null,filter='';
function api(method,path,body){
  var o={method:method,headers:{'Authorization':'Bearer '+token}};
  if(body){o.headers['Content-Type']='application/json';o.body=JSON.stringify(body)}
  return fetch('/v1'+path,o).then(function(r){return r.json().catch(function(){return{}}).then(function(j){
    if(r.status===401){signOut('That token was not accepted.');throw new Error('auth')}
    if(!r.ok)throw new Error(j.error||('Error '+r.status));return j})});
}
function signOut(msg){token='';try{sessionStorage.removeItem('mdu-token')}catch(e){}
  clearInterval(timer);$('app').classList.add('hidden');$('login').classList.remove('hidden');$('loginmsg').textContent=msg||''}
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function fmtBytes(n){if(!n&&n!==0)return '';var u=['B','KB','MB','GB','TB'],i=0;while(n>=1024&&i<4){n/=1024;i++}return n.toFixed(i?1:0)+' '+u[i]}
function fmtEta(s){if(!s&&s!==0)return '';s=Math.round(s);var h=Math.floor(s/3600),m=Math.floor(s%3600/60);return (h?h+'h ':'')+(m?m+'m ':'')+(s%60)+'s'}
var limited=false,LIMIT='This phone can pause, resume and retry. Cancel and remove are done on the computer.';
function act(path,method){return function(){api(method||'POST',path).then(refresh).catch(function(e){
  if(/device may only/i.test(e.message)){limited=true;refresh()}
  else showErr(e)})}}
function showErr(e){if(e.message!=='auth')$('msg').textContent=e.message}
function render(items){
  var box=$('list');box.textContent='';
  items=items.filter(function(i){return !filter||String(i.status).toLowerCase()===filter});
  if(!items.length){box.appendChild(el('div','meta','Nothing here.'));return}
  items.forEach(function(it){
    var row=el('div','item'),id=encodeURIComponent(it.id),st=String(it.status||'');
    var head=el('div','row');head.appendChild(el('span','title grow',it.title||it.url||it.id));
    head.appendChild(el('span','pill '+st,st));row.appendChild(head);
    var pct=parseFloat(it.progress);if(isFinite(pct)&&st==='Downloading'){var b=el('div','bar'),f=el('i');f.style.width=Math.max(0,Math.min(100,pct))+'%';b.appendChild(f);row.appendChild(b)}
    var bits=[];if(it.size)bits.push(it.size);if(it.speed)bits.push(it.speed);if(it.eta)bits.push('ETA '+it.eta);if(it.queue)bits.push(it.queue);
    if(bits.length)row.appendChild(el('div','meta',bits.join(' · ')));
    if(it.error)row.appendChild(el('div','meta err',it.error));
    var acts=el('div','row');
    function btn(label,path,method){var b=el('button','',label);b.type='button';b.addEventListener('click',act(path,method));acts.appendChild(b)}
    if(st==='Downloading'||st==='Queued')btn('Pause','/downloads/'+id+'/pause');
    if(st==='Paused')btn('Resume','/downloads/'+id+'/resume');
    if(st==='Failed'||st==='Canceled')btn('Retry','/downloads/'+id+'/retry');
    if(!limited){
      if(st==='Downloading'||st==='Queued'||st==='Paused')btn('Cancel','/downloads/'+id+'/cancel');
      btn('Remove','/downloads/'+id,'DELETE');
    }
    row.appendChild(acts);box.appendChild(row);
  });
}
function refresh(){
  return Promise.all([api('GET','/downloads'),api('GET','/status')]).then(function(r){
    $('msg').textContent=limited?LIMIT:'';render(r[0].items||[]);
    var c=r[1].counts||{},parts=[];Object.keys(c).forEach(function(k){if(c[k])parts.push(k+' '+c[k])});
    $('status').textContent=(r[1].paused?'Queue paused. ':'')+(parts.join(' · ')||'Queue is empty');
  }).catch(showErr);
}
function start(){$('login').classList.add('hidden');$('app').classList.remove('hidden');refresh();clearInterval(timer);timer=setInterval(refresh,2000)}
$('loginform').addEventListener('submit',function(e){e.preventDefault();token=$('tok').value.trim();$('tok').value='';
  api('GET','/status').then(function(){try{sessionStorage.setItem('mdu-token',token)}catch(x){}start()}).catch(function(x){if(x.message!=='auth')$('loginmsg').textContent=x.message})});
$('addform').addEventListener('submit',function(e){e.preventDefault();
  var urls=$('urls').value.split(/\s+/).filter(Boolean);if(!urls.length)return;
  api('POST','/downloads',{urls:urls}).then(function(r){$('urls').value='';
    var bad=(r.items||[]).filter(function(i){return i.status==='Rejected'});
    $('msg').textContent=bad.length?bad.length+' link(s) were rejected.':'';refresh()}).catch(showErr)});
[['pauseall','/queue/pause'],['resumeall','/queue/resume'],['retryall','/queue/retry-failed']].forEach(function(p){$(p[0]).addEventListener('click',act(p[1]))});
$('filter').addEventListener('change',function(){filter=this.value;refresh()});
$('signout').addEventListener('click',function(){signOut('')});
if(token)start();
})();
"""

_BODY = """<main>
<h1>Media Downloader Ultra</h1>
<section id="login" class="card"><form id="loginform">
<label for="tok">API token</label>
<div class="row"><input id="tok" type="password" class="grow" autocomplete="off" required>
<button class="primary" type="submit">Sign in</button></div>
<p class="meta">The token is in the file named when the server started, or the MDU_API_TOKEN value. It stays in this tab only. On a phone, scan the QR code from the app instead.</p>
<p id="loginmsg" class="err" role="alert"></p></form></section>
<div id="app" class="hidden">
<section class="card"><form id="addform"><label for="urls">Links (one per line: web pages, files, magnets, .torrent, Metalink, ftp)</label>
<textarea id="urls" rows="3"></textarea><div class="row end gap"><button class="primary" type="submit">Add downloads</button></div></form></section>
<section class="card"><div class="row"><span id="status" class="grow" role="status"></span>
<select id="filter" aria-label="Show"><option value="">All</option><option value="downloading">Downloading</option><option value="queued">Queued</option>
<option value="paused">Paused</option><option value="done">Done</option><option value="failed">Failed</option></select>
<button id="pauseall" type="button">Pause all</button><button id="resumeall" type="button">Resume all</button>
<button id="retryall" type="button">Retry failed</button><button id="signout" type="button">Sign out</button></div>
<p id="msg" class="err" role="alert"></p><div id="list"></div></section></div></main>"""


def _hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


PAGE = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Media Downloader Ultra</title>"
        f"<style>{_STYLE}</style></head><body>{_BODY}<script>{_SCRIPT}</script></body></html>").encode("utf-8")

CSP = ("default-src 'none'; connect-src 'self'; img-src 'self' data:; "
       f"style-src {_hash(_STYLE)}; script-src {_hash(_SCRIPT)}; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
