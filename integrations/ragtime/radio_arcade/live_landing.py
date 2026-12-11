"""Responsive read-only Arcade Live companion landing page (no RF controls)."""
from __future__ import annotations
from html import escape
from urllib.parse import urlsplit


def stream_href(value):
    """Optional operator-configured stream URL; never allow active schemes."""
    if not isinstance(value,str) or not value or len(value)>2048:return None
    if any(ord(c)<32 or ord(c)==127 or c=="\\" for c in value):return None
    try:
        parsed=urlsplit(value.strip())
        _=parsed.port
        if (parsed.scheme not in ('http','https') or not parsed.hostname
            or parsed.username or parsed.password or any(c in value for c in '\r\n\t')):
            return None
    except ValueError:return None
    return value.strip()


def landing_html(stream_url='', stream_label='Watch Live Stream'):
    url=stream_href(stream_url)
    if url:
        text=escape(str(stream_label or 'Watch Live Stream')[:60])
        link=(f'<a class="watch" href="{escape(url,quote=True)}" target="_blank" '
              f'rel="noopener noreferrer"><span class="play">▶</span>{text}<span class="east">↗</span></a>')
    else:
        link='<span class="watch off">Stream link not configured</span>'
    from .live_progression import badge_guide
    legend=''.join('<div class="badge-item"><span>'+escape(b['emoji'])+'</span><div><strong>'+escape(b['title'])+'</strong><div class="minor">'+escape(b['requirement'])+'</div></div></div>' for b in badge_guide())
    return _PAGE.replace('<!--WATCH-->',link).replace('<!--BADGES-->',legend)


