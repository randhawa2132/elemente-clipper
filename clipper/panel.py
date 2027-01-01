"""HTML / CSS / JS of the Settings panel on the review page (kept apart from review.py's server code)."""

CSS = r"""
body.cp main,body.cp .tools,body.cp #fb,body.cp #fs,body.cp #fr{display:none}
#cp{display:none;max-width:1180px;margin:0 auto;padding:14px 16px 80px}
#cp{--cp-top:calc(var(--hdr-h,84px) + 16px)}
body.cp #cp{display:grid;grid-template-columns:220px minmax(0,1fr);gap:32px;align-items:start}
.cp-nav{position:sticky;top:var(--cp-top);display:flex;flex-direction:column;gap:2px;max-height:calc(100vh - var(--cp-top) - 16px);overflow-y:auto}
.cp-nav a{display:flex;flex-direction:column;gap:1px;padding:8px 10px 8px 12px;border-left:3px solid transparent;border-radius:var(--radius-sm);color:var(--txt);text-decoration:none}
.cp-nav a b{font-size:14px;font-weight:600}
.cp-nav a small{font-size:13px;color:var(--dim);line-height:1.35}
.cp-nav a:hover{background:var(--chip)}
.cp-nav a.on{border-left-color:var(--acc);background:var(--acc-bg);color:var(--acc-text)}
.cp-nav a.on small{color:var(--acc-text)}
.cp-adv>summary{cursor:pointer;padding:12px 10px 8px 15px;font-weight:600;color:var(--dim)}.cp-adv>summary:hover{color:var(--txt)}
.cp-back{display:none}
.cp-nav a:focus-visible,.sw input:focus-visible+.sw-t,.seg button:focus-visible,.csave button:focus-visible,.cbtn:focus-visible,.rng input:focus-visible,.chk input:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.cp-main{min-width:0;max-width:860px;width:100%}
#cp .csec{display:none;margin:0}
#cp .csec.on{display:block}
.cs-h{margin:0 0 14px}
.cs-h h2{margin:0;font-family:var(--f-disp);font-size:22px;font-weight:650;color:var(--txt);line-height:1.25}
.cs-d{margin:4px 0 0;font-size:13px;color:var(--dim)}
.cs-live:not(:empty)::before{content:"\00A0\00B7\00A0"}
.csec>.cbody{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-lg,14px);padding:16px}
.sub{background:var(--sunk);border:1px solid var(--line2);border-radius:var(--radius);padding:12px 14px;display:flex;flex-direction:column;gap:12px}
.sub>h3{margin:0;font-size:13px;font-weight:650;color:var(--txt)}
@media(max-width:899px){
 body.cp #cp{display:block}
 /* phone: first the list of sections, then one section with a way back */
 .cp-nav{position:static;max-height:none;gap:8px;max-width:640px;margin:0 auto}
 #cp:not(.menu) .cp-nav,#cp.menu .cp-main{display:none}
 .cp-nav a,.cp-nav a.on{border:1px solid var(--line);border-radius:var(--radius);padding:12px 16px;background:var(--panel);color:var(--txt)}.cp-nav a.on small{color:var(--dim)}
 .cp-adv>summary{padding:12px 4px}.cp-adv a+a{margin-top:8px}
 .cp-back{display:inline-flex;align-items:center;min-height:44px;margin:0 0 6px;font-weight:600}
 .csec>.cbody{padding:12px}
}
.sw{min-height:28px;display:inline-flex;gap:10px;align-items:center;cursor:pointer;font-size:14px;color:var(--txt)}
.sw input{position:absolute;opacity:0;width:1px;height:1px}
.sw-t{position:relative;flex:none;width:38px;height:22px;border-radius:999px;background:var(--chip);border:1px solid var(--edge);transition:background .15s}
.sw-t::after{content:"";position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:var(--dim);transition:transform .15s,background .15s}
.sw input:checked+.sw-t{background:var(--acc);border-color:transparent}
.sw input:checked+.sw-t::after{transform:translateX(16px);background:var(--acc-ink)}
.wm-grid{display:grid;grid-template-columns:minmax(0,1fr) 200px;gap:18px;align-items:start}
@media(max-width:640px){.wm-grid{grid-template-columns:minmax(0,1fr)}}
.wm-ctl{display:flex;flex-direction:column;gap:14px;min-width:0}
.wm-acs{display:flex;flex-direction:column}
.wm-ac{display:grid;grid-template-columns:auto minmax(0,1fr) minmax(0,1.2fr) auto;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--line2);font-size:13px}
.wm-ac:first-child{border-top:0}
.wm-ac .nm{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wm-ac .wt{font-family:var(--f-disp);font-weight:600;color:var(--acc-text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wm-ac.off .wt{color:var(--dim);font-family:inherit;font-weight:400}
.wm-ac .src{color:var(--dim);font-size:12px;white-space:nowrap}
@media(max-width:640px){.wm-ac{grid-template-columns:auto minmax(0,1fr)}.wm-ac .wt{grid-column:1/-1}.wm-ac .src{grid-column:1/-1;white-space:normal}}
.wm-prevw{display:flex;flex-direction:column;gap:8px;align-items:center}
.wm-prev{position:relative;width:180px;height:320px;overflow:hidden;border-radius:var(--radius);border:1px solid var(--line);background:linear-gradient(165deg,#26233f,#1a1a1f 55%,#0f0f12)}
.wm-t{position:absolute;left:50%;top:52%;transform:translate(-50%,-50%);color:#fff;font-weight:700;white-space:nowrap;text-shadow:0 1px 3px rgba(0,0,0,.45);font-family:var(--f-ui);pointer-events:none}
.wm-prev[data-size=small] .wm-t{font-size:10px}
.wm-prev[data-size=medium] .wm-t{font-size:14px}
.wm-prev[data-size=large] .wm-t{font-size:19px}
.wm-prev[data-style=center] .wm-t{top:52%}
.wm-prev[data-style=low] .wm-t{top:70%}
.wm-prev[data-style=drift] .wm-t{animation:wmx 17s ease-in-out infinite,wmy 11s ease-in-out infinite}
.wm-prev.off .wm-t{display:none}
.wm-off{display:none;position:absolute;inset:0;align-items:center;justify-content:center;font-size:12px;color:#ffffffb0}
.wm-prev.off .wm-off{display:flex}
@keyframes wmx{0%,100%{left:50%}25%{left:70%}75%{left:30%}}
@keyframes wmy{0%,100%{top:50%}25%{top:58%}75%{top:42%}}
@media(prefers-reduced-motion:reduce){.wm-prev[data-style=drift] .wm-t{animation:none;top:50%}.sw-t,.sw-t::after{transition:none}}
.seg[role=radiogroup]{flex-wrap:wrap;max-width:100%}
#cp [hidden]{display:none!important}
.cbody{display:flex;flex-direction:column;gap:12px}
.cgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.fld{display:flex;flex-direction:column;gap:4px;min-width:0}
.fld>label,.fld>.lab{font-size:13px;color:var(--dim)}
.fld input[type=text],.fld input[type=number],.fld input[type=url],.fld input[type=date],.fld select,.fld textarea,.cp-in{width:100%;background:var(--field);color:var(--txt);border:1px solid var(--edge);border-radius:var(--radius-sm);padding:8px;font:inherit;min-width:0}
.fld input:focus,.fld select:focus,.fld textarea:focus,.cp-in:focus{outline:2px solid var(--acc);border-color:transparent}
.chk{display:flex;gap:8px;align-items:center;font-size:14px;color:var(--txt);cursor:pointer}
.chk input,.stt input[type=checkbox]{width:20px;height:20px;accent-color:var(--acc);flex:none}
#cp input[type=file]{max-width:100%;min-width:0}
.rng{display:flex;gap:8px;align-items:center}.rng span{flex:none}.rng input{flex:1;min-width:0;height:28px;accent-color:var(--acc)}.rng output{flex:none;min-width:48px;text-align:right;font-variant-numeric:tabular-nums}
.help{font-size:13px;color:var(--dim)}
.csave{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.csave button,.cbtn{border:0;border-radius:8px;padding:8px 16px;font:inherit;font-weight:600;cursor:pointer;color:var(--acc-ink);background:var(--acc)}
.cbtn.sec{background:var(--btn);color:var(--btn-ink)}.cbtn.dng{background:var(--bad-bg);color:var(--bad-ink)}.cbtn:disabled,.csave button:disabled{opacity:.5;cursor:default}
.cmsg{font-size:13px}.cmsg.ok{color:var(--ok-ink)}.cmsg.bad{color:var(--bad-ink)}.cmsg.warn{color:var(--warn-ink)}
.badge{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;background:var(--chip);color:var(--txt)}
.badge.ok{background:var(--ok-bg);color:var(--ok-ink)}.badge.bad{background:var(--bad-bg);color:var(--bad-ink)}.badge.warn{background:var(--warn-bg);color:var(--warn-ink)}
.plat{display:inline-block;min-width:34px;text-align:center;border-radius:6px;padding:1px 6px;font-size:11px;font-weight:700;color:#fff;background:var(--muted-fill)}
.plat.twitch{background:#7a4be0}.plat.youtube{background:#d33}.plat.kick{background:#2fa84f;color:#0f0f12}
.stt{width:100%;border-collapse:collapse;font-size:13px}
.stt th{text-align:left;color:var(--dim);font-weight:500;font-size:12px;padding:4px 6px;border-bottom:1px solid var(--line)}
.stt td{padding:6px;border-bottom:1px solid var(--line2);vertical-align:middle}
.stt input[type=text],.stt input[type=number],.stt select{background:var(--field);color:var(--txt);border:1px solid var(--edge);border-radius:var(--radius-sm);padding:5px 6px;font:inherit;width:100%;min-width:0}
.stt td.sc-why{font-size:12px;color:var(--dim);max-width:320px}.stt tr.off td.sc-why{opacity:1}
.stt td.u{max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.stt tr.dirty{background:var(--sel)}.stt tr.off td,.stt tr.off input{color:var(--dim)}.stt:not(.all) .x,.stt.all thead{display:none}
.stt.all,.stt.all tbody{display:block}.stt.all tr{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:2px 16px;padding:10px 0;border-bottom:1px solid var(--line)}
.stt.all td{display:flex;gap:8px;align-items:center;border:0;max-width:none}.stt.all td::before{content:attr(data-l);min-width:76px;flex:none;color:var(--dim)}.stt.all td[data-l=""]::before{display:none}
.stt tr:not(.dirty) [data-a=save]{display:none}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--muted-fill);margin-right:6px}.dot.on{background:var(--ok);box-shadow:0 0 6px var(--ok)}
.live-t{color:var(--dim);font-size:12px;display:block;max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.job{border:1px solid var(--line);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:6px;background:var(--sunk)}
.bar{height:8px;background:var(--chip);border-radius:6px;overflow:hidden}.bar>i{display:block;height:100%;background:var(--acc);transition:width .4s}
.job .top{display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:space-between}
.job .u{color:var(--dim);font-size:12px;word-break:break-all}
#gp-jobsub[hidden]{display:none}
.gp-col{display:flex;flex-direction:column;gap:10px}
.gp-src{border:1px solid var(--line);border-radius:10px;padding:10px;background:var(--panel);display:grid;grid-template-columns:135px minmax(0,1fr);gap:14px;align-items:start}
.gp-pic{position:relative;aspect-ratio:1080/1152;border-radius:var(--radius-sm);overflow:hidden;background:var(--chip);border:0;padding:0;width:100%;cursor:pointer;color:inherit;font:inherit}
.gp-pic img,.gp-pic video{width:100%;height:100%;object-fit:cover;display:block}
.gp-pic[data-pos=upper]>*{object-position:50% 0}.gp-pic[data-pos=lower]>*{object-position:50% 100%}
.gp-pic>.gp-play{position:absolute;left:6px;bottom:6px;background:#000c;color:#fff;border-radius:6px;padding:2px 8px;font-size:12px;font-weight:600}
.gp-pic:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.gp-b{display:flex;flex-direction:column;gap:8px;min-width:0}.gp-b .t{font-weight:600;overflow-wrap:anywhere}
.gp-b .seg button{min-height:36px}
.gp-src:has(video){grid-template-columns:minmax(0,220px) minmax(0,1fr)}
.gp-pc{display:flex;gap:6px 10px;align-items:center;flex-wrap:wrap;padding:5px 0;border-bottom:1px solid var(--line2);font-size:13px}.gp-pc .n{flex:1;min-width:120px}
@media(max-width:500px){.gp-src{grid-template-columns:96px minmax(0,1fr);gap:10px}.gp-src:has(video){grid-template-columns:minmax(0,1fr)}.gp-b .seg{display:flex}.gp-b .seg button{flex:1;padding:6px 4px}}
.pbk{font-size:12px;color:var(--dim)}
.tr-head{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.tr-head .sp{flex:1}
.tr-card{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:var(--sunk);display:flex;flex-direction:column;gap:8px}
.tr-card h4{margin:0;font-size:13px;color:var(--dim);font-weight:600}
.tr-card ul{margin:0;padding-left:18px;font-size:13px;display:flex;flex-direction:column;gap:3px}
.tr-diff{font-family:ui-monospace,Menlo,monospace;font-size:12px;border:1px solid var(--line);border-radius:8px;max-height:340px;overflow:auto;background:var(--field)}
.tr-diff div{padding:1px 8px;white-space:pre-wrap;word-break:break-word}
.tr-diff .add{background:var(--ok-bg);color:var(--ok-ink)}.tr-diff .del{background:var(--bad-bg);color:var(--bad-ink)}
.stt td.tt{max-width:340px}.stt td.tt a{color:var(--txt)}
.stt td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.stt tr.best{background:var(--ok-bg)}
.tr-rise{display:flex;gap:10px;align-items:center;justify-content:space-between;border-bottom:1px solid var(--line2);padding:6px 0;font-size:13px}
.tr-watch{max-height:260px;overflow:auto;display:flex;flex-direction:column;gap:2px;font-size:13px}
.tr-watch>div{display:flex;gap:8px;align-items:center;padding:3px 0;border-bottom:1px solid var(--line2)}
.tr-watch .n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tr-cm td{background:var(--field);font-size:12px}.tr-cm ul{margin:0;padding-left:18px}.tr-cmb{border:0;background:none;color:var(--acc-text);cursor:pointer;font-size:12px;padding:0}
.tr-x{border:0;background:none;color:var(--dim);cursor:pointer;font-size:15px;padding:0 6px}.tr-x:hover{color:var(--bad-ink)}
.ac-card{border:1px solid var(--line);border-radius:var(--radius-lg,14px);background:var(--sunk);padding:12px;display:flex;flex-direction:column;gap:10px}
.ac-top{display:flex;gap:8px 10px;align-items:center;flex-wrap:wrap}
.ac-top .nm{font-weight:650;font-size:15px}.ac-top .sp{flex:1}
.ac-row{display:flex;gap:8px 14px;align-items:center;flex-wrap:wrap;font-size:13px}
.ac-twenty{display:flex;flex-direction:column;gap:8px}
.ac-q{overflow-wrap:anywhere;min-width:0;margin:0;padding-left:18px;font-size:12px;color:var(--dim);display:flex;flex-direction:column;gap:2px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.seg button{border:0;background:var(--field);color:var(--dim);padding:6px 14px;font:inherit;font-weight:600;cursor:pointer}
.seg button.on{background:var(--acc);color:var(--acc-ink)}.seg button:disabled{opacity:.6;cursor:default}
.plat.instagram{background:#833ab4}
.ac-set{border-top:1px solid var(--line);padding-top:10px;display:flex;flex-direction:column;gap:12px}
.adv>summary{cursor:pointer;color:var(--dim);font-size:14px;font-weight:600;padding:4px 0}.adv[open]>summary{margin-bottom:10px}.adv .col{display:flex;flex-direction:column;gap:12px}
details.tr-card>summary{cursor:pointer;font-weight:600}
.fmsg{font-size:13px;min-height:0}.fmsg.warn{color:var(--warn-ink)}.fmsg.bad{color:var(--bad-ink)}
.chips{display:flex;flex-wrap:wrap;gap:5px;align-items:center;background:var(--field);border:1px solid var(--edge);border-radius:8px;padding:5px 6px}
.chips:focus-within{outline:2px solid var(--acc);border-color:transparent}
.chips .c{background:var(--chip);border-radius:6px;padding:1px 4px 1px 8px;font-size:12px;display:inline-flex;gap:4px;align-items:center}
.chips .c button{border:0;background:none;color:var(--dim);cursor:pointer;padding:0 3px;font-size:13px}.chips .c button:hover{color:var(--bad-ink)}
.chips input{border:0;outline:0;background:none;color:var(--txt);font:inherit;flex:1;min-width:90px;padding:3px}
.inl{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.ac-guide{margin:0;padding-left:20px;font-size:13px;display:flex;flex-direction:column;gap:5px}
.ac-guide li::marker{color:var(--dim)}
.codebox{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:var(--field);border:1px solid var(--line);border-radius:8px;padding:8px 10px;white-space:pre-wrap;word-break:break-all;margin:0;user-select:all}
.conn-row{display:flex;gap:8px 12px;align-items:center;flex-wrap:wrap;padding:6px 0;border-bottom:1px solid var(--line2);font-size:13px}
.found-row{display:flex;gap:10px;align-items:center;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--line2);font-size:13px}
@media(max-width:700px){
 #cp{padding:10px}
 .stt thead{display:none}
 .stt,.stt tbody,.stt tr,.stt td{display:block;width:100%}
 .stt tr{border:1px solid var(--line);border-radius:10px;padding:8px;margin-bottom:10px;background:var(--sunk)}
 .stt td{border:0;padding:3px 0;display:flex;gap:8px;align-items:center}
 .stt td.sc-why{display:block;max-width:none}
 .stt td::before{content:attr(data-l);min-width:76px;color:var(--dim);font-size:12px}
 .stt td.u{max-width:none;white-space:normal;word-break:break-all}
 .stt td[data-l=""]::before{display:none}
}
"""

BUTTON = r"""<button class="hbtn" id="gear" type="button">Settings</button>"""

