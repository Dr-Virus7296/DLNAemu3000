"""«Этот браузер» — воспроизведение прямо в веб-панели, без ресивера.

Куда играют кнопки ▶, решает вкладка «Воспроизведения», открытая последней: «Этот браузер» (/listen) или вкладка
ресивера (/player?rx=<марка>, у каждого включённого ресивера своя). Переключателя «Где играть» больше нет;
в шапке — значок, куда сейчас уходит ▶ (ссылка на эту вкладку). Для вкладки ресивера ко всем запросам страницы
добавляется ?rx=<марка> — сервер обслуживает именно этот ресивер.
В режиме браузера кнопки ▶ панели (поиск, каталоги, локальные файлы, мини-поиск «Воспроизведения»)
перехватываются: вместо запуска на ресивере сервер собирает очередь
(POST /api/local/resolve), и она играет во встроенном плеере внизу страницы (<audio>, поток через
/api/local/stream). Очередь и позиция сохраняются: при переходе на другую страницу панели музыка
продолжается с того же места. Работают кнопки медиаклавиатуры / шторки ОС (Media Session API).
Радио и vTuner режим не трогает: их ▶ всегда запускает ресивер, как и раньше; плеер ресивера внизу остаётся,
плеер браузера встаёт над ним.
"""

CSS = r"""
.out-pick{display:flex;flex-direction:column;gap:6px;margin-top:10px}
.out-pick>span{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}
.out-pick .seg{display:flex;gap:4px}
.out-pick button{flex:1;padding:7px 6px;font-size:12.5px;white-space:nowrap}
.out-pick button.on{background:var(--acc);color:var(--acc-fg,#000);border-color:var(--acc)}
#out-top{margin-left:auto;padding:6px 10px;font-size:13px;text-decoration:none;color:var(--text);border:1px solid var(--line2);
  border-radius:10px;white-space:nowrap;max-width:46vw;overflow:hidden;text-overflow:ellipsis}
html.lp-page #lp-bar{display:none !important}
html.lp-page main{padding-bottom:24px}
.lpp{display:grid;grid-template-columns:minmax(220px,360px) 1fr;gap:22px;align-items:start}
@media(max-width:820px){.lpp{grid-template-columns:1fr}}
.lpp-cover{position:relative;aspect-ratio:1;border-radius:18px;overflow:hidden;background:var(--card2);border:1px solid var(--line2)}
.lpp-cover img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.lpp-ph{position:absolute;inset:0;display:grid;place-items:center;font-size:72px;color:var(--muted)}
.lpp-t{font-size:22px;font-weight:700;margin:4px 0 2px;overflow-wrap:anywhere}
.lpp-s{color:var(--muted);font-size:14px;overflow-wrap:anywhere}
.lpp-prog{display:flex;align-items:center;gap:10px;margin:16px 0 6px;font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.lpp-prog input{flex:1;accent-color:var(--acc);padding:0;height:auto}
.lpp-ctl{display:flex;align-items:center;gap:10px;margin:10px 0;flex-wrap:wrap}
/* кнопки — те же .npg-b, что на плеере ресивера: скин красит их одинаково */
.lpp-ctl .npg-b{width:46px;height:46px;border-radius:50%;display:grid;place-items:center;padding:0;font-size:18px;line-height:1;
  cursor:pointer;background:transparent;border:1px solid var(--line2);color:var(--text)}
.lpp-ctl .npg-b.big{width:62px;height:62px;font-size:24px;background:var(--text);color:var(--bg)}
.lpp-ctl .npg-b.on{color:var(--acc);border-color:var(--acc)}
.lpp-ctl .npg-b{position:relative}
.lpp-ctl .npg-b svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.lpp-ctl .npg-b.big svg{width:28px;height:28px}
.lpp-ctl .npg-b .one{position:absolute;right:9px;bottom:8px;font-size:9px;font-weight:800;line-height:1}
.lpp-vol{display:flex;align-items:center;gap:10px;color:var(--muted);max-width:340px}
.lpp-vol input{flex:1;accent-color:var(--acc);padding:0;height:auto}
.lpp-hint{margin-top:14px;font-size:13.5px;color:var(--muted)}
.lpp-q{max-height:320px;overflow:auto}
.lpp-q a{display:block;padding:7px 10px;border-radius:8px;color:var(--text);text-decoration:none;font-size:13.5px;cursor:pointer;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lpp-q a:hover{background:var(--card2)}
.lpp-q a.cur{color:var(--acc);font-weight:600}
.lpp-cat{width:100%;min-height:120px;height:300px;border:0;border-radius:12px;background:transparent;display:block}
html.lp-on .rx-play.rx-only{display:inline-block !important}
html.lp-show main{padding-bottom:calc(var(--player,0px) + 130px)}
html.lp-show .rx-toasts{bottom:calc(var(--player,0px) + 96px)}
#lp-bar{position:fixed;left:0;right:0;bottom:var(--player,0px);z-index:55;display:none;align-items:center;gap:10px;padding:8px 14px;
  background:var(--card2);border-top:1px solid var(--line2);box-shadow:var(--shadow)}
html.lp-show #lp-bar{display:flex}
#lp-bar{left:var(--side,0px)}
@media(max-width:900px){#lp-bar{left:0}}
#lp-bar .lp-art{width:52px;height:52px;border-radius:8px;object-fit:cover;background:var(--card);flex:none}
#lp-bar .lp-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:3px}
#lp-bar .lp-t{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#lp-bar .lp-t.mq{text-overflow:clip}
#lp-bar .lp-t.mq>span{display:inline-block;white-space:nowrap;animation:lpmq var(--mqd,12s) linear infinite}
#lp-bar .lp-t.mq>span>i{font-style:normal;padding-right:48px}
@keyframes lpmq{from{transform:translateX(0)}to{transform:translateX(-50%)}}
#lp-bar .lp-s{font-size:12.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#lp-bar .lp-row{display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
#lp-bar input[type=range]{flex:1;min-width:60px;accent-color:var(--acc);padding:0;height:auto}
#lp-bar .lp-btns{display:flex;align-items:center;gap:4px;flex:none}
#lp-bar .lp-btns button{padding:6px 9px;font-size:15px;line-height:1}
#lp-bar .lp-btns button.on{color:var(--acc);border-color:var(--acc)}
#lp-bar .lp-btns button.lp-resume{animation:lppulse 1.2s ease-in-out infinite}
@keyframes lppulse{50%{box-shadow:0 0 0 6px var(--acc-soft,rgba(255,255,255,.18))}}
#lp-bar .lp-vol{width:90px;flex:none}
#lp-bar .lp-badge{font-size:10.5px;padding:2px 6px;border-radius:6px;border:1px solid var(--line2);color:var(--muted);flex:none}
#lp-q{position:fixed;right:12px;bottom:calc(var(--player,0px) + 86px);z-index:56;width:min(420px,calc(100vw - 24px));
  max-height:55vh;overflow:auto;background:var(--card2);border:1px solid var(--line2);border-radius:12px;box-shadow:var(--shadow);
  display:none;padding:6px}
#lp-q.open{display:block}
#lp-q .lp-qh{font-size:12px;color:var(--muted);padding:6px 8px;text-transform:uppercase;letter-spacing:.06em}
#lp-q a{display:block;padding:7px 10px;border-radius:8px;color:var(--text);text-decoration:none;font-size:13.5px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer}
#lp-q a:hover{background:var(--card)}
#lp-q a.cur{color:var(--acc);font-weight:600}
@media(max-width:640px){#lp-bar .lp-vol,#lp-bar .lp-hide-m{display:none}#lp-bar .lp-art{width:44px;height:44px}}
/* ---- «Текст» (караоке) на вкладке «Этот браузер»: те же классы, что на плеере ресивера, чтобы скины красили одинаково ---- */
.lpp-lc{display:flex;flex-direction:column;height:min(62vh,640px);min-height:340px;padding:0 !important;overflow:hidden;position:relative}
.lpp-lc.auto-h{height:auto;min-height:0;overflow:visible}
.lpp-tabs{display:flex;align-items:center;gap:6px;padding:12px;border-bottom:1px solid var(--line)}
.lpp-tabs button[data-tab]{background:transparent;border:1px solid transparent;color:var(--muted);padding:8px 16px;border-radius:10px;
  font:inherit;font-size:13.5px;cursor:pointer}
.lpp-tabs button[data-tab][hidden]{display:none!important}
.lpp-tabs button[data-tab]:hover{color:var(--text)}
.lpp-tabs button[data-tab].on{color:var(--text);background:var(--card2);border-color:var(--line2)}
.lpp-panel{display:none;flex:1;min-height:0;flex-direction:column}
.lpp-panel.on{display:flex}
.lpp-lc.auto-h .lpp-panel.on{flex:none}
.lpp-full{margin-left:auto;display:grid;place-items:center;width:38px;height:38px;padding:0 !important;border-radius:10px !important;
  background:transparent;border:1px solid var(--line2);color:var(--text);cursor:pointer}
.lpp-full[hidden]{display:none}
.lpp-full svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.qhead{padding:10px 16px;font-size:12px;color:var(--muted);border-bottom:1px solid var(--line);display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center}
.qhead .qht{flex:1 1 160px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.qlist{flex:1;overflow-y:auto;scrollbar-width:thin}
.lpp-lc.auto-h .qlist{flex:none;overflow:visible;max-height:none}
.qlist[hidden],.lpp-cat[hidden]{display:none}
.qi{display:flex;gap:12px;align-items:center;padding:9px 16px;border-bottom:1px solid var(--line)}
.qi .qa{width:46px;height:46px;border-radius:8px;object-fit:cover;background:var(--card2);flex:none}
.qi .qt{min-width:0}
.qi .qn{font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.qi .qs{font-size:12.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.qi .qd{margin-left:auto;font-family:var(--mono);font-size:11.5px;color:var(--muted);flex:none}
.qi.cur{background:var(--card2)}
.qi.pl{cursor:pointer}
.qi.pl:hover{background:var(--card2)}
.qi.pl:hover .qx::before{content:'\25b6'}
.qi .qx{width:18px;flex:none;text-align:center;font-size:11px;color:var(--muted);font-family:var(--mono)}
.lpp-lc .lpp-cat{flex:none;min-height:120px;border-radius:0;background:var(--card)}
.qbtns{display:flex;gap:8px;margin-left:auto;align-items:center;justify-content:flex-end}
.qhead .qbtn{flex:none;font:inherit;font-size:12px;padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--text);cursor:pointer;white-space:nowrap}
.qhead .qbtn:hover{background:var(--card2)}
.qi .qa.ph{display:grid;place-items:center;color:var(--muted);font-size:18px}
.lyr{flex:1 1 0;min-height:0;overflow-y:auto;position:relative;padding:12vh 28px;scrollbar-width:thin}
.lyr .msg{color:var(--muted);text-align:center;font-size:14px;padding:6px 0}
.ln{font-size:24px;font-weight:700;line-height:1.3;margin:16px 0;color:color-mix(in srgb,var(--text) 30%,transparent);
  transition:color .3s,transform .3s;transform-origin:left center}
.ln.gap{font-size:16px;margin:10px 0}
.ln.on{transform:scale(1.04);color:transparent;-webkit-text-fill-color:transparent;
  background:linear-gradient(90deg,var(--text) var(--p,0%),color-mix(in srgb,var(--text) 38%,transparent) var(--p,0%));
  -webkit-background-clip:text;background-clip:text}
.lyr.plain{padding:22px 28px}
.lyr.plain .ln{font-size:17px;font-weight:500;color:var(--text);opacity:.92;margin:8px 0;transform:none}
.lyr-foot{flex:none;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:10px 16px;border-top:1px solid var(--line);
  font-family:var(--mono);font-size:11px;color:var(--muted)}
.lyr-off{display:flex;align-items:center;gap:6px}
.lyr-off button{width:28px;height:28px;border-radius:50%;border:1px solid var(--line2);background:transparent;color:var(--text);
  cursor:pointer;padding:0;font-size:15px;line-height:1}
.lyr-off button:hover{background:var(--card2)}
.lyr-off span{min-width:58px;text-align:center}
.lpp-lc.full{position:fixed;inset:0;z-index:95;height:auto !important;max-height:none;border-radius:0;margin:0;background:var(--card)}
.lpp-lc.full .lyr{padding:28vh 8vw}
.lpp-lc.full .ln{font-size:clamp(28px,3.6vw,52px)}
.lpp-lc.full .ln.gap{font-size:22px}
.lpp-lc.full .lyr.plain{padding:6vh 8vw}
.lpp-lc:fullscreen{background:var(--card)}
.lpp-lc.full .lpp-tabs button[data-tab]{display:none}
.lpp-lc.full .lpp-full{width:46px;height:46px}
.lpp-lc.full .lpp-full svg{width:22px;height:22px}
@media(max-width:820px){.lpp-lc{height:72vh}}
@media(max-width:700px){.lpp-tabs{padding:10px 8px;gap:4px;overflow-x:auto}.lpp-tabs button[data-tab]{padding:8px 12px;white-space:nowrap}.lyr{padding:16vh 18px}.lyr.plain{padding:16px 18px}.ln{font-size:21px;margin:13px 0}.lyr-foot{padding:8px 12px}}
@media(prefers-reduced-motion:reduce){.ln,.ln.on{transition:none}}
"""

