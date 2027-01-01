"""Settings > Results: what our posts brought, the goal, and what Clipper does about it. Server side (get) and page side in one place;
review.py has the route and puts the text into the page. The numbers come from growth.view."""
from __future__ import annotations

from . import growth, message

NAV = '<a href="#settings/results" data-sec="results"><b>Results</b><small>Your goal, this week and what worked</small></a>\n'
_n = "{:,}".format


def _exam(e: dict | None, on: bool, clean: int, coming: int) -> str:
    wait = f" The next test runs by itself at {coming} clips that are 48 hours old. There are {clean} now, so {coming - clean} more are needed."
    if not e:
        return "Not tested yet on new clips. On the old clips it was no better than the usual score." + wait + (" It is on all the same." if on else "")
    if not e.get("new"):
        return f"Test at {e['clips']} clips: not passed, because too few clips could be compared." + wait
    a, b, h = e["new"], e["old"], e["hour"]
    return (f"Test at {e['clips']} clips: {'passed' if e['passed'] else 'not passed'}. It ranked {e['n']} clips it had not seen. {e['winners']} of them had over 1,000 views. "
            f"Its best third held {a['top']} of those, the usual score's best third {b['top']}, the posting hour alone {h['top']}."
            + wait)


def _changed(v: dict) -> list[str]:
    run = next((f for f in v["follows"] if f.get("run")), None)
    out = [f"“{run['title']}” has {_n(run['views'])} views, when your posts usually have {_n(run['usual'])}. For up to two weeks new clips of that streamer go out first, and 1 post in 5 is of someone else."] if run else []
    out += [f"“{r['title']}”: its two weeks are over or the newer clips of that streamer are back to normal, so they no longer go first." for r in v["ended"]]
    out += [f"“{f['title']}” got {_n(f['views'])} views within {f['age']} hours, when your posts usually have {_n(f['usual'])}. New clips of that streamer go out first until it is 36 hours old." for f in v["follows"] if not f.get("run")]
    w = v["layouts"]["winner"]
    if w:
        out.append(f"Clips with a big face now use {'the full screen' if w == 'full' else 'gameplay below'}, 4 of 5. The fifth keeps testing the other.")
    if v["week"]["state"] == "missed" and v["on"]:
        out.append("Because the week missed the goal, clips below your usual result wait.")
    return out


def get(cfg, store) -> dict:
    v = growth.view(cfg, store)
    return {"ok": True, **v, "changed": _changed(v), "cards": message.results(store), "test": _exam(v["exam"], v["on"], v["clean"], v["next_exam"]),
            "offer": bool((v["exam"] or {}).get("passed")) and not v["on"]}


CSS = r"""
.gr-big{font-size:26px;font-weight:700;line-height:1.2;color:var(--txt);font-variant-numeric:tabular-nums}
.gr-l{border-top:1px solid var(--line2);padding:9px 0;display:flex;gap:4px 14px;justify-content:space-between;align-items:baseline;flex-wrap:wrap;font-size:14px}
.gr-l:first-child{border-top:0}.gr-l>:first-child{flex:1 1 200px;overflow-wrap:anywhere;color:var(--txt)}.gr-l small{color:var(--dim);font-size:13px;font-variant-numeric:tabular-nums}
.gr-t{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}.gr-t th,.gr-t td{padding:8px 0 8px 10px;text-align:right;border-top:1px solid var(--line2)}
.gr-t th:first-child,.gr-t td:first-child{text-align:left;padding-left:0}.gr-t thead th{border-top:0;color:var(--dim);font-weight:500;font-size:13px}.gr-t tbody th{font-weight:500}
"""

HTML = r"""
<section class="csec" id="s-results" data-sec="results" aria-labelledby="h-results"><header class="cs-h"><h2 id="h-results">Results</h2><p class="cs-d">Your goal, this week and what worked</p></header><div class="cbody" id="gr-body"><div class="help">Loading...</div></div></section>
"""