_PAGE='''<!doctype html>
<html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<link rel="icon" href="/arcade-brand-icon.png"><title>Radio Arcade Live · On-Air Game Show</title>
<meta name="description" content="Follow the live amateur radio game show. View the current question, public results and SDR rotation. Play over radio."/>
<meta name="referrer" content="no-referrer"/>
<style>
:root{color-scheme:dark;--bg:#050509;--paper:#141424;--line:#30304a;--txt:#f5f7ff;--dim:#9292ae;--mint:#49e4b2;--gold:#ffcf78;--blue:#5cbfff;--pink:#ff81ad}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse 100% 55% at 65% 0%,#7928ff40,transparent 85%),radial-gradient(ellipse 80% 80% at 0% 110%,#ff00d41c,transparent 75%),var(--bg);color:var(--txt);font-family:system-ui,-apple-system,'Segoe UI',sans-serif;min-height:100vh}
body:before{content:"";position:fixed;inset:0;pointer-events:none;background-image:linear-gradient(#8ad0ed06 1px,transparent 1px),linear-gradient(90deg,#8ad0ed06 1px,transparent 1px);background-size:80px 80px;z-index:-1}
.wrap{max-width:1240px;padding:27px 24px 70px;margin:0 auto}.header,.brand,.statusline,.topline,.session,.meta,.selection,.numbers,.bottom{display:flex;align-items:center;justify-content:space-between;gap:14px}.header{margin-bottom:22px}.brand{justify-content:flex-start;gap:14px}.brand-icon{border:1px solid #50dcba83;background:#124c56;border-radius:17px;width:60px;height:60px;display:grid;place-items:center;color:var(--mint);font-size:31px;box-shadow:0 0 38px #31d1b921}.brand h1{font-size:27px;line-height:1;letter-spacing:.05em;margin:0;font-weight:900}.brand p{font-size:11px;letter-spacing:.24em;color:var(--dim);font-weight:800;margin:9px 0 0}.livepill{font-size:13px;font-weight:850;letter-spacing:.1em;background:#1a4a46;color:var(--mint);border:1px solid #3c8e79;border-radius:50px;padding:10px 16px}.livepill::before{content:"";display:inline-block;width:8px;height:8px;background:var(--mint);border-radius:50%;margin-right:9px;box-shadow:0 0 15px var(--mint)}
.hero{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(300px,.6fr);gap:20px}.card{background:linear-gradient(145deg,#1d1d32,#141424);border:1px solid #375976a8;box-shadow:0 13px 38px #0008,inset 0 1px 0 #ffffff12;border-radius:24px;padding:25px;overflow:hidden}.overline{font-size:11px;letter-spacing:.18em;font-weight:900;color:var(--mint);text-transform:uppercase;margin:0 0 12px}.topline{align-items:start;gap:16px}.tag{color:var(--gold);font-size:12px;font-weight:850;text-transform:uppercase;border:1px solid #725c40;background:#4b3b282d;padding:7px 10px;border-radius:9px;white-space:nowrap}.prompt{font-size:clamp(24px,3vw,38px);font-weight:850;line-height:1.19;letter-spacing:-.025em;margin:12px 0 25px;overflow-wrap:anywhere}.choices{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}.choice{display:flex;align-items:center;gap:13px;min-height:69px;background:#0d2234;border:1px solid #31516a;border-radius:13px;padding:12px 14px;font-size:15px;font-weight:650;overflow-wrap:anywhere}.choice b{flex:none;background:var(--mint);color:#071b27;border-radius:9px;display:grid;place-items:center;width:36px;height:36px}.choice:nth-child(2) b{background:var(--blue)}.choice:nth-child(3) b{background:var(--gold)}.choice:nth-child(4) b{background:var(--pink)}.choice.winner{border-color:var(--mint);background:#16433e}.choice.winner:after{content:'✓';color:var(--mint);margin-left:auto}.footerline{border-top:1px solid #38566a;margin-top:24px;padding-top:18px;color:var(--dim);font-size:13px}.callout{font-size:12px;color:var(--dim);margin-top:12px}
.digit{font-size:clamp(40px,5vw,65px);font-weight:950;letter-spacing:.045em;line-height:1.18}.codes{color:var(--dim);font-size:13px;margin:6px 0 17px;overflow-wrap:anywhere}.codeblock{padding:17px;border:1px solid #537086a5;border-radius:16px;background:#0b1c2d}.time{color:var(--gold);font-weight:900;font-size:clamp(30px,3vw,47px);font-variant-numeric:tabular-nums;letter-spacing:.015em}.micro{color:var(--dim);font-size:12px;font-weight:850;letter-spacing:.14em;text-transform:uppercase}.watch{display:flex;align-items:center;justify-content:center;gap:12px;text-decoration:none;background:var(--mint);color:#05201d;font-weight:900;border-radius:14px;padding:16px;margin-top:19px;box-shadow:0 8px 30px #32d2a82e;transition:filter .15s,transform .15s}.watch:hover{filter:brightness(1.08);transform:translateY(-2px)}.watch .play{font-size:17px}.watch .east{margin-left:auto}.watch.off{background:#25394b;box-shadow:none;color:#9db3c2}
.lower{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:20px}.small-title{font-size:17px;font-weight:850;margin:0 0 15px}.detail{font-size:15px;color:#d3eaf6;margin:4px 0}.minor{color:var(--dim);font-size:12px}.answer{color:var(--gold);font-size:20px;font-weight:800;line-height:1.4;overflow-wrap:anywhere}.lastprompt{color:var(--dim);margin-top:10px;font-size:14px}.scoreline{display:flex;justify-content:space-between;padding:9px 0;border-bottom:1px solid #39546b63;font-variant-numeric:tabular-nums}.scoreline:first-child{color:var(--gold)}.statusline{color:var(--dim);font-size:13px;margin:0 0 12px}.bottom{font-size:12px;color:var(--dim);margin-top:25px;align-items:flex-start;line-height:1.7}.loading{color:var(--dim)}.hidden{display:none!important}#next{margin-top:13px}#statusline{font-weight:700}.footnote{margin:13px 0 0;color:var(--dim);font-size:13px;line-height:1.6}.idle-panel{padding:22px;border-radius:16px;background:linear-gradient(130deg,#123b46,#102638);border:1px solid #4d8b8788;margin-top:12px}.idle-symbol{display:inline-grid;place-items:center;width:45px;height:45px;border-radius:14px;background:#237064;color:#cbfff0;font-size:25px;margin-bottom:14px}.idle-panel h3{font-size:22px;margin:0 0 10px}.idle-panel p{color:#bad0de;font-size:15px;line-height:1.65;margin:0}.standby-note{color:var(--gold);margin:15px 0 0;line-height:1.5;font-size:15px;font-weight:700}.show-date{font-size:18px;color:var(--mint);font-weight:800;margin:8px 0 0;line-height:1.3}
@media(max-width:790px){.hero,.lower{grid-template-columns:1fr}.wrap{padding:18px 13px 50px}.card{padding:19px;border-radius:17px}.brand h1{font-size:22px}.brand-icon{width:48px;height:48px}.livepill{font-size:11px}.choices{grid-template-columns:1fr}.choice{min-height:56px}.header{margin-bottom:17px}.bottom{display:block}}
@media(prefers-reduced-motion:reduce){.watch{transition:none}}
.badge-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin-top:12px}.badge-item{display:flex;gap:10px;align-items:center;padding:10px;border:1px solid var(--line);border-radius:10px}.badge-item>span{font-size:23px}.badge-guide{margin-top:15px;padding-top:12px;border-top:1px solid var(--line)}.badge-guide summary{cursor:pointer;color:var(--mint);font-weight:700}.records-summary{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0 20px}.record-counter{flex:1;min-width:110px;background:#0d2234;border:1px solid var(--line);border-radius:12px;padding:12px}.record-counter strong{display:block;font-size:25px;color:var(--mint);font-variant-numeric:tabular-nums}.records-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}.record-card{border:1px solid var(--line);background:#0d2234;border-radius:14px;padding:14px;min-width:0}.record-card h3{font-size:15px;margin:0 0 4px}.record-card .minor{min-height:30px}.record-card .scoreline{font-size:14px;gap:8px}.record-card .scoreline span{white-space:nowrap}.scope-switch{display:flex;gap:6px;flex-wrap:wrap}.scope-switch button{border:1px solid var(--line);background:#0d2234;color:var(--txt);padding:9px 13px;border-radius:8px;font-weight:700;cursor:pointer}.scope-switch button[aria-pressed=true]{background:var(--mint);color:#05201d;border-color:var(--mint)}.record-head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap}#copy-code{background:#163d43;color:var(--mint);border:1px solid #45766e;border-radius:8px;padding:9px 14px;font:inherit;font-weight:700;cursor:pointer}
#copy-code:focus-visible{outline:3px solid var(--gold);outline-offset:3px}
#clock.last-call{color:var(--pink)}
.brand-logo{width:clamp(82px,14vw,176px);height:auto;display:block}
.weatherpill{font-size:12px;font-weight:850;letter-spacing:.06em;border-radius:50px;padding:8px 14px;border:1px solid #475569;background:#1e293b;color:#cbd5e1}
.weatherpill.storm{background:#451a03;color:#fbbf24;border-color:#f59e0b;animation:wpulse 1.8s ease-in-out infinite}
.weatherpill.flare{background:#450a0a;color:#f87171;border-color:#ef4444;animation:wpulse 1.0s ease-in-out infinite}
.weatherpill.flux{background:#064e3b;color:#34d399;border-color:#10b981}
.weatherpill.quiet{background:#0c253d;color:#60a5fa;border-color:#3b82f6}
@keyframes wpulse{0%,100%{opacity:.85}50%{opacity:1;box-shadow:0 0 14px currentColor}}
</style></head><body><main class="wrap">
<header class="header"><div class="brand"><img class="brand-logo" src="/arcade-brand-logo.png" alt=""><div><h1>RADIO ARCADE <span style="color:var(--mint)">LIVE</span></h1><p>THE ON-AIR GAME SHOW</p></div></div><div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap"><span class="weatherpill hidden" id="weather-pill"></span><span class="livepill" id="status-pill">CONNECTING</span></div></header>
<div class="hero"><section class="card" aria-labelledby="current-title"><div class="topline"><div><p class="overline">NOW PLAYING</p><div class="micro" id="game-title">Waiting for the show</div></div><span class="tag" id="phase">STANDBY</span></div><h2 class="prompt" id="current-title">Tuning into the game…</h2><div class="idle-panel hidden" id="idle-panel"><span class="idle-symbol">✦</span><h3>Between shows, still on the air.</h3><p>Welcome to the Radio Arcade! Check back for the next round of trivia, Globus Geography, DX Challenge and more. Your game controller is the Radio Arcade app or Ragtime plugin, with answers sent over amateur radio.</p><div class="standby-note" id="idle-history">The next tournament has not started yet.</div></div><div class="choices" id="choices"></div><div class="footerline">Play with the Radio Arcade desktop app or Ragtime plugin. This website does not transmit, vote, or submit answers.</div></section>
<aside class="card"><p class="overline">ENTER YOUR GAME CODE</p><div class="codeblock"><div class="digit" id="short-code">— — — —</div><div class="codes" id="extended-code">Extended challenge code appears here when available</div><button id="copy-code" type="button" hidden>Copy game code</button> <span id="copy-status" role="status" class="minor"></span></div><p class="micro" style="margin:21px 0 6px" id="deadline-label">ROUND CLOCK</p><div class="time" id="clock">--:--</div><div class="show-date hidden" id="next-show-date"></div><div style="margin-top:10px" class="minor" id="round-label">Actual RF submissions are handled by your client.</div><!--WATCH--><p class="footnote">Spectate here; use your radio to compete. No account or app installation is required to watch.</p></aside></div>
<section class="card" style="margin-top:20px" aria-labelledby="how-to-play"><h2 class="small-title" id="how-to-play">New here? Play along on the radio</h2>
<p class="detail">Watch for free in your browser. To compete, use your amateur radio station and Data2G with either the Ragtime plugin or the standalone Radio Arcade app.</p>
<ol style="line-height:1.65;padding-left:22px"><li><b>Get Radio Arcade.</b> <a style="color:var(--mint)" href="https://github.com/tcarwash/radio_arcade/releases">Download releases</a> or read the <a style="color:var(--mint)" href="https://github.com/tcarwash/radio_arcade#start-playing">installation guide</a>. In Ragtime, install and enable the plugin from Settings → Plugins. Standalone players connect to their Data2G modem.</li>
<li><b>Set up your station.</b> Set your callsign, station locator and TX permissions. Tune to the show's announced frequency and mode.</li>
<li><b>Join this show.</b> In Arcade Live, choose this host under Show source(s), using this website address if adding a host, or load the game code shown above.</li>
<li><b>Play.</b> Choose an answer or check your DX locator, then click Transmit. Watch for your callsign and score on the broadcast. The website itself never transmits.</li></ol>
<a style="color:var(--mint);font-weight:800" href="https://github.com/tcarwash/radio_arcade/blob/main/docs/PLAY-LIVE.md">Read the complete player guide →</a></section>
<div class="lower"><section class="card"><h2 class="small-title">📡 On the air</h2><p class="overline">Current SDR</p><div class="detail" id="sdr">Awaiting receiver status</div><div class="minor" id="sdr-location">Receiver location not reported</div><div id="next"><p class="overline" style="margin-bottom:5px">Up next</p><div class="detail" id="next-sdr">No switch scheduled</div><div class="minor" id="next-location"></div></div><div class="statusline" style="margin-top:15px"><span id="activity">No submissions reported</span></div></section>
<section class="card"><h2 class="small-title" id="leaders-heading">🏆 Leaderboard</h2><div id="leaders" class="minor">Scores appear once the show begins</div><details class="badge-guide"><summary>What do the badges mean?</summary><p class="minor">Lifetime achievements · up to three shown next to a callsign. 🔵 Cyan = even callsign digit; 🟠 Amber = odd.</p><div class="badge-grid"><!--BADGES--></div></details><div style="border-top:1px solid var(--line);margin-top:19px;padding-top:20px"><h2 class="small-title">⏮ Previous answer</h2><div class="lastprompt" id="last-question">No completed questions yet</div><div class="answer" id="last-answer"></div></div></section></div>
<section class="card" style="margin-top:20px" aria-labelledby="lifetime-heading">
<h2 class="small-title" id="lifetime-heading">🏆 All-time leaderboard</h2>
<p class="minor">Total points across all Arcade Live events.</p>
<div id="all-time-leaders" class="minor">No lifetime scores yet</div>
</section>
<section class="card" style="margin-top:20px" aria-labelledby="records-heading">
<div class="record-head"><div><h2 class="small-title" id="records-heading">📡 On-air records</h2><p class="minor">Reception milestones from real Arcade Live submissions.</p></div>
<div class="scope-switch" aria-label="Record time period"><button type="button" id="records-event" aria-pressed="false">Event</button><button type="button" id="records-all" aria-pressed="true">All time</button></div></div>
<div class="records-summary" id="records-summary"></div>
<div class="records-grid">
<section class="record-card"><h3>🛰️ Longest distance</h3><p class="minor">Best reception using a self-reported locator.</p><div id="longest-distance"></div></section>
<section class="record-card"><h3>📶 Lowest SNR</h3><p class="minor">Weakest measured decoded Live submission, including votes.</p><div id="lowest-snr"></div></section>
<section class="record-card"><h3>🎮 Most check-ins</h3><p class="minor">Distinct played rounds; votes and retries excluded.</p><div id="most-checkins"></div></section>
<section class="record-card"><h3>🌐 Most SDRs</h3><p class="minor">Distinct identified receivers that heard a station.</p><div id="most-receivers"></div></section>
</div><p class="footnote">Records use saved reception metadata. Missing locator or SNR measurements do not count as zero.</p>
</section>
<div class="bottom"><span>Read-only companion · No RF control · Question content and public results refresh every 5 seconds.</span><span id="connection">Connecting to the public feed…</span></div>
</main><script>
'use strict';
const el=id=>document.getElementById(id);
let deadline=null,phase='standby';
function label(id,text){el(id).textContent=text==null?'':String(text);}
let playableCode='';
el('copy-code').addEventListener('click',async()=>{
 const code=playableCode;
 if(!code)return;
 try{await navigator.clipboard.writeText(code);if(code===playableCode)label('copy-status','Copied');}
 catch{if(code===playableCode)label('copy-status','Select and copy '+code);}
});
function clock(){
 el('clock').classList.remove('last-call');
 if(!deadline){label('clock','—');return;}
 const left=Math.max(0,Math.ceil((Number(deadline)*1000-Date.now())/1000));
 el('clock').classList.toggle('last-call',phase==='open'&&left>0&&left<=10);
 const h=Math.floor(left/3600),m=Math.floor(left%3600/60),s=left%60;
 label('clock',h?`${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`:`${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`);
}
let recordScope='all_time',latestRecords={};
function renderScores(id,rows,empty){
 const root=el(id);root.replaceChildren();
 let rank=0;
 (rows||[]).slice(0,15).forEach((r,i)=>{
  if(!i||r.points!==rows[i-1].points)rank=i+1;
  const row=document.createElement('div');row.className='scoreline';
  const name=document.createElement('strong');name.textContent=`${rank}. ${r.team==="Cyan"?"🔵 ":r.team==="Amber"?"🟠 ":""}${r.callsign} ${(r.badges||[]).slice(-3).map(b=>b.emoji).join("")}`;
  name.title=[r.team,...(r.badges||[]).map(b=>b.title)].filter(Boolean).join(' · ');
  const pts=document.createElement('span');pts.textContent=Number(r.points||0).toLocaleString()+' pts';row.append(name,pts);root.append(row);
 });
 if(!root.children.length)root.textContent=empty;
}
function renderRecords(){
 const records=latestRecords[recordScope]||{},totals=records.totals||{};
 el('records-event').setAttribute('aria-pressed',String(recordScope==='event'));
 el('records-all').setAttribute('aria-pressed',String(recordScope==='all_time'));
 const summary=el('records-summary');summary.replaceChildren();
 for(const [key,title] of [['stations','Stations heard'],['checkins','Round check-ins'],['rounds','Completed rounds']]){
  const card=document.createElement('div');card.className='record-counter';
  const value=document.createElement('strong');value.textContent=Number(totals[key]||0).toLocaleString();
  const caption=document.createElement('span');caption.className='minor';caption.textContent=title;
  card.append(value,caption);summary.append(card);
 }
 const definitions=[['longest-distance','longest_distance',v=>Math.round(v).toLocaleString()+' km'],
 ['lowest-snr','lowest_snr',v=>(v>0?'+':'')+v.toFixed(1)+' dB'],
 ['most-checkins','most_checkins',v=>v.toLocaleString()+' rounds'],
 ['most-receivers','most_receivers',v=>v.toLocaleString()+' SDRs']];
 for(const [id,key,format] of definitions){
  const root=el(id);root.replaceChildren();
  for(const [i,entry] of (records[key]||[]).entries()){
   const row=document.createElement('div');row.className='scoreline';
   const name=document.createElement('strong');name.textContent=(i+1)+'. '+entry.callsign;
   const val=document.createElement('span');val.textContent=format(Number(entry.value));
   row.append(name,val);root.append(row);
  }
  if(!root.children.length){const empty=document.createElement('p');empty.className='minor';empty.textContent='No recorded results yet';root.append(empty);}
 }
}
el('records-event').addEventListener('click',()=>{recordScope='event';renderRecords();});
el('records-all').addEventListener('click',()=>{recordScope='all_time';renderRecords();});
function render(data){
 const active=!!data.active;const revealed=data.state==='revealed';phase=active&&!revealed?'open':'standby';
 const code=active&&!revealed?(data.extended_code||data.round_code||''):'';
 if(code!==playableCode)label('copy-status','');
 playableCode=code;el('copy-code').hidden=!code;
 label('status-pill',active?'LIVE NOW':'STANDBY');label('phase',active?(revealed?'REVEALED':data.activity==='vote'?'VOTING':'ANSWERS OPEN'):'OFF AIR');
 const wp=el('weather-pill');if(wp){if(data.prop&&data.prop.pill_text){wp.textContent=data.prop.pill_text;wp.className='weatherpill '+(data.prop.theme||'normal');}else{wp.className='weatherpill hidden';}}
 label('game-title',active?data.title:'RADIO ARCADE LIVE');
 label('current-title',active?(data.prompt||'Ready for your next challenge'):'The Arcade Never Closes.');
 el('idle-panel').classList.toggle('hidden',active);
 label('idle-history',data.recent_event?`Last event: ${Number(data.recent_event.rounds||0)} completed rounds · ${new Date(Number(data.recent_event.ended)*1000).toLocaleDateString(undefined,{dateStyle:'medium'})}`:'No previous tournaments recorded yet. Your next adventure starts here.');
 label('short-code',active?data.round_code:'— — — —');label('extended-code',active?(data.extended_code?'EXTENDED · '+data.extended_code:'Short game code only'):'A code will appear when the game starts');
 deadline=active?data.deadline:(data.schedule?.starts_at||null);label('deadline-label',active?(data.phase==='reveal'?'NEXT STAGE':data.phase==='voting'?'VOTE CLOSES':'ANSWERS CLOSE'):(data.schedule?'NEXT SHOW STARTS IN':'NEXT SHOW'));clock();
 el('clock').classList.toggle('hidden',!active&&!data.schedule);
 el('next-show-date').classList.toggle('hidden',active||!data.schedule);
 label('next-show-date',data.schedule?`${data.schedule.title} · ${new Date(Number(data.schedule.starts_at)*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})}`:'');
 label('round-label',active?(revealed?'Round closed. Watch for the next code.':'Open Live Games, load the code and transmit your entry.'):(data.schedule?'Tune in for the next Arcade Live show.':'Schedule to be announced. Watch Twitch for stream updates.'));
 const choices=el('choices');choices.replaceChildren();
 if(active){(data.options||[]).forEach((opt,i)=>{const div=document.createElement('div');div.className='choice';if(revealed&&(data.winning_choices||[]).includes(i))div.classList.add('winner');const n=document.createElement('b');n.textContent='ABCD'[i]||'?';const txt=document.createElement('span');txt.textContent=String(opt);div.append(n,txt);choices.append(div);});}
 label('sdr',active?(data.receiver?.name||'Receiver not reported'):'No active receiver');
 label('sdr-location',active?([data.receiver?.country,data.receiver?.grid].filter(Boolean).join(' · ')||'Country and grid not reported'):'SDR information appears during live events');
 label('next-sdr',active?(data.next_receiver?.name||'No switch scheduled'):'Awaiting next event');
 label('next-location',data.next_receiver?[data.next_receiver.country,data.next_receiver.grid].filter(Boolean).join(' · '):'');
 label('activity',active?`${Number(data.checkins||0)} recorded submissions`:'Standby · No RF activity from this website');
 label('leaders-heading',active?'🏆 Event leaderboard':'🏆 Previous event leaderboard');
 renderScores('leaders',data.leaderboard,active?'No scores reported yet':'No completed event results yet');
 renderScores('all-time-leaders',data.all_time_leaderboard,'No lifetime scores recorded yet');
 latestRecords=data.records||{};renderRecords();
 label('last-question',data.previous_answer?.question||(active?'No completed questions yet':'Previous answers will appear after an event'));
 label('last-answer',data.previous_answer?.answer||'');
 label('connection','Feed connected · Read only');
}
async function poll(){
 try{const response=await fetch('/api/live/v1/state',{cache:'no-store'});if(!response.ok)throw Error('Offline');const data=await response.json();render(data);}
 catch{label('connection','Feed temporarily unavailable · Retrying');}
}
poll();setInterval(poll,5000);setInterval(clock,1000);
</script></body></html>'''