SWITCH_HTML = ""   # переключателя «Где играть» больше нет: решает открытая вкладка «Воспроизведения»

LISTEN_BODY = r"""
<script>window.PAGE_LISTEN=1;document.documentElement.classList.add('lp-page');</script>
<section class="card">
  <div class="lpp">
    <div class="lpp-cover"><img id="lpp-art" alt="" style="display:none"><div class="lpp-ph" id="lpp-ph">&#127911;</div></div>
    <div>
      <div class="lpp-t" id="lpp-t">Ничего не играет</div>
      <div class="lpp-s" id="lpp-s">Это вкладка «Этот браузер»: пока она открыта последней из вкладок воспроизведения,
        кнопки ▶ в Поиске и Каталогах запускают музыку здесь, в браузере. Радио всегда играет на ресивере.</div>
      <div class="lpp-s" id="lpp-fmt"></div>
      <div class="lpp-prog"><span id="lpp-cur">0:00</span><input type="range" id="lpp-seek" min="0" max="1000" value="0"
        aria-label="Перемотка"><span id="lpp-dur">0:00</span></div>
      <div class="lpp-ctl">
        <button type="button" class="npg-b tg" id="lpp-shuf" title="Случайный порядок"><svg viewBox="0 0 24 24"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg></button>
        <button type="button" class="npg-b" id="lpp-prev" title="Предыдущий"><svg viewBox="0 0 24 24"><polygon points="19 20 9 12 19 4 19 20" fill="currentColor"/><line x1="5" y1="19" x2="5" y2="5"/></svg></button>
        <button type="button" class="npg-b big" id="lpp-play" title="Играть / пауза"><svg viewBox="0 0 24 24"><polygon points="7 4 20 12 7 20 7 4" fill="currentColor" stroke="none"/></svg></button>
        <button type="button" class="npg-b" id="lpp-next" title="Следующий"><svg viewBox="0 0 24 24"><polygon points="5 4 15 12 5 20 5 4" fill="currentColor"/><line x1="19" y1="5" x2="19" y2="19"/></svg></button>
        <button type="button" class="npg-b tg" id="lpp-rep" title="Повтор"><svg viewBox="0 0 24 24"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg><span class="one" id="lpp-one" hidden>1</span></button>
        <button type="button" class="npg-b" id="lpp-stop" title="Остановить и очистить очередь"><svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="1.5" fill="currentColor" stroke="none"/></svg></button>
      </div>
      <div class="dl-ctl" id="lpp-dlbox" style="display:none;margin:10px 0;justify-content:center">
        <select class="dl-fmt" id="lpp-dlwhat" title="Что скачать"></select>
        <select class="dl-fmt" id="lpp-dlfmt" title="Формат"></select>
        <button type="button" class="small ghost" id="lpp-dl">&#11015; Скачать</button>
      </div>
      <div class="lpp-vol">&#128264;<input type="range" id="lpp-vol" min="0" max="100" value="100" aria-label="Громкость"></div>
      <div class="lpp-hint">Музыку можно выбрать в <a href="/search" style="color:var(--text)">Поиске</a> или в Каталогах ниже.</div>
    </div>
  </div>
</section>
<section class="card" id="lsf" hidden>
  <div class="qht" id="lsf-head"></div>
  <input type="search" id="lsf-q" autocomplete="off" style="width:100%;margin:8px 0">
  <div id="lsf-list" style="max-height:340px;overflow-y:auto"></div>
</section>
<script>
(function(){
  /* быстрый поиск: как на вкладке ресивера — на площадке играющего трека или по локальным файлам */
  function $(i){return document.getElementById(i);}
  var NAMES={deezer:'Deezer',yandex:'Яндекс.Музыка',kion:'КИОН Музыка',zvuk:'Звук',drivemusic:'DriveMusic',zaycev:'Zaycev.net'};
  var enc=encodeURIComponent,site='',timer=0,seq=0;
  function host(){return window.DLNALocal||(window.top!==window?window.top.DLNALocal:null);}
  function update(){
    var l=host(),it=l&&l.state().item,m=it&&it.stream.match(/^\/stream\/([a-z_]+)\//),s=m?m[1]:'';
    if(s==='file'||s==='local'||s==='net')s='__local';
    if(!it)s='__local';                       /* ничего не играет — ищем по своим файлам */
    if(s!=='__local'&&!NAMES[s])s='';
    $('lsf').hidden=!s;
    if(s&&s!==site){site=s;seq++;$('lsf-q').value='';$('lsf-list').textContent='';
      $('lsf-head').textContent=s==='__local'?'\uD83D\uDD0D Поиск в локальных файлах':'\uD83D\uDD0D Поиск на площадке: '+NAMES[s];
      $('lsf-q').placeholder=s==='__local'?'Исполнитель, трек или папка':'Исполнитель или трек';}
  }
  function msg(t){$('lsf-list').textContent=t;}
  function play(t,tracks,btn){
    var path,f;
    var rest=tracks.slice(tracks.indexOf(t),tracks.indexOf(t)+300);
    if(site==='__local'){path='/api/files/play';f={cid:t.id,search_tracks:JSON.stringify(rest)};}
    else{path='/search/play';f={site:site,type:'track',track_id:t.id,title:t.title,name:t.title,artist:t.artist||'',album:t.album||'',
      duration:t.duration||0,query:$('lsf-q').value.trim(),page_url:t.page_url||'',album_id:t.album_id||'',search_tracks:JSON.stringify(rest)};}
    btn.disabled=true;
    fetch(path,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:Object.keys(f).map(function(k){return enc(k)+'='+enc(f[k]);}).join('&')})
      .then(function(r){return r.json();}).then(function(j){btn.disabled=false;if(!j.ok)msg(j.error||'не удалось запустить');})
      .catch(function(){btn.disabled=false;msg('Нет связи с сервером');});
  }
  function run(){
    var q=$('lsf-q').value.trim(),my=++seq;
    if(q.length<2){msg('');return;}
    msg('\u2026');
    fetch(site==='__local'?'/api/files/search?q='+enc(q):'/api/search/tracks?site='+enc(site)+'&q='+enc(q),{cache:'no-store'})
      .then(function(r){return r.json();}).then(function(j){
        if(my!==seq)return;
        if(!j||!j.ok){msg((j&&j.error)||'Ошибка поиска');return;}
        if(!j.tracks.length){msg('Ничего не найдено');return;}
        msg('');
        j.tracks.forEach(function(t){
          var row=document.createElement('div');row.style.cssText='display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--line)';
          var n=document.createElement('div');n.style.cssText='flex:1;min-width:0;overflow-wrap:anywhere';n.textContent=t.title;
          var sm=document.createElement('small');sm.style.cssText='display:block;color:var(--muted)';
          sm.textContent=[t.artist,site==='__local'?t.folder:t.album].filter(Boolean).join(' \u00b7 ');n.appendChild(sm);
          var b=document.createElement('button');b.type='button';b.className='small acc';b.textContent='\u25b6';b.title='Играть в этом браузере';
          b.onclick=function(){play(t,j.tracks,b);};
          row.appendChild(n);row.appendChild(b);$('lsf-list').appendChild(row);
        });
      }).catch(function(){if(my===seq)msg('Нет связи с сервером');});
  }
  $('lsf-q').addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(run,450);});
  $('lsf-q').addEventListener('keydown',function(e){if(e.key==='Enter'){clearTimeout(timer);run();}});
  setInterval(update,700);
})();
</script>
<section class="card lpp-lc" id="lpp-lc">
  <div class="lpp-tabs">
    <button type="button" class="on" data-tab="lyrics">Текст</button>
    <button type="button" data-tab="queue">Каталоги</button>
    <button type="button" class="lpp-full" id="lpp-full" title="Текст песни во весь экран (Esc — выйти)" aria-label="Текст во весь экран"><svg viewBox="0 0 24 24"><polyline points="4 9 4 4 9 4"/><polyline points="20 9 20 4 15 4"/><polyline points="4 15 4 20 9 20"/><polyline points="20 15 20 20 15 20"/></svg></button>
  </div>
  <div class="lpp-panel on" id="lp-p-lyrics">
    <div class="lyr" id="lyr"><div class="msg">Ожидаю трек…</div></div>
    <div class="lyr-foot">
      <span id="lyr-src"></span>
      <button type="button" id="lyr-re" title="Найти текст заново" style="border:1px solid var(--line2);background:transparent;color:var(--text);border-radius:14px;padding:4px 12px;cursor:pointer">&#8635; Найти заново</button>
      <span class="lyr-off" id="lyr-offbox" style="visibility:hidden" title="Сдвиг текста относительно музыки">
        <button type="button" id="lyr-m">&#8249;</button><span id="lyr-off">0,0 с</span><button type="button" id="lyr-p">&#8250;</button>
      </span>
    </div>
  </div>
  <div class="lpp-panel" id="lp-p-queue">
    <div class="qhead"><span class="qht" id="lpp-qhead">Очередь пуста</span><div class="qbtns"><button type="button" class="qbtn" id="lpp-qbrowse" title="Путь по каталогам" aria-haspopup="menu">&#128193; Каталоги &#9662;</button></div></div>
    <div class="qlist" id="lpp-q"><span class="muted" style="padding:10px 16px">Пусто</span></div>
    <iframe class="lpp-cat auto-h" id="lpp-cat" hidden data-src="/browse?embed=1&amp;local=1" title="Каталоги"></iframe>
  </div>
</section>
<script>
(function(){
  function $(i){return document.getElementById(i);}
  function L(){return window.DLNALocal||(window.top!==window?window.top.DLNALocal:null);}
  function fmt(s){s=Math.max(0,Math.floor(s||0));var m=Math.floor(s/60),h=Math.floor(m/60);s=s%60;
    return (h?h+':'+String(m%60).padStart(2,'0'):m)+':'+String(s).padStart(2,'0');}
  function opts(id,list){
    var s=$(id),sig=JSON.stringify(list);if(s.getAttribute('data-sig')===sig)return;
    var keep=s.value;s.setAttribute('data-sig',sig);s.innerHTML='';
    list.forEach(function(x){var o=document.createElement('option');o.value=x[0];o.textContent=x[1];s.appendChild(o);});
    s.value=keep;if(!s.value)s.selectedIndex=0;s.style.display=list.length>1?'':'none';
  }
  var drag=false,tabNow='lyrics',qBrowse=false,qHeadTxt='';
  function draw(){
    var l=L();if(!l)return;var st=l.state(),it=st.item;
    $('lpp-play').innerHTML=st.paused?'<svg viewBox="0 0 24 24"><polygon points="7 4 20 12 7 20 7 4" fill="currentColor" stroke="none"/></svg>':'<svg viewBox="0 0 24 24"><rect x="6" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/><rect x="14" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/></svg>';
    $('lpp-shuf').classList.toggle('on',st.shuf);$('lpp-rep').classList.toggle('on',st.rep!=='off');
    $('lpp-one').hidden=st.rep!=='one';
    $('lpp-vol').value=Math.round(st.vol*100);
    $('lpp-fmt').textContent=st.quality||'';$('lpp-fmt').title=st.usb?'Играет файл с накопителя: '+st.usb:'';
    var fm=(it&&!it.live&&!st.usb&&st.formats)||[];
    $('lpp-dlbox').style.display=fm.length?'':'none';
    if(fm.length){
      opts('lpp-dlfmt',fm.map(function(f){return [f.id,f.label];}));
      var one=/\/stream\/(drivemusic|zaycev)\//.test(it.stream);
      opts('lpp-dlwhat',[['track','Трек']].concat(one?[]:[['album_of_track','Альбом']],st.q.length>1?[['playlist','Плейлист']]:[]));
      $('lpp-dl').onclick=function(){l.download($('lpp-dlwhat').value,$('lpp-dlfmt').value);};
    }
    if(!it){$('lpp-t').textContent='Ничего не играет';$('lpp-art').style.display='none';$('lpp-ph').style.display='';
      $('lpp-cur').textContent='0:00';$('lpp-dur').textContent='0:00';$('lpp-q').innerHTML='<span class=\"muted\" style=\"padding:10px 16px\">Пусто</span>';
      qHeadTxt='Очередь пуста';if(!qBrowse)$('lpp-qhead').textContent=qHeadTxt;$('lpp-q').removeAttribute('data-sig');return;}
    $('lpp-t').textContent=it.title||'—';
    $('lpp-s').textContent=[it.artist,it.album||st.title].filter(Boolean).join(' · ')+(it.live?' · ● эфир':'');
    var a=$('lpp-art');if(st.cover){if(a.getAttribute('src')!==st.cover)a.src=st.cover;a.style.display='';$('lpp-ph').style.display='none';}
    else{a.style.display='none';$('lpp-ph').style.display='';}
    $('lpp-cur').textContent=fmt(st.t);$('lpp-dur').textContent=it.live?'эфир':fmt(st.d);
    if(!drag&&st.d>0)$('lpp-seek').value=Math.round(st.t/st.d*1000);
    $('lpp-seek').disabled=!!it.live;
    var q=$('lpp-q');if(q.getAttribute('data-sig')!==st.sig){q.setAttribute('data-sig',st.sig);q.innerHTML='';
      qHeadTxt=(st.title?st.title+' \u00b7 ':'')+'трек '+(st.i+1)+' из '+st.q.length;if(!qBrowse)$('lpp-qhead').textContent=qHeadTxt;
      var curRow=null;
      st.q.forEach(function(x,ix){
        var row=document.createElement('div');row.className='qi'+(ix===st.i?' cur':' pl');
        if(ix!==st.i)row.onclick=function(){L().playAt(ix);};
        var nx=document.createElement('div');nx.className='qx';nx.textContent=ix===st.i?'\u25b6':'';row.appendChild(nx);
        var cv=x.cover?(x.cover.indexOf('/cover/')===0?'/api/local/cover?p='+enc(x.cover):x.cover):'',im;
        function ph(){var d=document.createElement('div');d.className='qa ph';d.textContent='\u266A';return d;}
        if(cv){im=document.createElement('img');im.className='qa';im.alt='';im.referrerPolicy='no-referrer';im.src=cv;
          im.onerror=function(){if(im.parentNode)im.parentNode.replaceChild(ph(),im);};}
        else im=ph();
        var tx=document.createElement('div');tx.className='qt';
        var n=document.createElement('div');n.className='qn';n.textContent=x.title||'';
        var sm=document.createElement('div');sm.className='qs';sm.textContent=[x.artist,x.album].filter(Boolean).join(' \u00b7 ');
        tx.appendChild(n);tx.appendChild(sm);row.appendChild(im);row.appendChild(tx);
        if(x.duration){var d=document.createElement('div');d.className='qd';d.textContent=fmt(x.duration);row.appendChild(d);}
        q.appendChild(row);if(ix===st.i)curRow=row;
      });
      if(curRow&&tabNow==='queue')q.scrollTop=Math.max(0,curRow.offsetTop-q.clientHeight/2+curRow.offsetHeight/2);}
  }
  document.addEventListener('dlna-lp',draw);
  $('lpp-play').onclick=function(){L()&&L().toggle();};
  $('lpp-next').onclick=function(){L()&&L().next();};
  $('lpp-prev').onclick=function(){L()&&L().prev();};
  $('lpp-shuf').onclick=function(){L()&&L().shuf();};
  $('lpp-rep').onclick=function(){L()&&L().rep();};
  $('lpp-stop').onclick=function(){L()&&L().stop(false);};
  var sk=$('lpp-seek');
  sk.addEventListener('input',function(){drag=true;});
  sk.addEventListener('change',function(){L()&&L().seekFrac(sk.value/1000);drag=false;});
  $('lpp-vol').addEventListener('input',function(){L()&&L().vol(this.value/100);});
  setTimeout(draw,0);setInterval(draw,1000);

  /* ---------------- текст / караоке (как на вкладке ресивера) ---------------- */
  var lyr=$('lyr'),LS={key:'',lines:[],synced:false,idx:-1,off:0,noAuto:0};
  function enc(x){return encodeURIComponent(x||'');}
  function fmtOff(o){var t=(Math.round(o*10)/10);return (t>0?'+':'')+t.toFixed(1).replace('.',',')+' \u0441';}
  function setTxt(id,t){var e=$(id);if(e)e.textContent=t||'';}
  ['wheel','touchmove','pointerdown'].forEach(function(ev){
    lyr.addEventListener(ev,function(){LS.noAuto=Date.now()+4000;},{passive:true});});
  function lyrMsg(t){lyr.className='lyr';lyr.innerHTML='';var d=document.createElement('div');d.className='msg';d.textContent=t;lyr.appendChild(d);
    LS.lines=[];LS.synced=false;LS.idx=-1;$('lyr-offbox').style.visibility='hidden';}
  function offKey(){return 'lpp-off:'+LS.key;}
  function showOff(){$('lyr-off').textContent=fmtOff(LS.off);}
  function loadOff(){LS.off=0;try{var v=parseFloat(localStorage.getItem(offKey()));if(!isNaN(v))LS.off=v;}catch(e){}showOff();}
  function saveOff(){try{if(LS.off)localStorage.setItem(offKey(),String(LS.off));else localStorage.removeItem(offKey());}catch(e){}showOff();}
  $('lyr-m').addEventListener('click',function(){LS.off=Math.round((LS.off-0.5)*10)/10;saveOff();});
  $('lyr-p').addEventListener('click',function(){LS.off=Math.round((LS.off+0.5)*10)/10;saveOff();});
  function renderLyrics(res,canSync){
    LS.lines=[];LS.idx=-1;lyr.innerHTML='';
    if(!res||!res.ok){lyrMsg((res&&res.error)||'Не удалось получить текст');setTxt('lyr-src','');return;}
    if(!res.found){lyrMsg('Текст не найден');setTxt('lyr-src','');return;}
    if(res.instrumental){lyrMsg('Инструментал');setTxt('lyr-src','Текст: '+res.source);return;}
    setTxt('lyr-src','Текст: '+res.source+(res.synced?'':' \u00b7 без таймкодов'));
    if(res.synced&&res.synced.length&&canSync){
      LS.synced=true;lyr.className='lyr';
      res.synced.forEach(function(p){
        var d=document.createElement('div'),txt=p[1]||'';
        d.className='ln'+(txt?'':' gap');d.textContent=txt||'\u266A';
        lyr.appendChild(d);LS.lines.push({t:p[0],txt:txt,el:d});
      });
      $('lyr-offbox').style.visibility='visible';
    }else if(res.plain){
      LS.synced=false;lyr.className='lyr plain';
      res.plain.split(/\r?\n/).forEach(function(l){var d=document.createElement('div');d.className='ln';d.textContent=l||'\u00a0';lyr.appendChild(d);});
      $('lyr-offbox').style.visibility='hidden';
    }else lyrMsg('Текст не найден');
  }
  function loadLyrics(it,key,dur,re){
    lyrMsg('Ищу текст…');setTxt('lyr-src','');
    if(!it.title){lyrMsg('Нет названия трека');return;}
    if(it.live){lyrMsg('Для радио/потока текст недоступен');return;}
    fetch('/api/lyrics?artist='+enc(it.artist)+'&title='+enc(it.title)+'&album='+enc(it.album)+'&duration='+Math.round(dur||0)+(re?'&refresh=1':''),{cache:'no-store'})
      .then(function(r){return r.json();}).then(function(res){if(key!==LS.key)return;renderLyrics(res,true);karaoke(true);})
      .catch(function(){if(key!==LS.key)return;lyrMsg('Не удалось получить текст');});
  }
  $('lyr-re').addEventListener('click',function(){LS.key=null;LS.re=true;});
  function activeIdx(t){var a=LS.lines,lo=0,hi=a.length-1,r=-1;
    while(lo<=hi){var mid=(lo+hi)>>1;if(a[mid].t<=t){r=mid;lo=mid+1;}else hi=mid-1;}return r;}
  function scrollToLine(i,instant){
    if(i<0||!LS.lines[i])return;var el=LS.lines[i].el;
    lyr.scrollTo({top:el.offsetTop-lyr.clientHeight/2+el.offsetHeight/2,behavior:instant?'auto':'smooth'});
  }
  /* 10 раз в секунду: смена трека → новый текст; подсветка строки и заливка слева направо */
  function karaoke(force){
    var l=L();if(!l)return;var st=l.state(),it=st.item;
    var key=it?((it.artist||'')+'|'+(it.title||'')+'|'+(it.stream||'')):'';
    /* аудиокнига: вкладки «Текст» нет вовсе */
    var bk=!!it&&/akniga/.test((it.stream||'')+' '+(it.cover||''));
    if(bk!==!!LS.book){LS.book=bk;document.querySelector('.lpp-tabs button[data-tab="lyrics"]').hidden=bk;openTab(bk?'queue':'lyrics');}
    if(bk){LS.key=null;return;}
    if(key!==LS.key){
      LS.key=key;
      if(!it){lyrMsg('Ожидаю трек…');setTxt('lyr-src','');return;}
      loadOff();loadLyrics(it,key,st.d||it.duration||0,LS.re);LS.re=false;return;
    }
    if(!it||!LS.synced||!LS.lines.length)return;
    var t=st.t-LS.off,i=activeIdx(t);
    if(i!==LS.idx||force){
      LS.idx=i;
      for(var k=0;k<LS.lines.length;k++)LS.lines[k].el.classList.toggle('on',k===i);
      if(i>=0&&Date.now()>LS.noAuto)scrollToLine(i,false);
    }
    if(i>=0){
      var cur=LS.lines[i],nxt=LS.lines[i+1],dur=st.d||it.duration||0;
      var gap=nxt?(nxt.t-cur.t):Math.max(2,(dur||cur.t+4)-cur.t);
      var span=Math.min(Math.max(gap,0.5),Math.max(1.5,cur.txt.length*0.12));
      var p=Math.max(0,Math.min(1,(t-cur.t)/span));
      cur.el.style.setProperty('--p',(p*100).toFixed(1)+'%');
    }
  }


  /* «Очередь» ⇄ «Каталоги»: как на плеере ресивера — показывается что-то одно, а не обе сразу */
  function setBrowse(on){
    qBrowse=on;var f=$('lpp-cat');
    $('lpp-q').hidden=on;f.hidden=!on;
    $('lpp-qhead').textContent=on?'Выберите источник, папку или трек':qHeadTxt;
    if(on&&!f.getAttribute('src'))f.setAttribute('src',f.getAttribute('data-src'));
    if(!on){var q=$('lpp-q'),c=q.querySelector('.qi.cur');if(c)q.scrollTop=Math.max(0,c.offsetTop-q.clientHeight/2+c.offsetHeight/2);}
  }
  /* мини-меню «Каталоги»: корень → путь → очередь */
  var cmenu=null;
  function menuClose(){if(cmenu){cmenu.remove();cmenu=null;}}
  function mItem(label,sub,fn){
    var b=document.createElement('button');b.type='button';b.setAttribute('role','menuitem');
    b.style.cssText='display:block;width:100%;text-align:left;background:transparent;border:0;border-radius:8px;color:var(--text);font:inherit;padding:8px 12px;cursor:pointer';
    b.textContent=label;
    if(sub){var sm=document.createElement('small');sm.textContent=sub;sm.style.cssText='display:block;color:var(--muted)';b.appendChild(sm);}
    b.onclick=function(){menuClose();fn();};return b;
  }
  function note(t){var d=document.createElement('div');d.textContent=t;d.style.cssText='color:var(--muted);font-size:13px;padding:6px 12px';return d;}
  function catOpen(id){
    var f=$('lpp-cat');f.setAttribute('src',f.getAttribute('data-src')+'&id='+enc(id));setBrowse(true);
  }
  function menuBuild(chain,loading,br){
    cmenu.innerHTML='';
    cmenu.appendChild(mItem('\uD83C\uDFE0 Корень каталогов','все источники',function(){catOpen('0');}));
    chain.forEach(function(n,i){
      var b=mItem('\uD83D\uDCC1 '+n.title,i===chain.length-1?(br?'вы здесь':'играет отсюда'):'',function(){catOpen(n.id);});
      b.style.paddingLeft=(12+Math.min(i+1,6)*10)+'px';cmenu.appendChild(b);
    });
    if(loading)cmenu.appendChild(note('Строю путь…'));
    else if(!chain.length&&!br)cmenu.appendChild(note('Папка играющего трека неизвестна'));
    var sp=document.createElement('div');sp.style.cssText='border-top:1px solid var(--line);margin:4px 8px';cmenu.appendChild(sp);
    cmenu.appendChild(mItem('\u21A9 К очереди','список треков, который играет сейчас'+(br?'':' \u00b7 вы здесь'),function(){setBrowse(false);}));
  }
  $('lpp-qbrowse').addEventListener('click',function(e){
    e.stopPropagation();
    if(cmenu){menuClose();return;}
    var br=qBrowse,q='';
    if(br){try{q='id='+enc(new URL($('lpp-cat').contentWindow.location.href).searchParams.get('id')||'0');}catch(x){q='id=0';}}
    else{var l=L(),it=l&&l.state().item;q='track='+enc((it&&it.stream)||'');}
    var r=this.getBoundingClientRect(),m=document.createElement('div');
    m.id='lpp-menu';m.setAttribute('role','menu');
    m.style.cssText='position:fixed;z-index:120;min-width:240px;max-width:min(340px,90vw);overflow:auto;padding:6px;background:var(--card2);border:1px solid var(--line2);border-radius:14px;box-shadow:0 8px 30px rgba(0,0,0,.5)';
    var up=r.bottom>window.innerHeight*0.55;
    m.style.right=Math.max(8,window.innerWidth-r.right)+'px';
    if(up){m.style.bottom=(window.innerHeight-r.top+6)+'px';m.style.maxHeight=(r.top-14)+'px';}
    else{m.style.top=(r.bottom+6)+'px';m.style.maxHeight=(window.innerHeight-r.bottom-14)+'px';}
    document.body.appendChild(m);cmenu=m;menuBuild([],true,br);
    fetch('/api/crumbs?'+q,{cache:'no-store'}).then(function(x){return x.json();})
      .then(function(j){if(cmenu===m)menuBuild(j.chain||[],false,br);})
      .catch(function(){if(cmenu===m)menuBuild([],false,br);});
  });
  document.addEventListener('click',function(e){if(cmenu&&!cmenu.contains(e.target))menuClose();});
  document.addEventListener('keydown',function(e){if(e.key==='Escape')menuClose();});
  /* вкладки «Текст» / «Каталоги» — как на плеере ресивера */
  function openTab(name){
    tabNow=name;
    Array.prototype.forEach.call(document.querySelectorAll('.lpp-tabs button[data-tab]'),function(x){x.classList.toggle('on',x.getAttribute('data-tab')===name);});
    ['lyrics','queue'].forEach(function(t){$('lp-p-'+t).classList.toggle('on',t===name);});
    $('lpp-lc').classList.toggle('auto-h',name==='queue');
    $('lpp-full').hidden=(name!=='lyrics');
    if(name!=='lyrics'&&$('lpp-lc').classList.contains('full'))lyrFull(false);
    if(name==='queue'){
      var q=$('lpp-q'),c=q.querySelector('.qi.cur');if(c)q.scrollTop=Math.max(0,c.offsetTop-q.clientHeight/2+c.offsetHeight/2);
    }else if(LS&&LS.idx>=0)setTimeout(function(){scrollToLine(LS.idx,true);},60);
  }
  Array.prototype.forEach.call(document.querySelectorAll('.lpp-tabs button[data-tab]'),function(b){
    b.addEventListener('click',function(){openTab(b.getAttribute('data-tab'));});});
  /* текст во весь экран */
  function lyrFull(on){
    var rp=$('lpp-lc');if(!rp)return;
    if(on===undefined)on=!rp.classList.contains('full');
    rp.classList.toggle('full',on);document.documentElement.style.overflow=on?'hidden':'';
    var b=$('lpp-full');if(b){b.title=on?'Свернуть (Esc)':'Текст песни во весь экран (Esc — выйти)';
      b.innerHTML=on?'<svg viewBox="0 0 24 24"><polyline points="9 4 9 9 4 9"/><polyline points="15 4 15 9 20 9"/><polyline points="9 20 9 15 4 15"/><polyline points="15 20 15 15 20 15"/></svg>'
                    :'<svg viewBox="0 0 24 24"><polyline points="4 9 4 4 9 4"/><polyline points="20 9 20 4 15 4"/><polyline points="4 15 4 20 9 20"/><polyline points="20 15 20 20 15 20"/></svg>';}
    try{
      if(on&&rp.requestFullscreen&&!document.fullscreenElement)rp.requestFullscreen().catch(function(){});
      else if(!on&&document.fullscreenElement)document.exitFullscreen().catch(function(){});
    }catch(e){}
    if(LS.idx>=0)setTimeout(function(){scrollToLine(LS.idx,true);},120);
  }
  $('lpp-full').addEventListener('click',function(){lyrFull();});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'){var rp=$('lpp-lc');if(rp&&rp.classList.contains('full'))lyrFull(false);}});
  document.addEventListener('fullscreenchange',function(){var rp=$('lpp-lc');
    if(!document.fullscreenElement&&rp&&rp.classList.contains('full'))lyrFull(false);});
  window.addEventListener('resize',function(){if(LS.idx>=0)scrollToLine(LS.idx,true);});
  setInterval(function(){karaoke(false);},100);
})();
</script>
"""