HTML = r"""
<section id="cp" aria-label="Settings">
<nav class="cp-nav" id="cp-nav" aria-label="Settings sections">
<a href="#settings/accounts" data-sec="accounts"><b>Accounts</b><small>Where clips go and how many a day</small></a>
<a href="#settings/streams" data-sec="streams"><b>Streams</b><small>Who Clipper watches</small></a>
<!--viewers-nav--><a href="#settings/vod" data-sec="vod"><b>Past streams</b><small>Clip an old stream or import a TikTok video</small></a>
<a href="#settings/gameplay" data-sec="gameplay"><b>Gameplay</b><small>The videos below the streamer</small></a>
<a href="#settings/look" data-sec="look"><b>Look and sound</b><small>Captions, clip length, loudness</small></a>
<a href="#settings/watermark" data-sec="watermark"><b>Watermark</b><small>Your name on posted clips</small></a>
<details class="cp-adv" id="cp-adv"><summary>Advanced</summary>
<a href="#settings/ai" data-sec="ai"><b>AI</b><small>Connection, titles, what works now</small></a>
<a href="#settings/niches" data-sec="niches"><b>Niches and names</b><small>Topics and correct spellings</small></a>
<a href="#settings/trends" data-sec="trends"><b>Trends</b><small>Tags of the day and what is winning</small></a>
<a href="#settings/help" data-sec="help"><b>Help</b><small>Messages on your phone, problem report</small></a>
</details>
</nav>
<div class="cp-main">
<a class="cp-back" href="#settings">All settings</a>
<section class="csec" id="s-accounts" data-sec="accounts" aria-labelledby="h-accounts"><header class="cs-h"><h2 id="h-accounts">Accounts</h2><p class="cs-d">Where clips go and how many a day<span class="cs-live" id="ac-sum"></span></p></header><div class="cbody">
 <div id="ac-list" style="display:flex;flex-direction:column;gap:12px"></div>
 <details class="tr-card" id="ac-back" hidden><summary>Finish a Google sign-in</summary><form id="ac-back-f" style="display:flex;flex-direction:column;gap:10px" autocomplete="off">
  <div class="help">After you allow it, the Google tab says that it cannot reach the page. That is normal. Copy the whole address of that tab and paste it here within 10 minutes.</div>
  <div class="fld"><label for="ac-back-in">Address of the Google tab</label><div class="csave"><input type="text" inputmode="url" id="ac-back-in" class="cp-in" style="flex:1;min-width:200px" placeholder="http://127.0.0.1:8765/oauth/..." autocapitalize="off" spellcheck="false"><button class="cbtn" type="submit">Finish sign-in</button></div></div>
  <div class="cmsg" id="ac-back-msg" role="status"></div></form></details>
 <details class="tr-card" id="ac-yt"><summary>Add a YouTube channel</summary><div id="ac-yt-body" style="display:flex;flex-direction:column;gap:10px"></div></details>
 <details class="tr-card" id="ac-ig"><summary>Add Instagram accounts</summary><div id="ac-ig-body" style="display:flex;flex-direction:column;gap:10px"></div></details>
</div></section>

<section class="csec" id="s-streams" data-sec="streams" aria-labelledby="h-streams"><header class="cs-h"><h2 id="h-streams">Streams</h2><p class="cs-d">Who Clipper watches<span class="cs-live" id="st-sum"></span></p></header><div class="cbody">
 <div class="sub"><h3>Add a streamer</h3>
 <form id="st-add" class="cgrid" autocomplete="off">
  <div class="fld" style="grid-column:1/-1"><label for="sa-url">Paste a channel link or type a name</label>
   <input type="text" id="sa-url" placeholder="Link from YouTube, Twitch or Kick, or a name" autocapitalize="off" spellcheck="false"></div>
  <details class="adv" style="grid-column:1/-1"><summary>Advanced</summary><div class="cgrid">
  <div class="fld"><label for="sa-name">Name for titles (optional)</label><input type="text" id="sa-name" maxlength="60"></div>
  <div class="fld"><label for="sa-lang">Language they speak</label><select id="sa-lang"><option value="">Clipper listens and decides</option><option value="en">English</option><option value="hi">Hindi or Hinglish</option><option value="other">Another language</option></select>
   <input type="text" id="sa-lang2" maxlength="6" placeholder="Code, for example es" aria-label="Language code" hidden></div>
   <div class="fld"><label for="sa-niche">Niche</label><select id="sa-niche" class="nichesel"><option value="">Automatic</option></select></div>
   <div class="fld"><label for="sa-min">Chat messages in 5 seconds that count as busy</label><input type="number" id="sa-min" min="1" max="1000" placeholder="Automatic"></div>
   <div class="fld"><span class="lab">Priority</span><label class="chk"><input type="checkbox" id="sa-star"> Star: post clips of this streamer first</label></div>
  </div></details>
  <div class="csave" style="grid-column:1/-1"><button type="submit" id="sa-btn">Find streamer</button><span class="cmsg" id="sa-msg" role="status"></span></div>
 </form>
 <div id="sa-found"></div>
 </div>
 <div class="sub"><h3>Chosen by Clipper</h3>
  <label class="sw"><input type="checkbox" role="switch" id="sc-on"><span class="sw-t"></span><span>Let Clipper choose streamers</span></label>
  <div class="help" id="sc-help"></div>
  <details class="adv" id="sc-log" hidden><summary>What changed in the last 30 days</summary><div id="sc-rows"></div></details>
  <details class="adv" id="sc-no" hidden><summary>Checked but not added</summary><div id="sc-nos"></div></details>
 </div>
 <div class="sub"><h3>Your streamers</h3>
 <input class="cp-in" id="st-filter" type="search" placeholder="Search streamers" aria-label="Search streamers">
 <div style="overflow-x:auto"><table class="stt" id="st-tbl"><thead><tr><th>Watch</th><th>Name</th><th>Why</th><th>Site</th><th>Now</th><th class="x">Link</th><th class="x">Language</th><th class="x">Niche</th><th class="x">Star</th><th class="x">Busy chat</th><th></th></tr></thead><tbody id="st-body"></tbody></table></div>
 <div><button class="cbtn sec" id="st-all" type="button" aria-pressed="false">Show links, languages and stars</button></div>
 </div>
</div></section>

<section class="csec" id="s-vod" data-sec="vod" aria-labelledby="h-vod"><header class="cs-h"><h2 id="h-vod">Past streams</h2><p class="cs-d">Clip an old stream or import a TikTok video</p></header><div class="cbody">
 <div class="help" id="vod-na" hidden>Past streams cannot be clipped on this installation.</div>
 <div class="sub"><h3>Clip a past stream</h3>
 <form id="vod-form" class="cgrid" autocomplete="off">
  <div class="fld" style="grid-column:1/-1"><label for="v-url">Link to the video on YouTube, Twitch or Kick</label><input type="text" id="v-url" inputmode="url" autocapitalize="off" spellcheck="false" placeholder="https://www.youtube.com/watch?v=..."></div>
  <div class="fld"><label for="v-name">Streamer name (optional)</label><input type="text" id="v-name" maxlength="60"></div>
  <div class="fld"><label for="v-lang">Language they speak</label><select id="v-lang"><option value="en">English</option><option value="hi">Hindi or Hinglish</option><option value="other">Another language</option></select><input type="text" id="v-lang2" maxlength="6" placeholder="Code, for example es" aria-label="Language code" hidden></div>
  <details class="adv" style="grid-column:1/-1"><summary>Advanced</summary><div class="cgrid">
   <div class="fld"><label for="v-max">Most clips to make</label><input type="number" id="v-max" min="1" max="50" value="10"></div>
   <div class="fld"><label for="v-start">Start at (hours:minutes:seconds)</label><input type="text" id="v-start" placeholder="00:00:00"></div>
   <div class="fld"><label for="v-end">Stop at (hours:minutes:seconds)</label><input type="text" id="v-end" placeholder="End of the video"></div>
   <div class="fld"><label for="v-niche">Niche</label><select id="v-niche" class="nichesel"><option value="">Automatic</option></select></div>
  </div></details>
  <div class="csave" style="grid-column:1/-1"><button type="submit" id="v-btn">Clip this stream</button><span class="cmsg" id="v-msg" role="status"></span></div>
 </form>
 </div>
 <div class="sub"><h3>Import a TikTok video</h3>
 <form id="im-form" class="cgrid" autocomplete="off">
  <div class="fld" style="grid-column:1/-1"><label for="im-url">TikTok link</label><input type="text" id="im-url" inputmode="url" autocapitalize="off" spellcheck="false" placeholder="https://www.tiktok.com/@name/video/..."><div class="help">Up to 3 minutes. It becomes one clip with gameplay below and the creator's name on the video. If that would cut off text or a face, the video fills the screen without gameplay.</div></div>
  <div class="fld" style="grid-column:1/-1"><label class="chk"><input type="checkbox" id="im-perm"> This is my video, or I have permission to use it</label></div>
  <div class="fld" style="grid-column:1/-1"><label class="chk"><input type="checkbox" id="im-post"> Post when ready</label><div class="help">Clipper posts it by itself within the daily limits, also on an account that is on Manual. Without this tick it waits in Up next until you post it.</div></div>
  <div class="fld" id="im-acf" hidden><label for="im-ac">Account</label><select id="im-ac"></select></div>
  <div class="csave" style="grid-column:1/-1"><button type="submit" id="im-btn">Import</button><span class="cmsg" id="im-msg" role="status"></span></div>
 </form></div>
 <div class="sub"><h3>When clips run short</h3>
  <label class="chk"><input type="checkbox" id="v-fill"> Let Clipper cut past streams by itself</label>
  <div class="help">Only for a YouTube account on Auto with fewer than 3 clips ready. At most 2 streams a day from your own list, up to 3 hours and 8 clips of each. Streams that were already clipped live are left out.</div>
  <div class="csave"><button data-save="fill" type="button">Save</button><span class="cmsg" id="m-fill" role="status"></span></div></div>
 <div class="sub"><h3>New videos of your streamers and of big creators</h3>
  <label class="chk"><input type="checkbox" id="v-makers"> Let Clipper cut new videos by itself</label>
  <div class="help">Your own streamers: when a new video on their YouTube channel does well, Clipper makes up to 5 clips of it, one video a day of each. They go out like the clips of their streams. Big creators who do not stream: up to 3 clips of a video, at most 2 videos and 2 posts a day. The first post of a day goes ahead of the usual clips of your streamers, but behind big moments and the next part of a story. The second one only goes out when no clip of a stream is ready. Always with the creator's name and a link to the video. When YouTube takes one down, blocks or refuses it, that account posts no more of them until you start it again.</div>
  <div class="csave"><button data-save="makers" type="button">Save</button><span class="cmsg" id="m-makers" role="status"></span></div>
  <div class="err" id="mk-stop" hidden></div>
  <div class="help" id="mk-quiet" role="status" hidden></div>
  <div id="mk-list"></div>
  <form id="mk-form" class="csave" autocomplete="off"><input type="text" id="mk-add" class="cp-in" style="flex:1;min-width:220px" placeholder="@handle or channel link" aria-label="Add a creator" autocapitalize="off" spellcheck="false"><button type="submit" class="cbtn" id="mk-btn">Add creator</button><span class="cmsg" id="mk-msg" role="status"></span></form></div>
 <div class="sub"><h3>In progress and finished</h3><div id="vod-jobs" style="display:flex;flex-direction:column;gap:8px"></div></div>
</div></section>

<!--viewers--><section class="csec" id="s-gameplay" data-sec="gameplay" aria-labelledby="h-gameplay"><header class="cs-h"><h2 id="h-gameplay">Gameplay</h2><p class="cs-d">The videos below the streamer</p></header><div class="cbody">
 <div class="sub" id="gp-sum" aria-live="polite"><div class="help">Loading...</div></div>
 <div class="sub"><h3>Found by Clipper</h3>
  <label class="sw"><input type="checkbox" role="switch" id="gf-on"><span class="sw-t"></span><span>Let Clipper find gameplay</span></label>
  <div class="help">Clipper adds videos that their owners allow others to use: games from YouTube, and a small reserve of ASMR from free video libraries and YouTube. It takes wide ones first, cuts off their sides and moves the score and power bars into the picture. It names the owner in the description of every clip.</div>
  <div id="gf-now" role="status"></div>
  <div class="help" id="gf-last"></div>
  <div class="fld"><span class="lab">Kinds in your clips</span><div class="help">Switch a kind off and new clips stop using it at once. Clips get games. ASMR comes only when no unused game piece is left. Most clips get Subway Surfers, the others come in between. A piece is deleted when it was used and its clips are posted or rejected.</div><div id="gf-kinds"></div></div>
  <details class="adv" id="gf-new" hidden><summary></summary><div class="gp-col" style="margin-top:8px"></div></details>
  <div class="csave"><button type="button" id="gf-go">Find now</button></div>
  <details class="adv" id="gm-box"><summary>Let Gemini pick the best part (optional)</summary>
   <div class="help" style="margin-top:8px">Google's Gemini watches a public gameplay video before Clipper downloads it, and Clipper takes only the best part. Google gets the link of the video, nothing else. Without a key everything works as before.</div>
   <div class="help" id="gm-now" role="status"></div>
   <div class="help">Create the key at aistudio.google.com in a project without billing, so that it stays free.</div>
   <form id="gm-form" class="csave" autocomplete="off"><input type="password" id="gm-key" class="cp-in" style="flex:1;min-width:220px" aria-label="Gemini API key" placeholder="Paste Gemini API key" autocomplete="new-password" autocapitalize="off" spellcheck="false" data-lpignore="true"><button type="submit" class="cbtn" id="gm-btn">Save key</button><button type="button" class="cbtn dng" id="gm-rm" hidden>Remove key</button></form>
   <div class="cmsg" id="gm-msg" role="status"></div></details>
  <details class="adv" id="px-box"><summary>More ASMR from Pexels (optional)</summary>
   <div class="help" style="margin-top:8px">Clipper takes free ASMR videos from Wikimedia Commons without a key. With a free Pexels key it also looks there for soap cutting, slime, kinetic sand and more.</div>
   <div class="help" id="px-now" role="status"></div>
   <div class="help">Create the key at pexels.com/api. It costs nothing.</div>
   <form id="px-form" class="csave" autocomplete="off"><input type="password" id="px-key" class="cp-in" style="flex:1;min-width:220px" aria-label="Pexels API key" placeholder="Paste Pexels API key" autocomplete="new-password" autocapitalize="off" spellcheck="false" data-lpignore="true"><button type="submit" class="cbtn" id="px-btn">Save key</button><button type="button" class="cbtn dng" id="px-rm" hidden>Remove key</button></form>
   <div class="cmsg" id="px-msg" role="status"></div></details>
 </div>
 <div class="sub"><h3>Add gameplay yourself</h3>
 <form id="gp-form" class="cgrid" autocomplete="off">
  <div class="fld" style="grid-column:1/-1"><label for="gp-links">YouTube links, one per line</label><textarea id="gp-links" rows="3" autocapitalize="off" spellcheck="false" placeholder="https://www.youtube.com/watch?v=..."></textarea><div class="help">Wide videos in 1080p fit best. Their sides are cut off. From 30 seconds to 60 minutes, at least 720p.</div></div>
  <div class="fld"><label for="gp-cat">Category</label><select id="gp-cat"></select></div>
  <div class="fld" style="grid-column:1/-1"><label class="chk"><input type="checkbox" id="gp-perm"> I have permission to use these videos</label><div class="help">Not needed for Creative Commons videos. Clipper checks the licence and asks you if it needs your permission.</div></div>
  <div class="csave" style="grid-column:1/-1"><button type="submit" id="gp-btn">Add videos</button><span class="cmsg" id="gp-msg" role="status"></span></div>
 </form></div>
 <div class="sub" id="gp-jobsub" hidden><h3>Downloads</h3><div id="gp-jobs" class="gp-col"></div></div>
 <div class="sub"><h3>Your videos</h3><div id="gp-list" class="gp-col"></div></div>
 <details class="sub"><summary class="help" style="cursor:pointer">Advanced</summary><div class="gp-col" style="margin-top:10px">
  <div class="fld"><label for="gp-vol">Gameplay sound, compared with the streamer</label><div class="rng"><input type="range" id="gp-vol" min="0" max="50" step="5"><output id="o-gp-vol"></output></div></div>
  <div class="cgrid"><div class="fld"><label for="gf-days">Look for gameplay on</label><select id="gf-days"><option value="daily">Every day</option><option value="tue_fri">Tuesday and Friday</option><option value="wed_sat">Wednesday and Saturday</option></select></div>
  <div class="fld"><label for="gf-at">Start time, server clock</label><input type="time" id="gf-at"></div></div>
  <div class="csave"><button data-save="gameplay" type="button">Save</button><span class="cmsg" id="m-gameplay" role="status"></span></div>
  <div class="fld"><span class="lab">What Clipper searches for</span><div class="help">Empty words bring the original ones back.</div></div>
  <div id="gf-cats" class="gp-col"></div>
  <div class="csave"><button type="button" id="gf-words">Save searches</button><span class="cmsg" id="gf-wmsg" role="status"></span></div>
  <div id="gf-block" class="gp-col"></div></div></details>
</div></section>

<section class="csec" id="s-look" data-sec="look" aria-labelledby="h-look"><header class="cs-h"><h2 id="h-look">Look and sound</h2><p class="cs-d">Captions, clip length, loudness</p></header><div class="cbody">
 <div class="help">Every clip shows the streamer on the top 40% and gameplay on the bottom 60%. When there is no gameplay, the streamer fills the whole height.</div>
 <div class="sub"><h3>Captions</h3><div class="cgrid">
  <div class="fld"><span class="lab">Spoken words</span><label class="chk"><input type="checkbox" id="l-cap"> Show captions</label></div>
  <div class="fld"><label for="l-size">Text size</label><div class="rng"><input type="range" id="l-size" min="36" max="96" step="2"><output id="o-size"></output></div></div>
  <div class="fld"><label for="l-mins">Caption minutes in your ElevenLabs plan (a month)</label><input type="number" id="l-mins" min="0" max="1000000" step="1"><div class="help"><span id="l-used"></span> Clipper tells you when 80% is used. 0 = do not tell me.</div></div>
  </div></div>
 <div class="sub"><h3>Clip length</h3><div class="cgrid">
  <div class="fld"><label for="l-min">Shortest clip (seconds)</label><input type="number" id="l-min" min="3" max="60"></div>
  <div class="fld"><label for="l-max">Longest clip (seconds)</label><input type="number" id="l-max" min="10" max="180"><div class="help" id="l-top"></div></div>
 </div></div>
 <div class="sub"><h3>Loudness</h3><div class="cgrid">
  <div class="fld"><span class="lab">Clip sound</span><label class="chk"><input type="checkbox" id="a-ln"> Same loudness for every clip</label></div>
  </div></div>
 <div class="csave"><button data-save="look">Save</button><span class="cmsg" id="m-look" role="status"></span></div>
</div></section>

<section class="csec" id="s-watermark" data-sec="watermark" aria-labelledby="h-watermark"><header class="cs-h"><h2 id="h-watermark">Watermark</h2><p class="cs-d">Your name on posted clips</p></header><div class="cbody">
 <div class="sub"><h3>Look</h3>
  <div class="wm-grid">
   <div class="wm-ctl">
    <label class="sw"><input type="checkbox" id="wm-on" role="switch"><span class="sw-t"></span><span>Put a watermark on posted clips</span></label>
    <div class="fld"><span class="lab" id="wm-st-l">Style</span>
     <div class="seg" role="radiogroup" aria-labelledby="wm-st-l" id="wm-style"><button type="button" role="radio" data-v="drift">Drifting, recommended</button><button type="button" role="radio" data-v="center">Center</button><button type="button" role="radio" data-v="low">Lower middle</button></div></div>
    <div class="fld"><label for="wm-op">Opacity</label><div class="rng"><input type="range" id="wm-op" min="0.1" max="0.6" step="0.05"><output id="o-wm-op" for="wm-op"></output></div></div>
    <div class="fld"><span class="lab" id="wm-sz-l">Size</span>
     <div class="seg" role="radiogroup" aria-labelledby="wm-sz-l" id="wm-size"><button type="button" role="radio" data-v="small">Small</button><button type="button" role="radio" data-v="medium">Medium</button><button type="button" role="radio" data-v="large">Large</button></div></div>
   </div>
   <div class="wm-prevw"><div class="wm-prev" id="wm-prev" data-style="drift" data-size="medium" aria-hidden="true"><span class="wm-t" id="wm-pt">@yourchannel</span><span class="wm-off">Watermark off</span></div><span class="help">Preview</span></div>
  </div>
  <div class="help">Added when a clip is posted. Your saved clips stay clean.</div>
 </div>
 <div class="sub"><h3>Text per platform</h3>
  <div class="help">Your page names are often different on each platform. Set them here once for all your accounts.</div>
  <div class="cgrid">
   <div class="fld"><label for="wm-yt"><span class="plat youtube">YouTube</span> text</label><input type="text" id="wm-yt" maxlength="40" placeholder="@yourchannel" autocapitalize="off" spellcheck="false"></div>
   <div class="fld"><label for="wm-ig"><span class="plat instagram">Instagram</span> text</label><input type="text" id="wm-ig" maxlength="40" placeholder="@yourpage" autocapitalize="off" spellcheck="false"></div>
   <div class="fld"><label for="wm-text">Default text</label><input type="text" id="wm-text" maxlength="40" placeholder="@yourname" autocapitalize="off" spellcheck="false">
    <div class="help">Used on downloads, and on accounts with no handle.</div></div>
  </div>
  <div class="help">Left empty, each account shows its own name. A text set in Accounts comes first.</div>
 </div>
 <div class="sub"><h3>What each account will show</h3>
  <div class="wm-acs" id="wm-acs"><div class="help">Loading accounts…</div></div>
 </div>
 <div class="csave"><button data-save="watermark">Save</button><span class="cmsg" id="m-watermark" role="status"></span></div>
</div></section>

<section class="csec" id="s-ai" data-sec="ai" aria-labelledby="h-ai"><header class="cs-h"><h2 id="h-ai">AI</h2><p class="cs-d">Connection, titles, what works now</p></header><div class="cbody">
 <div class="sub" id="ai-conn"><h3>Connect the AI</h3>
  <div class="help" id="ai-state">Checking...</div>
  <div class="csave"><button type="button" class="cbtn sec" id="ai-test">Test AI</button><span class="cmsg" id="ai-tmsg" role="status"></span></div>
  <details class="adv" id="ai-more"><summary>Change the connection</summary><div class="col">
  <div class="fld"><span class="lab" id="ai-be-l">How Clipper reaches Claude</span>
   <div class="seg" role="radiogroup" aria-labelledby="ai-be-l" id="ai-backend"><button type="button" role="radio" data-v="auto">Auto</button><button type="button" role="radio" data-v="cli">Claude Code</button><button type="button" role="radio" data-v="api">API key</button></div>
   <div class="help">Auto uses your API key when one is saved, otherwise the Claude Code login on the server.</div></div>
  <div class="fld"><label for="ai-model">Model for the API key</label><select id="ai-model"><option value="claude-opus-5-5">Opus 5.5 (recommended)</option><option value="claude-sonnet-5-5">Sonnet 5.5</option><option value="claude-haiku-5-5">Haiku 5.5</option></select></div>
  <div class="csave"><button data-save="aiconn">Save</button><span class="cmsg" id="m-aiconn" role="status"></span></div>
  <div class="fld"><label for="ai-key">Anthropic API key</label>
   <form id="ai-kform" class="csave" autocomplete="off"><input type="password" id="ai-key" class="cp-in" style="flex:1;min-width:220px" placeholder="Paste key (sk-ant-...)" autocomplete="new-password" autocapitalize="off" spellcheck="false" data-lpignore="true"><button type="submit" class="cbtn" id="ai-kbtn">Save key</button><button type="button" class="cbtn dng" id="ai-krm" hidden>Remove key</button></form>
   <div class="cmsg" id="ai-kmsg" role="status"></div>
   <div class="help">The key is stored on the server and never shown again. You get one at console.anthropic.com. API calls are billed by Anthropic to your key.</div></div>
  </div></details>
 </div>
 <div class="sub"><h3>Picking clips</h3><div class="cgrid">
  <div class="fld"><span class="lab">New games</span><label class="chk"><input type="checkbox" id="i-launch"> The first minutes of a new game are worth a clip</label></div>
  <div class="fld"><label for="i-min">Lowest score to keep (0 to 10). Clips below go to Rejected.</label><input type="number" id="i-min" min="0" max="10" step="0.5"></div>
 </div>
 <div class="csave"><button data-save="ai">Save</button><span class="cmsg" id="m-ai" role="status"></span></div></div>
 <div class="sub"><h3>Titles and descriptions</h3><div class="cgrid">
  <div class="fld"><span class="lab">Mention channels</span><label class="chk"><input type="checkbox" id="i-mention"> Write @handles in descriptions</label></div>
 </div>
 <div class="help">A mention is the streamer's channel and the creator the clip is about. YouTube says a mention does not make a video more likely to be shown to that channel's fans.</div>
 <div class="help" id="i-titles">Title languages: decided after the next trend update.</div>
 <div class="csave"><button data-save="titles">Save</button><span class="cmsg" id="m-titles" role="status"></span></div></div>
 <div class="sub"><h3>Playbook</h3>
 <div class="help">What works right now. Clipper rewrites this text every day and reads the first 3,500 characters before it picks a clip or writes a title. Lines you add or change stay until you delete them.</div>
 <details class="adv"><summary>Read or change the text</summary><div class="col"><div class="fld"><label for="pb-text">Playbook of your main niche</label><textarea id="pb-text" rows="16" spellcheck="false" style="font-family:ui-monospace,Menlo,monospace;font-size:13px"></textarea></div>
 <div class="csave"><button id="pb-save">Save playbook</button><span class="cmsg" id="pb-msg" role="status"></span><span class="pbk" id="pb-info"></span></div></div></details></div>
</div></section>

<section class="csec" id="s-niches" data-sec="niches" aria-labelledby="h-niches"><header class="cs-h"><h2 id="h-niches">Niches and names</h2><p class="cs-d">Topics and correct spellings<span class="cs-live" id="n-sum"></span></p></header><div class="cbody">
 <div class="sub"><h3>Names</h3>
 <div class="help">Correct names of people, shows and games in your main niche. Titles, descriptions and captions use them. Misheard forms are only corrected when the stream is about that name.</div>
 <details><summary class="help" style="cursor:pointer" id="nm-sum">Names</summary><div style="overflow-x:auto"><table class="stt" id="nm-tbl"><thead><tr><th>Name</th><th>Type</th><th>Channel</th><th>Misheard as</th><th>Mention</th><th></th></tr></thead><tbody></tbody></table></div></details>
 <form id="nm-form" class="csave" autocomplete="off"><input type="text" id="nm-name" class="cp-in" style="flex:1;min-width:160px" maxlength="40" placeholder="Correct name" aria-label="Correct name"><select id="nm-kind" class="cp-in" style="width:auto" aria-label="Type"><option value="creator">Person</option><option value="show">Show</option><option value="game">Game</option></select><input type="text" id="nm-spell" class="cp-in" style="flex:2;min-width:200px" placeholder="Other spellings (separate with commas)" aria-label="Other spellings"><input type="text" id="nm-heard" class="cp-in" style="flex:2;min-width:200px" placeholder="Misheard as (separate with commas)" aria-label="Misheard as"><button type="submit" class="cbtn">Save name</button></form>
 <div class="cmsg" id="nm-msg" role="status"></div></div>
 <div class="sub"><h3>All niches</h3>
 <div class="help">Each niche tells Clipper which moments, words and tags fit. Choose one per streamer in Streams.</div>
 <div id="n-list" style="display:flex;flex-direction:column;gap:8px"></div></div>
</div></section>

<section class="csec" id="s-trends" data-sec="trends" aria-labelledby="h-trends"><header class="cs-h"><h2 id="h-trends">Trends</h2><p class="cs-d">Tags of the day and what is winning<span class="cs-live" id="tr-sum"></span></p></header><div class="cbody">
 <div class="sub"><div class="tr-head"><span id="tr-when" class="help">Not loaded yet</span><span class="badge" id="tr-pill">...</span><span class="sp"></span><button class="cbtn sec" id="tr-run" type="button">Update now</button></div>
  <div class="help" id="tr-next"></div><div class="cmsg" id="tr-msg" role="status"></div>
  <div class="fld" id="tr-nichebox" hidden style="max-width:260px"><label for="tr-niche">Niche shown below</label><select id="tr-niche"></select></div>
 </div>
 <div class="tr-card" id="tr-changes"></div>
 <div class="tr-card" id="tr-prop" hidden></div>
 <div class="tr-card" id="tr-tags"><h4>Trending tags today</h4><div class="help" id="tr-tagwhen"></div><div style="overflow-x:auto"><table class="stt" id="tr-tagtbl"><thead><tr><th>Tag</th><th>Why</th><th>Where it is used</th><th></th></tr></thead><tbody></tbody></table></div><div><button class="cbtn sec" id="tr-tagmore" type="button" hidden></button></div>
  <div class="help">A clip gets up to 5 hashtags, at most two of them from this list, and only tags that are true for it. "Always use" adds a tag to every clip it is true for, also when it does not trend.</div>
  <form id="tr-tagform" class="csave" autocomplete="off"><input type="text" id="tr-tag" class="cp-in" style="flex:1;min-width:160px" maxlength="40" placeholder="Another tag" aria-label="Another tag"><button type="submit" class="cbtn sec" value="always">Always use</button><button type="submit" class="cbtn sec" value="block">Block</button><span class="cmsg" id="tr-tagmsg" role="status"></span></form></div>
 <div class="tr-card"><h4>Our channel</h4><div style="overflow-x:auto"><table class="stt" id="tr-own"><thead><tr><th>Short</th><th>Views</th><th>Age</th><th>What we chose</th></tr></thead><tbody></tbody></table></div><div class="help" id="tr-stats"></div></div>
 <div class="tr-card"><h4>Winning right now</h4><div style="overflow-x:auto"><table class="stt" id="tr-win"><thead><tr><th>Short</th><th>Views</th><th>Against usual</th><th>Views an hour</th><th>Length</th><th>Age</th><th>Channel</th></tr></thead><tbody></tbody></table></div><div><button class="cbtn sec" id="tr-more" hidden></button></div></div>
 <div class="tr-card"><h4>Popular streams to clip</h4><div class="help">Long videos and streams that grow fast this week. "Clip this" adds one to Past streams.</div><div style="overflow-x:auto"><table class="stt" id="tr-hot"><thead><tr><th>Video</th><th>Views</th><th>Views an hour</th><th>Length</th><th>Age</th><th>Channel</th><th></th></tr></thead><tbody></tbody></table></div></div>
 <div class="tr-card"><h4>Rising streamers</h4><div id="tr-rise"></div><div class="help">Only add streamers who allow clips.</div></div>
 <div class="tr-card"><h4>Rising creators</h4><div class="help">Small channels (under 100K subscribers) with a Short at 5x or more of their usual views.</div><div id="tr-creators"></div></div>
 <div class="tr-card" id="tr-igcard"><h4>Our Instagram</h4><div class="cmsg warn" id="tr-ighint"></div><div style="overflow-x:auto"><table class="stt" id="tr-ig-tbl"><thead><tr><th>Post</th><th>Likes</th><th>Comments</th><th>Views</th><th>Reach</th><th>Shares</th><th>Saves</th><th>Avg watch</th><th>What we chose</th></tr></thead><tbody></tbody></table></div></div>
 <details class="adv"><summary>Advanced</summary><div class="col">
 <div class="tr-card"><h4>Daily update</h4><div class="cgrid">
  <div class="fld"><span class="lab">Every day</span><label class="chk"><input type="checkbox" id="tr-on"> Look for trends</label></div>
  <div class="fld"><label for="tr-at">Time</label><input type="time" id="tr-at" class="cp-in"></div>
  <div class="fld"><label for="tr-mode">New playbook</label><select id="tr-mode"><option value="auto">Use it at once</option><option value="review">Ask me first</option></select></div>
 </div></div>
 <div class="tr-card" id="tr-research"><h4>YouTube searches</h4>
  <div class="bar"><i id="tr-qbar" style="width:0"></i></div>
  <div class="help" id="tr-qtxt"></div>
  <div class="cgrid">
   <div class="fld"><label for="tr-budget">Daily limit in YouTube units (10,000 are free)</label><input type="number" id="tr-budget" min="200" max="9500" step="100"></div>
   <div class="fld"><label for="tr-planner">Who chooses the searches</label><select id="tr-planner"><option value="ai">Claude, new every day</option><option value="seeds">The fixed list of the niche</option></select></div>
   <div class="fld"><label for="tr-maxq">Searches per niche per day</label><input type="number" id="tr-maxq" min="4" max="30" step="1"></div>
  </div>
  <div class="help" id="tr-queries"></div>
 </div>
 <div class="tr-card"><h4>Channels Clipper learns from</h4>
  <div class="help" id="tr-src"></div>
  <details><summary class="help" style="cursor:pointer" id="tr-wsum">Channels</summary><div class="tr-watch" id="tr-wlist"></div></details>
  <form id="tr-wform" class="csave" autocomplete="off"><input type="text" id="tr-wadd" class="cp-in" style="flex:1;min-width:220px" placeholder="@handle, channel link, or a Short link" autocapitalize="off" spellcheck="false"><label class="chk"><input type="checkbox" id="tr-wset"> Trendsetter</label><button type="submit" class="cbtn" id="tr-wbtn">Add channel</button></form>
  <div class="help">Trendsetters, such as MrBeast, post finished videos. Clipper learns how their hits are built and cuts their new videos (Settings, Past streams). It also finds up to 5 more for your viewers by itself.</div>
  <div class="help" id="tr-api"></div>
  <details id="tr-keyhelp"><summary class="help" style="cursor:pointer">How to get a YouTube API key (free, 2 minutes)</summary>
   <ol class="ac-guide" style="margin-top:6px"><li>Create the key in a <b>SEPARATE Google Cloud project</b> (not the one you upload with), so research never uses your upload quota.</li>
   <li>APIs &amp; Services &gt; Library: enable <b>YouTube Data API v3</b>.</li>
   <li>APIs &amp; Services &gt; Credentials &gt; Create credentials &gt; <b>API key</b>.</li>
   <li>Edit the key and restrict it: API restrictions &gt; YouTube Data API v3 only.</li>
   <li>Paste it in the box below. It is stored on the server and never shown again.</li></ol></details>
  <form id="tr-kform" class="csave" autocomplete="off"><input type="password" id="tr-key" class="cp-in" style="flex:1;min-width:220px" placeholder="Paste API key (AIza...)" autocomplete="new-password" autocapitalize="off" spellcheck="false" data-lpignore="true"><button type="submit" class="cbtn" id="tr-kbtn">Save key</button><button type="button" class="cbtn dng" id="tr-krm" hidden>Remove key</button></form>
  <div class="cmsg" id="tr-kmsg" role="status"></div>
  <div class="help" id="tr-ig"></div>
 </div>
 </div></details>
</div></section>

<section class="csec" id="s-help" data-sec="help" aria-labelledby="h-help"><header class="cs-h"><h2 id="h-help">Help</h2><p class="cs-d">Messages on your phone, problem report and export</p></header><div class="cbody">
 <div class="sub" id="ph"><h3>Messages on your phone</h3>
  <div class="help">Clipper writes to you when it needs you: a sign-in, a full disk, a fresh clip to check, a day without posts, or a change it made by itself: at most <span id="ph-n">5</span> a day. When the posts of the day are used up, it also asks about each big moment at once, and about the other clips at most every 2 hours.</div>
  <div class="csave" id="ph-off"><button class="cbtn" id="ph-on" type="button">Turn on messages</button></div>
  <div id="ph-box" hidden style="display:flex;flex-direction:column;gap:12px">
   <ol class="ac-guide" style="margin:0"><li>Install the free app <b>ntfy</b> from the App Store or Google Play.</li>
    <li id="ph-tap" hidden>Tap <a id="ph-open" href="#settings/help">Add Clipper in ntfy</a>. The app opens and subscribes by itself.</li>
    <li class="ph-hand">In the app press +, choose “Use another server” and enter the server address below.</li>
    <li class="ph-hand">Enter the topic below and press Subscribe.</li>
    <li>Press “Send a test” here.</li></ol>
   <div class="help ph-hand">On an Android phone it is easier: open this page there, and one tap does steps 2 and 3.</div>
   <div class="fld"><label for="ph-url">Server address</label><div class="csave"><input type="url" id="ph-url" class="cp-in" style="flex:1;min-width:200px" autocapitalize="off" spellcheck="false"><button class="cbtn sec" type="button" data-ph="url">Copy address</button><button class="cbtn sec" id="ph-save" type="button" hidden>Save address</button></div></div>
   <div class="fld"><label for="ph-topic">Topic</label><div class="csave"><input type="text" id="ph-topic" class="cp-in" style="flex:1;min-width:200px" readonly><button class="cbtn sec" type="button" data-ph="topic">Copy topic</button></div><div class="help">Keep it to yourself: whoever knows it can read these messages.</div></div>
   <div class="fld"><label for="ph-from">Your night</label><div class="csave"><input type="time" id="ph-from" class="cp-in"><span>to</span><input type="time" id="ph-to" class="cp-in" aria-label="End of your night"></div><div class="help">In these hours only big moments and problems reach you.</div></div>
   <div class="help">Your own server reaches the phone only at home in the same network, and an iPhone often late. To get messages at once and everywhere, enter https://ntfy.sh as the server address here and in the app. They then pass through that public server.</div>
   <div class="csave"><button class="cbtn" id="ph-test" type="button">Send a test</button><button class="cbtn sec" id="ph-stop" type="button">Turn off messages</button></div></div>
  <div class="cmsg" id="ph-msg" role="status"></div></div>
 <div class="sub"><h3>Something is wrong</h3><div class="help">The report holds the state of Clipper and its last messages, without passwords and keys. Send it to whoever helps you.</div>
  <div class="csave"><button class="cbtn" id="ac-diag" type="button">Copy problem report</button><span class="cmsg" id="ac-diag-msg" role="status"></span></div></div>
 <div class="sub"><h3>Export</h3><div class="help">Copies every waiting clip and its text into a folder on the server.</div>
  <div class="csave"><button class="cbtn sec" id="ex" type="button">Export waiting clips</button><span class="cmsg" id="ex-msg" role="status"></span></div></div>
 <div class="sub"><h3>Your sign-ins</h3><div class="help" id="ac-store"></div></div>
 <div class="tr-card" id="ac-old" hidden><h4>Old sign-in files</h4><div id="ac-old-body" style="display:flex;flex-direction:column;gap:8px"></div></div>
</div></section>
</div>
</section>
"""

