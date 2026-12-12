#pragma once
static const char portal[] = R"HTML(<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Picopod · Mesh</title>
<style>
*{box-sizing:border-box}body{margin:0 auto;padding:24px 16px 48px;max-width:640px;background:#080e14;color:#f3f7fa;font:16px/1.45 system-ui}header,section{margin-bottom:16px}section{background:#15222e;border-radius:18px;padding:18px}
small,p{color:#a2b9cb}small{font-size:13px}b,a,h2{color:#50e2bb}h1{font-size:28px;letter-spacing:-1px;margin:6px 0}h2{font-size:15px;margin:0 0 10px}p{margin:6px 0}button,select,textarea{width:100%;border:0;border-radius:10px;padding:12px;background:#0a131d;color:inherit;font:inherit;margin:5px 0}button{background:#50e2bb;color:#080e14;font-weight:650}button:disabled{background:#5a737f}article{display:flex;justify-content:space-between;padding:11px 0;border-top:1px solid #2e4050}output{overflow-wrap:anywhere;white-space:pre-wrap}#host{font:600 24px monospace;letter-spacing:-1px}
</style>
<header><b>PICOPOD</b><h1 id="node">Connecting…</h1><small>Local LoRa network · No Internet</small></header>
<section><h2>Your server address</h2><div id="host">—</div><p>Bind your app to this IP. Share the IP and port with a peer. For example, HTTP on port 8000.</p><small id="example"></small></section>
<section><h2>Mesh routes</h2><div id="routes"></div><small id="stats"></small></section>
<section><h2>Send a message</h2><form><select aria-label="Destination" id="to"></select><textarea id="msg" rows="3" maxlength="220" required placeholder="Write to a node"></textarea><small id="bytes">0 / 220 bytes</small><button disabled>Send</button></form><p id="receipt" role="status"></p></section>
<section><h2>Latest message</h2><output id="inbox">No messages yet</output></section>
<script>
const $=id=>document.getElementById(id),to=$('to'),msg=$('msg'),send=document.querySelector('button');
let busy=true,posting=false,previous='',online=false;
function refresh(){let n=new TextEncoder().encode(msg.value).length;$('bytes').textContent=n+' / 220 bytes';send.disabled=posting||!online||busy||!to.value||!msg.value.trim()||n>220}
to.onchange=msg.oninput=refresh;
async function poll(){try{
const r=await fetch('/api/state',{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!r.ok)throw Error();
const d=await r.json();online=true;busy=d.busy;
$('node').textContent='Mesh · Node '+d.node;$('host').textContent=d.client;
$('example').textContent='http://'+d.client+':8000/';
$('stats').textContent=d.tx+' IP sent  /  '+d.rx+' received  /  '+d.drops+' dropped';
const key=JSON.stringify(d.routes);if(key!==previous){
previous=key;let selected=to.value;to.replaceChildren(new Option('Choose a node',''));$('routes').replaceChildren();
for(const [id,via,hops] of d.routes){
let row=document.createElement('article'),name=document.createElement('span'),link=document.createElement('a');
name.textContent='#'+id+' · '+(hops===1?'Direct':hops+' hops via '+via);
row.append(name);if(id>0&&id<255){link.textContent='10.77.'+id+'.1';link.href='http://'+link.textContent+'/';row.append(link)}
$('routes').append(row);to.add(new Option(name.textContent,id))}
to.value=selected;if(!d.routes.length)$('routes').textContent='Listening for peers…'}
if(!posting)$('receipt').textContent=d.delivery;
$('inbox').textContent=d.inbox?'#'+d.inbox.from+'   '+d.inbox.text:'No messages yet';
}catch(e){online=false;$('node').textContent='Reconnecting…'}refresh();setTimeout(poll,2500)}
document.querySelector('form').onsubmit=async e=>{e.preventDefault();if(send.disabled)return;posting=true;refresh();
try{let r=await fetch('/api/send?to='+to.value,{method:'POST',headers:{'X-Picopod':'1'},body:msg.value});$('receipt').textContent=await r.text();if(r.ok){msg.value='';busy=true}}
catch(e){$('receipt').textContent='No confirmation. Check before resending.'}posting=false;refresh()};poll()
</script></html>)HTML";
