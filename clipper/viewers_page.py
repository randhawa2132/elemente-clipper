"""Settings > Your viewers: the audience profile, line by line. Server side (get, post) and page side (HTML, JS) in one place;
review.py has the two routes and puts the text into the page, panel.py has the link."""
from __future__ import annotations

from . import audience, setups, trends, viewers

NAV = '<a href="#settings/viewers" data-sec="viewers"><b>Your viewers</b><small>Who your clips are for</small></a>\n'


def get(cfg, sid: str = "") -> dict:
    """sid = a setup that is still being built; else the one in use."""
    a = audience.current(cfg, sid)
    titles = {x["video_id"]: trends.clean(x.get("title"), 80) for x in (trends.load_latest(cfg) or {}).get("winners") or [] if x.get("video_id")}
    d = viewers.view(cfg, a["id"])
    for g in d["groups"]:
        for x in g["lines"]:
            x["videos"] = [{"id": v, "title": titles.get(v, "")} for v in x["videos"][:3]]
    return {"ok": True, **d, "id": a["id"], "used": a["id"] == audience.key(cfg), "where": setups.COUNTRIES[a["country"]][0], "hears": audience.said(a["hears"]),
            "reads": audience.TITLES.get(a["text"], a["text"]), "likes": [{"irl": "IRL"}.get(x, x) for x in a["likes"]]}


def post(cfg, payload: dict) -> dict:
    """{"id": setup, "line": id, "text": "..."} corrects a line, an empty text removes it, {"id": setup, "back": true} brings it back; {"id": setup, "undo": true}. ValueError = say this."""
    if audience.current(cfg, str(payload.get("id") or "-"))["id"] != payload.get("id"):
        raise ValueError("your viewers changed meanwhile: look at the page again")
    if payload.get("back"):
        viewers.back(cfg, payload["id"])
    elif payload.get("undo"):
        viewers.undo(cfg, payload["id"])
    else:
        viewers.change(cfg, payload["id"], str(payload.get("line") or ""), str(payload.get("text") or ""))
    return get(cfg, payload["id"])


CSS = r"""
.vw-l{border-top:1px solid var(--line2)}.vw-l:first-of-type{border-top:0}
.vw-b{display:flex;gap:4px 14px;justify-content:space-between;align-items:baseline;flex-wrap:wrap;width:100%;min-height:44px;padding:9px 0;background:none;border:0;color:var(--txt);text-align:left;font:inherit;font-size:14px;cursor:pointer}
.vw-b span:first-child{flex:1 1 220px;overflow-wrap:anywhere}.vw-b small{color:var(--dim);font-size:12.5px;white-space:nowrap}
.vw-b:hover span:first-child{color:var(--acc-text)}.vw-b:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.vw-e{display:flex;flex-direction:column;gap:10px;padding:10px 0 14px}.vw-e textarea{width:100%;box-sizing:border-box}
"""

HTML = r"""
<section class="csec" id="s-viewers" data-sec="viewers" aria-labelledby="h-viewers"><header class="cs-h"><h2 id="h-viewers">Your viewers</h2><p class="cs-d" id="vw-sum">Who your clips are for</p></header><div class="cbody">
<!--setup--> <div id="vw-body" style="display:contents">
 <div class="help">Clipper picks clips and writes titles for these people. Tap a line to correct it. Your own lines are never changed again.</div>
 <div class="sub" id="vw-new" hidden><div class="help" id="vw-newt"></div><div class="csave"><button class="cbtn sec" id="vw-undo" type="button">Undo the last update</button></div></div>
 <div id="vw-list" style="display:contents"><div class="help">Loading...</div></div>
 </div>
</div></section>
"""

JS = r"""
(()=>{
const $=s=>document.querySelector(s),mk=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
let D=null,open="",gone=null;
const say=(t,bad)=>t&&toast(t,bad);
const send=async(b,done)=>{try{D=await api("/api/viewers",{id:D.id,...b});open="";draw();say(done)}catch(e){say(e.message,true)}};
function edit(x){const e=mk("div","vw-e"),t=mk("textarea");t.rows=3;t.maxLength=160;t.value=x.text;t.setAttribute("aria-label","Your correction");e.append(t);
 if(x.videos.length){const p=mk("div","help","For example: ");x.videos.forEach((v,i)=>{const a=mk("a","",v.title||"video "+(i+1));a.href="https://www.youtube.com/shorts/"+encodeURIComponent(v.id);a.target="_blank";a.rel="noopener noreferrer";p.append(i?", ":"",a)});e.append(p)}
 const r=mk("div","csave"),b=(n,c,f)=>{const k=mk("button","cbtn "+c,n);k.type="button";k.onclick=f;r.append(k)};
 b("Save","",()=>{const v=t.value.trim();if(!v){say("Write something, or press Remove.",true);return}v===x.text?(open="",draw()):send({line:x.id,text:v},"Saved")});
 b("Remove","sec",()=>{const g=D.groups.find(g=>g.lines.includes(x));gone={name:g.name,at:g.lines.indexOf(x)};send({line:x.id,text:""})});b("Cancel","sec",()=>{open="";draw();say("")});e.append(r);return e}
function draw(){const L=$("#vw-list");L.replaceChildren();
 $("#vw-sum").textContent=(D.used?"":"New, not in use yet: ")+`${D.where}. They hear ${D.hears}, read ${D.reads}, and like ${D.likes.join(", ")}.`;
 $("#vw-new").hidden=!D.changed;$("#vw-newt").textContent=D.changed===1?"Clipper changed 1 line in its last weekly update.":`Clipper changed ${D.changed} lines in its last weekly update.`;
 if(!D.groups.length)L.append(mk("div","help","Nothing is known about these viewers yet."));
 const undo=()=>{const w=mk("div","vw-l"),r=mk("div","csave"),k=mk("button","cbtn sec","Undo");r.style.padding="8px 0";k.type="button";k.onclick=()=>{gone=null;send({back:true},"The line is back")};r.append(mk("span","help","Removed."),k);w.append(r);setTimeout(()=>k.focus());return w};
 const G=[...D.groups];if(gone&&!G.some(g=>g.name===gone.name))G.push({name:gone.name,lines:[]});
 for(const g of G){const s=mk("div","sub");s.append(mk("h3","",g.name));const c=mk("div");s.append(c);
  const here=gone&&gone.name===g.name;
  for(const x of g.lines){if(here&&g.lines.indexOf(x)===gone.at)c.append(undo());const w=mk("div","vw-l"),b=mk("button","vw-b");b.type="button";b.append(mk("span","",x.text),mk("small","",x.source));b.setAttribute("aria-expanded",open===x.id);
   b.onclick=()=>{gone=null;open=open===x.id?"":x.id;say("");draw();const t=L.querySelector("textarea");if(t)t.focus()};w.append(b);if(open===x.id)w.append(edit(x));c.append(w)}
  if(here&&gone.at>=g.lines.length)c.append(undo());
  L.append(s)}}
$("#vw-undo").onclick=()=>send({undo:true},"The last update is taken back");
async function show(){if(location.hash!=="#settings/viewers"||open||gone)return;try{const r=await fetch("/api/viewers?id="+encodeURIComponent(window.vwId||""));if(!r.ok)throw 0;D=await r.json();draw()}catch(e){say("This page cannot reach Clipper. Try again.",true)}}
window.vwShow=()=>{open="";gone=null;show()};addEventListener("hashchange",show);show()})();
"""