JS = r"""
(()=>{
const $=s=>document.querySelector(s), esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const j=async(p,o)=>{const r=await fetch(p,o);let d={};try{d=await r.json()}catch(e){}if(!r.ok||d.ok===false)throw new Error(d.error||("HTTP "+r.status));return d};
const post=(p,b)=>j(p,{method:"POST",headers:{"X-Review":"1","Content-Type":"application/json"},body:JSON.stringify(b||{})});
// The one way to answer a button: the text stands beside it, and also in the toast when that place is not on the screen.
const seen=e=>{const r=e.getBoundingClientRect(),y=[r.top+2,r.bottom-2];return r.width>0&&y.every(v=>e.contains(document.elementFromPoint(r.left+Math.min(8,r.width/2),v)))};
const msg=(id,t,k)=>{const e=typeof id==="string"?$(id):id;if(!e)return;e.textContent=t||"";e.className="cmsg "+(k||"");if(!t)return;
 const far=()=>{if(e.isConnected&&e.textContent===t&&!seen(e)){toast(t,k==="bad");return true}};
 requestAnimationFrame(()=>{if(!far())setTimeout(far,700)})};      // again later: the list above it may have grown
let S=null,AC=null,AI=null,aiBackend="auto",streams=[],watcher={},vodTimer=null,liveTimer=null,opened=false,vodOk=true,pbText="";
const val=(id)=>$(id).value, num=(id)=>{const v=val(id).trim();return v===""?null:Number(v)};

function show(on){document.body.classList.toggle("cp",on);const tab=$("#tabs .on");if(tab)on?tab.removeAttribute("aria-current"):tab.setAttribute("aria-current","page");$("#gear").textContent=on?"Close settings":"Settings";
 if(on){if(!opened){opened=true}loadAll();startTimers()}else{stopTimers()}}
function stopTimers(){clearTimeout(trTimer);clearTimeout(vodTimer);clearTimeout(gpTimer);clearInterval(liveTimer);vodTimer=liveTimer=null}
function startTimers(){stopTimers();liveTimer=setInterval(()=>{if(!document.body.classList.contains("cp"))return;loadStreams(true).catch(()=>{});loadAccounts().catch(()=>{})},15000);loadVod();loadGp()}
$("#gear").onclick=()=>{if(document.body.classList.contains("cp")){history.replaceState(null,"","#"+(typeof cur!=="undefined"?cur:"pending"));show(false)}else{location.hash=PHONE.matches?"settings":"settings/"+curSec}};
const PHONE=matchMedia("(max-width:899px)"),SECS=["accounts","streams","viewers","results","vod","gameplay","look","watermark","ai","niches","trends","help"],SEC_ALIAS={past:"vod","past-streams":"vod",posting:"accounts",post:"accounts",sound:"look",sound_and_edits:"look",edits:"look"};
let curSec="accounts";
function selectSec(id){if(!SECS.includes(id))id="accounts";curSec=id;
 document.querySelectorAll("#cp .csec").forEach(x=>x.classList.toggle("on",x.dataset.sec===id));
 document.querySelectorAll("#cp-nav a").forEach(a=>{const on=a.dataset.sec===id;a.classList.toggle("on",on);if(on)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});
 if($("#cp-adv").querySelector("a.on"))$("#cp-adv").open=true;
 return id}
function route(){const h=location.hash;
 if(h==="#accounts"||h.startsWith("#accounts?")){const q=new URLSearchParams(h.split("?")[1]||"");
  history.replaceState(null,"","#settings/accounts");
  if(!document.body.classList.contains("cp"))show(true);
  $("#cp").classList.remove("menu");selectSec("accounts");
  loadAccounts().then(()=>{
   if(q.get("connected")){const a=((AC||{}).accounts||[]).find(x=>x.id===q.get("connected"));toast("Connected: "+(a?a.name:q.get("connected")))}
   const ru=acById(q.get("rules"));if(ru){(twentyBtn(ru)?acTwenty:acOpen).add(ru.id);renderAccounts();document.querySelector(`.ac-card[data-id="${CSS.escape(ru.id)}"]`).scrollIntoView({block:"start"});return}
   if(q.get("error"))toast(q.get("error"),true);
   $("#s-accounts").scrollIntoView({behavior:"smooth",block:"start"})}).catch(e=>toast(e.message,true));return}
 const m=/^#settings(?:\/([\w-]+))?\/?$/.exec(h);
 if(!m){show(false);return}
 let id=m[1]||"accounts";id=SEC_ALIAS[id]||id;if(!SECS.includes(id))id="accounts";
 const was=document.body.classList.contains("cp"),prev=curSec;
 if(!was)show(true);
 const menu=!m[1]&&PHONE.matches;$("#cp").classList.toggle("menu",menu);
 if(menu){window.scrollTo(0,0);return}
 selectSec(id);
 if(h!=="#settings/"+id)history.replaceState(null,"","#settings/"+id);
 if(was&&id!==prev)window.scrollTo(0,0)}
window.addEventListener("hashchange",route);

async function loadAll(){await loadNiches().catch(e=>toast(e.message,true));await Promise.all([loadAccounts(),loadSettings(),loadAi(),loadStreams(),loadPlaybook(),loadTrends(),loadPhone()].map(p=>p.catch(e=>toast(e.message,true))))}

// ---------- settings sections
function fillSettings(){
 const s=S.settings;
 $("#l-cap").checked=!!s.captions.enabled;$("#l-size").value=s.captions.font_size;$("#l-mins").value=s.captions.minutes_a_month||0;$("#l-used").textContent=(S.minutes||{}).used+" minutes used this month."; $("#a-ln").checked=!!s.audio.loudnorm;$("#l-min").value=s.clip.min_seconds;$("#l-max").value=s.clip.max_seconds;$("#l-top").textContent=S.longest?`${S.longest.niche}: never longer than ${S.longest.seconds} seconds, also when the number here is higher.`:"";
 $("#gp-vol").value=Math.round(s.gameplay.volume*100);$("#o-gp-vol").textContent=val("#gp-vol")+"%";$("#gf-days").value=s.gameplay.find_days;$("#gf-at").value=s.gameplay.find_at;
 $("#i-launch").checked=!!s.ai.launch_mode;$("#i-min").value=s.ai.min_score;
 $("#i-mention").checked=s.youtube.mention_channels!==false;$("#v-fill").checked=s.youtube.fill_from_past!==false;$("#v-makers").checked=s.youtube.big_creators!==false;
 aiBackend=["auto","cli","api"].includes(s.ai.backend)?s.ai.backend:"auto";setSeg("#ai-backend",aiBackend);
 {const m=$("#ai-model"),want=s.ai.api_model||"claude-opus-5-5";if(![...m.options].some(o=>o.value===want)){const o=document.createElement("option");o.value=want;o.textContent=want;m.append(o)}m.value=want}
 sliders();fillWatermark();
}
const WM_DEF={enabled:false,text:"",style:"drift",opacity:0.25,size:"medium"};
let wmStyle="drift",wmSize="medium";
function setSeg(id,v){document.querySelectorAll(id+" button").forEach(b=>{const on=b.dataset.v===v;b.classList.toggle("on",on);b.setAttribute("aria-checked",on?"true":"false");b.tabIndex=on?0:-1})}
function wmPreview(){const p=$("#wm-prev");if(!p)return;p.dataset.style=wmStyle;p.dataset.size=wmSize;p.classList.toggle("off",!$("#wm-on").checked);
 const t=val("#wm-yt").trim()||val("#wm-ig").trim()||val("#wm-text").trim();$("#wm-pt").textContent=t||"@yourchannel";wmAccts();$("#wm-pt").style.opacity=String(Number(val("#wm-op")));
 $("#o-wm-op").textContent=Math.round(Number(val("#wm-op"))*100)+"%";setSeg("#wm-style",wmStyle);setSeg("#wm-size",wmSize)}
function fillWatermark(){const w=Object.assign({},WM_DEF,(S&&S.settings&&S.settings.watermark)||{});
 $("#wm-on").checked=!!w.enabled;$("#wm-text").value=w.text||"";$("#wm-yt").value=w.youtube_text||"";$("#wm-ig").value=w.instagram_text||"";wmStyle=["drift","center","low"].includes(w.style)?w.style:"drift";wmSize=["small","medium","large"].includes(w.size)?w.size:"medium";
 const o=Number(w.opacity);$("#wm-op").value=Number.isFinite(o)?Math.min(0.6,Math.max(0.1,o)):0.25;
 wmPreview()}
["#wm-on","#wm-text","#wm-op","#wm-yt","#wm-ig"].forEach(i=>$(i).addEventListener("input",wmPreview));
function wmEff(a){const w=a.watermark||{};if(w.enabled===false)return null;
 const h=String(a.handle||"").trim(),hd=h&&!h.startsWith("@")?"@"+h:h,pl=a.platform==="youtube"?val("#wm-yt"):a.platform==="instagram"?val("#wm-ig"):"";
 for(const [t,src] of [[w.text,"text of this account"],[pl,"text above"],[hd,"account handle"],[val("#wm-text"),"default text"],[a.name,"account name"]]){const x=String(t||"").trim().replace(/\s+/g," ");if(x)return [x.slice(0,40),src]}return ["","nothing set"]}
function wmAccts(){const box=$("#wm-acs");if(!box)return;const accs=(typeof AC!=="undefined"&&AC&&AC.accounts)||[];box.replaceChildren();
 if(!accs.length){box.append(el("div",{class:"help",text:"No accounts yet."}));return}
 const on=$("#wm-on").checked;
 for(const a of accs){const e=wmEff(a),row=el("div",{class:"wm-ac"+(e?"":" off")});
  row.append(el("span",{class:"plat "+a.platform,text:a.platform==="youtube"?"YouTube":a.platform==="instagram"?"Instagram":a.platform}),
   el("span",{class:"nm",text:a.name||a.id}),
   el("span",{class:"wt",text:!e?"Watermark off for this account":(e[0]||"(no text)")}),
   el("span",{class:"src",text:!e?"":(on?"":"switched off above, ")+"from: "+e[1]}));
  box.append(row)}}
for(const [id,set] of [["#wm-style",v=>{wmStyle=v}],["#wm-size",v=>{wmSize=v}]]){
 $(id).addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;set(b.dataset.v);wmPreview()});
 $(id).addEventListener("keydown",e=>{if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))return;const bs=[...$(id).querySelectorAll("button")],i=bs.indexOf(document.activeElement);if(i<0)return;e.preventDefault();
  const n=bs[(i+(e.key==="ArrowLeft"||e.key==="ArrowUp"?-1:1)+bs.length)%bs.length];set(n.dataset.v);wmPreview();n.focus()})}
function sliders(){$("#o-size").textContent=$("#l-size").value+" px"}
$("#l-size").addEventListener("input",sliders);
async function loadSettings(){const d=await j("/api/settings");S=d;watcher=d.watcher||{};fillSettings()}
const payloads={
 look:()=>({clip:{min_seconds:num("#l-min"),max_seconds:num("#l-max")},captions:{enabled:$("#l-cap").checked,font_size:Number(val("#l-size")),minutes_a_month:num("#l-mins")||0},audio:{loudnorm:$("#a-ln").checked}}),
 gameplay:()=>({gameplay:{volume:Number(val("#gp-vol"))/100,find_days:val("#gf-days"),...(val("#gf-at")?{find_at:val("#gf-at")}:{})}}),
 ai:()=>({ai:{launch_mode:$("#i-launch").checked,min_score:num("#i-min")}}),
 fill:()=>({youtube:{fill_from_past:$("#v-fill").checked}}),
 makers:()=>({youtube:{big_creators:$("#v-makers").checked}}),
 titles:()=>({youtube:{mention_channels:$("#i-mention").checked}}),
 aiconn:()=>({ai:{backend:aiBackend,api_model:val("#ai-model")}}),
 watermark:()=>({watermark:{enabled:$("#wm-on").checked,text:val("#wm-text").trim(),youtube_text:val("#wm-yt").trim(),instagram_text:val("#wm-ig").trim(),style:wmStyle,opacity:Math.round(Number(val("#wm-op"))*100)/100,size:wmSize}})};
document.querySelectorAll("#cp button[data-save]").forEach(b=>b.onclick=async()=>{
 const k=b.dataset.save;b.disabled=true;msg("#m-"+k,"Saving...");
 try{const r=await post("/api/settings",payloads[k]());msg("#m-"+k,r.message+((r.notes||[]).length?" ("+r.notes.join("; ")+")":""),r.restart_needed&&r.restart_needed.length?"warn":"ok");await loadSettings();if(k==="niche")await loadNiches();if(k==="aiconn")await loadAi()}
 catch(e){msg("#m-"+k,e.message,"bad")}finally{b.disabled=false}});

// ---------- AI connection (write-only key, backend, model, test)
async function loadAi(){const d=await j("/api/ai");AI=d;renderAi()}
function renderAi(){const d=AI;if(!d)return;
 const where=d.backend==="api"?"Anthropic API ("+d.api_model+")":d.backend==="cli"?"Claude Code on the server":"nothing yet";
 let t="Using: "+where+". ";
 t+=d.key_stored?"An API key is saved.":d.key_from_env?"A key is set on the server.":"No API key saved.";
 if(d.backend_setting!=="api")t+=d.cli_found?" Claude Code was found.":" Claude Code was not found.";
 if(!d.ready){$("#ai-more").open=true;t+=" Not ready: "+(d.backend==="none"?"add an API key below, or install Claude Code and sign in on the server.":d.backend==="api"?"paste an API key below.":"install Claude Code and sign in on the server, or switch to API key.")}
 $("#ai-state").textContent=t;
 $("#ai-krm").hidden=!d.key_stored;$("#ai-key").placeholder=d.key_stored?"Paste a new key to replace it":"Paste key (sk-ant-...)"}
$("#ai-backend").addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;aiBackend=b.dataset.v;setSeg("#ai-backend",aiBackend)});
$("#ai-backend").addEventListener("keydown",e=>{if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))return;const bs=[...$("#ai-backend").querySelectorAll("button")],i=bs.indexOf(document.activeElement);if(i<0)return;e.preventDefault();
 const n=bs[(i+(e.key==="ArrowLeft"||e.key==="ArrowUp"?-1:1)+bs.length)%bs.length];aiBackend=n.dataset.v;setSeg("#ai-backend",aiBackend);n.focus()});
$("#ai-kform").onsubmit=async e=>{e.preventDefault();const b=$("#ai-kbtn"),v=val("#ai-key").trim();if(!v){msg("#ai-kmsg","Paste the key first.","bad");return}
 b.disabled=true;msg("#ai-kmsg","Saving...");
 try{await post("/api/keys/anthropic",{value:v});$("#ai-key").value="";msg("#ai-kmsg","Saved. The key is stored and will not be shown again.","ok");await loadAi()}catch(err){msg("#ai-kmsg",err.message,"bad")}finally{b.disabled=false}};
$("#ai-krm").onclick=async()=>{if(!confirm("Remove the stored Anthropic API key?"))return;
 try{await post("/api/keys/anthropic/remove",{});msg("#ai-kmsg","Removed.","ok");await loadAi()}catch(err){msg("#ai-kmsg",err.message,"bad")}};
$("#ai-test").onclick=async()=>{const b=$("#ai-test");b.disabled=true;msg("#ai-tmsg","Saving your choices and asking Claude (about 10 seconds)...");
 try{await post("/api/settings",payloads.aiconn());await loadSettings();await loadAi();const r=await post("/api/ai/test",{});msg("#ai-tmsg","It works: "+(r.backend==="api"?"Anthropic API, "+r.model:"Claude Code, "+r.model),"ok")}
 catch(err){msg("#ai-tmsg",err.message,"bad")}finally{b.disabled=false}};

// ---------- streams
const PL={twitch:"Twitch",youtube:"YouTube",kick:"Kick"};
function langSel(v){const o=["en","hi"];if(v&&!o.includes(v))o.push(v);return `<select class="sl" aria-label="Language">${o.map(x=>`<option value="${esc(x)}"${x===v?" selected":""}>${esc({en:"English",hi:"Hindi or Hinglish"}[x]||x)}</option>`).join("")}<option value="__other">Another language</option></select>`}
let NICHES=[];
function nicheSel(v){const o=NICHES.map(p=>`<option value="${esc(p.id)}"${p.id===v?" selected":""}>${esc(p.name)}</option>`);
 if(v&&!NICHES.some(p=>p.id===v))o.push(`<option value="${esc(v)}" selected>${esc(v)} (missing)</option>`);
 return `<select class="sx" aria-label="Niche"><option value=""${v?"":" selected"}>Automatic</option>${o.join("")}</select>`}
function rowHtml(s){
 const live=s.live===true?`<span class="dot on"></span>Live${s.title||s.game?`<span class="live-t" title="${esc(s.title)}">${esc(s.title||s.game)}</span>`:""}`:(watcher.running&&s.enabled?`<span class="dot"></span>Not live`:`<span class="dot"></span><span class="help">${s.enabled?"Clipper has stopped":"Not watched"}</span>`);
 return `<tr data-key="${esc(s.key)}" class="${s.enabled?"":"off"}">
 <td data-l="Watch"><input type="checkbox" class="se"${s.enabled?" checked":""} aria-label="Watch ${esc(s.name||s.handle||s.url)}"></td>
 <td data-l="Name"><input type="text" class="sn" maxlength="60" value="${esc(s.name||"")}" placeholder="${esc(s.handle||"")}" aria-label="Name"></td>
 ${s.off_why&&!s.enabled||s.note||s.auto?`<td class="sc-why" data-l="">${s.off_why&&!s.enabled?`<b>Switched off by Clipper.</b> ${esc(s.off_why)} <button class="cbtn sec" data-a="on" type="button">Turn back on</button>`:esc(s.note||"Chosen by Clipper. "+s.why)}</td>`:`<td class="sc-why" data-l="">Added by you.</td>`}
 <td data-l="Site"><span class="plat ${esc(s.platform)}">${esc(PL[s.platform]||s.platform)}</span></td>
 <td data-l="Now">${live}</td>
 <td class="u x" data-l="Link" title="${esc(s.url)}"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url.replace(/^https?:\/\/(www\.)?/,""))}</a></td>
 <td class="x" data-l="Language">${langSel(s.lang||"en")}</td>
 <td class="x" data-l="Niche">${nicheSel(s.niche||"")}</td>
 <td class="x" data-l="Star"><input type="checkbox" class="ss"${s.star?" checked":""} aria-label="Star: post clips of this streamer first"></td>
 <td class="x" data-l="Busy chat"><input type="number" class="sm" min="1" max="1000" value="${s.min_messages??""}" placeholder="Automatic" aria-label="Chat messages in 5 seconds that count as busy"></td>
 <td data-l=""><button class="cbtn" data-a="save" disabled>Save</button> <button class="cbtn dng" data-a="del">Remove</button></td></tr>`}
const turning=new Set();
function renderStreams(){
 const f=($("#st-filter").value||"").toLowerCase().trim(),B=$("#st-body"),act=document.activeElement,at=act?.closest?.("#st-body tr"),old=new Map([...B.rows].map(r=>[r.dataset.key,r])),T=document.createElement("tbody");
 // a row with changes that are not saved stays, whatever the filter says. It keeps its fields until then, like one with the cursor in it; all the rest shows at once what the server says
 const rows=streams.filter(s=>!f||old.get(s.key)?.classList.contains("dirty")||(s.name+" "+s.url+" "+s.key).toLowerCase().includes(f));
 const want=rows.map(s=>{const o=old.get(s.key),h=rowHtml(s);if(o&&o.h===h)return o;T.innerHTML=h;const n=T.rows[0];n.h=h;
  if(!o||!o.classList.contains("dirty")&&!(o===at&&act.matches("select,[type=text],[type=number]")))return n;
  for(const q of ["[data-l=Watch]","[data-l=Now]",".sc-why"])o.querySelector(q).replaceWith(n.querySelector(q));o.classList.toggle("off",!s.enabled);return o});
 if(!want.length){T.innerHTML=`<tr><td colspan="11" class="help">${f?"No streamer matches.":"No streamers yet. Add the first one above."}</td></tr>`;want.push(T.rows[0])}
 for(const r of old.values())if(!want.includes(r))r.remove();
 want.forEach((r,i)=>{if(B.rows[i]!==r)B.insertBefore(r,B.rows[i]||null)});
 for(const r of want)if(turning.has(r.dataset.key))r.querySelector(".se").disabled=true;
 if(at&&!B.contains(act)){const r=want.find(r=>r.dataset.key===at.dataset.key);if(r)(act.dataset.a&&r.querySelector(`[data-a=${act.dataset.a}]:enabled`)||r.querySelector(".se")).focus({preventScroll:true})}
 const on=streams.filter(s=>s.enabled).length,live=streams.filter(s=>s.live===true).length;
 $("#st-sum").textContent=`${on} of ${streams.length} watched${watcher.running?`, ${live} live now`:""}`}
function gotStreams(d){streams=d.streams;watcher=d.watcher||watcher;renderScout(d.scout);renderStreams()}
function renderScout(c){if(!c)return;$("#sc-on").checked=c.auto;
 $("#sc-help").textContent=`${c.on} of ${c.max} places are taken. `+(!c.auto?"Off: only you change the list. Clipper still listens once to a streamer you add, to find out the language.":!c.ready?"Clipper needs a YouTube key to look for streamers. Save one under Settings, Trends.":`Clipper looks once a day and fills free places. After the first selection it makes at most 2 changes a week. Streamers you added are never deleted. Starred ones are never touched.`);
 const line=(b,t)=>`<div class="conn-row"><b>${esc(b)}</b><span>${esc(t)}</span></div>`,verb={added:"Added",removed:"Removed",off:"Switched off"};
 $("#sc-log").hidden=!c.log.length;$("#sc-rows").innerHTML=c.log.map(x=>line(x.name,`${verb[x.kind]} on ${new Date(x.at*1000).toLocaleDateString([],{day:"numeric",month:"short"})}. ${x.why}`)).join("");
 $("#sc-no").hidden=!c.no.length;$("#sc-nos").innerHTML=c.no.map(x=>line(x.name,x.why)).join("")}
$("#sc-on").onchange=async e=>{const on=e.target.checked;try{await post("/api/settings",{settings:{scout:{enabled:on}}});toast(on?"Clipper chooses streamers":"Only you change the list");gotStreams(await j("/api/streams"))}catch(err){e.target.checked=!on;toast(err.message,true)}};
async function loadStreams(quiet){gotStreams(await j("/api/streams"))}
$("#st-all").onclick=e=>{const on=$("#st-tbl").classList.toggle("all");e.target.textContent=on?"Show less":"Show links, languages and stars";e.target.setAttribute("aria-pressed",on)};
$("#st-filter").addEventListener("input",renderStreams);
function langPick(selId,inId){const s=$(selId),i=$(inId);s.onchange=()=>{i.hidden=s.value!=="other";if(!i.hidden)i.focus()}}
langPick("#sa-lang","#sa-lang2");langPick("#v-lang","#v-lang2");
const langVal=(selId,inId)=>{const v=val(selId);return v==="other"?val(inId).trim().toLowerCase():v};
let found=[];
$("#st-add").onsubmit=async e=>{e.preventDefault();const b=$("#sa-btn");b.disabled=true;$("#sa-found").innerHTML="";msg("#sa-msg","Looking...");
 try{found=(await post("/api/streams",{action:"find",text:val("#sa-url")})).found;msg("#sa-msg",found.length?"":"No channel found. Paste the link of the channel instead.","warn");
  $("#sa-found").innerHTML=found.map((c,i)=>`<div class="found-row"><div><b>${esc(c.name)}</b> <span class="help">${esc([c.handle&&c.handle!==c.name?"@"+c.handle:"",c.fans==null?"":Intl.NumberFormat("en",{notation:"compact"}).format(c.fans)+" subscribers"].filter(Boolean).join(", "))}</span>${c.note?`<div class="help">${esc(c.note)}</div>`:""}</div>${c.watched?`<span class="help">Already in your list</span>`:`<button class="cbtn" type="button" data-found="${i}" aria-label="Add ${esc(c.name)}">${c.note?"Add anyway":"Add"}</button>`}</div>`).join("")}
 catch(err){msg("#sa-msg",err.message,"bad")}finally{b.disabled=false}};
$("#sa-found").onclick=async e=>{const b=e.target.closest("[data-found]");if(!b)return;const c=found[b.dataset.found];b.disabled=true;
 try{const r=await post("/api/streams",{action:"add",url:c.url,name:val("#sa-name")||c.name,lang:langVal("#sa-lang","#sa-lang2"),star:$("#sa-star").checked,min_messages:num("#sa-min"),niche:val("#sa-niche")});
  msg("#sa-msg",r.message,"ok");["#sa-url","#sa-name","#sa-min"].forEach(s=>$(s).value="");$("#sa-star").checked=false;$("#sa-found").innerHTML="";gotStreams(r)}
 catch(err){msg("#sa-msg",err.message,"bad");b.disabled=false}};
// a streamer that is not watched any more: the clips that wait would still go out
async function askWaiting(key,{left:n,left_part}){if(!n||!confirm(`${n===1?"1 clip of this streamer still waits":n+" clips of this streamer still wait"} and can go out. Also reject ${n===1?"it":"them"}?${left_part?" The next part of a story goes as well, so that story stays without an end.":""}`))return;
 toast((await post("/api/streams",{action:"reject_waiting",key})).message)}
// on or off goes to the server alone and at once; the row changes when the server has answered. turning = the switches that wait for it
async function watch(tr,on){const key=tr.dataset.key,sw=tr.querySelector(".se"),had=tr.contains(document.activeElement),row=()=>$(`#st-body tr[data-key="${CSS.escape(key)}"]`),
  done=()=>{turning.delete(key);const r=row();if(r)r.h=""},back=()=>{if(had&&(document.activeElement||document.body)===document.body)row()?.querySelector(".se").focus({preventScroll:true})};
 turning.add(key);sw.checked=on;sw.disabled=true;
 try{const r=await post("/api/streams",{action:"update",key,changes:{enabled:on}});done();toast(r.message);gotStreams(r);back();await askWaiting(key,r)}
 catch(err){done();toast(err.message,true);renderStreams();back()}}
$("#st-body").addEventListener("input",e=>{const tr=e.target.closest("tr");if(!tr||e.target.matches(".se"))return;tr.classList.add("dirty");tr.querySelector("[data-a=save]").disabled=false});
$("#st-body").addEventListener("change",e=>{if(e.target.classList.contains("sl")&&e.target.value==="__other"){const c=prompt("Language code (for example es):","");const v=(c||"").trim().toLowerCase();
  if(/^[a-z]{2,3}$/.test(v)){e.target.insertAdjacentHTML("afterbegin",`<option value="${esc(v)}">${esc(v)}</option>`);e.target.value=v}else{e.target.value="en"}}
 const tr=e.target.closest("tr");if(!tr)return;if(e.target.matches(".se"))return watch(tr,e.target.checked);tr.classList.add("dirty");tr.querySelector("[data-a=save]").disabled=false});
$("#st-body").addEventListener("click",async e=>{const b=e.target.closest("button[data-a]");if(!b)return;const tr=b.closest("tr"),key=tr.dataset.key,s=streams.find(x=>x.key===key);
 if(b.dataset.a==="on"){b.disabled=true;await watch(tr,true);b.disabled=false;return}
 if(b.dataset.a==="del"){if(!confirm(`Remove ${s?(s.name||s.url):key} from the list? Its recording stops (a clip already being cut still finishes).`))return;
  try{const r=await post("/api/streams",{action:"delete",key});toast(r.message);gotStreams(r);await askWaiting(key,r)}catch(err){toast(err.message,true)}return}
 b.disabled=true;
 try{const r=await post("/api/streams",{action:"update",key,changes:{name:tr.querySelector(".sn").value,lang:tr.querySelector(".sl").value,niche:tr.querySelector(".sx").value,star:tr.querySelector(".ss").checked,min_messages:tr.querySelector(".sm").value===""?null:Number(tr.querySelector(".sm").value)}});
  toast(r.message);tr.classList.remove("dirty");tr.h="";gotStreams(r)}catch(err){toast(err.message,true);b.disabled=false}});

// ---------- past streams (VOD)
const DONE=["done","finished","complete","completed","failed","error","cancelled","canceled"];
function pct(p){p=Number(p)||0;if(p<=1)p*=100;return Math.max(0,Math.min(100,Math.round(p)))}
function jobHtml(x){const id=x.id||x.job_id||"",st=String(x.status||"queued").toLowerCase(),running=!DONE.includes(st);
 const k=st==="failed"||st==="error"?"bad":DONE.includes(st)&&!["cancelled","canceled"].includes(st)?"ok":"warn";
 const made=x.clips_made??x.clips??x.n_clips??0,p=pct(x.progress);
 return `<div class="job"><div class="top"><div><b>${esc(x.name||x.streamer||"Past stream")}</b> <span class="badge ${k}">${esc(st)}</span> ${x.stage?`<span class="help">${esc(x.stage)}</span>`:""}</div>
 ${running?`<button class="cbtn dng" data-cancel="${esc(id)}">Cancel</button>`:""}</div>
 ${x.maker?`<div class="help">A new video of a big creator, added by Clipper.</div>`:x.auto?`<div class="help">Added by Clipper because there were too few clips.</div>`:""}${x.waits_for?`<div class="help">Waits for the past stream${x.waits_for.streamer?" of "+esc(x.waits_for.streamer):""} that Clipper added by itself. <button class="cbtn sec" data-cancel="${esc(x.waits_for.id)}">Cancel that one and start this</button></div>`:""}<div class="u">${esc(x.url||"")}</div>
 ${running||p?`<div class="bar"><i style="width:${p}%"></i></div>`:""}
 <div class="help">${p?p+"% · ":""}${esc(made)} clip${made==1?"":"s"} made${x.max_clips?" of up to "+esc(x.max_clips):""}</div>
 ${x.error?`<div class="err">${esc(x.error)}</div>`:""}</div>`}
function renderMakers(m){if(!m)return;
 $("#mk-quiet").hidden=!m.quiet;$("#mk-quiet").textContent=m.quiet||"";
 $("#mk-stop").hidden=!m.stopped.length;$("#mk-stop").innerHTML=m.stopped.length?`${m.stopped.map(esc).join(" ")} Look in YouTube Studio, under Content. <button class="cbtn sec" type="button" data-again>Start again</button>`:"";
 $("#mk-list").innerHTML=m.rows.map(r=>`<div class="conn-row"><b>${esc(r.title||r.handle)}</b><span>${r.own?"One of your streamers":r.auto?"Found by Clipper for your viewers":"In your list"}</span> <button class="cbtn dng" type="button" data-mk="${esc(r.channel_id)}" aria-label="Remove ${esc(r.title||r.handle)}">Remove</button></div>`).join("")||`<div class="help">No creators yet.</div>`}
$("#mk-list").onclick=async e=>{const b=e.target.closest("[data-mk]");if(!b||!confirm("Remove this creator? Clipper takes no more of their videos."))return;b.disabled=true;
 try{renderMakers((await post("/api/makers",{remove:b.dataset.mk})).makers)}catch(err){msg("#mk-msg",err.message,"bad");b.disabled=false}};
$("#mk-stop").onclick=async e=>{if(!e.target.closest("[data-again]"))return;try{renderMakers((await post("/api/makers",{again:true})).makers)}catch(err){msg("#mk-msg",err.message,"bad")}};
$("#mk-form").onsubmit=async e=>{e.preventDefault();const b=$("#mk-btn");b.disabled=true;msg("#mk-msg","Looking...");
 try{await post("/api/trends/watch",{add:val("#mk-add"),setter:true});$("#mk-add").value="";msg("#mk-msg","Added.","ok");renderMakers((await j("/api/vod")).makers)}catch(err){msg("#mk-msg",err.message,"bad")}finally{b.disabled=false}};
async function loadVod(){clearTimeout(vodTimer);
 try{const d=await j("/api/vod");vodOk=d.available!==false;$("#vod-na").hidden=vodOk;$("#vod-form").style.display=vodOk?"":"none";
  renderMakers(d.makers);const jobs=d.jobs||[];$("#vod-jobs").innerHTML=jobs.map(jobHtml).join("")||`<div class="help">Nothing yet.</div>`;
  const any=jobs.some(x=>!DONE.includes(String(x.status||"queued").toLowerCase()));
  if(any&&document.body.classList.contains("cp"))vodTimer=setTimeout(loadVod,3000)}
 catch(e){$("#vod-jobs").innerHTML=`<div class="err">${esc(e.message)}</div>`}}
$("#vod-form").onsubmit=async e=>{e.preventDefault();const b=$("#v-btn");b.disabled=true;msg("#v-msg","Adding...");
 try{const r=await post("/api/vod",{url:val("#v-url").trim(),name:val("#v-name").trim(),lang:langVal("#v-lang","#v-lang2"),niche:val("#v-niche"),start:val("#v-start").trim(),end:val("#v-end").trim(),max_clips:num("#v-max")||10});
  msg("#v-msg",r.message||"Queued","ok");$("#v-url").value="";loadVod()}catch(err){msg("#v-msg",err.message,"bad")}finally{b.disabled=false}};
$("#vod-jobs").addEventListener("click",async e=>{const b=e.target.closest("[data-cancel]");if(!b)return;b.disabled=true;
 try{await post("/api/vod/"+encodeURIComponent(b.dataset.cancel)+"/cancel",{});toast("Cancel requested")}catch(err){toast(err.message,true)}loadVod()});

// ---------- TikTok import
$("#im-post").onchange=()=>{const on=$("#im-post").checked,s=$("#im-ac");$("#im-acf").hidden=!on;
 if(on)s.replaceChildren(...accts.filter(a=>a.enabled).map(a=>el("option",{value:a.id,text:a.name||a.id})));
 msg("#im-msg",on&&!s.options.length?"Connect an account first, under Accounts.":"","bad")};
$("#im-form").onsubmit=async e=>{e.preventDefault();const b=$("#im-btn");b.disabled=true;msg("#im-msg","Checking the link...");
 try{const r=await post("/api/import",{url:val("#im-url").trim(),permission:$("#im-perm").checked,post:$("#im-post").checked,account:val("#im-ac")});
  e.target.reset();$("#im-acf").hidden=true;msg("#im-msg",r.message,"ok");loadVod()}
 catch(err){msg("#im-msg",err.message,"bad")}finally{b.disabled=false}};

// ---------- gameplay library
let gpTimer=null;const gpEls=new Map();
const gpN=(n,w="piece")=>n+" "+w+(n===1?"":"s");
const gpPost=async(what,b,ok)=>{try{const r=await post("/api/gameplay/"+what,b);if(ok)toast(ok);return r}catch(e){toast(e.message,true)}finally{loadGp()}};
function gpSum(d){const w=d.drive.why,days=d.days==null?"":d.days<1?"less than 1 day":"about "+gpN(Math.round(d.days),"day");
 const big=!d.ready?"No gameplay to use. New clips show only the streamer, at full height.":!d.drive.connected?"New clips show only the streamer, at full height, until the USB drive is back.":
  !d.left?"Every piece has been used. New clips reuse the least used ones. Add more videos.":`${gpN(d.left)} not used yet${days?", enough for "+days:""}.`;
 const small=[];if(w)small.push(w);if(d.missing)small.push(gpN(d.missing)+(d.missing===1?" is":" are")+" not on this USB drive. Plug in the drive you used before, or remove those videos.");if(d.left&&d.pace)small.push(`Your clips use about ${gpN(Math.max(1,Math.round(d.pace)))} a day.`);else if(d.left)small.push("The number of days appears once clips use them.");
 if(!w)small.push(`USB drive: ${Math.round(d.drive.free/1e9)} GB free.`);if(!d.running)small.push("The clipper is not running. New videos wait until it starts.");
 const low=w||!d.left||(d.days!=null&&d.days<3);
 $("#gp-sum").replaceChildren(el("div",{class:low?"cmsg warn":"",style:"font-weight:600",text:big}),el("div",{class:"help",text:small.join(" ")}))}
function gpJob(x){const st=x.status,bad=st==="failed",ask=x.needs||[],p=pct(x.progress),box=el("div",{class:"job"});
 const label=ask.length?"needs your answer":bad?"failed":st==="queued"?"waiting":st==="rendering"?"cutting":"downloading";
 const go=b=>gpPost("job",{id:x.id,...b});
 box.append(el("div",{class:"top"},el("div",{},el("b",{text:x.title||"YouTube video"})," ",el("span",{class:"badge "+(bad&&!ask.length?"bad":"warn"),text:label})),
  bad?null:el("button",{class:"cbtn dng",type:"button",text:"Cancel",onclick:()=>go({action:"cancel"})})),
  el("a",{class:"u",href:x.url,target:"_blank",rel:"noopener noreferrer",text:x.url}),
  el("div",{class:"help",text:[x.streamer,x.category,x.license].filter(Boolean).join(" · ")}));
 if(!bad){box.append(el("div",{class:"help",text:x.stage}));if(x.waits_for)box.append(el("button",{class:"cbtn sec",type:"button",text:"Cancel that one and start this",onclick:async()=>{try{await post("/api/vod/"+encodeURIComponent(x.waits_for.id)+"/cancel",{});toast("Cancel requested")}catch(e){toast(e.message,true)}loadGp()}}));if(p)box.append(el("div",{class:"bar"},el("i",{style:`width:${p}%`})));return box}
 box.append(el("div",{class:ask.length?"":"err",text:x.error||"The download failed."}));
 const tick=ask.includes("permission")?el("input",{type:"checkbox"}):null,yes=el("button",{class:"cbtn",type:"button",text:ask.length?"Add video":"Try again",
  onclick:()=>go({action:"retry",permission:!!(tick&&tick.checked)})});
 if(tick){yes.disabled=true;tick.onchange=()=>{yes.disabled=!tick.checked};box.append(el("label",{class:"chk"},tick," I have permission to use this video"))}
 box.append(el("div",{class:"csave"},yes,el("button",{class:"cbtn sec",type:"button",text:"Remove from list",onclick:()=>go({action:"dismiss"})})));return box}
function gpSrc(s){const first=s.pieces.find(p=>p.state!=="broken"),pic=el("button",{class:"gp-pic",type:"button","aria-label":"Play a preview of "+s.title});pic.dataset.pos=s.position;
 const play=id=>{const v=el("video",{controls:"",playsinline:"",src:`/gameplay/${id}.mp4`});v.muted=true;
  v.onerror=()=>{if(v.getAttribute("src"))toast("This video cannot be played. Check the USB drive.",true)};
  const w=el("div",{class:"gp-pic"},v);w.dataset.pos=pos;box.querySelector(".gp-pic").replaceWith(w);v.play().catch(()=>{})};
 let pos=s.position;if(s.pieces.length)pic.append(el("img",{src:`/gameplay/${s.id}.jpg`,alt:"",loading:"lazy"}));
 if(first){pic.append(el("span",{class:"gp-play",text:"Play"}));pic.onclick=()=>play(first.id)}else pic.disabled=true;
 const b=el("div",{class:"gp-b"},el("a",{class:"t",href:s.url,target:"_blank",rel:"noopener noreferrer",text:s.title}),
  el("div",{class:"help",text:[s.category+(s.look?", "+s.look:""),s.channel+(s.others?` and ${s.others} more`:""),s.silent&&"no sound"].filter(Boolean).join(" · ")}),
  el("div",{class:"help",text:s.license+(s.permission?" · you have permission":"")+(s.found?" · found by Clipper":"")}),
  el("div",{},el("b",{text:gpN(s.left)+" left"}),` · ${s.used} used · ${mb(s.bytes)}`+(s.broken?` · ${s.broken} damaged`:"")+(s.missing?` · ${s.missing} not on this drive`:"")+(s.adding?" · still being cut":"")));
 if(s.portrait){const seg=el("div",{class:"seg",role:"group","aria-label":"Part of the video that clips show"});
  for(const [k,t] of [["auto","Automatic"],["upper","Upper"],["middle","Middle"],["lower","Lower"]]){const x=el("button",{type:"button",text:t,class:k===pos?"on":"","aria-pressed":String(k===pos)});
   x.onclick=async()=>{const old=pos,set=v=>{pos=v;box.querySelector(".gp-pic").dataset.pos=v;[...seg.children].forEach(c=>{const on=c.dataset.k===v;c.classList.toggle("on",on);c.setAttribute("aria-pressed",String(on))})};
    set(k);if(!await gpPost("source",{id:s.id,action:"position",position:k},"Saved. New clips show this part."))set(old)};x.dataset.k=k;seg.append(x)}
  b.append(el("div",{},el("div",{class:"help",style:"margin-bottom:4px",text:"Part that clips show"}),seg))}
 else if(s.wide)b.append(el("div",{class:"help",text:"Wide video: the sides are cut off."}));
 if(s.blocked)b.prepend(el("div",{class:"err",text:"Blocked. New clips do not use it. Its pieces are deleted when the USB drive is connected."}));
 const det=el("details",{},el("summary",{class:"help",style:"cursor:pointer",text:gpN(s.pieces.length)+" of 30 seconds"}));
 det.addEventListener("toggle",()=>{if(!det.open||det.children.length>1)return;
  for(const p of s.pieces){const off=p.state==="off",bad=p.state==="broken";
   det.append(el("div",{class:"gp-pc"},el("span",{class:"n",text:`Piece ${p.n+1} · `+(p.what?p.what+" · ":"")+(bad?"damaged":(p.uses?"used "+gpN(p.uses,"time"):"not used")+(off?" · off":""))}),
    bad?null:el("button",{class:"cbtn sec",type:"button",text:"Play",onclick:()=>{play(p.id);box.scrollIntoView({block:"nearest"})}}),
    bad?null:el("button",{class:"cbtn sec",type:"button",text:off?"Turn on":"Turn off",onclick:()=>gpPost("piece",{id:p.id,action:off?"on":"off"})}),
    el("button",{class:"cbtn dng",type:"button",text:"Delete",onclick:()=>{if(confirm(`Delete piece ${p.n+1} of "${s.title}"? This cannot be undone.`))gpPost("piece",{id:p.id,action:"delete"},"Piece deleted")}})))}});
 const rm=el("button",{class:"cbtn dng",type:"button",text:"Remove video"});
 rm.onclick=async()=>{if(!confirm(`Remove "${s.title}" and its ${gpN(s.pieces.length)} (${mb(s.bytes)})? This cannot be undone.\n\nClips you already made stay as they are.`))return;
  rm.disabled=true;rm.textContent="Removing...";const r=await gpPost("source",{id:s.id,action:"remove"});if(r)toast(`Removed, ${mb(r.freed)} freed`);else{rm.disabled=false;rm.textContent="Remove video"}};
 const own=!s.found?[]:[el("label",{class:"chk"},el("input",{type:"checkbox",...(s.keep?{checked:""}:{}),onchange:e=>gpPost("finder",{action:"keep",id:s.id,keep:e.target.checked},e.target.checked?"Its used pieces stay":"Clipper deletes its used pieces in time")})," Keep its used pieces"),
  !s.library&&el("button",{class:"cbtn dng",type:"button",text:"Block channel",onclick:async()=>{if(!confirm(`Block ${s.channel}? All its videos leave your library, and Clipper never adds this channel again.`))return;const r=await gpPost("finder",{action:"block",id:s.id});if(r)toast(`Blocked, ${mb(r.freed)} freed`)}})];
 b.append(det,el("div",{class:"csave"},rm,...own.filter(Boolean)));
 const box=el("div",{class:"gp-src"},pic,b);return box}
function gpDraw(box,rows,make){const keep=new Set();   // only what changed is drawn again: an open player or a ticked box stays
 rows.forEach((x,i)=>{const sig=JSON.stringify(x);let c=gpEls.get(x.id);const v=c&&c.el.querySelector("video");
  if(!c||(c.sig!==sig&&!(v&&!v.paused))){const open=c&&c.el.querySelector("details[open]"),n=make(x);if(open)n.querySelector("details").open=true;
   if(c){if(v){v.removeAttribute("src");v.load()}c.el.replaceWith(n)}c={sig,el:n};gpEls.set(x.id,c)}
  keep.add(c.el);if(box.children[i]!==c.el)box.insertBefore(c.el,box.children[i]||null)});
 [...box.children].forEach(n=>{if(!keep.has(n)){n.remove();for(const [k,c] of gpEls)if(c.el===n)gpEls.delete(k)}})}
function gfDraw(f){$("#gf-on").checked=f.on;const when=f.until?f.text.replace("{time}",fmtNext(f.until)):f.text;
 $("#gf-now").textContent=f.busy?when:f.on?`Next search: ${new Date(f.next*1000).toLocaleString([],{weekday:"long",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}.`:"Off. Clipper only searches when you press the button.";
 const n=f.added.length,p=f.added.reduce((t,x)=>t+x.pieces,0),no=f.skipped.reduce((t,x)=>t+x.n,0),S=[];
 if(f.last||f.busy){S.push(n?`Added ${gpN(n,"video")} (${gpN(p)}).`:f.busy?"Nothing added yet.":"Nothing was added.");if(no)S.push(`Skipped ${no}: `+f.skipped.slice(0,4).map(x=>`${x.n} ${x.reason}`).join(", ")+(f.skipped.length>4?" and others":"")+".");if(!f.busy&&f.why)S.push(f.why)}
 $("#gf-last").textContent=S.length?(f.busy?"":"Last search, "+new Date(f.last*1000).toLocaleDateString([],{day:"numeric",month:"short"})+": ")+S.join(" "):"";
 const d=$("#gf-new");d.hidden=!n;d.firstChild.textContent="What was added";d.lastChild.replaceChildren(...f.added.map(x=>el("div",{class:"help",text:`${x.title} · from ${x.channel} · ${gpN(x.pieces)}`})));
 const b=$("#gf-go");b.textContent=f.busy?"Stop search":"Find now";b.dataset.a=f.busy?"stop":"now";
 const c=$("#gf-cats");if(!c.children.length)c.append(...f.categories.map(x=>{const t=el("input",{type:"text",class:"cp-in",maxlength:"80",id:"gf-w-"+x.id});t.value=x.words;
  const r=el("div",{class:"fld"},el("label",{for:t.id,text:x.name}),t,...(x.note?[el("div",{class:"help",text:x.note})]:[]));r.dataset.c=x.id;return r}));
 const G=f.gemini,P=f.pexels;for(const [p,x,n] of [["gm",G,"Gemini"],["px",P,"Pexels"]]){$(`#${p}-rm`).hidden=!x.on;$(`#${p}-key`).placeholder=x.on?"Paste a new key to replace it":`Paste ${n} API key`}
 $("#px-now").textContent=P.on?(P.note||"Key saved."):"No key saved.";
 $("#gm-now").textContent=G.on?(G.note||`Key saved. Gemini watched ${G.minutes} of ${G.limit} minutes today.`):"No key saved.";
 const seen=x=>x.posts<f.enough?`${x.posts} of ${f.enough} posts to compare`:`${x.posts} posts, usually ${x.views.toLocaleString()} views`+(x.watched==null?"":`, ${x.watched}% watched`),sig=JSON.stringify(f.categories),K=$("#gf-kinds");
 if(K.dataset.sig!==sig){K.dataset.sig=sig;K.replaceChildren(...f.categories.map(x=>{const k=el("input",{type:"checkbox",role:"switch","aria-label":x.name});k.checked=x.on;
  k.onchange=async()=>{if(!await gpPost("finder",{action:"kind",id:x.id,on:k.checked},x.name+(k.checked?" is on":" is off. New clips do not get it"))){k.checked=!k.checked}};
  return el("div",{class:"gp-pc"},el("label",{class:"sw n"},k,el("span",{class:"sw-t"}),el("span",{text:x.name})),el("span",{class:"help",text:`${gpN(x.left)} left · ${seen(x)}`}))}))}
 $("#gf-block").replaceChildren(...(f.blocked.length?[el("span",{class:"lab",text:"Blocked channels"})]:[]),...f.blocked.map(x=>el("div",{class:"gp-pc"},el("span",{class:"n",text:x.channel}),el("button",{class:"cbtn sec",type:"button",text:"Unblock",onclick:()=>gpPost("finder",{action:"unblock",id:x.id},"Unblocked")}))))}
$("#gf-on").onchange=async e=>{const on=e.target.checked;try{await post("/api/settings",{gameplay:{auto_find:on}});toast(on?"Clipper looks for gameplay every day":"Clipper does not look for gameplay by itself any more")}catch(err){e.target.checked=!on;toast(err.message,true)}loadGp()};
for(const [p,id,name] of [["gm","gemini","Gemini"],["px","pexels","Pexels"]]){const say=(t,k)=>msg(`#${p}-msg`,t,k);
$(`#${p}-form`).onsubmit=async e=>{e.preventDefault();const b=$(`#${p}-btn`),v=val(`#${p}-key`).trim();if(!v){say("Paste the key first.","bad");return}
 b.disabled=true;try{await post("/api/keys/"+id,{value:v});say("Saved. The key will not be shown again.","ok");await loadGp()}
 catch(err){say(err.message,"bad")}finally{$(`#${p}-key`).value="";b.disabled=false}};
$(`#${p}-rm`).onclick=async()=>{if(!confirm(`Remove the stored ${name} key?`))return;
 try{await post(`/api/keys/${id}/remove`,{});say("Removed.","ok");await loadGp()}catch(err){say(err.message,"bad")}}}
$("#gf-go").onclick=async e=>{const b=e.target,a=b.dataset.a;b.disabled=true;await gpPost("finder",{action:a},a==="now"?"The search starts in a moment":"The search stops");b.disabled=false};
$("#gf-words").onclick=async()=>{const c={};for(const r of $("#gf-cats").children)c[r.dataset.c]={words:r.querySelector("[type=text]").value};
 try{await post("/api/gameplay/finder",{action:"words",categories:c});$("#gf-cats").replaceChildren();msg("#gf-wmsg","Saved. The next search uses this.","ok");loadGp()}catch(e){msg("#gf-wmsg",e.message,"bad")}};
async function loadGp(){clearTimeout(gpTimer);let busy=false;
 try{const d=await j("/api/gameplay"),cat=$("#gp-cat");if(!cat.options.length)cat.append(el("option",{value:"",text:"Choose..."}),...d.categories.map(c=>el("option",{value:c.id,text:c.name})));
  gpSum(d);gfDraw(d.finder);$("#gp-jobsub").hidden=!d.jobs.length;gpDraw($("#gp-jobs"),d.jobs,gpJob);gpDraw($("#gp-list"),d.sources,gpSrc);
  if(!d.sources.length)$("#gp-list").replaceChildren(el("div",{class:"help",text:"Nothing here yet."}));
  busy=d.finder.busy||d.jobs.some(x=>x.status!=="failed")}
 catch(e){$("#gp-sum").replaceChildren(el("div",{class:"err",text:e.message}));busy=true}
 clearTimeout(gpTimer);if(document.body.classList.contains("cp"))gpTimer=setTimeout(loadGp,busy?3000:20000)}
$("#gp-form").onsubmit=async e=>{e.preventDefault();const b=$("#gp-btn");b.disabled=true;msg("#gp-msg","Adding...");
 try{const r=await post("/api/gameplay",{links:[val("#gp-links")],category:val("#gp-cat"),permission:$("#gp-perm").checked});
  $("#gp-links").value=r.refused.map(x=>x.link).join("\n");if(!r.refused.length)$("#gp-perm").checked=false;
  msg("#gp-msg",[r.added.length?gpN(r.added.length,"video")+" added to the queue.":"",...r.refused.map(x=>x.link+": "+x.reason)].filter(Boolean).join(" "),r.refused.length?"bad":"ok");loadGp()}
 catch(err){msg("#gp-msg",err.message,"bad")}finally{b.disabled=false}};
$("#gp-vol").addEventListener("input",()=>{$("#o-gp-vol").textContent=val("#gp-vol")+"%"});

// ---------- niches
function fillNicheSelects(){
 const opt=p=>el("option",{value:p.id,text:p.name});
 document.querySelectorAll("select.nichesel").forEach(sel=>{const k=sel.value;[...sel.querySelectorAll("option")].forEach(o=>{if(o.value)o.remove()});NICHES.forEach(p=>sel.append(opt(p)));sel.value=k})}
function renderNiches(d){
 const box=$("#n-list");box.replaceChildren();
 for(const p of NICHES){
  const det=el("details",{class:"tr-card"});
  const sum=el("summary",{style:"cursor:pointer"});
  sum.append(el("b",{text:p.name}));
  if(p.id===d.default)sum.append(document.createTextNode(" "),el("span",{class:"badge ok",text:"main niche"}));
  if(p.extends)sum.append(document.createTextNode(" "),el("span",{class:"help",text:"based on "+p.extends}));
  if(p.source==="user")sum.append(document.createTextNode(" "),el("span",{class:"badge warn",text:"your own"}));
  det.append(sum,el("div",{class:"help",text:p.description||""}),el("div",{class:"help",text:"Themes: "+(p.themes||[]).join(", ")}));
  const pre=el("pre",{style:"white-space:pre-wrap;font-size:12px;margin:8px 0 0;max-height:320px;overflow:auto"});
  const lab=el("div",{class:"help",text:"What works in this niche"});
  det.addEventListener("toggle",async()=>{if(!det.open||det.dataset.loaded)return;det.dataset.loaded="1";pre.textContent="Loading...";
   try{const r=await j("/api/niches/"+encodeURIComponent(p.id)+"/playbook");pre.textContent=r.text||"(no playbook text yet)"}catch(e){pre.textContent=e.message;delete det.dataset.loaded}});
  det.append(lab,pre);box.append(det)}
 for(const b of d.broken||[])box.append(el("div",{class:"help",text:"The niche "+b.id+" could not be loaded: "+b.error}));
 $("#n-sum").textContent="main niche: "+(NICHES.find(p=>p.id===d.default)||{name:d.default}).name}
async function loadNiches(){const d=await j("/api/niches");NICHES=(d.packs||[]).filter(p=>p.source!=="broken");d.broken=(d.packs||[]).filter(p=>p.source==="broken");
 fillNicheSelects();renderNiches(d);if(streams.length)renderStreams();renderNames(await j("/api/names"))}
let nmShown="";          // the name whose entry is in the form
function renderNames(d){const tb=$("#nm-tbl tbody");tb.replaceChildren();$("#nm-sum").textContent=d.names.length+" names";
 const save=async body=>{try{renderNames(await post("/api/names",body));msg("#nm-msg","Saved.","ok");return true}catch(e){msg("#nm-msg",e.message,"bad")}};
 // what is saved replaces the old entry, so a name on the list first brings its own spellings into the form
 const form=$("#nm-form"),find=()=>{const k=val("#nm-name").trim().toLowerCase();return d.names.find(n=>[n.name,...n.spellings].some(s=>s.toLowerCase()===k))};
 const fill=()=>{const n=find(),nm=val("#nm-name"),id=n?n.name:"";if(nmShown&&id!==nmShown){form.reset();$("#nm-name").value=nm}
  if(n&&id!==nmShown){if(!val("#nm-spell"))$("#nm-spell").value=n.spellings.join(", ");if(!val("#nm-heard"))$("#nm-heard").value=n.heard.join(", ");if(val("#nm-kind")==="creator"&&n.kind!=="streamer")$("#nm-kind").value=n.kind}nmShown=id};
 $("#nm-name").onchange=fill;
 for(const n of d.names){const c=el("input",{type:"checkbox","aria-label":"Mention "+n.name});c.checked=n.mention;c.onchange=()=>save({name:n.name,mention:c.checked});
  const x=el("button",{class:"cbtn sec",type:"button",text:"Remove","aria-label":"Remove "+n.name});x.onclick=()=>save({name:n.name,off:true});
  const ed=el("button",{class:"cbtn sec",type:"button",text:"Edit","aria-label":"Edit "+n.name});ed.onclick=()=>{form.reset();nmShown="";$("#nm-name").value=n.name;fill();$("#nm-name").focus()};
  tb.append(el("tr",{},el("td",{class:"tt","data-l":"Name",text:n.name}),el("td",{"data-l":"Type",text:{show:"Show",game:"Game"}[n.kind]||"Person"}),el("td",{"data-l":"Channel",text:n.handle?"@"+n.handle:"-"}),el("td",{"data-l":"Misheard as",class:"help",text:n.heard.join(", ")||"-"}),el("td",{"data-l":"Mention"},c),el("td",{style:"white-space:nowrap"},ed," ",x)))}
 form.onsubmit=async e=>{e.preventDefault();fill();const list=i=>val(i).split(",").map(s=>s.trim()).filter(Boolean),old=find(),kind=val("#nm-kind");
  if(await save({name:val("#nm-name").trim(),off:false,kind:old&&old.kind==="streamer"&&kind==="creator"?"streamer":kind,heard:list("#nm-heard"),spellings:list("#nm-spell")})){form.reset();nmShown=""}}}

// ---------- playbook
async function loadPlaybook(){const d=await j("/api/playbook");pbText=d.text;$("#pb-text").value=d.text;if(d.titles)$("#i-titles").textContent="Title languages: "+d.titles;
 $("#pb-info").textContent=`${d.chars} characters${d.backups&&d.backups.length?" · last backup "+d.backups[0]:""}`}
$("#pb-save").onclick=async()=>{const b=$("#pb-save");b.disabled=true;msg("#pb-msg","Saving...");
 try{const r=await post("/api/playbook",{text:val("#pb-text")});msg("#pb-msg",r.message,"ok");await loadPlaybook()}catch(e){msg("#pb-msg",e.message,"bad")}finally{b.disabled=false}};
// ---------- trends (every string from the data goes in with textContent: it is untrusted web text)
let TR=null,trTimer=null,trAll=false,trWasRunning=false,trNiche="";
const el=(tag,props,...kids)=>{const e=document.createElement(tag);for(const[k,v]of Object.entries(props||{})){if(k==="class")e.className=v;else if(k==="text")e.textContent=v;else if(k.startsWith("on"))e[k]=v;else e.setAttribute(k,v)}for(const c of kids)if(c!=null)e.append(c);return e};
const fmtV=n=>{n=Number(n)||0;return n>=1e6?(n/1e6).toFixed(1).replace(/\.0$/,"")+"M":n>=1e3?(n/1e3).toFixed(1).replace(/\.0$/,"")+"K":String(Math.round(n))};
const fmtAge=h=>{h=Number(h)||0;return h<48?Math.round(h)+" h":Math.round(h/24)+" d"};
const fmtLen=d=>d?Math.round(d)+" s":"-";
const okUrl=(u,pre)=>typeof u==="string"&&pre.some(p=>u.startsWith(p));
const fmtWhen=iso=>{const t=Date.parse(iso);if(!t)return "never";const m=(Date.now()-t)/60000;return m<1?"just now":m<90?Math.round(m)+" min ago":m<2880?Math.round(m/60)+" h ago":new Date(t).toLocaleDateString()};
function lineDiff(a,b){const x=a.split("\n"),y=b.split("\n"),n=x.length,m=y.length,L=Array.from({length:n+1},()=>new Array(m+1).fill(0));
 for(let i=n-1;i>=0;i--)for(let j=m-1;j>=0;j--)L[i][j]=x[i]===y[j]?L[i+1][j+1]+1:Math.max(L[i+1][j],L[i][j+1]);
 const out=[];let i=0,j=0;while(i<n&&j<m){if(x[i]===y[j]){out.push(["same",x[i]]);i++;j++}else if(L[i+1][j]>=L[i][j+1]){out.push(["del",x[i++]])}else{out.push(["add",y[j++]])}}
 while(i<n)out.push(["del",x[i++]]);while(j<m)out.push(["add",y[j++]]);return out}
const trView=()=>{const L=TR&&TR.latest;if(!L)return {};const n=L.niches||{};return (trNiche&&n[trNiche])?n[trNiche]:L};
const fmtDur=d=>{d=Math.round(Number(d)||0);if(!d)return "-";const h=Math.floor(d/3600),m=Math.floor(d%3600/60);return h?h+"h "+m+"m":m+" min"};
function trTitleCell(it){const td=el("td",{class:"tt","data-l":"Short"});if(okUrl(it.url,["https://www.youtube.com/"])){td.append(el("a",{href:it.url,target:"_blank",rel:"noopener noreferrer",text:it.title||"(no title)"}))}else td.textContent=it.title||"";return td}
let tagSaid=null,tagAll=false;      // the answer stands beside the button that was pressed: tag "" = the form below the list
const tagRule=async(tag,action,form,was)=>{try{const r=await post("/api/trends/tags",{tag,action});TR.tags=r.tags;tagSaid={tag:form?"":tag,text:r.message,k:"ok"};renderTags();if(!form){const b=document.querySelector(`#tr-tagtbl [data-tag="${CSS.escape(tag)}"][data-a="${was||action}"]`);if(b)b.focus()}return true}catch(e){tagSaid={tag:form?"":tag,text:e.message,k:"bad"};renderTags();toast(e.message,true)}};
function renderTags(){const T=TR.tags||{niches:{}},k=Object.keys(T.niches),N=T.niches[trNiche]||T.niches[k[0]]||{tags:[]},tb=$("#tr-tagtbl tbody"),on=N.fresh;tb.replaceChildren();
 $("#tr-tagwhen").textContent=!N.updated?"No list yet. It comes with the next trend update. Until then clips use the fixed tags of their niche.":"Last updated "+fmtWhen(new Date(N.updated*1000).toISOString())+(on?"":". That is too old, so clips use the fixed tags of their niche until the next trend update.");
 const seen=new Set(N.tags.map(t=>t.tag)),rows=[...N.tags.filter((t,i)=>i<(tagAll?99:8)||[...T.always||[],...T.block||[]].includes(t.tag)),...[...T.always||[],...T.block||[]].filter(t=>!seen.has(t)).map(tag=>({tag}))];
 for(const t of rows){const s=(T.block||[]).includes(t.tag)?"block":(T.always||[]).includes(t.tag)?"always":"";
  const b=(a,off,onn)=>el("button",{class:"cbtn "+(s===a?"":"sec"),type:"button","aria-pressed":String(s===a),"aria-label":(s===a?onn:off)+" #"+t.tag,"data-tag":t.tag,"data-a":a,text:s===a?onn:off,onclick:()=>tagRule(t.tag,s===a?"clear":a,false,a)});
  tb.append(el("tr",{},el("td",{class:"tt","data-l":"Tag",text:"#"+t.tag}),el("td",{"data-l":"Why",text:t.channels?fmtV(t.vph)+" views an hour on "+t.channels+" channels"+(t.rising?", rising":""):"Not trending now"}),
   el("td",{"data-l":"Used",class:"help",text:s==="block"?"Never":t.use||"When it is true for the clip"}),el("td",{style:"display:flex;flex-wrap:wrap;gap:6px"},b("always","Always use","Always used"),b("block","Block","Blocked"),tagSaid&&tagSaid.tag===t.tag?el("div",{class:"cmsg "+tagSaid.k,role:"status",style:"flex-basis:100%",text:tagSaid.text}):null)))}
 $("#tr-tagtbl").hidden=!rows.length;$("#tr-tagmore").hidden=tagAll||N.tags.length<=8;$("#tr-tagmore").textContent="Show all "+N.tags.length;
 const said=tagSaid&&!tagSaid.tag?tagSaid.text:"";if($("#tr-tagmsg").textContent!==said)msg("#tr-tagmsg",said,tagSaid?tagSaid.k:"")}
$("#tr-tagmore").onclick=()=>{tagAll=true;renderTags()};
$("#tr-tagform").onsubmit=async e=>{e.preventDefault();const t=val("#tr-tag").trim();if(t&&await tagRule(t,(e.submitter||{}).value||"always",true))$("#tr-tag").value=""};
function renderTrends(){
 if(!TR)return;const L=TR.latest,st=TR.settings;
 $("#tr-on").checked=!!st.enabled;$("#tr-mode").value=st.mode;$("#tr-at").value=st.run_at;
 const pill=$("#tr-pill"),status=L?L.status:"never";pill.textContent=TR.running?"updating":{applied:"updated",proposed:"waits for your OK",collected:"nothing new",kept:"kept as it was",rejected:"not used",error:"failed",never:"not run yet"}[status]||status;pill.className="badge "+(TR.running?"warn":{applied:"ok",proposed:"warn",collected:"",kept:"",rejected:"bad",error:"bad"}[status]||"");
 $("#tr-when").textContent=L?"Last update "+fmtWhen(L.ran_at)+(L.error?" - "+L.error:""):"No update yet";
 $("#tr-next").textContent=!st.enabled?"The daily update is off.":(TR.watcher.running?"Next update about "+(TR.next_run?new Date(TR.next_run*1000).toLocaleString([], {weekday:"short",hour:"2-digit",minute:"2-digit"}):"-"):"Clipper has stopped, so the daily update waits.");
 const rb=$("#tr-run");rb.disabled=!!TR.running;rb.textContent=TR.running?"Updating...":"Update now";
 $("#tr-sum").textContent=L&&L.counts?`${L.counts.winners||0} strong videos found`:"";
 // what changed
 const ch=$("#tr-changes");ch.replaceChildren(el("h4",{text:"What changed"}));
 if(L&&(L.summary||(L.changes||[]).length)){ch.append(el("div",{text:L.summary||""}));
  if((L.changes||[]).length)ch.append(el("ul",{},...L.changes.map(c=>el("li",{text:c}))));
  ch.append(el("div",{class:"help",text:"How sure: "+(L.confidence||"unknown")}))}
 else ch.append(el("div",{class:"help",text:L?L.status==="kept"&&L.summary?L.summary:"The last update changed nothing.":"Nothing yet. Press Update now."}));
 const rv=el("button",{class:"cbtn sec",text:"Go back to the previous version"});rv.disabled=!TR.backups;
 rv.onclick=async()=>{if(!confirm("Go back to the previous playbook? The current one is kept as a backup."))return;rv.disabled=true;
  try{const r=await post("/api/trends/revert",{});msg("#tr-msg",r.message,"ok");await loadTrends();loadPlaybook().catch(()=>{})}catch(e){msg("#tr-msg",e.message,"bad");rv.disabled=false}};
 ch.append(el("div",{},rv));
 // proposal
 const pr=$("#tr-prop");pr.hidden=!TR.proposal;pr.replaceChildren();
 if(TR.proposal){pr.append(el("h4",{text:"New playbook, waiting for your OK"}));
  const d=el("div",{class:"tr-diff"});for(const[k,t]of lineDiff(TR.playbook_current||"",TR.proposal.playbook||"")){d.append(el("div",{class:k==="same"?"":k,text:(k==="add"?"+ ":k==="del"?"- ":"  ")+t}))}
  pr.append(d);const ap=el("button",{class:"cbtn",text:"Apply"}),di=el("button",{class:"cbtn sec",text:"Discard"});
  const act=async a=>{ap.disabled=di.disabled=true;try{const r=await post("/api/trends/proposal",{action:a});msg("#tr-msg",r.message,"ok");await loadTrends();loadPlaybook().catch(()=>{})}catch(e){msg("#tr-msg",e.message,"bad");ap.disabled=di.disabled=false}};
  ap.onclick=()=>act("apply");di.onclick=()=>act("discard");pr.append(el("div",{class:"csave"},ap,di))}
 // winners
 const V=trView(),W=V.winners||[],tb=$("#tr-win tbody");tb.replaceChildren();
 for(const it of (trAll?W:W.slice(0,15))){const tt=trTitleCell(it),cms=(it.comments||[]).filter(c=>c&&c.text);let cmRow=null;
  if(cms.length){const cb=el("button",{class:"tr-cmb",type:"button",text:"Viewer comments ("+cms.length+")"});
   cmRow=el("tr",{class:"tr-cm"},el("td",{colspan:"7"},el("ul",{},...cms.map(c=>el("li",{text:c.text+"  ("+fmtV(c.likes)+" likes)"})))));cmRow.hidden=true;
   cb.onclick=()=>{cmRow.hidden=!cmRow.hidden};tt.append(el("div",{},cb))}
  tb.append(el("tr",{},tt,
  el("td",{class:"num","data-l":"Views",text:fmtV(it.views)}),el("td",{class:"num","data-l":"Against usual",title:it.subs!=null?fmtV(it.subs)+" subscribers":"",text:"x"+Number(it.outlier||0).toFixed(1)}),
  el("td",{class:"num","data-l":"Views an hour",text:fmtV(it.velocity)}),el("td",{class:"num","data-l":"Length",text:fmtLen(it.duration_s)}),
  el("td",{class:"num","data-l":"Age",text:fmtAge(it.age_hours)}),el("td",{"data-l":"Channel",text:it.channel_handle?"@"+it.channel_handle:(it.channel_title||"")})));
  if(cmRow)tb.append(cmRow)}
 if(!W.length)tb.append(el("tr",{},el("td",{colspan:"7",class:"help",text:"No strong videos yet."})));
 const mb=$("#tr-more");mb.hidden=W.length<=15;mb.textContent=trAll?"Show top 15":"Show all "+W.length;
 // own
 const O=(L&&L.own)||[],ot=$("#tr-own tbody");ot.replaceChildren();
 const bestV=Math.max(0,...O.map(x=>x.views||0));
 for(const it of O){const o=it.ours||{},bits=[o.layout,o.event,o.theme].filter(Boolean).join(" · ");
  ot.append(el("tr",{class:it.views===bestV&&bestV>0?"best":""},trTitleCell(it),el("td",{class:"num","data-l":"Views",text:fmtV(it.views)}),el("td",{class:"num","data-l":"Age",text:fmtAge(it.age_hours)}),el("td",{"data-l":"Chosen",class:"help",text:bits||"-"})))}
 if(!O.length)ot.append(el("tr",{},el("td",{colspan:"4",class:"help",text:"No data yet."})));
 const G=(L&&L.own_stats)||{},by=G.by||{};$("#tr-stats").replaceChildren(...(G.posts?[el("div",{text:G.posts+" posts older than 48 hours, each compared with posts of the same age (x1.0 = usual views). Groups under 15 posts are only a hint."}),
  ...Object.keys(by).map(k=>el("div",{text:"By "+k+": "+Object.entries(by[k]).sort((a,b)=>b[1].ratio-a[1].ratio).map(([v,g])=>`${v} x${g.ratio.toFixed(1)} (${g.n} posts, median ${g.median} views)`).join("; ")}))]:[]));
 // research: budget meter, settings, today's queries, niche picker
 const q=TR.quota||{used:0,budget:0},lq=(L&&L.quota)||{};
 $("#tr-qbar").style.width=Math.min(100,q.budget?100*q.used/q.budget:0)+"%";
 $("#tr-qtxt").textContent=TR.has_api_key?((q.searches||0)+" of "+q.search_limit+" searches and "+q.used+" of "+q.budget+" units used today"+(q.full?". YouTube's own limit for today is used up":"")+(lq.exhausted?". The budget was reached, so later passes were skipped"+((lq.skipped||[]).length?" ("+[...new Set(lq.skipped)].join(", ")+")":"")+".":".")):"No YouTube key yet, so Clipper reads only the channels below. Add a key to search all of YouTube.";
 $("#tr-budget").value=st.api_daily_budget;$("#tr-planner").value=st.planner;$("#tr-maxq").value=st.max_queries;
 const qs=(V.queries||[]);$("#tr-queries").textContent=qs.length?"Searched today: "+qs.join(", "):"";
 const nn=(L&&L.niches)||{},nk=Object.keys(nn);$("#tr-nichebox").hidden=nk.length<2;
 if(nk.length>=2){const sel=$("#tr-niche");if(sel.options.length!==nk.length||[...sel.options].some((o,i)=>o.value!==nk[i])){sel.replaceChildren(...nk.map(k=>el("option",{value:k,text:nn[k].name||k})))}sel.value=trNiche&&nn[trNiche]?trNiche:nk[0];if(!trNiche)trNiche=nk[0]}
 // hot sources
 const HS=V.hot_sources||[],ht=$("#tr-hot tbody");ht.replaceChildren();
 for(const h of HS){const b=el("button",{class:"cbtn sec",type:"button",text:"Clip this"});
  b.onclick=async()=>{b.disabled=true;try{const r=await post("/api/vod",{url:h.url,niche:h.niche||trNiche||undefined});msg("#tr-msg",r.message||"Queued.","ok")}catch(e){msg("#tr-msg",e.message,"bad")}finally{b.disabled=false}};
  ht.append(el("tr",{},trTitleCell({url:h.url,title:(h.live?"Stream: ":"")+h.title}),el("td",{class:"num","data-l":"Views",text:fmtV(h.views)}),el("td",{class:"num","data-l":"Views an hour",text:fmtV(h.views_per_hour)}),
   el("td",{class:"num","data-l":"Length",text:fmtDur(h.duration_s)}),el("td",{class:"num","data-l":"Age",text:fmtAge(h.age_hours)}),el("td",{"data-l":"Channel",text:h.channel||""}),el("td",{},b)))}
 if(!HS.length)ht.append(el("tr",{},el("td",{colspan:"7",class:"help",text:TR.has_api_key?"No long videos or streams found yet.":"Needs the YouTube API key."})));
 // rising creators
 const cr=$("#tr-creators");cr.replaceChildren();
 for(const r of V.rising_creators||[]){const who=r.handle?"@"+r.handle:(r.title||r.channel_id);
  let act;if(r.watched){act=el("span",{class:"help",text:"already added"})}else{act=el("button",{class:"cbtn sec",type:"button",text:"Learn from this channel"});
   act.onclick=async()=>{act.disabled=true;try{const d=await post("/api/trends/watch",{add:r.channel_id});TR.watchlist=d.watchlist;r.watched=true;msg("#tr-msg",d.message,"ok");renderTrends()}catch(e){msg("#tr-msg",e.message,"bad");act.disabled=false}}}
  cr.append(el("div",{class:"tr-rise"},el("div",{},el("b",{text:who})," ",el("span",{class:"help",text:fmtV(r.subs)+" subscribers · x"+Number(r.outlier).toFixed(0)+" · "+(r.best_title||"")+" ("+fmtV(r.best_views)+" views)"})),act))}
 if(!cr.children.length)cr.append(el("div",{class:"help",text:"None yet."}));
 // our Instagram
 const IG=(L&&L.instagram)||[],it2=$("#tr-ig-tbl tbody");it2.replaceChildren();const hints=[];
 for(const a of IG){if(a.error)hints.push("@"+(a.username||a.account_id)+": "+a.error);if(a.insights_error)hints.push("@"+(a.username||a.account_id)+": "+a.insights_error);
  for(const m of a.media||[]){const o=m.ours||{},bits=[o.layout,o.event,o.theme].filter(Boolean).join(" · "),ig=k=>m[k]!=null?fmtV(m[k]):"-";
   const t=el("td",{class:"tt","data-l":"Post"});const cap=(m.caption||"").slice(0,70)||m.media_product_type||"post";
   if(okUrl(m.permalink,["https://www.instagram.com/"]))t.append(el("a",{href:m.permalink,target:"_blank",rel:"noopener noreferrer",text:cap}));else t.textContent=cap;
   it2.append(el("tr",{},t,el("td",{class:"num",text:fmtV(m.like_count)}),el("td",{class:"num",text:fmtV(m.comments_count)}),el("td",{class:"num",text:ig("views")}),el("td",{class:"num",text:ig("reach")}),el("td",{class:"num",text:ig("shares")}),el("td",{class:"num",text:ig("saved")}),
    el("td",{class:"num",text:m.ig_reels_avg_watch_time!=null?(m.ig_reels_avg_watch_time/1000).toFixed(1)+" s":"-"}),el("td",{class:"help",text:bits||"-"})))}}
 if(!it2.children.length)it2.append(el("tr",{},el("td",{colspan:"9",class:"help",text:IG.length?"No posts read.":"No Instagram account connected, or nothing read yet."})));
 $("#tr-ighint").textContent=[...new Set(hints)].join(" ");$("#tr-igcard").hidden=!IG.length;
 // rising
 const rs=$("#tr-rise");rs.replaceChildren();
 for(const r of (L&&L.rising_streamers)||[]){const b=el("button",{class:"cbtn sec",text:"Add stream",type:"button"});
  b.onclick=()=>{location.hash="settings/streams";$("#sa-name").value=r.name;$("#sa-url").focus();$("#st-add").scrollIntoView({behavior:"smooth",block:"center"})};
  rs.append(el("div",{class:"tr-rise"},el("div",{},el("b",{text:r.name})," ",el("span",{class:"help",text:r.why||""})),b))}
 if(!rs.children.length)rs.append(el("div",{class:"help",text:"No suggestions yet."}));
 renderTags();
 // sources
 const src=(L&&L.sources)||{},w=src.watchlist||{};
 $("#tr-src").textContent=`Last update: ${w.ok||0} channels read, ${w.failed||0} not reached. `+((src.api||{}).problems||[]).join(" ");
 $("#tr-wsum").textContent=`${TR.watchlist.length} channels`;
 const wl=$("#tr-wlist");wl.replaceChildren();
 for(const r of TR.watchlist){const key=r.handle||r.channel_id;const x=el("button",{class:"tr-x",title:"Remove","aria-label":"Remove "+key,text:"\u2715",type:"button"});
  x.onclick=async()=>{if(!confirm("Remove "+(r.handle?"@"+r.handle:r.channel_id)+" from this list?"))return;try{const d=await post("/api/trends/watch",{remove:key});TR.watchlist=d.watchlist;renderTrends();toast(d.message)}catch(e){msg("#tr-msg",e.message,"bad")}};
  wl.append(el("div",{},el("span",{class:"n",text:(r.handle?"@"+r.handle:r.channel_id)+(r.title?"  "+r.title:"")}),el("span",{class:"help",text:(r.setter?"trendsetter":r.source)+(r.fails?" · not reached "+r.fails+" times":"")}),x))}
 $("#tr-api").textContent=TR.has_api_key?"YouTube key: saved. Clipper searches all of YouTube.":"YouTube key: missing. Clipper reads only the channels above.";
 $("#tr-krm").hidden=!TR.has_api_key;$("#tr-key").placeholder=TR.has_api_key?"Paste a new key to replace it":"Paste API key (AIza...)";$("#tr-keyhelp").open=!TR.has_api_key&&$("#tr-keyhelp").open;
 $("#tr-ig").textContent="On Instagram, Clipper reads only your own account."}
async function loadTrends(){const d=await j("/api/trends");TR=d;renderTrends();
 clearTimeout(trTimer);if(d.running&&document.body.classList.contains("cp")){trWasRunning=true;trTimer=setTimeout(()=>loadTrends().catch(()=>{}),3000)}
 else if(trWasRunning){trWasRunning=false;loadPlaybook().catch(()=>{});d.latest&&d.latest.status==="error"?toast("The trend update failed",true):toast("Trends updated")}}
$("#tr-run").onclick=async()=>{const b=$("#tr-run");b.disabled=true;msg("#tr-msg","Starting...");
 try{await post("/api/trends/run",{});msg("#tr-msg","This takes about a minute.","ok");trWasRunning=true;await loadTrends()}catch(e){msg("#tr-msg",e.message,"bad");b.disabled=false}};
const trSave=async()=>{try{const at=$("#tr-at").value;const body={trends:{enabled:$("#tr-on").checked,mode:val("#tr-mode"),planner:val("#tr-planner")}};if(/^\d\d:\d\d$/.test(at))body.trends.run_at=at;
 const nb=num("#tr-budget"),nq=num("#tr-maxq");if(nb!=null)body.trends.api_daily_budget=nb;if(nq!=null)body.trends.max_queries=nq;
 const r=await post("/api/settings",body);msg("#tr-msg",r.message,"ok");await loadTrends()}catch(e){msg("#tr-msg",e.message,"bad");loadTrends().catch(()=>{})}};
["#tr-on","#tr-mode","#tr-at","#tr-budget","#tr-planner","#tr-maxq"].forEach(s=>$(s).addEventListener("change",trSave));
$("#tr-niche").addEventListener("change",()=>{trNiche=val("#tr-niche");renderTrends()});
$("#tr-more").onclick=()=>{trAll=!trAll;renderTrends()};
$("#tr-wform").onsubmit=async e=>{e.preventDefault();const b=$("#tr-wbtn");b.disabled=true;msg("#tr-msg","Looking the channel up...");
 try{const r=await post("/api/trends/watch",{add:val("#tr-wadd"),setter:$("#tr-wset").checked});TR.watchlist=r.watchlist;$("#tr-wadd").value="";$("#tr-wset").checked=false;msg("#tr-msg",r.message,"ok");renderTrends()}catch(err){msg("#tr-msg",err.message,"bad")}finally{b.disabled=false}};
$("#tr-kform").onsubmit=async e=>{e.preventDefault();const b=$("#tr-kbtn"),v=val("#tr-key").trim();if(!v){msg("#tr-kmsg","Paste the key first.","bad");return}
 b.disabled=true;msg("#tr-kmsg","Checking...");
 try{await post("/api/keys/youtube_api",{value:v});msg("#tr-kmsg","Saved. The key will not be shown again.","ok");await loadTrends()}
 catch(err){msg("#tr-kmsg",err.message,"bad")}finally{$("#tr-key").value="";b.disabled=false}};
$("#tr-krm").onclick=async()=>{if(!confirm("Remove the stored YouTube API key?"))return;
 try{await post("/api/keys/youtube_api/remove",{});msg("#tr-kmsg","Removed.","ok");await loadTrends()}catch(err){msg("#tr-kmsg",err.message,"bad")}};
// ---------- accounts (every string from the server goes in with textContent: names, handles, errors are untrusted)
const PLN={youtube:"YouTube",instagram:"Instagram"};
const kids=(e,...c)=>{for(const x of c)if(x!=null&&x!==false)e.append(x);return e};
const acById=id=>((AC||{}).accounts||[]).find(a=>a.id===id);
const acPlat=p=>PLN[p]||p;
const quoteSh=p=>"'"+String(p).replace(/'/g,"'\\''")+"'";
async function copyText(t){
 try{if(!navigator.clipboard||!window.isSecureContext)throw 0;await navigator.clipboard.writeText(t);return true}
 catch(e){const ta=document.createElement("textarea");ta.value=t;ta.style.cssText="position:fixed;top:0;left:0;opacity:.01";document.body.appendChild(ta);ta.focus();ta.select();
  let ok=false;try{ok=document.execCommand("copy")}catch(e2){}ta.remove();return ok}}
async function loadAccounts(){const d=await j("/api/accounts");AC=d;renderAccounts();wmAccts()}
window.acLoad=loadAccounts;        // setups_page.py: other viewers have other hours

function chipInput(init,ph){
 let vals=[...(init||[])];const box=el("div",{class:"chips"}),inp=el("input",{type:"text",placeholder:ph||"type, then comma or Enter",autocapitalize:"off",spellcheck:"false",autocomplete:"off"});
 const draw=()=>{box.replaceChildren();for(const v of vals){const x=el("button",{type:"button",title:"Remove","aria-label":"Remove "+v,text:"✕"});
   x.onclick=()=>{vals=vals.filter(y=>y!==v);draw()};box.append(el("span",{class:"c"},el("span",{text:v}),x))}box.append(inp)};
 const commit=()=>{const parts=inp.value.split(",").map(t=>t.trim()).filter(Boolean);for(const t of parts)if(!vals.some(v=>v.toLowerCase()===t.toLowerCase()))vals.push(t.slice(0,60));inp.value="";draw()};
 inp.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===","){e.preventDefault();commit()}else if(e.key==="Backspace"&&!inp.value&&vals.length){vals.pop();draw()}});
 inp.addEventListener("blur",commit);box.addEventListener("click",()=>inp.focus());draw();
 return {node:box,get:()=>{commit();return [...vals]}}}

// ---- the expandable settings of one account
function buildSettings(a){
 const L=a.limits||{},C=a.criteria||{},ceil=a.ceiling||100,F={},slots={};
 const slot=k=>(slots[k]=el("div",{class:"fmsg",role:"status"}));
 const fld=(k,label,input,help)=>el("div",{class:"fld"},el("label",{text:label}),input,help?el("div",{class:"help",text:help}):null,slot(k));
 const numIn=(v,min,max,step)=>el("input",{type:"number",min:String(min),max:String(max),step:String(step||1),value:v==null?"":String(v)});
 const chk=(v,text)=>{const i=el("input",{type:"checkbox"});i.checked=!!v;return [i,el("label",{class:"chk"},i,text)]};
 const [enI,enL]=chk(a.enabled,"Use this account. Off stops all posting.");
 const ppd=numIn(L.posts_per_day,1,ceil),gmin=numIn(L.min_gap_min,0,1440),gmax=numIn(L.max_gap_min,0,1440);
 const psd=numIn(L.per_streamer_daily,1,1000),ramp=el("input",{type:"text",value:(L.ramp||[]).join(", "),placeholder:"20, 25, 30"}),rst=el("input",{type:"date",value:L.ramp_start||""});
 const ms=numIn(C.min_score,5,10,0.5),[bgI,bgL]=chk(C.bangers_only,"Post only bangers, the few clips that stand out most"),st=chipInput(C.streamers,"all streamers"),
  age=numIn(C.max_age_hours,0.5,2160,0.5),[skI,skL]=chk(C.skip_if_on_platform!==false,"Skip clips that are already on another "+acPlat(a.platform)+" account");
 const orgs=[["live","Live streams"],["vod","Past streams"]].map(([k,t])=>{const [i,l]=chk((C.origins||["live","vod"]).includes(k),t);i.dataset.k=k;return [i,l]});
 const W=a.watermark||{},[wmI,wmL]=chk(W.enabled!==false,"Watermark this account's posts"),wmT=el("input",{type:"text",value:W.text||"",maxlength:"40",placeholder:a.handle||a.name||a.id,autocapitalize:"off",spellcheck:"false"});
 const root=el("div",{class:"ac-set"});
 const adv=el("div",{class:"cgrid"});
 root.append(enL,
  el("div",{class:"cgrid"},
   fld("posts_per_day","Posts a day",ppd,"In 24 hours, at most "+ceil+" on "+acPlat(a.platform)+". Clips you post yourself always go out."),
   el("div",{class:"fld"},el("span",{class:"lab",text:"No automatic posts between"}),el("span",{text:String(L.quiet_hours||"").replace("-"," and ")+", "+String(L.quiet_tz||"").split("/").pop().replace(/_/g," ")+" time"}),el("div",{class:"help"},"This follows ",el("a",{href:"#settings/viewers",text:"your viewers"}),". Big moments that happen right now still go out.")),
   fld("min_score","Lowest score to post",ms,"The best clips go first. Clips under 5 never go out by themselves."),
   el("div",{class:"fld"},el("span",{class:"lab",text:"Only the best"}),bgL)),
  el("details",{class:"adv"},el("summary",{text:"Advanced"}),adv));
 adv.append(
   fld("min_gap_min","Shortest time between posts (minutes)",gmin),
   fld("max_gap_min","Longest time between posts (minutes)",gmax,"Clipper picks a random time between the two, shorter when it is behind."),
   fld("per_streamer_daily","Most posts a day from one streamer",psd,"Live and past streams count together. Big moments, and a streamer who is doing well, may go up to 10 over it."),
   fld("ramp","Slow start (posts a day for week 1, week 2, ...)",ramp,"The last number stays. Empty = no slow start."),
   fld("ramp_start","Slow start begins on",rst,"Empty = the day of the first post."),
   fld("max_age_hours","Oldest clip to post (hours)",age),
   fld("streamers","Only these streamers",st.node,"Empty = all."),
   el("div",{class:"fld"},el("span",{class:"lab",text:"Post clips from"}),el("div",{class:"inl"},...orgs.map(x=>x[1])),slot("origins")),
   el("div",{class:"fld"},el("span",{class:"lab",text:"No doubles"}),skL),
   el("div",{class:"fld"},el("span",{class:"lab",text:"Watermark"}),wmL),fld("watermark","Watermark text",wmT,"Empty = the name of this account."));
 let ytG=null,igG=null;
 if(a.platform==="youtube"){const y=a.youtube||{};
  const pv=el("select",{});for(const v of["public","unlisted","private"])pv.append(el("option",{value:v,text:v}));pv.value=y.privacy||"public";
  const cat=el("input",{type:"text",value:y.category_id||"20",inputmode:"numeric",maxlength:"4"});
  ytG={pv,cat};
  adv.append(fld("privacy","Who can see new posts",pv),fld("category_id","YouTube category number",cat,"20 = Gaming."))}
 else if(a.platform==="instagram"){const [i,l]=chk((a.instagram||{}).share_to_feed!==false,"Also share Reels to the feed");igG=i;adv.append(el("div",{class:"fld"},l,slot("share_to_feed")))}
 const save=el("button",{class:"cbtn",type:"button",text:"Save settings"}),sm=el("span",{class:"cmsg",role:"status"});
 root.append(el("div",{class:"csave"},save,sm));
 const clearMsgs=()=>{for(const s of Object.values(slots)){s.textContent="";s.className="fmsg"}sm.textContent="";sm.className="cmsg"};
 const keyFor=(t,warn)=>{const x=t.toLowerCase();
  if(warn){if(/posts a day|per day/.test(x))return "posts_per_day";if(/gap/.test(x))return "min_gap_min";return null}
  for(const k of Object.keys(slots).sort((p,q)=>q.length-p.length))if(x.includes(k))return k;
  if(/ramp/.test(x))return "ramp";if(/gap/.test(x))return "min_gap_min";return null};
 const put=(t,cls,warn)=>{const k=keyFor(t,warn);if(k&&slots[k]){slots[k].textContent=(slots[k].textContent?slots[k].textContent+" ":"")+t;slots[k].className="fmsg "+cls;const d=slots[k].closest("details");if(d)d.open=true;return true}return false};
 save.onclick=async()=>{clearMsgs();
  const N=x=>x.value.trim()===""?null:Number(x.value);
  const rampArr=ramp.value.split(/[\s,]+/).filter(Boolean).map(Number);
  const body={enabled:enI.checked,
   limits:{posts_per_day:N(ppd),min_gap_min:N(gmin),max_gap_min:N(gmax),per_streamer_daily:N(psd),ramp:rampArr,ramp_start:rst.value||""},
   criteria:{min_score:N(ms),bangers_only:bgI.checked,streamers:st.get(),origins:orgs.filter(x=>x[0].checked).map(x=>x[0].dataset.k),max_age_hours:N(age),skip_if_on_platform:skI.checked},
   watermark:{enabled:wmI.checked,text:wmT.value.trim()}};
  if(ytG)body.youtube={privacy:ytG.pv.value,category_id:ytG.cat.value.trim()};
  if(igG)body.instagram={share_to_feed:igG.checked};
  if(rampArr.some(n=>!Number.isFinite(n))){put("ramp must be whole numbers like 20, 25, 30","bad");msg(sm,"Not saved.","bad");return}
  save.disabled=true;msg(sm,"Saving...");
  try{const r=await post("/api/accounts/"+encodeURIComponent(a.id),body);
   const i=AC.accounts.findIndex(x=>x.id===a.id);if(i>=0)AC.accounts[i]=r.account;a=r.account;
   const rest=[];for(const w of r.warnings||[])if(!put(w,"warn",true))rest.push(w);
   msg(sm,((r.warnings||[]).length?"Saved. See the notes above. ":"Saved. ")+(r.forecast||""),/ 0 of /.test(r.forecast||"")?"warn":"ok");
   if(rest.length){msg(sm,"Saved. "+rest.join(" ")+" "+(r.forecast||""),"warn")}
   renderAccounts()}
  catch(err){if(!put(err.message,"bad")){} msg(sm,"Not saved: "+err.message,"bad")}
  finally{save.disabled=false}};
 return root}

// Google sends the browser back to 127.0.0.1: from another device that page is not there, so its address is brought here by hand
const HERE=/^(localhost$|127\.|\[::1\])/.test(location.hostname);
$("#ac-back").hidden=HERE;
window.googleSignIn=id=>{const u="/oauth/google/start?account="+encodeURIComponent(id);if(HERE){location.href=u;return}
 window.open(u,"_blank","noopener");location.hash="#settings/accounts";$("#ac-back").open=true;msg("#ac-back-msg","");setTimeout(()=>{$("#ac-back").scrollIntoView({behavior:"smooth",block:"center"});$("#ac-back-in").focus({preventScroll:true})},60)};
$("#ac-back-f").onsubmit=e=>{e.preventDefault();let u=null;try{u=new URL(val("#ac-back-in").trim())}catch(x){}
 if(!u||u.pathname!=="/oauth/google/callback"){msg("#ac-back-msg","This is not the right address. It begins with http://127.0.0.1 and stands in the Google tab.","bad");return}
 location.href=u.pathname+u.search};
// ---- one card (head part is rebuilt on every refresh; the settings part is built once and kept so edits survive)
function renderHead(a,head){
 head.replaceChildren();
 const top=el("div",{class:"ac-top"});
 top.append(el("span",{class:"plat "+a.platform,text:acPlat(a.platform)}),el("span",{class:"nm",text:a.name||a.id}));
 if(a.handle)top.append(el("span",{class:"help",text:a.handle}));
 top.append(el("span",{class:"sp"}));
 if(!a.enabled)top.append(el("span",{class:"badge",text:"off"}));
 const stl={connected:["ok","Connected"],not_connected:["warn","Not connected"],expired:["bad","Sign in again"],error:["bad","Error"]}[a.state]||["","unknown"];
 top.append(el("span",{class:"badge "+stl[0],text:stl[1]+(a.state==="error"&&a.error?": "+a.error:"")}));
 if(a.state!=="error"&&a.error)top.append(el("span",{class:"badge warn",text:a.error}));
 if(a.paused_reason)top.append(el("span",{class:"badge warn",text:"paused: "+a.paused_reason}));
 head.append(top);
 const row=el("div",{class:"ac-row"}),seg=el("div",{class:"seg",role:"group","aria-label":"Posting mode"});
 for(const [m,t] of [["manual","Manual"],["auto","Auto"]]){const b=el("button",{type:"button",text:t});if(a.mode===m)b.className="on";
  b.onclick=async()=>{if(a.mode===m)return;seg.querySelectorAll("button").forEach(x=>x.disabled=true);
   try{const r=await post("/api/accounts/"+encodeURIComponent(a.id),{mode:m});const i=AC.accounts.findIndex(x=>x.id===a.id);if(i>=0)AC.accounts[i]=r.account;toast(m==="auto"?`${a.name} now posts by itself. ${paceWhy(r.account.pace)}`:a.name+" is on Manual");renderAccounts()}
   catch(e){toast(e.message,true);renderAccounts()}};seg.append(b)}
 row.append(seg,el("span",{text:paceSum(a.pace)}));
 if(a.platform==="youtube"&&a.state==="connected"&&!a.remote_id)row.append(el("span",{class:"help",text:"Posting works. Press “Sign in again” once, and Clipper can also show the channel name and look whether an upload arrived."}));
 head.append(row,el("div",{class:a.pace.alert?"fmsg warn":"help",text:paceWhy(a.pace)}));
 if(a.mode==="auto"){const q=el("ol",{class:"ac-q"});for(const c of (a.queue||[]).slice(0,5))q.append(el("li",{text:(c.score!=null?Number(c.score).toFixed(1)+"  ":"")+(c.title||c.id)+(c.streamer?"  ("+c.streamer+")":"")}));
  if(q.children.length)head.append(el("div",{},el("div",{class:"help",text:"Up next in the queue"}),q))}
 const acts=el("div",{class:"ac-row"}),msgEl=el("span",{class:"cmsg",role:"status"});
 const test=el("button",{class:"cbtn sec",type:"button",text:"Test"});
 const am=acMsg[a.id];if(am){msgEl.textContent=am.text;msgEl.className="cmsg "+am.cls}
 test.onclick=async()=>{test.disabled=true;msg(msgEl,"Testing...");
  try{const rr=await fetch("/api/accounts/"+encodeURIComponent(a.id)+"/test",{method:"POST",headers:{"X-Review":"1","Content-Type":"application/json"},body:"{}"});let r={};try{r=await rr.json()}catch(x){}
   acMsg[a.id]={text:(r.message||r.error||("HTTP "+rr.status)),cls:r.ok?"ok":"bad"};loadAccounts().catch(()=>{});msg(msgEl,acMsg[a.id].text,acMsg[a.id].cls)}
  catch(e){acMsg[a.id]={text:e.message,cls:"bad"};loadAccounts().catch(()=>{});msg(msgEl,e.message,"bad")}finally{test.disabled=false}};
 const rc=el("button",{class:"cbtn"+(a.state==="connected"?" sec":""),type:"button",text:"Sign in again"});
 rc.onclick=()=>{if(a.platform==="youtube"){if(!(AC.google||{}).client_secret){toast("Add the Google file first, under Add a YouTube channel.",true);$("#ac-yt").open=true;$("#ac-yt").scrollIntoView({behavior:"smooth",block:"center"});return}
   googleSignIn(a.id)}
  else{openTokenBox(a.connection);$("#ac-ig").open=true;$("#ac-ig").scrollIntoView({behavior:"smooth",block:"center"})}};
 const sb=el("button",{class:"cbtn sec",type:"button",text:acOpen.has(a.id)?"Hide settings":"Settings"});
 sb.onclick=()=>{if(acOpen.has(a.id))acOpen.delete(a.id);else acOpen.add(a.id);renderAccounts()};
 const tw=twentyBtn(a);
 const rm=el("button",{class:"cbtn dng",type:"button",text:"Remove"});
 rm.onclick=async()=>{if(!confirm("Remove "+(a.name||a.id)+" from Clipper?"+(a.platform==="youtube"?" Its stored YouTube login is deleted too.":" The connection to Instagram stays until you remove it below.")+" Posts already made stay in your history."))return;
  rm.disabled=true;try{await post("/api/accounts/"+encodeURIComponent(a.id)+"/remove",{});acOpen.delete(a.id);toast("Removed "+(a.name||a.id));await loadAccounts()}catch(e){toast(e.message,true);rm.disabled=false}};
 acts.append(...(a.state==="connected"?[sb,...(tw?[tw]:[]),test,rc]:[rc,sb,...(tw?[tw]:[]),test]),rm,msgEl);head.append(acts);
 if(acTwenty.has(a.id)&&tw)head.append(twentyBox(a));
 if(!acOpen.has(a.id))for(const w of a.warnings||[])head.append(el("div",{class:"fmsg warn",text:w}))}
const acOpen=new Set(),acMsg={},acTwenty=new Set();let acSeen=false;
// ---- "Post 20 a day": shows what would change, changes it only after a second press
const TWENTY={posts_per_day:"Posts a day",min_gap_min:"Shortest time between posts (minutes)",max_gap_min:"Longest time between posts (minutes)",per_streamer_daily:"Most posts a day from one streamer",
 ramp:"Slow start",min_score:"Lowest score to post",bangers_only:"Post only bangers",max_age_hours:"Oldest clip to post (hours)"};
function twentyBtn(a){if(!Object.keys(a.twenty||{}).length)return null;
 const b=el("button",{class:"cbtn sec",type:"button",text:"Post 20 a day","aria-expanded":String(acTwenty.has(a.id))});
 b.onclick=()=>{if(acTwenty.has(a.id))acTwenty.delete(a.id);else acTwenty.add(a.id);renderAccounts()};return b}
function twentyBox(a){
 const say=v=>v===true?"on":v===false?"off":Array.isArray(v)?(v.length?v.join(", "):"none"):v===""||v==null?"none":String(v),ul=el("ul",{class:"ac-q"});
 for(const g of ["limits","criteria"])for(const [k,v] of Object.entries(a.twenty[g]||{}))ul.append(el("li",{text:TWENTY[k]+": "+say((a[g]||{})[k])+" → "+say(v)}));
 const ok=el("button",{class:"cbtn",type:"button",text:"Change these settings"}),no=el("button",{class:"cbtn sec",type:"button",text:"Cancel"}),m=el("span",{class:"cmsg",role:"status"});
 no.onclick=()=>{acTwenty.delete(a.id);renderAccounts()};
 ok.onclick=async()=>{ok.disabled=true;try{const r=await post("/api/accounts/"+encodeURIComponent(a.id),a.twenty);const i=AC.accounts.findIndex(x=>x.id===a.id);if(i>=0)AC.accounts[i]=r.account;
   acTwenty.delete(a.id);acOpen.delete(a.id);toast(a.name+" can now post up to "+r.account.cap+" a day");renderAccounts()}
  catch(e){msg(m,"Not changed: "+e.message,"bad");ok.disabled=false}};
 return el("div",{class:"ac-twenty"},el("div",{class:"help",text:"This changes the settings of "+(a.name||a.id)+". Everything else stays. "+(a.mode==="auto"?"This account is on Auto, so posting starts at once.":"This account stays on Manual, so nothing goes out until you switch it to Auto.")}),ul,el("div",{class:"ac-row"},ok,no,m))}
function renderAccounts(){
 if(!AC)return;const box=$("#ac-list"),accs=AC.accounts||[];
 // summary and secret storage line
 const yt=accs.filter(a=>a.platform==="youtube").length,ig=accs.filter(a=>a.platform==="instagram").length,au=accs.filter(a=>a.mode==="auto"&&a.enabled).length;
 $("#ac-sum").textContent=accs.length?`${yt} YouTube, ${ig} Instagram, ${au} on Auto`:"no accounts yet";
 $("#ac-store").textContent=AC.secret_backend==="keychain"?"Kept in the password store of the server.":"Kept in protected files on the server that only Clipper can read.";
 if(!acSeen){acSeen=true;$("#ac-yt").open=!accs.length}
 // cards
 const have=new Map([...box.querySelectorAll(":scope>.ac-card")].map(c=>[c.dataset.id,c]));
 const ids=new Set(accs.map(a=>a.id));for(const [id,c] of have)if(!ids.has(id)){c.remove();have.delete(id)}
 let prev=null;
 for(const a of accs){let c=have.get(a.id);
  if(!c){c=el("div",{class:"ac-card","data-id":a.id},el("div",{class:"ac-head",style:"display:flex;flex-direction:column;gap:10px"}));have.set(a.id,c)}
  renderHead(a,c.querySelector(".ac-head"));
  let set=c.querySelector(".ac-set");
  if(acOpen.has(a.id)){if(!set){c.append(buildSettings(a))}}else if(set)set.remove();
  if(prev?prev.nextElementSibling!==c:box.firstElementChild!==c)box.insertBefore(c,prev?prev.nextElementSibling:box.firstChild);prev=c}
 if(!accs.length&&!box.querySelector(".help.none"))box.replaceChildren(el("div",{class:"help none",text:"No accounts yet. Add a YouTube channel or an Instagram account below."}));
 else if(accs.length)box.querySelectorAll(".help.none").forEach(x=>x.remove());
 renderYtAdd();renderIgAdd();renderOld()}

// ---- add a YouTube channel
const GUIDE_YT=[
 "Open console.cloud.google.com and sign in with the Google account that owns your channels.",
 "Create a new project (the project name at the top > New project). Any name works.",
 "APIs & Services > Library: search for YouTube Data API v3 and press Enable. Do the same for YouTube Analytics API, which shows Clipper how long people watch.",
 "APIs & Services > OAuth consent screen (in the newer console: Google Auth platform). User type External. Fill in the app name and your email, then add every Google account you will sign in with as a Test user.",
 "Press Publish app (Audience > Publish app, so it says In production). If you skip this, Google keeps the app in Testing and every YouTube login expires after 7 days, so you would have to reconnect each week. Google may say the app is unverified when you sign in: that is expected for your own app, choose Advanced and continue.",
 "Credentials > Create credentials > OAuth client ID > Application type: Desktop app > Create, then Download JSON.",
 "Upload that downloaded file below. It is checked, stored on the server and not shown again."];
let ytReplace=false;
function renderYtAdd(){
 const body=$("#ac-yt-body"),has=!!(AC.google||{}).client_secret;
 if(body.dataset.has===String(has)&&body.dataset.rep===String(ytReplace)&&body.children.length)return;
 body.dataset.has=String(has);body.dataset.rep=String(ytReplace);body.replaceChildren();
 const guide=el("details",{},el("summary",{class:"help",style:"cursor:pointer",text:"Step by step: get a Google client file (once)"}),el("ol",{class:"ac-guide",style:"margin-top:8px"},...GUIDE_YT.map(t=>el("li",{text:t}))));
 guide.open=!has;
 const up=()=>{const fi=el("input",{type:"file",accept:".json,application/json",id:"ac-cs-file"}),btn=el("button",{class:"cbtn",type:"button",text:"Upload the file"}),m=el("span",{class:"cmsg",role:"status"});
  btn.onclick=async()=>{const f=fi.files&&fi.files[0];if(!f){msg(m,"Choose the downloaded file first.","bad");return}
   if(f.size>16384){msg(m,"That is not the right file: it is too large.","bad");return}
   btn.disabled=true;msg(m,"Checking...");
   try{const text=await f.text();const r=await post("/api/google/client-secret",{json:text});msg(m,"Saved.","ok");ytReplace=false;toast("Google file saved");await loadAccounts()}
   catch(e){msg(m,e.message,"bad")}finally{fi.value="";btn.disabled=false}};
  return el("div",{class:"inl"},fi,btn,m)};
 if(!has){body.append(el("div",{class:"help",text:"Connecting a channel needs a one-time Google client file. It takes about five minutes."}),guide,up())}
 else{
  const cn=el("button",{class:"cbtn",type:"button",text:"Connect a YouTube channel"});cn.onclick=()=>googleSignIn("new");
  body.append(el("div",{},cn),
   el("div",{class:"help",text:"Google will ask which channel; pick a brand channel to add it. Repeat for each channel."}),guide);
  const rp=el("button",{class:"cbtn sec",type:"button",text:ytReplace?"Cancel":"Replace the Google client file"});rp.onclick=()=>{ytReplace=!ytReplace;renderYtAdd()};
  body.append(el("div",{},rp));if(ytReplace)body.append(up())}}

// ---- add Instagram accounts
const GUIDE_IG=[
 "The Instagram account must be a Professional account: Instagram app > Settings > Account type and tools > Switch to professional > Creator.",
 "Create a Meta developer app at developers.facebook.com > My Apps > Create app, with the Instagram use case (Manage messaging & content on Instagram). The app needs a Business portfolio for the Unified login tab to show.",
 "Open Use cases > Customize > API setup with Unified login > Create new configuration > Edit permissions. Turn on instagram_content_publish (and instagram_manage_insights if you want stats), keep the ones it insists on, and set the access token expiration to Never if offered. Use this configuration.",
 "Under Generate access tokens press Add account and invite the Instagram account as an Instagram Tester. Accept it on instagram.com > Settings > Website permissions > Apps and websites > Tester Invites.",
 "Press Generate token next to the account (this is a system user token, set to Never expire). The token is shown once: copy it.",
 "Paste it below and press Connect. Then press Add next to each Instagram account you want to post to. Never paste the token anywhere else."];
let igFound=null,igTokenFor=null,igMsg={text:"",cls:""};
function foundList(connId,accts){
 const w=el("div",{});w.append(el("div",{class:"help",text:accts.length?"Instagram accounts this token can reach:":"This token does not reach any Instagram account. Check the permissions and that the account is a Professional account and an Instagram Tester."}));
 for(const x of accts){const b=el("button",{class:"cbtn",type:"button",text:"Add"});
  const row=el("div",{class:"found-row"},el("span",{text:"@"+String(x.username||x.id).replace(/^@/,"")}));
  if(x.added)row.append(el("span",{class:"help",text:"already added"}));
  else{b.onclick=async()=>{b.disabled=true;try{const r=await post("/api/instagram/add",{connection:connId,ig_user_id:x.id});x.added=true;toast("Added @"+String(x.username||x.id).replace(/^@/,""));acOpen.add(r.account.id);await loadAccounts()}catch(e){toast(e.message,true);b.disabled=false}};row.append(b)}
  w.append(row)}
 return w}
function openTokenBox(connId){igTokenFor=connId;renderIgAdd(true)}
function tokenForm(connId,label){
 const tok=el("input",{type:"password",class:"cp-in",style:"flex:1;min-width:220px",placeholder:"Paste the access token",autocomplete:"new-password",autocapitalize:"off",spellcheck:"false","data-lpignore":"true"});
 tok.value="";const btn=el("button",{class:"cbtn",type:"button",text:label}),m=el("span",{class:"cmsg",role:"status"});
 const run=async()=>{const v=tok.value.trim();if(!v){msg(m,"Paste the token first.","bad");return}
  btn.disabled=true;msg(m,"Checking with Meta...");
  try{const body={token:v};if(connId)body.connection=connId;const r=await post("/api/meta/connect",body);
   igFound={conn:r.connection,accounts:r.accounts||[]};igTokenFor=null;igMsg={text:connId?"Token replaced.":"Connected.",cls:"ok"};await loadAccounts();renderIgAdd(true)}
  catch(e){msg(m,e.message,"bad")}finally{tok.value="";btn.disabled=false}};
 btn.onclick=run;tok.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();run()}});
 return el("div",{class:"inl"},tok,btn,m)}
function renderIgAdd(force){
 const body=$("#ac-ig-body"),conns=AC.connections||[];
 const sig=JSON.stringify([conns.map(c=>[c.id,c.state,c.days_left,c.accounts]),igFound,igTokenFor,igMsg]);
 const ae=document.activeElement;if(!force&&body.dataset.sig===sig)return;
 if(!force&&ae&&body.contains(ae)&&ae.tagName==="INPUT"&&ae.value)return; // never wipe a half typed token on a background refresh
 body.dataset.sig=sig;body.replaceChildren();
 const guide=el("details",{},el("summary",{class:"help",style:"cursor:pointer",text:"Step by step: get an Instagram access token (Unified login)"}),el("ol",{class:"ac-guide",style:"margin-top:8px"},...GUIDE_IG.map(t=>el("li",{text:t}))));
 guide.open=!conns.length;
 body.append(guide);
 if(igMsg.text){body.append(el("div",{class:"cmsg "+igMsg.cls,text:igMsg.text}))}
 body.append(el("div",{class:"help",text:"Paste a token to connect. It is checked, stored on the server and never shown again."}),tokenForm(null,"Connect"));
 if(igFound&&igFound.conn){body.append(foundList(igFound.conn,igFound.accounts))}
 if(conns.length){
  body.append(el("h4",{text:"Connections",style:"margin:6px 0 0;font-size:13px;color:var(--dim);font-weight:600"}));
  for(const c of conns){
   const k=c.state==="connected"?"ok":c.state==="expired"?"bad":"warn";
   const row=el("div",{class:"conn-row"},el("b",{text:(c.label||"Connection")+" ("+c.id+")"}),el("span",{class:"badge "+k,text:c.state==="connected"?"connected":c.state==="expired"?"token expired":"not connected"}),
    el("span",{class:"help",text:(c.token_kind==="system_user"?"never expires":(c.days_left!=null?"~"+Number(c.days_left).toFixed(0)+" days left":"expiry unknown"))+(c.accounts&&c.accounts.length?" · used by "+c.accounts.map(id=>(acById(id)||{}).name||id).join(", "):" · no accounts added")}));
   const re=el("button",{class:"cbtn sec",type:"button",text:"Re-list accounts"}),rp=el("button",{class:"cbtn sec",type:"button",text:"Replace token"}),rm=el("button",{class:"cbtn dng",type:"button",text:"Remove"});
   re.onclick=async()=>{re.disabled=true;try{const r=await j("/api/meta/"+encodeURIComponent(c.id)+"/accounts");igFound={conn:c.id,accounts:r.accounts||[]};igMsg={text:"",cls:""};renderIgAdd(true)}catch(e){toast(e.message,true);re.disabled=false}};
   rp.onclick=()=>{igTokenFor=igTokenFor===c.id?null:c.id;renderIgAdd(true)};
   rm.onclick=async()=>{
    if(!confirm("Remove the connection "+(c.label||c.id)+"? Its token is deleted."))return;rm.disabled=true;
    try{await post("/api/meta/"+encodeURIComponent(c.id)+"/remove",{});toast("Connection removed");igFound=null;await loadAccounts()}
    catch(e){
     if(c.accounts&&c.accounts.length&&confirm("These accounts use that connection: "+c.accounts.map(id=>(acById(id)||{}).name||id).join(", ")+". Remove them too?")){
      try{await post("/api/meta/"+encodeURIComponent(c.id)+"/remove",{force:true});toast("Connection and accounts removed");igFound=null;await loadAccounts()}catch(e2){toast(e2.message,true);rm.disabled=false}}
     else{if(!(c.accounts&&c.accounts.length))toast(e.message,true);rm.disabled=false}}};
   row.append(re,rp,rm);body.append(row);
   if(igTokenFor===c.id){const f=tokenForm(c.id,"Save new token");f.style.padding="6px 0";body.append(f)}}}}

// ---- old token files
function renderOld(){
 const m=AC.migration||{},files=m.files_safe_to_delete_after_check||[],box=$("#ac-old"),body=$("#ac-old-body");
 box.hidden=!files.length;if(!files.length){body.replaceChildren();return}
 const sig=JSON.stringify(files);if(body.dataset.sig===sig)return;body.dataset.sig=sig;body.replaceChildren();
 const cmd="rm -- "+files.map(quoteSh).join(" ");
 const cp=el("button",{class:"cbtn sec",type:"button",text:"Copy command"});cp.onclick=async()=>{toast(await copyText(cmd)?"Command copied":"Could not copy; select the text and copy it.",false)};
 body.append(el("div",{text:"These older copies of your sign-ins are not needed any more. They can be deleted when every account passes its test:"}),
  el("ul",{style:"margin:0;padding-left:18px;font-size:13px"},...files.map(f=>el("li",{text:f}))),
  el("div",{class:"help",text:"Clipper never deletes them for you. To delete them, run this on the server:"}),
  el("pre",{class:"codebox",text:cmd}),el("div",{},cp))}

$("#ex").onclick=async()=>{const b=$("#ex");b.disabled=true;msg("#ex-msg","Copying...");try{const r=await post("/api/export",{});msg("#ex-msg",r.count?`${r.count} clip${r.count===1?"":"s"} copied to ${r.folder}`:"No clips are waiting.","ok")}catch(e){msg("#ex-msg",e.message,"bad")}finally{b.disabled=false}};
// ---------- messages on the phone
let PH=null;
function showPhone(d){PH=d;$("#ph-off").hidden=d.on;$("#ph-off").style.display=d.on?"none":"";$("#ph-box").hidden=!d.on;$("#ph-box").style.display=d.on?"flex":"none";$("#ph-n").textContent=d.a_day;$("#ph-url").value=d.url;$("#ph-topic").value=d.topic;$("#ph-save").hidden=true;[$("#ph-from").value,$("#ph-to").value]=d.night.split("-");
 const tap=/Android/.test(navigator.userAgent);$("#ph-tap").hidden=!tap;for(const x of document.querySelectorAll("#ph .ph-hand"))x.hidden=tap;
 if(d.on){const u=new URL(d.url);$("#ph-open").href=`ntfy://${u.host}/${d.topic}?display=Clipper${u.protocol==="http:"?"&secure=false":""}`}
 if(d.on&&d.failed)msg("#ph-msg","The last message did not get through. "+d.failed.why,"bad")}
const PHB=()=>({page:location.origin,tz:Intl.DateTimeFormat().resolvedOptions().timeZone});
async function loadPhone(){const d=await j("/api/phone");showPhone(d.on&&!d.page?await post("/api/phone",{on:true,url:d.url,...PHB()}):d)}
$("#ph-from").onchange=$("#ph-to").onchange=async()=>{const a=val("#ph-from"),b=val("#ph-to");if(!a||!b)return;try{showPhone(await post("/api/phone",{on:true,url:PH.url,night:a+"-"+b}));msg("#ph-msg","Night saved.","ok")}catch(e){msg("#ph-msg",e.message,"bad")}};
async function setPhone(on,url,said){msg("#ph-msg","Saving...");try{showPhone(await post("/api/phone",{on,url,...PHB()}));msg("#ph-msg",said,"ok")}catch(e){msg("#ph-msg",e.message,"bad")}}
$("#ph-on").onclick=()=>setPhone(true,"","Messages are on. Follow the three steps on your phone.");
$("#ph-stop").onclick=()=>setPhone(false,"","Messages are off.");
$("#ph-save").onclick=()=>setPhone(true,val("#ph-url"),"Address saved. Send a test to check it.");
$("#ph-url").addEventListener("input",()=>{$("#ph-save").hidden=val("#ph-url").trim()===PH.url});
$("#ph").addEventListener("click",async e=>{const b=e.target.closest("[data-ph]");if(!b)return;const t=b.dataset.ph;msg("#ph-msg",await copyText(val("#ph-"+t))?(t==="url"?"Address copied.":"Topic copied."):"Could not copy. Select the text and copy it yourself.")});
$("#ph-test").onclick=async()=>{const b=$("#ph-test");b.disabled=true;msg("#ph-msg","Sending...");
 try{await post("/api/phone/test",{});msg("#ph-msg","The server took the test. If your phone shows nothing within 10 seconds, the ntfy app is not subscribed to this topic, or the phone cannot reach the server address.","ok")}catch(e){msg("#ph-msg","Not sent. "+e.message,"bad")}finally{b.disabled=false}};
$("#ac-diag").onclick=async()=>{const b=$("#ac-diag");b.disabled=true;msg("#ac-diag-msg","Collecting...");
 try{const r=await fetch("/api/diagnostics");if(!r.ok)throw new Error("HTTP "+r.status);const t=await r.text();
  if(await copyText(t)){msg("#ac-diag-msg","Copied","ok")}else msg("#ac-diag-msg","Could not copy to the clipboard","bad")}
 catch(e){msg("#ac-diag-msg",e.message,"bad")}finally{b.disabled=false}};
route();
})();
"""


