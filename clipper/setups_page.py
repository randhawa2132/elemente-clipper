"""The steps "other viewers" inside Settings > Your viewers: choose, check the lines, start (clipper/setups.py does the work).
review.py has the two routes and puts the text into the page, the list of lines is viewers_page.py."""
from __future__ import annotations

from . import setups


def get(cfg) -> dict:
    return {"ok": True, **setups.view(cfg)}


def post(cfg, payload: dict) -> dict:
    setups.act(cfg, payload)
    return get(cfg)


CSS = r"""
.au-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}.au-k select,.au-k .chk{min-height:44px}
.au-k fieldset{border:0;margin:0;padding:0;min-width:0;grid-column:1/-1}.au-k legend{font-size:13px;color:var(--dim);padding:0}.au-k fieldset div{display:flex;flex-wrap:wrap;gap:0 22px}
.au-p{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.au-p a{color:var(--dim);font-size:12.5px;text-decoration:none;overflow:hidden}.au-p img{width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:var(--radius-sm);display:block;margin-bottom:4px;background:var(--field)}
.au-p span{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.au-t1{display:flex;justify-content:space-between;gap:12px;align-items:baseline}.au-t1 h3{margin:0;font-size:16px}.au-t1 small{color:var(--dim);white-space:nowrap}
.au-l{margin:0;padding:0;list-style:none}.au-l li{padding:8px 0;border-top:1px solid var(--line2);font-size:14px}.au-l li:first-child{border-top:0}.au-l small{display:block;color:var(--dim);font-size:12.5px}
#au-now .cbtn,#au-wiz .cbtn{min-height:44px}#au-wiz pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:13.5px;margin:0}
"""

HTML = r"""
 <div class="sub" id="au-now" hidden></div>
 <div class="sub" id="au-wiz" hidden><div class="au-t1"><h3 id="au-h" tabindex="-1"></h3><small id="au-n"></small></div>
  <form class="au-k" id="au-f">
   <div class="fld"><label for="au-c">Country</label><select id="au-c"></select></div>
   <div class="fld"><label for="au-r">Region</label><select id="au-r"></select></div>
   <div class="fld"><label for="au-a">They hear</label><select id="au-a"></select></div>
   <div class="fld"><label for="au-t">They read</label><select id="au-t"></select></div>
   <div class="fld"><label for="au-g">Their age</label><select id="au-g"></select></div>
   <fieldset><legend>They like (one or two)</legend><div id="au-likes"></div></fieldset>
  </form>
  <div id="au-s" style="display:contents"></div>
 </div>
"""