BAR_HTML = (
    '<div id="lp-bar" role="region" aria-label="Плеер этого браузера">'
    '<img class="lp-art" id="lp-art" alt="">'
    '<div class="lp-main">'
    '<div class="lp-t" id="lp-t">—</div><div class="lp-s" id="lp-s"></div>'
    '<div class="lp-row"><span id="lp-cur">0:00</span><input type="range" id="lp-seek" min="0" max="1000" value="0">'
    '<span id="lp-dur">0:00</span></div>'
    '</div>'
    '<div class="lp-btns">'
    '<span class="lp-badge lp-hide-m" title="Играет в этом браузере">💻 браузер</span>'
    '<button type="button" class="ghost lp-hide-m" id="lp-shuf" title="Случайный порядок">🔀</button>'
    '<button type="button" class="ghost" id="lp-prev" title="Предыдущий">⏮</button>'
    '<button type="button" id="lp-play" title="Играть / пауза">▶</button>'
    '<button type="button" class="ghost" id="lp-next" title="Следующий">⏭</button>'
    '<button type="button" class="ghost lp-hide-m" id="lp-rep" title="Повтор">🔁</button>'
    '<button type="button" class="ghost" id="lp-list" title="Очередь">≡</button>'
    '<button type="button" class="ghost" id="lp-dl" title="Скачать трек">⬇</button>'
    '<input type="range" class="lp-vol" id="lp-vol" min="0" max="100" value="100" title="Громкость">'
    '<button type="button" class="ghost" id="lp-close" title="Остановить и закрыть">✕</button>'
    '</div></div><div id="lp-q"></div><audio id="lp-audio" preload="auto"></audio>'
)

