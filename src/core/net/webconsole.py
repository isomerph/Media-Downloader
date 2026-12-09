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
button.primary{background:var(--acc);border-color:var(--acc);color:#fff}@media (prefers-color-scheme:dark){button.primary{color:#12151b}}button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row.end{justify-content:flex-end}.grow{flex:1 1 220px}
.item{border-top:1px solid var(--line);padding:10px 0}.item:first-child{border-top:0}
.title{font-weight:600;overflow-wrap:anywhere}.meta{color:var(--mut);font-size:13px;overflow-wrap:anywhere}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden;margin:6px 0}.bar>i{display:block;height:100%;background:var(--acc)}
.pill{font-size:12px;border:1px solid var(--line);border-radius:99px;padding:1px 8px;color:var(--mut)}
@media (max-width:600px){main{padding:12px}button{min-height:44px;padding:10px 16px}input,textarea{min-height:44px;padding:12px;font-size:16px}.row{gap:10px}.row.end{justify-content:stretch}.row.end>button{flex:1 1 auto}}
.Done{color:var(--ok)}.Failed{color:var(--bad)}.err{color:var(--bad)}.hidden{display:none}.gap{margin-top:8px}
"""

_SCRIPT = r"""
(function(){
'use strict';
var $=function(id){return document.getElementById(id)};
var token='';try{token=sessionStorage.getItem('mdu-token')||''}catch(e){}
try{var pm=/[#&]t=([\w\-]+)/.exec(location.hash);if(pm){token=pm[1];sessionStorage.setItem('mdu-token',token);history.replaceState(null,'',location.pathname)}}catch(e){}
var timer=null,filter='',limited=false,rows={},inflight=null,again=false,notice='',noticeTimer=null;
var LIMIT='This phone can pause, resume and retry. Cancel and remove are done on the computer.';
var emptyNote=null;
function api(method,path,body){
  var o={method:method,headers:{'Authorization':'Bearer '+token}};
  if(body){o.headers['Content-Type']='application/json';o.body=JSON.stringify(body)}
  return fetch('/v1'+path,o).then(function(r){return r.json().catch(function(){return{}}).then(function(j){
    if(r.status===401){signOut('That token was not accepted.');throw new Error('auth')}
    if(!r.ok){var err=new Error(j.error||('Error '+r.status));err.status=r.status;throw err}
    return j})});
}
function signOut(msg){token='';limited=false;rows={};try{sessionStorage.removeItem('mdu-token')}catch(e){}
  clearInterval(timer);timer=null;notice='';$('list').textContent='';$('msg').textContent='';
  $('app').classList.add('hidden');$('login').classList.remove('hidden');$('loginmsg').textContent=msg||''}
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function setText(node,text){text=String(text);if(node.textContent!==text)node.textContent=text}
function act(path,method){return function(){api(method||'POST',path).then(refresh).catch(function(e){
  if(e.status===403){limited=true;refresh()}else showErr(e)})}}
function say(text){notice=text;clearTimeout(noticeTimer);if(text)noticeTimer=setTimeout(function(){notice='';setText($('msg'),limited?LIMIT:'')},15000);setText($('msg'),text||(limited?LIMIT:''))}
function showErr(e){if(e.message==='auth')return;
  setText($('msg'),e instanceof TypeError?'Cannot reach the app. Is it running?':e.message)}
function build(){
  var row=el('div','item'),head=el('div','row'),title=el('span','title grow'),pill=el('span','pill');
  head.appendChild(title);head.appendChild(pill);row.appendChild(head);
  var bar=el('div','bar hidden'),fill=el('i');bar.appendChild(fill);row.appendChild(bar);
  var meta=el('div','meta hidden'),err=el('div','meta err hidden'),acts=el('div','row');
  row.appendChild(meta);row.appendChild(err);row.appendChild(acts);
  row._p={title:title,pill:pill,bar:bar,fill:fill,meta:meta,err:err,acts:acts,sig:''};
  return row;
}
function update(row,it){
  var p=row._p,st=String(it.status||''),id=encodeURIComponent(it.id);
  setText(p.title,it.title||it.url||it.id);
  setText(p.pill,st);var cls='pill '+st;if(p.pill.className!==cls)p.pill.className=cls;
  var pct=parseFloat(it.progress),showBar=isFinite(pct)&&st==='Downloading';
  p.bar.classList.toggle('hidden',!showBar);if(showBar)p.fill.style.width=Math.max(0,Math.min(100,pct))+'%';
  var bits=[];if(it.size)bits.push(it.size);if(it.speed)bits.push(it.speed);if(it.eta)bits.push('ETA '+it.eta);if(it.queue)bits.push(it.queue);
  setText(p.meta,bits.join(' · '));p.meta.classList.toggle('hidden',!bits.length);
  setText(p.err,it.error||'');p.err.classList.toggle('hidden',!it.error);
  var sig=st+'|'+limited;
  if(p.sig===sig)return;                 // the buttons stay as they are, so keyboard focus and clicks are not lost
  p.sig=sig;p.acts.textContent='';
  var btn=function(label,path,method){var b=el('button','',label);b.type='button';b.addEventListener('click',act(path,method));p.acts.appendChild(b)};
  if(st==='Downloading'||st==='Queued')btn('Pause','/downloads/'+id+'/pause');
  if(st==='Paused')btn('Resume','/downloads/'+id+'/resume');
  if(st==='Failed'||st==='Canceled')btn('Retry','/downloads/'+id+'/retry');
  if(!limited){
    if(st==='Downloading'||st==='Queued'||st==='Paused')btn('Cancel','/downloads/'+id+'/cancel');
    btn('Remove','/downloads/'+id,'DELETE');
  }
}
function render(items){
  var box=$('list');
  items=items.filter(function(i){return !filter||String(i.status).toLowerCase()===filter});
  if(!emptyNote)emptyNote=el('div','meta','Nothing here.');
  if(!items.length){rows={};box.textContent='';box.appendChild(emptyNote);return}
  if(emptyNote.parentNode===box)box.removeChild(emptyNote);
  var seen={},prev=null;
  items.forEach(function(it){
    var key=String(it.id),row=rows[key];
    if(!row){row=build();rows[key]=row}
    update(row,it);seen[key]=true;
    var want=prev?prev.nextSibling:box.firstChild;
    if(row!==want)box.insertBefore(row,want);
    prev=row;
  });
  Object.keys(rows).forEach(function(k){if(!seen[k]){var r=rows[k];if(r.parentNode)r.parentNode.removeChild(r);delete rows[k]}});
}
function refresh(){
  if(inflight){again=true;return inflight}           // one request at a time: an older reply can never overwrite a newer one
  inflight=Promise.all([api('GET','/downloads'),api('GET','/status')]).then(function(r){
    setText($('msg'),notice||(limited?LIMIT:''));render(r[0].items||[]);
    var c=r[1].counts||{},parts=[];Object.keys(c).forEach(function(k){if(c[k])parts.push(k+' '+c[k])});
    setText($('status'),(r[1].paused?'Queue paused. ':'')+(parts.join(' · ')||'Queue is empty'));
  }).catch(showErr).then(function(){inflight=null;if(again){again=false;return refresh()}});
  return inflight;
}
function start(){$('login').classList.add('hidden');$('app').classList.remove('hidden');refresh();clearInterval(timer);
  timer=setInterval(function(){if(!document.hidden)refresh()},2000)}
document.addEventListener('visibilitychange',function(){if(!document.hidden&&token&&timer)refresh()});
$('loginform').addEventListener('submit',function(e){e.preventDefault();token=$('tok').value.trim();$('tok').value='';limited=false;
  api('GET','/status').then(function(){try{sessionStorage.setItem('mdu-token',token)}catch(x){}start()}).catch(function(x){if(x.message!=='auth')$('loginmsg').textContent=x.message})});
$('addform').addEventListener('submit',function(e){e.preventDefault();
  var urls=$('urls').value.split(/\s+/).filter(Boolean);if(!urls.length)return;
  api('POST','/downloads',{urls:urls}).then(function(r){$('urls').value='';
    var bad=(r.items||[]).filter(function(i){return i.status==='Rejected'});
    say(bad.length?bad.length+' link(s) were rejected: '+(bad[0].error||'not accepted')+(bad.length>1?' (and others)':''):'');refresh()}).catch(showErr)});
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
<option value="paused">Paused</option><option value="done">Done</option><option value="failed">Failed</option><option value="canceled">Canceled</option></select>
<button id="pauseall" type="button">Pause all</button><button id="resumeall" type="button">Resume all</button>
<button id="retryall" type="button">Retry failed</button><button id="signout" type="button">Sign out</button></div>
<p id="msg" class="err" role="alert"></p><div id="list"></div></section></div></main>"""


def _hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


PAGE = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Media Downloader Ultra</title>"
        f"<style>{_STYLE}</style></head><body>{_BODY}<script>{_SCRIPT}</script></body></html>").encode()

CSP = ("default-src 'none'; connect-src 'self'; img-src 'self' data:; "
       f"style-src {_hash(_STYLE)}; script-src {_hash(_SCRIPT)}; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")