JS = r"""
(()=>{
const $=s=>document.querySelector(s),mk=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
let V=null,open=false,F=null,late=0,last="",timer=0,shown="";
const here=()=>location.hash==="#settings/viewers",say=(t,bad)=>t&&toast(t,bad);
const send=async(b,done)=>{try{V=await api("/api/viewers-setup",b);say(done);draw()}catch(e){say(e.message,true);load()}};
const row=(...bs)=>{const r=mk("div","csave");for(const [n,c,f] of bs){const k=mk("button","cbtn "+c,n);k.type="button";k.onclick=f;r.append(k)}return r};
const act=(d,m)=>()=>send({do:d},m),help=t=>mk("div","help",t),text=t=>{const p=mk("div","",t);p.style.fontSize="14.5px";return p};
const opts=(s,L,v)=>{s.replaceChildren(...L.map(([k,n,off])=>{const o=mk("option","",n);o.value=k;o.disabled=!!off;return o}));s.value=v};
const time=t=>new Date(t*1000).toLocaleString([],{weekday:"short",hour:"numeric",minute:"2-digit"});
function form(){const O=V.options,c=O.countries.find(x=>x.id===F.country);
 opts($("#au-c"),O.countries.map(x=>[x.id,x.name]),F.country);opts($("#au-r"),[["","Whole country"],...c.regions.map(r=>[r,r])],F.region);$("#au-r").parentNode.style.display=c.regions.length?"":"none";
 opts($("#au-a"),[...c.hears.map(l=>[l,O.hears[l]]),...c.soon.map(l=>[l,l+": not ready yet",true]),...Object.entries(O.hears).filter(([l])=>!c.hears.includes(l))],F.audio);        // the languages of the country first
 opts($("#au-t"),O.reads[F.audio],F.text);$("#au-t").disabled=O.reads[F.audio].length<2;opts($("#au-g"),Object.entries(O.ages),F.age);
 for(const i of $("#au-likes").querySelectorAll("input")){i.checked=F.likes.includes(i.value);i.disabled=!i.checked&&F.likes.length>1}}
function changed(e){const O=V.options,b=e.target;
 if(b.id==="au-c"){const c=O.countries.find(x=>x.id===b.value);F={...F,country:c.id,region:"",audio:c.hears[0],text:O.reads[c.hears[0]][0][0]}}
 else if(b.id==="au-a"){F.audio=b.value;F.text=O.reads[b.value][0][0]}else if(b.id==="au-r"){F.region=b.value;const l=O.there[b.value];if(l){F.audio=l;F.text=O.reads[l][0][0]}}else if(b.id==="au-g")F.age=b.value;else if(b.id==="au-t")F.text=b.value;
 else F.likes=[...$("#au-likes").querySelectorAll("input:checked")].map(i=>i.value);
 form();clearTimeout(late);late=0;say("");
 if(F.likes.length)late=setTimeout(()=>{late=0;send({do:"look",choices:F})},3000);status()}
const pics=D=>{const p=mk("div","au-p");for(const v of D.pics){const a=mk("a");a.href="https://www.youtube.com/shorts/"+encodeURIComponent(v.id);a.target="_blank";a.rel="noopener noreferrer";
 const i=mk("img");i.referrerPolicy="no-referrer";i.src="https://i.ytimg.com/vi/"+encodeURIComponent(v.id)+"/mqdefault.jpg";i.alt="";i.loading="lazy";i.onerror=()=>i.remove();a.append(i,mk("span","",v.title));p.append(a)}return p};
const region=D=>D.there==null?"":help(D.there<3?`${["None of these Shorts mentions","Only 1 of these Shorts mentions","Only 2 of these Shorts mention"][D.there]} ${D.choices.region}, so Clipper goes by the whole country.`:`${D.there} of these Shorts are about ${D.choices.region}. They come first.`);
const keep=()=>["Keep my viewers","sec",()=>{open=false;clearTimeout(late);late=0;V.draft?send({do:"stop"},"Nothing was changed"):draw()}];
const NOTE="YouTube decides who sees a video. The country and region guide topics and times, not who gets it.";
function status(){const B=$("#au-s"),D=V.draft,s=D&&D.state;B.replaceChildren();
 const hear=V.options.hears[F.audio];
 if(!F.likes.length)return B.append(help("Choose at least one thing they like."),row(keep()));
 if(late||s==="looking")return B.append(text("Looking for examples..."),help("Clipper searches YouTube and listens to streamers. This can take up to half an hour. You can leave this page. The start page tells you when it is done."),row(keep()));
 if(!D||s==="same")return B.append(help("These are your viewers now. Change an answer to look for others."),row(keep()));
 if(s==="enough")return B.append(text(D.often?`Good choice. ${D.shorts} Shorts did well this week. ${D.people} streamers speak ${hear}${D.often===D.people?" and are often live":`, ${D.often} of them ${D.often===1?"is":"are"} often live`}.`:"Enough examples, but few new clips: these streamers are rarely live."),region(D),pics(D),help("Views come from all countries. "+NOTE),row(["Build my playbook","",act("build")],keep()));
 if(s==="few"){B.append(text(`Not enough yet. We found ${D.shorts||0} Shorts that did well (we need ${D.need[0]}) and ${D.people||0} streamers who speak ${hear} (we need ${D.need[1]}).`),help("The Shorts must come from at least 4 channels. Your viewers stay as they are."));
  for(const [k,h] of [[true,"These work:"],[false,"Not tried yet, may work:"]]){const T=D.tries.filter(t=>t.known===k);if(T.length)B.append(help(h),row(...T.map(t=>[t.text,"sec",()=>{F={...t.choices};form();send({do:"look",choices:F})}])))}
  return B.append(row(["Look again tomorrow","",act("tomorrow")],keep()))}
 if(s==="later")return B.append(text(D.limit?"We have looked up as much as YouTube allows today.":"We look again tomorrow."),help("The start page tells you when it is done. Your viewers stay as they are."),row(keep()));
}
function steps(){const D=V.draft,s=D?D.state:"",B=$("#au-s"),two=s==="building"||s==="profile"||s==="failed"&&D.was==="building",three=s==="writing"||s==="ready"||s==="failed"&&D.was==="writing";
 $("#au-n").textContent=D&&D.known?"":`Step ${three?3:two?2:1} of 3`;$("#au-f").hidden=two||three;
 $("#au-f").style.display=two||three?"none":"";
 $("#au-h").textContent=three?(s==="ready"?"Ready for "+D.where:"Your playbook for "+D.where):two?"Your viewers in "+D.where:"Who are your Shorts for?";
 if(s==="failed"){B.replaceChildren(text(D.why),help("Your viewers stay as they are."),row(["Try again","",act("again")],keep()));return}
 if(!two&&!three)return status();
 if(s==="building")return B.replaceChildren(text("Clipper describes your viewers..."),help("This takes a few minutes. You can leave this page."),row(keep()));
 if(s==="writing")return B.replaceChildren(text("Clipper writes your playbook..."),help("This takes a few minutes. You can leave this page."),row(keep()));
 if(s==="profile")return B.replaceChildren(help("Read the lines below. Tap a line to correct it. Lines marked \"our guess\" are not proven."),row(["Looks right","",act("right")],["Back","sec",act("back")],keep()));
 B.replaceChildren();
 if(D.only_text){$("#au-h").textContent="Captions and titles";return B.append(text(`Hindi speech gets captions in ${V.options.reads[D.choices.audio].find(x=>x[0]===D.choices.text)[1]}${D.choices.text==="english"?", and all titles are in English":""}. Streamers, playbook and channel stay as they are.`),row(["Start","",async()=>{open=false;await send({do:"start"},"Started")}],keep()))}
 if(D.rules.length){const w=mk("div"),d=mk("details"),u=mk("ul","au-l");w.append(mk("b","","Your playbook"));D.rules.forEach(r=>u.append(mk("li","",r)));w.append(u);d.append(mk("summary","help","Read all of it"),mk("pre","",D.book));w.append(d);B.append(w)}
 const w=mk("div"),u=mk("ul","au-l");w.append(mk("b","",D.people.length?"Clipper follows these streamers":"No streamers yet"));D.people.forEach(p=>{const l=mk("li","",p.name);l.append(mk("small","",p.why));u.append(l)});w.append(u,help("You can add more at any time under Streams."));B.append(w);
 B.append(text(D.clips));if(D.hours)B.append(help(D.hours));
 const n=D.waiting,wait=n===1?"1 clip":n+" clips";
 B.append(text(D.channels.length?`${D.channels.join(", ")} posts for ${D.where} again.${n?` ${wait} made for ${V.now.name} will stay here. After you switch back, Clipper posts what is still fresh.`:""}`:`${V.now.name} pauses. Its channel gets no new clips until you switch back.${n?` ${wait} already waiting will still be posted there.`:""}`),
  row(["Start","",async()=>{open=false;await send({do:"start"},"Started")}],...(D.known?[]:[["Back","sec",act("back")]]),keep()))}
function now(){const B=$("#au-now");B.replaceChildren(mk("h3","","Making Shorts for"),text(V.now.name),help(`Following ${V.now.following} streamer${V.now.following===1?"":"s"}. ${V.now.hours}`));
 if(V.next){const w=V.next.waits;B.append(text(w.length?`${V.next.name} starts when this has ended: ${w.join(", ")}. At the latest ${time(V.next.by)}.`:`${V.next.name} starts in a moment.`),row(["Do not switch","sec",act("stay","Nothing was changed")]));return}
 if(V.connect){const c=V.connect;B.append(text(c.text));const r=row(["Connect a channel","",()=>{location.hash="#settings/accounts"}]);B.append(r,help("No channel yet? Make a new one on YouTube first, then connect it here. One channel for each country is best."));
  for(const a of c.accounts)r.append(...row(["Use "+a.name,"sec",()=>{if(confirm(`${a.name} has these viewers: ${a.viewers}. They may not understand the new clips. Clips waiting for them stay here. Use it anyway?`))send({do:"use",account:a.id},"Clips for these viewers now go to "+a.name).then(window.acLoad)}]).children)}
 const P=V.proposal;if(P)B.append(text(P.text),row([`Look at ${P.where}`,"",()=>{F={...P.choices};open=true;send({do:"look",choices:F})}],[`Keep ${P.home}`,"sec",()=>send({do:"no",country:P.country},"Your viewers stay as they are")]));
 B.append(row(["Change","sec",()=>{open=true;F={...V.now.choices,likes:[...V.now.choices.likes]};draw();$("#au-h").focus()}]));
 if(V.earlier.length)B.append(help("Earlier setups. Streamers, playbook and results are kept."),row(...V.earlier.map(e=>[e.name,"sec",()=>send({do:"go",id:e.id})])))}
function draw(){const D=V.draft,wiz=open||!!D;
 if(D&&!late)F={...D.choices,likes:[...D.choices.likes]};
 $("#au-now").hidden=wiz;$("#au-wiz").hidden=!wiz;$("#au-now").style.display=wiz?"none":"";$("#au-wiz").style.display=wiz?"":"none";
 if(wiz){form();steps()}else now();
 const id=D&&D.state==="profile"?D.id:"",show=!wiz||!!id;$("#vw-body").style.display=show?"contents":"none";
 const k=(id||V.now.id)+V.now.choices.text;if(k!==shown){if(shown&&!id)window.acLoad();shown=k;window.vwId=id;window.vwShow()}          // also after a switch or another way of writing
 clearTimeout(timer);if(V.next||D&&["looking","building","writing"].includes(D.state))timer=setTimeout(load,4000)}
async function load(){if(!here())return;try{const r=await fetch("/api/viewers-setup"),j=await r.json();if(!r.ok)throw new Error(j.error||"This page cannot reach Clipper. Try again.");
 const k=JSON.stringify(j);if(V&&k===last){clearTimeout(timer);timer=setTimeout(load,4000);return}last=k;V=j;if(!late)draw()}catch(e){say(e.message,true);clearTimeout(timer);timer=setTimeout(load,8000)}}
fetch("/api/viewers-setup").then(r=>r.json()).then(j=>{if(j.options)$("#au-likes").replaceChildren(...Object.entries(j.options.likes).map(([k,n])=>{const l=mk("label","chk"),i=mk("input");i.type="checkbox";i.value=k;l.append(i,mk("span","",n));return l}))}).catch(()=>{}).finally(load);
$("#au-f").addEventListener("change",changed);$("#au-f").addEventListener("submit",e=>e.preventDefault());
addEventListener("hashchange",()=>{last="";load()})})();
"""