JS = r"""
(function(){
  var KEY='dlna-out', SAVE='dlna-lp';
  var PLAY={'/search/play':1,'/browse/play':1,'/api/files/play':1};
  /* радио и vTuner сюда не входят: их ▶ в любом режиме запускает ресивер, как раньше */
  var root=document.documentElement, enc=encodeURIComponent;
  var isTop=(window.top===window);
  function ls(k,v){try{if(v===undefined)return localStorage.getItem(k);if(v===null)localStorage.removeItem(k);else localStorage.setItem(k,v);}catch(e){return null;}}
  function mode(){return pageRx()?'rx':pageListen()?'local':ls(KEY)==='local'?'local':'rx';}
  function pageRx(){var r=window.PAGE_RX||'';if(!r&&!isTop){try{r=window.top.PAGE_RX||'';}catch(e){}}return r;}
  function pageListen(){var r=!!window.PAGE_LISTEN;if(!r&&!isTop){try{r=!!window.top.PAGE_LISTEN;}catch(e){}}return r;}
  /* открытая вкладка «Воспроизведения» = куда играют кнопки ▶ */
  if(pageRx())ls(KEY,'rx:'+pageRx());else if(pageListen())ls(KEY,'local');
  /* ресивер, которому адресованы запросы страницы: вкладка этого ресивера или последняя открытая вкладка ресивера */
  function rxBrand(){var r=pageRx();if(r)return r;var v=ls(KEY)||'';return v.indexOf('rx:')===0?v.slice(3):'';}
  var NORX=/^\/(app|skins|stream|cover|static)\//;
  function withRx(url){
    var b=rxBrand();if(!b)return url;
    try{var u=new URL(url,location.href);
      if(u.origin!==location.origin||NORX.test(u.pathname)||u.searchParams.has('rx'))return url;
      u.searchParams.set('rx',b);return u.pathname+u.search+u.hash;}catch(e){return url;}
  }
  function toast(msg,sub,err){
    var t=window.rxToast; try{if(!t&&!isTop)t=window.top.rxToast;}catch(e){}
    if(t)t('lp',msg,sub||'',err?'err':'',err?8000:4000);
  }
  var ofetch=window.fetch.bind(window);

  function resolve(what,params){
    return ofetch('/api/local/resolve',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},
      body:'what='+enc(what)+(params?'&'+params:'')}).then(function(r){return r.json();});
  }
  function host(){ if(isTop)return window.DLNALocal; try{return window.top.DLNALocal;}catch(e){return null;} }
  function startLocal(what,params){
    toast('🎧 Запускаю в браузере…','',false);
    return resolve(what,params).then(function(j){
      var h=host();
      if(j&&j.ok&&h){h.load(j);var it=j.items[j.index]||{};toast('🎧 '+(it.title||j.title||''),'играет в этом браузере',false);}
      else toast('Не удалось запустить в браузере',(j&&j.error)||'',true);
      return j||{ok:false};
    }).catch(function(x){toast('Нет связи с сервером',String(x),true);return {ok:false,error:String(x)};});
  }
  function bodyStr(b){
    if(!b)return '';
    if(typeof b==='string')return b;
    try{if(b instanceof URLSearchParams)return b.toString();if(b instanceof FormData)return new URLSearchParams(b).toString();}catch(e){}
    return '';
  }
  /* ▶ через fetch (поиск, радио, vTuner, мини-поиск, файлы) */
  window.fetch=function(input,init){
    try{
      if(mode()!=='local'&&typeof input==='string')input=withRx(input);
      if(mode()==='local'){
        var url=(typeof input==='string')?input:(input&&input.url)||'';
        var u=new URL(url,location.href);
        var m=((init&&init.method)||(input&&input.method)||'GET').toUpperCase();
        if(u.origin===location.origin&&PLAY[u.pathname]&&m==='POST'){
          return startLocal(u.pathname,bodyStr(init&&init.body)).then(function(j){
            var out=j.ok?{ok:true,title:'🎧 '+((j.items[j.index]||{}).title||''),note:'в этом браузере'}:{ok:false,error:j.error||'не удалось'};
            return new Response(JSON.stringify(out),{headers:{'Content-Type':'application/json'}});
          });
        }
      }
    }catch(e){}
    return ofetch(input,init);
  };
  /* ▶ через обычную форму (каталоги и т.п.) — ловим раньше всех обработчиков страницы */
  window.addEventListener('submit',function(e){
    var f=e.target; if(!f||!f.getAttribute)return;
    if(mode()!=='local'){
      /* вкладка ресивера: форма уходит именно ему */
      var b=rxBrand(); if(!b)return;
      try{
        var u=new URL(f.getAttribute('action')||location.href,location.href);
        if(u.origin!==location.origin)return;
        if((f.method||'get').toLowerCase()==='post'){if(!u.searchParams.has('rx')){u.searchParams.set('rx',b);f.setAttribute('action',u.pathname+u.search);}}
        else if(!f.querySelector('input[name=rx]')){var hi=document.createElement('input');hi.type='hidden';hi.name='rx';hi.value=b;f.appendChild(hi);}
      }catch(x){}
      return;
    }
    var p; try{p=new URL(f.getAttribute('action')||location.href,location.href).pathname;}catch(x){return;}
    if(!PLAY[p])return;
    e.preventDefault(); e.stopImmediatePropagation();
    startLocal(p,(p==='/search/play'&&window.dlnaSearchParams?window.dlnaSearchParams(f):new URLSearchParams(new FormData(f))).toString());
  },true);

  /* ссылки внутри вкладки «Каталоги» (iframe): переходы по папкам тоже адресуем «своему» ресиверу */
  if(!isTop)document.addEventListener('click',function(e){
    if(mode()==='local')return;
    var a=e.target.closest&&e.target.closest('a[href]');if(!a||a.target==='_top'||a.target==='_blank')return;
    var h=withRx(a.getAttribute('href'));if(h!==a.getAttribute('href'))a.setAttribute('href',h);
  },true);
  function applyMode(){
    var m=mode();
    root.classList.toggle('lp-on',m==='local');
    var t=document.getElementById('out-top');
    if(t){
      var b=rxBrand(),name='Ресивер';
      if(b){var n=document.querySelector('a.nav[href="/player?rx='+b+'"] span');if(n)name=n.textContent;}
      t.textContent=m==='local'?'▶ 💻 Браузер':'▶ 🔊 '+name;
      t.setAttribute('href',m==='local'?'/listen':(b?'/player?rx='+b:'/player'));
    }
  }
  applyMode();
  window.addEventListener('storage',function(e){if(e.key===KEY)applyMode();});
  if(!isTop)return;

  var tb=document.querySelector('.topbar');
  if(tb&&!document.getElementById('out-top')&&document.querySelector('a.nav[href="/listen"]')){
    var ob=document.createElement('a');ob.id='out-top';
    ob.title='Куда играют кнопки ▶ — последняя открытая вкладка «Воспроизведения». Нажмите, чтобы перейти к ней.';
    tb.appendChild(ob); applyMode();
  }

  /* iframe.auto-h (каталоги на «Воспроизведении» и «Этом браузере»): высота = высоте содержимого,
     следим за ней и после перехода по папкам */
  function autoFrame(f){
    if(f._autoh)return;f._autoh=1;var ro=null;
    function fit(){
      try{var d=f.contentDocument;if(!d||!d.body)return;
        var m=d.querySelector('main')||d.body,cs=d.defaultView.getComputedStyle(d.body);
        var h=Math.ceil(m.getBoundingClientRect().height+(m===d.body?0:(parseFloat(cs.paddingTop)||0)+(parseFloat(cs.paddingBottom)||0)));
        if(h>0&&Math.abs(h-f.offsetHeight)>2)f.style.height=h+'px';}catch(e){}
    }
    f.addEventListener('load',function(){
      if(ro)try{ro.disconnect();}catch(e){}
      fit();try{ro=new ResizeObserver(fit);ro.observe(f.contentDocument.body);}catch(e){}
      setTimeout(fit,300);setTimeout(fit,1200);
    });
    fit();
  }
  function scanFrames(){var fs=document.querySelectorAll('iframe.auto-h');for(var i=0;i<fs.length;i++)autoFrame(fs[i]);}
  scanFrames();document.addEventListener('DOMContentLoaded',scanFrames);

  /* ---------------------------------------------------------------- плеер */
  var A=document.getElementById('lp-audio'); if(!A)return;
  function $(i){return document.getElementById(i);}
  var S={q:[],i:0,title:'',shuf:false,rep:'off'}, errs=0, dragging=false;
  /* восстановление после обновления / перехода: пока пользователь не продолжил, сохранённое не затираем */
  var R=null;   /* {t, playing} */
  try{var vv=parseFloat(ls('dlna-lp-vol'));if(!isNaN(vv))A.volume=vv;}catch(e){}
  $('lp-vol').value=Math.round(A.volume*100);

  function fmt(s){s=Math.max(0,Math.floor(s||0));var m=Math.floor(s/60),h=Math.floor(m/60);s=s%60;
    return (h?h+':'+String(m%60).padStart(2,'0'):m)+':'+String(s).padStart(2,'0');}
  function cover(c){if(!c)return '';return c.indexOf('/cover/')===0?'/api/local/cover?p='+enc(c):c;}
  function cur(){return S.q[S.i]||null;}
  /* бегущая строка: не влезает — крутим по кругу (текст дважды, сдвиг на половину) */
  function setMq(el,t){
    if(el.getAttribute('data-t')===t)return;
    el.setAttribute('data-t',t);el.classList.remove('mq');el.textContent=t;
    requestAnimationFrame(function(){
      if(el.scrollWidth<=el.clientWidth+2)return;
      el.textContent='';var sp=document.createElement('span');
      for(var k=0;k<2;k++){var i=document.createElement('i');i.textContent=t;sp.appendChild(i);}
      el.appendChild(sp);el.classList.add('mq');el.style.setProperty('--mqd',Math.max(8,t.length*0.32)+'s');
    });
  }
  function save(){
    if(!S.q.length){ls(SAVE,null);return;}
    var it=cur();
    ls(SAVE,JSON.stringify({q:S.q,i:S.i,title:S.title,shuf:S.shuf,rep:S.rep,
      t:R?R.t:((it&&!it.live)?A.currentTime:0),playing:R?R.playing:!A.paused,ts:Date.now()}));
  }
  function emit(){try{document.dispatchEvent(new Event('dlna-lp'));}catch(e){}}
  function render(){
    var it=cur();
    root.classList.toggle('lp-show',!!it);
    emit();
    if(!it)return;
    setMq($('lp-t'),it.title||'—');
    $('lp-s').textContent=[quality(it),it.artist,it.album||S.title].filter(Boolean).join(' · ')+(it.live?'  ·  ● эфир':'');
    $('lp-dl').style.display=it.live?'none':'';
    var a=$('lp-art'),c=cover(it.cover);
    if(c){a.src=c;a.style.visibility='';}else{a.removeAttribute('src');a.style.visibility='hidden';}
    a.onerror=function(){a.style.visibility='hidden';};
    $('lp-play').textContent=A.paused?'▶':'⏸';
    $('lp-play').classList.toggle('lp-resume',!!(R&&A.paused));
    $('lp-shuf').classList.toggle('on',S.shuf);
    $('lp-rep').classList.toggle('on',S.rep!=='off');
    $('lp-rep').textContent=S.rep==='one'?'🔂':'🔁';
    $('lp-seek').disabled=!!it.live;
    renderQ();
    if('mediaSession' in navigator){
      try{
        navigator.mediaSession.metadata=new MediaMetadata({title:it.title||'',artist:it.artist||'',album:it.album||S.title||'',
          artwork:c?[{src:new URL(c,location.href).href,sizes:'512x512'}]:[]});
        navigator.mediaSession.playbackState=A.paused?'paused':'playing';
      }catch(e){}
    }
  }
  function renderQ(){
    var box=$('lp-q'); if(!box.classList.contains('open'))return;
    box.innerHTML='';
    var h=document.createElement('div');h.className='lp-qh';h.textContent=(S.title||'Очередь')+' · '+S.q.length;box.appendChild(h);
    S.q.forEach(function(it,ix){
      var a=document.createElement('a');a.className=ix===S.i?'cur':'';
      a.textContent=(ix+1)+'. '+(it.artist?it.artist+' — ':'')+(it.title||'');
      a.onclick=function(){userMove();playAt(ix,0,true);};
      box.appendChild(a);
    });
    var c=box.querySelector('a.cur'); if(c&&c.scrollIntoView)c.scrollIntoView({block:'nearest'});
  }
  /* перемотать на t, как только браузер узнает длительность (и ещё раз при старте — на случай, если не успел) */
  var pend=[];
  function dropSeek(){pend.forEach(function(p){A.removeEventListener(p[0],p[1]);});pend=[];}
  function seekWhenReady(t){
    dropSeek();
    if(!t)return;
    function go(){try{if(Math.abs(A.currentTime-t)>1.5)A.currentTime=t;}catch(e){}}
    if(A.readyState>=1)go();
    ['loadedmetadata','playing'].forEach(function(n){
      function once(){A.removeEventListener(n,once);go();}
      pend.push([n,once]);A.addEventListener(n,once);
    });
  }
  /* формат, битрейт, копия с USB */
  var INFO={};
  function quality(it){
    var j=it&&INFO[it.stream];if(!j)return '';
    var k=j.kbps,est=j.estimated,d=isFinite(A.duration)&&A.duration>0?A.duration:(it.duration||0);
    if(!k&&j.size&&d>0){k=Math.round(j.size*8/d/1000);est=true;}
    return [j.usb?'💾 USB':'',j.format,k?(est?'≈ ':'')+k+' кбит/с':''].filter(Boolean).join(' · ');
  }
  function loadInfo(){
    var it=cur();if(!it)return;
    ofetch('/api/local/info?p='+enc(it.stream),{cache:'no-store'}).then(function(r){return r.json();})
      .then(function(j){if(j&&j.ok){INFO[it.stream]=j;if(cur()===it)render();}}).catch(function(){});
  }
  function download(what,fmtId){
    var it=cur();if(!it||it.live)return;
    what=typeof what==='string'?what:'track';fmtId=typeof fmtId==='string'?fmtId:'';
    if(what==='playlist'){
      var items=S.q.map(function(x){var k=x.stream.match(/^\/stream\/([a-z_]+)\/(?:a\d+\/)?([^\/?#]+)/);
        return k&&k[1]!=='file'&&k[1]!=='local'?{site:k[1],id:decodeURIComponent(k[2]),artist:x.artist,title:x.title}:null;}).filter(Boolean);
      ofetch('/download/tracks',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},
        body:'name='+enc(S.title||'Плейлист')+'&fmt='+enc(fmtId)+'&items='+enc(JSON.stringify(items))})
        .then(function(r){return r.json();}).then(function(j){
          if(j&&j.ok)toast('⬇ Плейлист поставлен в загрузки',items.length+' тр.',false);
          else toast('Не удалось скачать',(j&&j.error)||'',true);})
        .catch(function(x){toast('Нет связи с сервером',String(x),true);});
      return;
    }
    var m=it.stream.match(/^\/stream\/(deezer|yandex|kion|zvuk|drivemusic|zaycev|promodj)\/(?:a\d+\/)?([^\/?#]+)/);
    if(m&&window.rxDownload){window.rxDownload({kind:what,fmt:fmtId,site:m[1],id:decodeURIComponent(m[2]),artist:what==='track'?it.artist:'',
      title:what==='track'?it.title:(it.album||it.title),album:it.album});return;}
    var name=(it.artist?it.artist+' - ':'')+(it.title||'track'),ext=it.stream.match(/\.(flac|mp3|m4a|ogg|opus|wav|dsf|dff|ape|aac)$/i);
    var a=document.createElement('a');a.href='/api/local/stream?p='+enc(it.stream);a.download=name+(ext&&!name.toLowerCase().endsWith(ext[0].toLowerCase())?ext[0]:'');
    a.setAttribute('data-nonav','1');document.body.appendChild(a);a.click();a.remove();
  }
  function playAt(ix,t,autoplay){
    if(ix<0||ix>=S.q.length)return;
    S.i=ix; var it=cur();
    dropSeek();
    A.src='/api/local/stream?p='+enc(it.stream);
    if(!it.live)seekWhenReady(t);
    render(); save();
    if(autoplay!==false){
      var p=A.play();
      if(p&&p.catch)p.catch(function(){
        render();
        if(R)toast('▶ Продолжить: нажмите в любом месте страницы','браузер не даёт звуку стартовать сам — продолжу с '+fmt(R.t),false);
        else toast('Нажмите ▶, чтобы продолжить','браузер не дал запустить звук сам',false);
      });
    }
  }
  /* первый клик / клавиша на странице — продолжить (жест пользователя браузер разрешает) */
  function onGesture(e){
    if(!R)return off();
    if(e&&e.target&&e.target.closest&&e.target.closest('#lp-bar'))return;   /* кнопки плеера справятся сами */
    if(A.paused&&R.playing){var p=A.play();if(p&&p.catch)p.catch(function(){});}
    off();
  }
  function off(){document.removeEventListener('pointerdown',onGesture,true);document.removeEventListener('keydown',onGesture,true);}
  function nextIx(dir){
    if(!S.q.length)return -1;
    if(S.shuf&&S.q.length>1&&dir>0){var r;do{r=Math.floor(Math.random()*S.q.length);}while(r===S.i);return r;}
    var n=S.i+dir;
    if(n>=S.q.length)return S.rep==='all'?0:-1;
    if(n<0)return S.rep==='all'?S.q.length-1:0;
    return n;
  }
  function userMove(){if(R){R=null;off();}}
  function next(){userMove();var n=nextIx(1);if(n>=0)playAt(n,0,true);else{A.pause();render();}}
  function prev(){userMove();if(A.currentTime>3&&!(cur()||{}).live){A.currentTime=0;return;}var n=nextIx(-1);if(n>=0)playAt(n,0,true);}
  function toggle(){if(!cur())return;if(A.paused){var p=A.play();if(p&&p.catch)p.catch(function(){});}else A.pause();}
  function stop(silent){A.pause();A.removeAttribute('src');try{A.load();}catch(e){}S.q=[];S.i=0;save();render();
    $('lp-q').classList.remove('open');if(!silent)toast('Плеер браузера остановлен','',false);}

  A.addEventListener('play',function(){if(R){var keep=R.t;R=null;off();seekWhenReady(keep);}render();save();});
  A.addEventListener('pause',function(){render();save();});
  A.addEventListener('playing',function(){errs=0;loadInfo();setTimeout(loadInfo,2500);});
  A.addEventListener('ended',function(){if(S.rep==='one'){A.currentTime=0;A.play();}else next();});
  A.addEventListener('error',function(){
    if(!A.getAttribute('src'))return;
    errs++; var it=cur()||{};
    toast('Не удалось воспроизвести',(it.title||'')+(errs<3&&S.q.length>1?' — следующий…':''),true);
    if(errs<3&&S.q.length>1)setTimeout(next,1500);
  });
  A.addEventListener('timeupdate',function(){
    var it=cur(); if(!it)return;
    var d=isFinite(A.duration)?A.duration:(it.duration||0);
    $('lp-cur').textContent=fmt(A.currentTime);
    $('lp-dur').textContent=it.live?'эфир':fmt(d);
    if(!dragging&&d>0)$('lp-seek').value=Math.round(A.currentTime/d*1000);
  });
  var sk=$('lp-seek');
  sk.addEventListener('input',function(){dragging=true;var d=isFinite(A.duration)?A.duration:0;$('lp-cur').textContent=fmt(sk.value/1000*d);});
  sk.addEventListener('change',function(){var d=isFinite(A.duration)?A.duration:0;if(d>0)A.currentTime=sk.value/1000*d;dragging=false;});
  $('lp-vol').addEventListener('input',function(){A.volume=this.value/100;ls('dlna-lp-vol',String(A.volume));});
  $('lp-play').onclick=toggle; $('lp-next').onclick=next; $('lp-prev').onclick=prev;
  $('lp-close').onclick=function(){stop(false);};
  $('lp-dl').onclick=function(){download();};
  $('lp-shuf').onclick=function(){S.shuf=!S.shuf;render();save();};
  $('lp-rep').onclick=function(){S.rep=S.rep==='off'?'all':(S.rep==='all'?'one':'off');render();save();};
  $('lp-list').onclick=function(){$('lp-q').classList.toggle('open');renderQ();};
  if('mediaSession' in navigator){
    try{
      navigator.mediaSession.setActionHandler('play',function(){A.play();});
      navigator.mediaSession.setActionHandler('pause',function(){A.pause();});
      navigator.mediaSession.setActionHandler('nexttrack',next);
      navigator.mediaSession.setActionHandler('previoustrack',prev);
    }catch(e){}
  }
  setInterval(function(){if(!A.paused)save();},2000);
  window.addEventListener('pagehide',save);

  window.DLNALocal={
    load:function(j){R=null;off();S.q=j.items||[];S.title=j.title||'';errs=0;$('lp-q').classList.remove('open');playAt(j.index||0,0,true);},
    stop:stop,
    /* для вкладки «Этот браузер» (/listen) */
    state:function(){var it=cur();var d=isFinite(A.duration)?A.duration:((it&&it.duration)||0);
      return {item:it,paused:A.paused,t:A.currentTime||0,d:d,q:S.q,i:S.i,title:S.title,shuf:S.shuf,rep:S.rep,vol:A.volume,
        formats:(it&&INFO[it.stream]&&INFO[it.stream].formats)||[],
        quality:quality(it),usb:(it&&INFO[it.stream]&&INFO[it.stream].usb)||'',
        cover:it?cover(it.cover):'',sig:S.q.length+':'+S.i+':'+((S.q[0]&&S.q[0].stream)||'')};},
    toggle:function(){userMove();toggle();}, next:next, prev:prev, download:download,
    playAt:function(ix){userMove();playAt(ix,0,true);},
    seekFrac:function(f){var d=isFinite(A.duration)?A.duration:0;if(d>0)A.currentTime=f*d;},
    vol:function(v){A.volume=Math.max(0,Math.min(1,v));$('lp-vol').value=Math.round(A.volume*100);ls('dlna-lp-vol',String(A.volume));emit();},
    shuf:function(){S.shuf=!S.shuf;render();save();},
    rep:function(){S.rep=S.rep==='off'?'all':(S.rep==='all'?'one':'off');render();save();}
  };

  /* Пока музыка играет, другие вкладки открываются в рамке над этой страницей: <audio> не перезагружается */
  var NAV=null, wasListen=false;
  function playing(){return !!cur()&&!A.paused;}
  function fitNav(){
    if(!NAV)return;
    var bar=$('lp-bar'),h=bar.getBoundingClientRect().height;
    try{var w=NAV.contentWindow,d=w.document;if(!d||!d.head)return;
      var ph=parseFloat(w.getComputedStyle(d.documentElement).getPropertyValue('--player'))||0;
      var pl=d.querySelector('.player');if(!pl||!pl.getBoundingClientRect().height)ph=0;
      bar.style.bottom=ph+'px';
      var s=d.getElementById('lp-room');if(!s){s=d.createElement('style');s.id='lp-room';d.head.appendChild(s);}
      s.textContent='main{padding-bottom:'+(ph+h+20)+'px !important}.rx-toasts{bottom:'+(ph+h+12)+'px !important}'+
        '@media(max-width:900px){aside{padding-bottom:'+(ph+h+14)+'px !important}}';
    }catch(e){}
  }
  function openNav(){
    if(NAV)return NAV;
    wasListen=root.classList.contains('lp-page');root.classList.remove('lp-page');
    NAV=document.createElement('iframe');NAV.name='lp-nav';
    NAV.style.cssText='position:fixed;left:0;top:0;width:100%;height:100%;border:0;z-index:50;background:var(--bg)';
    NAV.addEventListener('load',function(){
      try{var w=NAV.contentWindow;if(w.location.href==='about:blank')return;
        history.replaceState({lp:1},'',w.location.pathname+w.location.search);document.title=w.document.title;}catch(e){}
      fitNav();setTimeout(fitNav,500);
    });
    history.pushState({lp:1},'',location.href);
    document.body.appendChild(NAV);document.body.style.overflow='hidden';fitNav();
    return NAV;
  }
  function closeNav(){if(!NAV)return;NAV.remove();NAV=null;$('lp-bar').style.bottom='';document.body.style.overflow='';if(wasListen)root.classList.add('lp-page');}
  window.addEventListener('resize',fitNav);
  window.addEventListener('popstate',function(e){if(NAV&&!(e.state&&e.state.lp))closeNav();});
  document.addEventListener('click',function(e){
    if(e.defaultPrevented||e.button||e.ctrlKey||e.metaKey||e.shiftKey||!(NAV||playing()))return;
    var a=e.target.closest&&e.target.closest('a[href]');
    if(!a||a.hasAttribute('download')||a.hasAttribute('data-nonav')||a.target==='_blank')return;
    var u=new URL(a.href,location.href);
    if(u.origin!==location.origin||/^\/(api|download|stream)\//.test(u.pathname)||a.getAttribute('href').charAt(0)==='#')return;
    e.preventDefault();openNav().src=u.pathname+u.search+u.hash;
  });
  window.addEventListener('submit',function(e){
    if(!e.defaultPrevented&&playing()&&!NAV){openNav();e.target.target='lp-nav';}
  });

  /* продолжить после перехода на другую страницу панели */
  try{
    var sv=JSON.parse(ls(SAVE)||'null');
    /* очередь браузера продолжаем всегда (а не только когда ▶ адресованы браузеру): открыть вкладку ресивера —
       не повод обрывать музыку, которая играет здесь */
    if(sv&&sv.q&&sv.q.length&&Date.now()-(sv.ts||0)<6*3600*1000){
      S.q=sv.q;S.i=Math.min(sv.i||0,sv.q.length-1);S.title=sv.title||'';S.shuf=!!sv.shuf;S.rep=sv.rep||'off';
      R={t:sv.t||0,playing:!!sv.playing};
      if(R.playing){document.addEventListener('pointerdown',onGesture,true);document.addEventListener('keydown',onGesture,true);}
      playAt(S.i,R.t,R.playing);
    }
  }catch(e){}
})();
"""


def page_parts() -> dict:
    return {"css": CSS, "switch": SWITCH_HTML, "bar": BAR_HTML, "js": JS, "listen": LISTEN_BODY}