# ---------------------------------------------------------------------------------------------------------------
# Feed view: one clip at a time, vertical snap scroll. It reuses the review page's own functions and buttons
# (openPicker for "Post to...", the #list click handler for reject/restore) and never talks to the server itself.
# Every string from the data goes in with textContent (titles are AI text) or through esc().

FEED_CSS = r"""
:root{--fbar:48px}
.brain{grid-template-columns:repeat(2,minmax(0,1fr))}
#fbar{display:none;position:fixed;top:0;left:0;right:0;height:var(--fbar);z-index:9;background:var(--bg);border-bottom:1px solid var(--line);padding:0 12px;gap:8px;align-items:center;overflow-x:auto;white-space:nowrap}
#fbar select{background:var(--field);color:var(--txt);border:1px solid var(--line);border-radius:999px;padding:5px 8px;font:inherit;font-size:13px;max-width:130px;flex:none}
#fbar .fc{color:var(--dim);font-size:12px;flex:none;margin-left:auto}
body.feed:not(.cp){overflow:hidden}
body.feed:not(.cp) header{display:none}
body.feed:not(.cp) #fbar{display:flex}
body.cp #list.feed,body.cp #fbar{display:none}
#list.feed{display:block;position:fixed;top:var(--fbar);left:0;right:0;bottom:0;max-width:none;margin:0;padding:0;gap:0;overflow-y:auto;scroll-snap-type:y mandatory;overscroll-behavior:contain;background:#000;z-index:8}
#list.feed .slide{height:calc(100vh - var(--fbar));height:calc(100dvh - var(--fbar));scroll-snap-align:start;scroll-snap-stop:always;border:0;border-radius:0;box-shadow:none;background:#000;flex-direction:row;justify-content:center;align-items:center;gap:22px;padding:8px 16px;position:relative;overflow:hidden}
.slide .stage{position:relative;height:100%;aspect-ratio:9/16;max-width:100%;background:#0a0c10;border-radius:14px;overflow:hidden;flex:none;cursor:pointer}
.slide .stage video{width:100%;height:100%;max-height:none;aspect-ratio:auto;object-fit:contain;display:block;background:#000}
.slide .stage .prog{position:absolute;left:0;bottom:0;height:3px;width:0;background:var(--acc);pointer-events:none}
.slide .stage .pz{position:absolute;inset:0;display:none;align-items:center;justify-content:center;font-size:54px;color:#fffc;pointer-events:none;text-shadow:0 2px 12px #000}
.slide .stage.paused .pz{display:flex}
.slide .stage .mt{position:absolute;top:10px;right:10px;border:0;border-radius:999px;background:#000a;color:#fff;font:inherit;font-size:12px;padding:5px 10px;cursor:pointer}
.slide .novid{height:100%;width:100%;max-height:none}
.slide .ov{width:360px;max-width:100%;max-height:100%;overflow:auto;display:flex;flex-direction:column;gap:10px;background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px}
.slide .ft{margin:0;font-size:17px;line-height:1.3;font-weight:650;overflow-wrap:anywhere}
.slide .ov .meta{margin:0}
.slide .ov .row .b,.slide .ov .row .lnk{flex:1 1 auto}
.slide .ov .row{align-items:stretch}
.slide .ov .row .rej{flex:1 1 100%;order:1;margin:8px 0 0}   /* on a row of its own, away from Post */
.slide .kp{background:var(--acc-bg);color:var(--acc-text)}
@media(max-width:820px){
 #list.feed .slide{padding:8px 16px;display:grid;grid-template:minmax(0,1fr) auto/minmax(0,1fr);gap:6px}   /* the text stands below the picture: it hid the words on it */
 .slide .stage{width:100%;height:100%;min-height:0;aspect-ratio:auto;max-width:none}
 .slide .stage video{position:absolute;inset:0}
 .slide .ov{--txt:#f5f5f7;--dim:#b9b9c0;--chip:#ffffff22;--line:#ffffff2a;width:100%;max-height:46vh;border:0;border-radius:0;padding:4px 0 0;gap:7px;background:none}
 :root{--fbar:96px}   /* two rows: what is shown first, then how it is chosen */
 #fbar{gap:6px;padding:0 12px;flex-wrap:wrap;align-content:center;overflow:visible}
 #fbar::after{content:"";flex-basis:100%;order:1}
 #fbar select{order:2;flex:1 1 0;min-width:0;max-width:none;padding:5px 8px}
 #fbar .seg2 button{padding:6px 10px}
 .slide .ft{font-size:15px}
 .slide .ov .brain{grid-template-columns:repeat(3,minmax(0,1fr));gap:3px 8px}
 .slide .ov .bz{font-size:10px;gap:4px}
 .slide .ov .row .b,.slide .ov .row .lnk{padding:8px 6px;font-size:13px}
}
"""