JS = r"""
(()=>{
const mk=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
const N=n=>n==null?"no number yet":Number(n).toLocaleString("en-US"),many=(n,w)=>N(n)+" "+w+(n===1?"":"s");
const link=(id,t)=>{const a=mk("a","",t||"Untitled");a.href="https://www.youtube.com/shorts/"+encodeURIComponent(id);a.target="_blank";a.rel="noopener noreferrer";return a};
const box=(h,...kids)=>{const s=mk("div","sub");s.append(mk("h3","",h),...kids.filter(Boolean));return s};
const span=h=>h<72?many(h,"hour"):many(Math.round(h/24),"day");
const line=(a,b)=>{const r=mk("div","gr-l"),l=mk("span");l.append(a);r.append(l,mk("small","",b));return r};
const list=rows=>{const d=mk("div");d.append(...rows);return d};
function goal(r){if(!r)return box("Your goal",mk("div","help","No views have been read yet. The first numbers come 3 hours after a post."));
 const w=mk("div");w.append(mk("div","gr-big",N(r.goal)+" views"));const p=mk("div","help","20% more than your best clip so far, ");p.append(link(r.id,r.title)," with "+N(r.views)+" views."+(r.likes?" For likes: "+N(r.likes_goal)+", the best so far is "+N(r.likes)+".":"")+" Read "+new Date(r.at*1000).toLocaleString()+". Clipper reads new clips again every hour, and when one gets more, the goal moves up with it. YouTube Studio is often ahead of this number.");w.append(p);
 return box("Your goal",w,r.new.length&&mk("div","help","Your newest clips:"),r.new.length&&list(r.new.map(x=>line(link(x.id,x.title),many(x.now,"view")+" after "+span(x.hours)+(x.best==null?"":`. At ${span(x.age)}: ${N(x.views)}, best clip ${N(x.best)}`)))))}
function usual(s){if(!s||s.usual==null)return null;const g=s.groups.filter(x=>x.x>=1.2).slice(0,6);
 return box("Your usual now",mk("div","",`A clip typically has ${N(s.usual)} views, from ${many(s.n,"clip")} of the last 30 days that are at least a day old.`+(s.old?" They are from before 30 December 2026, until 15 newer clips are a day old.":"")),
  g.length&&mk("div","help","Above your usual:"),g.length&&list(g.map(x=>line(x.value+(x.kind==="streamer"?"":" ("+x.kind+")"),`typical ${N(x.views)} views, x${x.x}, ${many(x.n,"clip")}`))),mk("div","help","Clipper gives these numbers to the plan for new clips. Few clips are a hint, not a proof."))}
function week(w){const a=w.now,b=w.before,t=mk("table","gr-t"),h=mk("thead"),B=mk("tbody"),hr=mk("tr");["","Week before","This week","Change"].forEach(x=>hr.append(mk("th","",x)));h.append(hr);
 const pc=(x,y)=>x==null||y==null||!y?"":(x>=y?"+":"")+Math.round(100*(x/y-1))+"%";
 for(const [n,k] of [["Typical clip","typical"],["Average clip","average"],["Likes per 100 views","likes"],["Clips","n"]]){const r=mk("tr"),th=mk("th","",n);th.scope="row";r.append(th,mk("td","",b[k]==null?"none":N(b[k])),mk("td","",a[k]==null?"none":N(a[k])),mk("td","",k==="n"?"":pc(a[k],b[k])));B.append(r)}
 t.append(h,B);
 return box("This week against the week before",mk("div","",{early:"Too early to compare: each week needs at least 15 clips that are 48 hours old.",met:"Goal met: the typical and the average clip are both up by 20% or more.",missed:"Goal missed: the typical and the average clip must both be up by 20%."}[w.state]),t,mk("div","help","Views are counted when a clip is 48 hours old, so new and old clips are treated the same."))}
const LV={1:"Look for a fault",2:"Fewer and better clips",3:"Another packaging",4:"Other streamers",5:"Other viewers",6:"New score",0:"Goal reached"},ST={on:"Being measured",kept:"Kept",undone:"Taken back",done:"",fault:"Needs a look",met:""};
function tried(L){const day=t=>new Date(t*1000).toLocaleDateString("en-GB",{day:"numeric",month:"short"});
 return box("What Clipper tried",mk("div","help","When both the typical and the average clip of a week miss the goal, Clipper changes one thing at a time. It checks each change on 15 clips that are 48 hours old. A change that brought fewer views is taken back, and “Another packaging” stays only when it was clearly better. What you take back stays away for 60 days."),L.length?list(L.map(x=>{
  const a=mk("div");a.append(mk("b","",LV[x.level]+(ST[x.state]?": "+ST[x.state].toLowerCase():"")),mk("div","",x.text));if(x.result||x.rule)a.append(mk("div","help",x.result||x.rule));const r=line(a,day(x.started));
  if(x.state==="on"||x.state==="kept"){const b=mk("button","cbtn sec","Take it back");b.type="button";b.setAttribute("aria-label","Take it back: "+x.text);b.onclick=async()=>{b.disabled=true;try{draw(await api("/api/growth/undo",{id:x.id}));toast("Taken back")}catch(e){b.disabled=false;toast(e.message,true)}};r.append(b)}return r})):mk("div","help","Nothing yet."))}
const old=b=>b.n?box("Before 30 December 2026",mk("div","",`${many(b.n,"clip")} from before that day, typical ${N(b.typical)} views.`+(b.measured?` ${N(b.frozen)} of ${N(b.measured)} measured clips began with a frozen picture.`:"")),mk("div","help","That fault is repaired. These clips are not compared with newer ones anywhere on this page. Only your best clip so far still sets the goal.")):null;
const side=(n,x)=>line(n,x.n?`typical ${N(x.views)} views, ${many(x.n,"clip")}, ${x.big} over 1,000`+(x.likes==null?"":`, ${x.likes} likes per 100 views`)+(x.watched==null?"":`, ${x.watched}% watched`):"no clip is 48 hours old yet");
function layouts(L){return box("Full screen or gameplay below",mk("div","help","Clips from outside or from an event with a big face take turns. All other clips keep gameplay."),list([side("Full screen",L.full),side("With gameplay",L.split)]),
 mk("div","",L.winner?(L.winner==="full"?"Full screen":"Gameplay")+" is clearly ahead and is now the normal layout for these clips.":L.full.n<15||L.split.n<15?"Nothing is decided before each side has 15 clips.":"Neither side is clearly ahead, so the test goes on."))}
function cards(C){const a=C.with,b=C.without;return a.n||b.n?box("Super Chat on the border",mk("div","help","When the streamer reads a Super Chat, the clip starts there and shows it as a card. While Clipper compares, half of these clips go without the card."),list([side("With the card",a),side("Without the card",b)]),
 mk("div","",C.winner?"Clips "+C.winner+" the card are clearly ahead, so all new ones are made that way.":a.n<C.need||b.n<C.need?`Nothing is decided before each side has ${C.need} clips.`:"Neither side is clearly ahead, so new clips keep the card.")):null}
function parts(s){return s.n?box("Stories in parts",mk("div","",s.ratio==null?`${N(s.n)} ${s.n===1?"story":"stories"} measured. Clipper compares part 1 and part 2 after ${s.need}.`:`Part 1 typically gets ${N(s.one)} views, part 2 ${N(s.two)} (${s.n} stories, 48 hours after posting).`),s.subs!=null&&mk("div","help",`New subscribers per part: ${s.subs} on average.`)):null}
function watched(y){const k=[];
 for(const a of y.ask){k.push(mk("div","",(y.ask.length>1?a.name+": ":"")+a.text));const r=mk("div","csave");
  if(a.problem==="permission"){const b=mk("button","cbtn sec","Connect again");b.type="button";b.onclick=()=>googleSignIn(a.id);r.append(b)}
  if(a.problem!=="later"){const l=mk("a",a.problem==="off"?"cbtn sec":"","Open Google Cloud");l.href="https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com";l.target="_blank";l.rel="noopener noreferrer";r.append(l)}
  if(r.children.length)k.push(r);if(a.problem==="permission")k.push(mk("div","help","First switch on “YouTube Analytics API” in the same Google Cloud project, then connect again."))}
 const row=x=>line(link(x.id,x.title),`${x.watched}% watched`+(x.why?`, ${x.why}`:x.leave?`, ${x.leave.end}% still there at the end`:""));
 if(y.n){k.push(mk("div","",`On average people watch ${y.watched}% of a clip (${many(y.n,"clip")} with 100 views or more). Aim for 90%.`),list(y.best.map(row)));if(y.worst.length)k.push(mk("div","help","Least watched:"),list(y.worst.map(row)))}
 else if(!y.ask.length)k.push(mk("div","help","No numbers yet. YouTube gives them 2 to 3 days after a post."));
 return box("How much of a clip people watch",...k)}
const words=y=>y.searched.length?box("What people searched to find you",mk("div","help","Search words on YouTube that led to your videos in the last 28 days. Few people find Shorts by search, so this is only a hint for titles."),list(y.searched.map(([t,n])=>line(t,many(n,"view"))))):null;
function choice(D){const set=async on=>{await api("/api/settings",{youtube:{new_choice:on}});toast(on?"Clips are now ranked by your results":"Clips are ranked by the usual score again");await show()};
 if(D.offer){const b=mk("button","cbtn","Turn on"),r=mk("div","csave");b.type="button";b.onclick=async()=>{b.disabled=true;try{await set(true)}catch(e){b.disabled=false;toast(e.message,true)}};r.append(b);
  return box("The new score passed its test",mk("div","",D.test),r,mk("div","help","It ranks clips by your own results. Clips clearly weaker than your best ones are then not posted, and older clips lose their place to newer ones. "+(D.away?"It was switched off, so Clipper does not switch it on by itself before "+new Date(D.away*1000).toLocaleDateString("en-GB",{day:"numeric",month:"long"})+".":"Clipper switches it on by itself as soon as no other change is being measured.")))}
 const l=mk("label","sw"),i=mk("input");i.type="checkbox";i.setAttribute("role","switch");i.checked=D.on;l.append(i,mk("span","sw-t"),mk("span","","Rank clips by your own results"));
 i.onchange=async()=>{i.disabled=true;try{await set(i.checked)}catch(e){i.checked=!i.checked;toast(e.message,true)}i.disabled=false};
 return box("New score",l,mk("div","",D.test),mk("div","help","When it is on, clips clearly weaker than your best ones are not posted, and older clips lose their place to newer ones. Clipper switches it on by itself after it passed its test, and off again when views drop. It tells you both times. Once off, it stays off for 60 days unless you switch it on."))}
function draw(D){const b=document.querySelector("#gr-body");b.replaceChildren(...[
 D.offer&&choice(D),!D.key&&mk("div","","Clipper cannot read your views: add a YouTube key under Settings, Trends."),goal(D.record),usual(D.standing),week(D.week),
 box("What worked and what did not",D.worked.length?list(D.worked.map(x=>line(x.kind+": "+x.value,`typical ${N(x.views)} views, x${x.x} the usual, ${many(x.n,"clip")}`))):mk("div","help","Clipper names a group only when it has 15 clips that are 48 hours old."),D.worked.length&&mk("div","help","These go together with more or fewer views. That does not prove they are the reason.")),
 tried(D.levels),box("At work now",D.changed.length?list(D.changed.map(t=>line(t,""))):mk("div","help","Nothing at the moment.")),
 layouts(D.layouts),cards(D.cards),parts(D.series),watched(D.youtube),words(D.youtube),!D.offer&&choice(D),old(D.before),mk("div","help",D.read?"Views last read "+new Date(D.read*1000).toLocaleString()+".":"")].filter(Boolean))}
async function show(){if(location.hash!=="#settings/results")return;try{const r=await fetch("/api/growth");if(!r.ok)throw 0;draw(await r.json())}catch(e){toast("This page cannot reach Clipper. Try again.",true)}}
addEventListener("hashchange",show);show()})();
"""