FEED_HTML = r"""<div id="fbar" role="toolbar" aria-label="Feed controls"><span class="seg2"><button type="button" data-view="grid">List</button><button type="button" data-view="feed">One by one</button></span>
<select id="fstat" aria-label="Which clips"></select><select id="fnich" aria-label="Kind of clip"></select>
<select id="fsort" aria-label="Order"><option value="brain">Most appealing to viewers</option><option value="score">Highest score</option><option value="new">Newest first</option></select>
<span class="fc" id="fcnt"></span></div>"""

FEED_JS = r"""
(()=>{
const list=document.getElementById("list"),bar=document.getElementById("fbar");
const mk=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e};
let slides=[],rest=[],idx=0,curId="",muted=true,io=null;
const fstat=document.getElementById("fstat"),fnich=document.getElementById("fnich"),fsort=document.getElementById("fsort"),fcnt=document.getElementById("fcnt");
fsort.value=feedSort;
fsort.onchange=()=>{feedSort=fsort.value;saveF();render()};
fnich.onchange=()=>{nicheF=fnich.value;saveF();render()};
fstat.onchange=()=>{cur=fstat.value;location.hash=cur;lastSig="";showN=PAGE_N;load(true)};
function ensureSrc(v){if(v&&!v.getAttribute("src")&&v.dataset.src){v.preload="auto";v.src=v.dataset.src}}
function vidOf(i){return slides[i]?slides[i].querySelector("video"):null}
function setCount(){fcnt.textContent=slides.length?(idx+1)+" / "+(slides.length+rest.length):"0"}
function addSlides(n){for(const c of rest.splice(0,n)){const s=slide(c);slides.push(s);list.append(s);if(io)io.observe(s)}}
function activate(i){if(i<0||i>=slides.length)return;idx=i;curId=slides[i].dataset.id;if(i>=slides.length-5)addSlides(300);
 slides.forEach((s,k)=>{const v=s.querySelector("video");if(!v)return;
  if(k===i){ensureSrc(v);v.muted=muted;const p=v.play();if(p&&p.catch)p.catch(()=>{})}else if(!v.paused)v.pause()});
 ensureSrc(vidOf(i+1));setCount()}
window.feedSync=(shown,filtered)=>{
 const opt=(v,t,sel)=>{const o=document.createElement("option");o.value=v;o.textContent=t;o.selected=sel;return o};
 fstat.replaceChildren(...TABS.map(([k,l])=>opt(k,l+" ("+(counts[k]||0)+")",k===cur)));
 fnich.replaceChildren(...[...document.getElementById("nich").options].map(o=>opt(o.value,o.textContent,o.value===nicheF)));
 fsort.value=feedSort;fnich.hidden=document.getElementById("nich").hidden;
 if(view==="feed")fcnt.textContent=shown.length?(idx+1)+" / "+shown.length:"0"};
window.feedStop=()=>{if(io){io.disconnect();io=null}list.querySelectorAll("video").forEach(v=>{v.pause();v.removeAttribute("src");v.load()});slides=[]};
function toggle(v){if(!v)return;if(v.paused){const p=v.play();if(p&&p.catch)p.catch(()=>{})}else v.pause()}
function setMuted(m){muted=m;list.querySelectorAll("video").forEach(v=>v.muted=m);list.querySelectorAll(".mt").forEach(b=>b.textContent=m?"Sound off (m)":"Sound on (m)")}
function slide(c){
 const base="/media/"+encodeURIComponent(c.id),can=["pending","rejected","failed"].includes(c.status),vid=c.has_video;
 const s=mk("div","card slide"+(c.banger?" banger":"")+(c.sensitive?" sens":""));
 s.dataset.id=c.id;s.dataset.sens=c.sensitive?(c.sensitive_reason||"flagged"):"";
 const st=mk("div","stage");
 if(vid){const v=document.createElement("video");v.className="vid";v.muted=muted;v.loop=true;v.playsInline=true;v.preload="none";v.poster=base+"/thumb.jpg?v="+c.thumb_v;v.dataset.src=base+"/clip.mp4";
  const pr=mk("i","prog"),pz=mk("div","pz","▶"),mt=mk("button","mt",muted?"Sound off (m)":"Sound on (m)");mt.type="button";
  v.addEventListener("timeupdate",()=>{pr.style.width=(v.duration?v.currentTime/v.duration*100:0)+"%"});
  v.addEventListener("pause",()=>st.classList.add("paused"));v.addEventListener("play",()=>st.classList.remove("paused"));
  st.classList.add("paused");
  mt.onclick=e=>{e.stopPropagation();setMuted(!muted)};
  st.onclick=e=>{if(e.target===mt)return;if(!v.getAttribute("src"))ensureSrc(v);toggle(v)};
  st.append(v,pz,pr,mt)}
 else st.append(mk("div","novid",noVid(c)));
 const ov=mk("div","ov");
 ov.append(mk("h2","ft",c.title||""));
 const meta=mk("div","meta");
 if(c.banger)meta.append(mk("span","fire","Banger"));
 meta.append(mk("span","who",(c.star?"⭐ ":"")+(c.display_name||c.channel||"")));
 const sc=mk("span","chip","score "+(c.score!=null?Number(c.score).toFixed(1):"?"));meta.append(sc);
 const bb=document.createElement("span");bb.style.display="contents";bb.innerHTML=brainBadges(c);meta.append(bb);
 if(c.duration)meta.append(mk("span","",Math.round(c.duration)+" s"));
 ov.append(meta);
 const extra=document.createElement("div");extra.style.display="contents";extra.innerHTML=brainHtml(c)+sensesHtml(c);ov.append(extra);
 if(c.sensitive)ov.append(mk("div","warnb","Check before posting: "+(c.sensitive_reason||"flagged")));
 if(c.fault)ov.append(mk("div","err","This clip has a fault: "+c.fault+"."));
 else{const w=document.createElement("div");w.style.display="contents";w.innerHTML=whenHtml(c);ov.append(w)}
 if(c.error)ov.append(mk("div","err",c.error));
 const pc=document.createElement("div");pc.style.display="contents";pc.innerHTML=postChips(c);ov.append(pc);
 const row=mk("div","row");
 if(vid&&!c.fault&&c.status!=="uploading"&&!(c.series&&c.series.n>1&&!c.series.started)){const b=mk("button",c.status==="uploaded"?"b":"b post",c.status==="uploaded"?"Post again":"Post");b.dataset.a="postto";row.append(b)}
 const kp=mk("button","b kp","Next clip");kp.type="button";kp.onclick=()=>go(1);row.append(kp);
 if(c.status==="pending"||c.status==="failed"){const b=mk("button","b rej","Reject");b.dataset.a="reject";row.append(b)}
 if(vid&&(c.status==="rejected"||c.status==="failed")){const b=mk("button","b","Move to Up next");b.dataset.a="restore";row.append(b)}
 if(vid){const a=mk("a","lnk","Open");a.href=base+"/clip.mp4";a.target="_blank";a.rel="noopener";row.append(a)}
 ov.append(row);s.append(st,ov);return s}
window.feedRender=(shown,filtered)=>{
 const keepId=curId,keepIdx=idx;
 if(io){io.disconnect();io=null}
 list.querySelectorAll("video").forEach(v=>v.pause());
 list.replaceChildren();slides=[];
 if(!shown.length){list.append(mk("div","empty",filtered?"No clips match these filters.":"Nothing here."));fcnt.textContent="0";return}
 rest=[...shown];addSlides(Math.max(300,keepIdx+10));
 let ti=slides.findIndex(s=>s.dataset.id===keepId);if(ti<0)ti=Math.min(keepIdx,slides.length-1);
 list.style.scrollSnapType="none";list.scrollTop=ti*list.clientHeight;
 io=new IntersectionObserver(es=>{for(const e of es){
   if(e.isIntersecting&&e.intersectionRatio>=.6)activate(slides.indexOf(e.target));
   else if(!e.isIntersecting){const v=e.target.querySelector("video");if(v&&!v.paused)v.pause()}}},{root:list,threshold:[0,.6]});
 slides.forEach(s=>io.observe(s));
 requestAnimationFrame(()=>{list.style.scrollSnapType="";activate(ti)})};
function go(d){if(!slides.length)return;const n=Math.max(0,Math.min(slides.length-1,idx+d));slides[n].scrollIntoView({behavior:"smooth",block:"start"})}
document.addEventListener("keydown",e=>{
 if(view!=="feed"||document.body.classList.contains("cp")||e.metaKey||e.ctrlKey||e.altKey)return;
 const t=(e.target&&e.target.tagName)||"";if(t==="INPUT"||t==="TEXTAREA"||t==="SELECT")return;
 if(popId)return;
 const k=e.key;
 if(k==="ArrowDown"||k==="j"){e.preventDefault();go(1)}
 else if(k==="ArrowUp"||k==="k"){e.preventDefault();go(-1)}
 else if(k===" "){if(t==="BUTTON"||t==="A")return;e.preventDefault();toggle(vidOf(idx))}
 else if(k==="m"){setMuted(!muted)}
 else if(k==="Escape"){setView("grid")}});
document.addEventListener("visibilitychange",()=>{if(document.hidden)list.querySelectorAll("video").forEach(v=>v.pause())});
window.addEventListener("hashchange",()=>{if(document.body.classList.contains("cp"))list.querySelectorAll("video").forEach(v=>v.pause())});
})();
"""
