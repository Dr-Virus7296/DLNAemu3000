"""Страница «Воспроизведение» (/player): большая обложка, управление ресивером и вкладки
«Текст» (караоке с подсветкой строки), «Далее» (очередь + кнопка «📁 Каталоги» — весь каталог эмулятора
со сменой источника: Deezer, Яндекс.Музыка, локальные файлы, «Мои поиски», текущие плейлисты…) и «О музыке».

Тело страницы — обычная строка (не f-string), поэтому CSS/JS можно писать с одинарными скобками.
"""

PLAYER_BODY = r"""
<style>
.npg{display:grid;grid-template-columns:minmax(320px,440px) minmax(0,1fr);gap:22px;align-items:start}
.npg-left{display:flex;flex-direction:column;align-items:center;text-align:center;padding:26px 24px 22px}
.npg-cover{width:100%;max-width:340px;aspect-ratio:1/1;border-radius:18px;overflow:hidden;background:var(--card2);
  box-shadow:0 18px 50px rgba(0,0,0,.55);position:relative}
.npg-art{width:100%;height:100%;object-fit:cover;display:block;border-radius:0}
.npg-ph{position:absolute;inset:0;display:grid;place-items:center;font-size:72px;color:var(--muted)}
.npg-title{margin-top:20px;font-size:22px;font-weight:700;line-height:1.25;max-width:100%;overflow-wrap:anywhere}
.npg-artist{margin-top:4px;font-size:15px;font-weight:600;opacity:.88;max-width:100%;overflow-wrap:anywhere}
.npg-album{margin-top:2px;font-size:13px;color:var(--muted);max-width:100%;overflow-wrap:anywhere}
.npg-find{margin-top:16px;width:100%;text-align:left}
.fs-head{font-size:12px;color:var(--muted);margin-bottom:6px}
.fs-box{position:relative}
.fs-box input{width:100%;box-sizing:border-box;padding:9px 34px 9px 12px}
.fs-st{position:absolute;right:11px;top:50%;transform:translateY(-50%);font-size:12px;color:var(--muted)}
.fs-list{margin-top:6px;max-height:300px;overflow:auto;border-radius:10px}
.fs-row{display:flex;align-items:center;gap:8px;padding:7px 4px 7px 2px;border-bottom:1px solid var(--line);font-size:13.5px}
.fs-row .fn{flex:1;min-width:0;overflow-wrap:anywhere;line-height:1.3}
.fs-row .fn small{display:block;color:var(--muted);font-size:12px}
.fs-row button{flex:none}
.fs-msg{padding:8px 4px;font-size:12.5px;color:var(--muted)}
.npg-usb{margin-top:14px;padding:6px 14px;border-radius:8px;background:var(--card2);border:1px solid var(--line2);font-size:13px;opacity:.9}
.npg-badge{margin-top:12px;padding:4px 12px;border-radius:8px;background:var(--card2);border:1px solid var(--line2);
  font-family:var(--mono);font-size:11.5px;letter-spacing:.05em}
.npg-prog{width:100%;display:flex;align-items:center;gap:12px;margin-top:20px;font-family:var(--mono);font-size:11.5px;color:var(--muted)}
.npg-prog span{min-width:38px}
.npg-bar{flex:1;height:20px;position:relative;cursor:pointer;touch-action:none;outline:none;-webkit-tap-highlight-color:transparent}
.npg-bar::before{content:"";position:absolute;left:0;right:0;top:50%;height:5px;margin-top:-2.5px;border-radius:5px;background:var(--line2)}
.npg-bar i{position:absolute;left:0;top:50%;height:5px;margin-top:-2.5px;width:0;background:var(--text);border-radius:5px}
.npg-bar b{position:absolute;left:0;top:50%;width:14px;height:14px;margin:-7px 0 0 -7px;border-radius:50%;background:var(--text);
  box-shadow:0 1px 4px rgba(0,0,0,.5);opacity:0;transition:opacity .15s}
.npg-bar:hover b,.npg-bar:focus-visible b,.npg-bar.drag b{opacity:1}
.npg-bar:hover::before,.npg-bar:hover i,.npg-bar.drag::before,.npg-bar.drag i{height:7px;margin-top:-3.5px}
.npg-bar.off{cursor:default;pointer-events:none}.npg-bar.off b{display:none}
.npg-ctl{display:flex;align-items:center;justify-content:center;gap:12px;margin-top:20px}
.npg-b{width:44px;height:44px;border-radius:50%;display:grid;place-items:center;background:transparent;border:1px solid transparent;
  color:var(--text);cursor:pointer;padding:0;position:relative;transition:background .15s}
.npg-b:hover{background:var(--card2)}
.npg-b svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.npg-b.big{width:68px;height:68px;background:var(--text);color:var(--bg)}
.npg-b.big svg{width:28px;height:28px}
.npg-b.big:hover{background:var(--text);opacity:.88}
.npg-b.tg{color:var(--muted)}
.npg-b.tg.on{color:var(--text);background:var(--card2);border-color:var(--line2)}
.npg-b .one{position:absolute;right:8px;bottom:7px;font-size:9px;font-weight:800;line-height:1}
.npg-vol{display:flex;align-items:center;gap:14px;margin-top:12px;color:var(--muted)}
.npg-vol .npg-b{width:38px;height:38px;border-color:var(--line2)}
.npg-vol svg{width:18px;height:18px}
.npg-vol [hidden]{display:none !important}
.npg-sep{width:1px;height:26px;background:var(--line2);opacity:.7}
#npg-power.on{color:var(--acc);border-color:var(--acc)}
#npg-power.off{opacity:.75}
.npg-kw{position:relative;display:inline-block;width:84px;height:84px}
.npg-kv{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;pointer-events:none;font-size:17px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--text)}
.npg-kw[hidden]{display:none !important}
.npg-volv{min-width:46px;text-align:center;font-weight:600;font-variant-numeric:tabular-nums;color:var(--text)}
.npg-knob{position:relative;width:84px;height:84px;border-radius:50%;background:var(--card2);border:2px solid var(--line2);
  box-shadow:var(--shadow);cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;flex:none;outline:none}
.npg-knob:focus-visible,.npg-knob:active{border-color:var(--text);cursor:grabbing}
.npg-knob i{position:absolute;left:50%;top:5px;width:8px;height:8px;margin-left:-4px;border-radius:50%;background:var(--text)}
/* метка крутилки — точка у самого края (а не черта к центру): по кругу она больше не заезжает на цифры громкости */
.npg-kw,.npg-knob{width:92px;height:92px}
.npg-knob::after{inset:18px !important}
.npg-kv{font-size:15px;letter-spacing:-.02em}
.npg-knob::after{content:"";position:absolute;inset:16px;border-radius:50%;border:1px dashed var(--line2)}
.npg-dl{margin-top:12px}
.npg-save{margin-top:10px;display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap;width:100%}
.npg-save-in{display:inline-flex;align-items:center;gap:8px}
.npg-sleep{position:relative;display:inline-flex}
#npg-sleep-btn{display:inline-flex;align-items:center;gap:6px}
#npg-sleep-btn svg{width:16px;height:16px;flex:none}
#npg-sleep-btn.on{color:var(--acc);border-color:var(--acc)}
.npg-sleep-menu{position:absolute;bottom:calc(100% + 6px);left:50%;transform:translateX(-50%);z-index:20;display:flex;gap:4px;
  padding:6px;background:var(--card2);border:1px solid var(--line2);border-radius:12px;box-shadow:var(--shadow);white-space:nowrap}
.npg-sleep-menu[hidden]{display:none}
.npg-vol .npg-sleep-menu{left:auto;right:0;transform:none}
/* луна — такая же кнопка .npg-b, как соседние (скины красят её так же); с таймером — «пилюля» с минутами */
.npg-vol #npg-sleep-btn{justify-content:center;padding:0}
.npg-vol #npg-sleep-btn svg{width:18px;height:18px;fill:currentColor;stroke:none}
.npg-vol #npg-sleep-btn #npg-sleep-lbl:empty{display:none}
.npg-vol #npg-sleep-btn.on{width:auto;border-radius:19px;padding:0 10px}
#npg-gear{text-decoration:none}   /* цвет — от кнопки скина (.npg-b), не от ссылки */
.npg-save-msg{font-size:12px;color:var(--muted)}
.npg.snap .npg-title,.npg.snap .npg-artist,.npg.snap .npg-album{opacity:.55}
.npg-dev{margin-top:14px;font-family:var(--mono);font-size:11px;color:var(--muted);letter-spacing:.06em}
.npg-right{display:flex;flex-direction:column;height:calc(100vh - 190px);min-height:440px;padding:0;overflow:hidden;position:relative}
.npg-tabs{display:flex;gap:6px;padding:12px;border-bottom:1px solid var(--line)}
.npg-tabs button{background:transparent;border:1px solid transparent;color:var(--muted);padding:8px 16px;border-radius:10px;
  font:inherit;font-size:13.5px;cursor:pointer}
.npg-tabs button:hover{color:var(--text)}
.npg-tabs button[hidden]{display:none}
.rh-row{display:flex;align-items:center;gap:10px;padding:9px 16px;border-bottom:1px solid var(--line);font-size:14px}
.rh-row .rt{flex:none;width:3.6em;color:var(--muted);font-family:var(--mono);font-size:12px}
.rh-row .rn{flex:1;min-width:0;overflow-wrap:anywhere}
.rh-row.live{background:var(--card2)}
.rs-fav{margin-left:auto;flex:none;width:32px;height:32px;border-radius:50%;border:1px solid var(--line2);background:transparent;
  color:var(--muted);cursor:pointer;font-size:15px;line-height:1;padding:0;display:flex;align-items:center;justify-content:center}
.rs-fav:hover{color:var(--text);background:var(--card2)}
.rsf-modal{position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:16px}
.rsf-box{background:var(--card);border:1px solid var(--line2);border-radius:14px;padding:20px 22px;width:min(440px,100%);max-height:90vh;overflow:auto;color:var(--text)}
.rsf-box h3{margin:0 0 4px;font-size:17px}
.rsf-name{color:var(--muted);font-size:13.5px;margin-bottom:12px;overflow-wrap:anywhere}
.rsf-box label{display:block;margin:10px 0 4px;color:var(--muted);font-size:13.5px}
.rsf-box select,.rsf-box input{width:100%;box-sizing:border-box;padding:10px 12px}
.rsf-row{display:flex;gap:10px;margin-top:16px}
.rs-h{padding:10px 16px;font-size:12px;color:var(--muted);border-bottom:1px solid var(--line);cursor:pointer;user-select:none}
.npg-tabs button.on{color:var(--text);background:var(--card2);border-color:var(--line2)}
.npg-panel{display:none;flex:1;min-height:0;flex-direction:column}
.npg-panel.on{display:flex}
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
.qlist,.ab{flex:1;overflow-y:auto;scrollbar-width:thin}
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
.qi.busy{opacity:.55;pointer-events:none}
.qi.cur .qn{color:var(--text)}
.qi .qx{width:18px;flex:none;text-align:center;font-size:11px;color:var(--muted);font-family:var(--mono)}
.qhead{padding:10px 16px;font-size:12px;color:var(--muted);border-bottom:1px solid var(--line);display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center}
.qhead .qht{flex:1 1 160px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.qbtns{display:flex;gap:8px;flex:0 1 auto;flex-wrap:wrap;margin-left:auto;align-items:center;justify-content:flex-end;min-width:0}
.qmw{position:relative;flex:none}
.qhead .qbtn{flex:none;font:inherit;font-size:12px;padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--text);cursor:pointer}
.qhead .qbtn:hover:not(:disabled){background:var(--card2)}
.qhead .qbtn{white-space:nowrap}
.qhead .qbtn:disabled{opacity:.45;cursor:default}
.qhead .qbtn.on,.qhead .qbtn[aria-expanded=true]{background:var(--card2);border-color:var(--line2)}
.qmenu{position:absolute;right:0;top:calc(100% + 6px);z-index:40;min-width:240px;max-width:min(340px,80vw);max-height:60vh;overflow:auto;padding:6px;
  background:var(--card2);border:1px solid var(--line2);border-radius:12px;box-shadow:0 14px 40px rgba(0,0,0,.55)}
.qmenu[hidden]{display:none}
.qmi{display:flex;flex-direction:column;align-items:flex-start;gap:1px;width:100%;text-align:left;font:inherit;font-size:13px;color:var(--text);background:transparent;border:0;border-radius:8px;padding:8px 10px;cursor:pointer}
.qmi:hover{background:var(--card)}
.qmi small{font-size:11px;color:var(--muted)}
.qmi.cur .qml,.qmi.last .qml{font-weight:600}
.qm-sep{height:1px;margin:5px 4px;background:var(--line)}
.qm-note{padding:8px 10px;font-size:12px;color:var(--muted)}
#p-queue.menu-open .cat-frame,#p-queue.menu-open .qlist{pointer-events:none}
.qi.qb{border-bottom:1px solid var(--line)}.qi.qb .qx{font-size:15px}
.qhead .qbtn[hidden]{display:none}
.qi.dir{cursor:pointer}.qi.dir:hover{background:var(--card2)}.qi.dir .qn{font-weight:500}
.cat-frame{flex:1;min-height:0;width:100%;border:0;background:var(--card);display:block}.cat-frame[hidden]{display:none}
/* «Каталоги» / «Далее»: карточка растёт по содержимому (сколько папок/треков — такой и высоты), без пустоты снизу */
.npg-right.auto-h{height:auto;min-height:0;overflow:visible}
.npg-right.auto-h .npg-panel.on{flex:none}
.npg-right.auto-h .qlist{flex:none;overflow:visible;max-height:none}
.npg-right.auto-h .cat-frame{flex:none;min-height:120px}
.ab{padding:10px 22px}
.ab div{display:flex;justify-content:space-between;gap:18px;padding:10px 0;border-bottom:1px solid var(--line);font-size:14px}
.ab div span:first-child{color:var(--muted);flex:none}
.ab div span:last-child{text-align:right;overflow-wrap:anywhere}
/* индикатор загрузки и уведомления во вкладке «Каталоги» */
.spin{display:inline-block;width:14px;height:14px;box-sizing:border-box;border:2px solid var(--line2);border-top-color:var(--text);border-radius:50%;
  animation:npgspin .8s linear infinite;flex:none}
.spin[hidden]{display:none}
.spin.big{width:34px;height:34px;border-width:3px}
@keyframes npgspin{to{transform:rotate(360deg)}}
#p-queue{position:relative}
.cat-load{position:absolute;left:0;right:0;bottom:0;top:46px;z-index:5;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;
  padding:24px;text-align:center;font-size:13.5px;color:var(--muted);background:color-mix(in srgb,var(--card) 80%,transparent);
  -webkit-backdrop-filter:blur(2px);backdrop-filter:blur(2px)}
.cat-load[hidden]{display:none}
.npg-toast{position:absolute;left:50%;bottom:18px;transform:translateX(-50%);z-index:10;display:flex;align-items:center;gap:10px;max-width:calc(100% - 32px);
  padding:10px 16px;border-radius:12px;background:var(--card2);border:1px solid var(--line2);box-shadow:0 10px 30px rgba(0,0,0,.45);
  font-size:13.5px;color:var(--text);animation:npgtoast .18s ease-out}
.npg-toast[hidden]{display:none}
.npg-toast.err{border-color:#c0504d}
@keyframes npgtoast{from{opacity:0;transform:translate(-50%,8px)}to{opacity:1;transform:translate(-50%,0)}}
@media (max-width:1000px){.npg{grid-template-columns:1fr}.npg-right{height:72vh}}
/* ---- раскладка как у «Этого браузера»: сверху карточка «обложка | всё о треке и кнопки», под ней — вкладки во всю ширину ---- */
.npg{grid-template-columns:1fr}
.npg-left{display:block;text-align:left;padding:22px}
.npg-top{display:grid;grid-template-columns:minmax(220px,340px) minmax(0,1fr);gap:26px;align-items:start}
.npg-cover{max-width:none;box-shadow:0 14px 40px rgba(0,0,0,.45)}
.npg-info{display:flex;flex-direction:column;align-items:flex-start;min-width:0}
.npg-info .npg-title{margin-top:2px;font-size:24px}
.npg-info .npg-prog{margin-top:18px}
.npg-info .npg-prog span{color:var(--text);opacity:.72}   /* время читается в любом скине (в светлых --muted почти пропадал) */
.npg-info .npg-ctl{justify-content:flex-start;margin-top:14px;margin-left:-6px}
.npg-info .npg-vol{flex-wrap:wrap;justify-content:flex-start;row-gap:10px}
.npg-info .npg-save{justify-content:flex-start}
.npg-right{height:min(62vh,640px)}
@media (max-width:820px){
  .npg-top{grid-template-columns:1fr;gap:16px}
  .npg-cover{max-width:340px;width:100%;margin:0 auto}
  .npg-info{align-items:center;text-align:center}
  .npg-info .npg-ctl,.npg-info .npg-vol,.npg-info .npg-save{justify-content:center;margin-left:0}
  .npg-right{height:72vh}
}
/* «Каталоги»: длинная очередь прокручивается внутри своей карточки (уже сыгранные — выше играющего) */
.npg-right.auto-h .qlist{max-height:70vh;overflow:auto}
/* текст песни во весь экран */
.npg-tabs{align-items:center}
.npg-full{margin-left:auto;display:grid;place-items:center;width:38px;height:38px;padding:0 !important;border-radius:10px !important}
.npg-full svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.npg-full[hidden]{display:none}
.npg-right.full{position:fixed;inset:0;z-index:95;height:auto !important;max-height:none;border-radius:0;margin:0;background:var(--card)}
.npg-right.full .lyr{padding:28vh 8vw}
.npg-right.full .ln{font-size:clamp(28px,3.6vw,52px)}
.npg-right.full .ln.gap{font-size:22px}
.npg-right.full .lyr.plain{padding:6vh 8vw}
.npg-right.full .npg-tabs button[data-tab]{display:none}
.npg-tabs button[data-tab][hidden]{display:none!important}
.npg-right:fullscreen{background:var(--card)}
.npg-right.full .npg-full{width:46px;height:46px}
.npg-right.full .npg-full svg{width:22px;height:22px}
@media (max-width:520px){.npg-info .npg-vol{gap:8px}.npg-vol .npg-b{width:34px;height:34px}}
/* телефон: поля текста караоке не должны быть выше панели (иначе подвал с кнопками сдвига уезжает за край),
   меню «Каталоги» — нижний лист на всю ширину вместо выпадашки, которая вылезает за экран */
@media (max-width:700px){
  .lyr{padding:16vh 18px}.lyr.plain{padding:16px 18px}.ln{font-size:21px;margin:13px 0}
  .lyr-foot{padding:8px 12px}
  .npg-tabs{padding:10px 8px;gap:4px;overflow-x:auto}.npg-tabs button{padding:8px 12px;white-space:nowrap}
  .qhead{padding:8px 12px}.qbtns{margin-left:0;width:100%;justify-content:flex-end}
  .qmenu{position:fixed;left:8px;right:8px;top:auto;bottom:max(8px,env(safe-area-inset-bottom));z-index:60;min-width:0;max-width:none;
    max-height:min(70vh,520px);padding:8px;border-radius:16px;box-shadow:0 -10px 40px rgba(0,0,0,.6)}
  .qmi{padding:12px 12px;font-size:15px}
  .qmi small{font-size:12px}
  #p-queue.menu-open::after{content:"";position:fixed;inset:0;z-index:50;background:rgba(0,0,0,.45)}
}
@media (prefers-reduced-motion:reduce){.ln,.ln.on{transition:none}.spin{animation-duration:2.4s}.npg-toast{animation:none}}
</style>

<div class="npg keep-color" id="npg">
  <section class="card npg-left">
   <div class="npg-top">
    <div class="npg-cover">
      <img id="npg-art" class="npg-art color-img" alt="" style="display:none" referrerpolicy="no-referrer">
      <div class="npg-ph" id="npg-ph">&#9834;</div>
    </div>
    <div class="npg-info">
    <div class="npg-title" id="npg-title">Загрузка…</div>
    <div class="npg-artist" id="npg-artist"></div>
    <div class="npg-album" id="npg-album"></div>
    <div class="npg-badge" id="npg-badge" style="visibility:hidden">—</div>
    <div class="npg-prog">
      <span id="npg-pos">0:00</span>
      <div class="npg-bar off" id="npg-bar" role="slider" tabindex="0" aria-label="Перемотка" title="Перемотка"><i id="npg-fill"></i><b id="npg-thumb"></b></div>
      <span id="npg-dur">0:00</span>
    </div>
    <div class="npg-save">
      <span class="npg-save-in" id="npg-save" style="display:none">
      <button type="button" class="small ghost" id="npg-save-btn" title="Дослушать позже. Сохраняет весь список, из которого сейчас играет трек (альбом, плейлист, страницу исполнителя или папку каталога), в папку «Недослушанное» и запоминает трек, на котором вы остановились. Потом откройте «Недослушанное» на ресивере, в приложении или в «Каталогах» — и продолжите с этого места. Ничего не сохраняется само: только по этой кнопке. Flow, волны, радио и локальные файлы сохранить нельзя.">💾 Дослушать</button>
      </span>
      <span class="npg-save-msg" id="npg-save-msg" role="status" aria-live="polite"></span>
    </div>
    <div class="npg-ctl">
      <button type="button" class="npg-b tg" id="npg-shuffle" data-cmd="shuffle" title="Случайный порядок" style="visibility:hidden">
        <svg viewBox="0 0 24 24"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg>
      </button>
      <button type="button" class="npg-b" id="npg-prev" data-cmd="prev" title="Предыдущий">
        <svg viewBox="0 0 24 24"><polygon points="19 20 9 12 19 4 19 20" fill="currentColor"/><line x1="5" y1="19" x2="5" y2="5"/></svg>
      </button>
      <button type="button" class="npg-b big" id="npg-pause" data-cmd="pause" title="Пауза / играть"></button>
      <button type="button" class="npg-b" id="npg-next" data-cmd="next" title="Следующий">
        <svg viewBox="0 0 24 24"><polygon points="5 4 15 12 5 20 5 4" fill="currentColor"/><line x1="19" y1="5" x2="19" y2="19"/></svg>
      </button>
      <button type="button" class="npg-b tg" id="npg-repeat" data-cmd="repeat" title="Повтор" style="visibility:hidden">
        <svg viewBox="0 0 24 24"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>
        <span class="one" id="npg-one" style="display:none">1</span>
      </button>
    </div>
    <div class="npg-vol">
      <button type="button" class="npg-b tg" id="npg-power" title="Питание ресивера: включить / выключить (в режим ожидания)" aria-label="Питание ресивера">
        <svg viewBox="0 0 24 24"><path d="M12 3v9"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/></svg>
      </button>
      <span class="npg-sep"></span>
      <button type="button" class="npg-b" id="npg-vdn" data-cmd="vol_down" title="Тише"><svg viewBox="0 0 24 24"><line x1="5" y1="12" x2="19" y2="12"/></svg></button>
      <button type="button" class="npg-b tg" id="npg-mute" data-cmd="mute_toggle" title="Без звука">
        <svg viewBox="0 0 24 24"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>
          <g id="npg-waves"><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/></g>
          <g id="npg-x" style="display:none"><line x1="16" y1="9" x2="22" y2="15"/><line x1="22" y1="9" x2="16" y2="15"/></g></svg>
      </button>
      <button type="button" class="npg-b" id="npg-vup" data-cmd="vol_up" title="Громче"><svg viewBox="0 0 24 24"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg></button>
      <span class="npg-kw" id="npg-kw" hidden><div class="npg-knob" id="npg-knob" role="slider" aria-label="Громкость" tabindex="0"><i></i></div><span class="npg-kv" id="npg-kv">&mdash;</span></span>
      <span class="npg-volv" id="npg-volv" title="Громкость ресивера">&mdash;</span>
      <button type="button" class="npg-b tg" id="npg-vmode" title="Кнопки / крутилка" aria-label="Переключить кнопки и крутилку">
        <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><line x1="12" y1="12" x2="12" y2="6"/></svg>
      </button>
      <span class="npg-sleep" id="npg-sleep" style="display:none">
        <button type="button" class="npg-b tg" id="npg-sleep-btn" aria-haspopup="true" aria-expanded="false"
          title="Таймер сна: ресивер сам выключится через выбранное время. Нажмите и выберите 15, 30, 60 или 90 минут; «Выкл» — отменить таймер.">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 14.2A8.5 8.5 0 0 1 9.8 3.5a8.5 8.5 0 1 0 10.7 10.7z" fill="currentColor"/></svg>
          <span id="npg-sleep-lbl"></span>
        </button>
        <span class="npg-sleep-menu" id="npg-sleep-menu" role="menu" hidden>
          <button type="button" class="small ghost" data-m="0" role="menuitem">Выкл</button>
          <button type="button" class="small ghost" data-m="15" role="menuitem">15 мин</button>
          <button type="button" class="small ghost" data-m="30" role="menuitem">30 мин</button>
          <button type="button" class="small ghost" data-m="60" role="menuitem">60 мин</button>
          <button type="button" class="small ghost" data-m="90" role="menuitem">90 мин</button>
        </span>
      </span>
      <a class="npg-b" id="npg-gear" href="__RX_SETTINGS__" title="Настройки этого ресивера" aria-label="Настройки ресивера">
        <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>
      </a>
    </div>
    <div class="npg-dev" id="npg-dev"></div>
    <div class="npg-find" id="npg-find" style="display:none">
      <div class="fs-head" id="fs-head">&#128269; Поиск</div>
      <div class="fs-box"><input id="fs-q" type="search" placeholder="Исполнитель или трек" autocomplete="off" enterkeyhint="search"><span class="fs-st" id="fs-st"></span></div>
      <div class="fs-list" id="fs-list"></div>
    </div>
    <div class="npg-usb" id="npg-usb" style="display:none" title="Эмулятор подменил поток стриминга файлом с USB-накопителя">&#128190; Играет с USB &middot; трек уже скачан</div>
    <div class="npg-dl" id="npg-dl" style="display:none">
      <span class="dl-ctl"><select class="dl-fmt" id="npg-dl-what" title="Что скачать"></select>
      <select class="dl-fmt" id="npg-dl-fmt" title="Формат"></select>
      <button type="button" class="small ghost" id="npg-dl-track">⬇ Скачать</button></span>
    </div>
    </div>
   </div>
  </section>

  <section class="card npg-right">
    <div class="npg-tabs">
      <button type="button" class="on" data-tab="lyrics">Текст</button>
      <button type="button" data-tab="rhist" hidden>Ротация радио</button>
      <button type="button" data-tab="queue">Каталоги</button>
      <button type="button" data-tab="rstn" hidden>Радиостанции</button>
      <button type="button" data-tab="about">О музыке</button>
      <button type="button" class="npg-full" id="npg-full" title="Текст песни во весь экран (Esc — выйти)"
        aria-label="Текст во весь экран"><svg viewBox="0 0 24 24"><polyline points="4 9 4 4 9 4"/><polyline points="20 9 20 4 15 4"/><polyline points="4 15 4 20 9 20"/><polyline points="20 15 20 20 15 20"/></svg></button>
    </div>
    <div class="npg-panel on" id="p-lyrics">
      <div class="lyr" id="lyr"><div class="msg">Ожидаю трек…</div></div>
      <div class="lyr-foot">
        <span id="lyr-src"></span>
        <button type="button" id="lyr-re" title="Найти текст заново" style="border:1px solid var(--line2);background:transparent;color:var(--text);border-radius:14px;padding:4px 12px;cursor:pointer">&#8635; Найти заново</button>
        <span class="lyr-off" id="lyr-offbox" style="visibility:hidden" title="Сдвиг текста относительно музыки">
          <button type="button" id="lyr-m">&#8249;</button><span id="lyr-off">0,0 с</span><button type="button" id="lyr-p">&#8250;</button>
        </span>
      </div>
    </div>
    <div class="npg-panel" id="p-queue"><div class="qhead"><span class="spin" id="qspin" hidden></span><span class="qht" id="qhead"></span><div class="qbtns"><div class="qmw"><button type="button" class="qbtn" id="qbrowse" aria-haspopup="menu" aria-expanded="false" title="Быстрый переход по папкам к тому месту, откуда играет трек">📁 Каталоги ▾</button><div class="qmenu" id="qmenu" role="menu" hidden></div></div><button type="button" class="qbtn" id="qpl" title="Создать или изменить локальный плейлист" hidden>&#127925; Плейлист</button><button type="button" class="qbtn" id="qedit" title="Редактирование доступно для локальных файлов" aria-pressed="false" disabled>✎ Редактировать</button></div></div><div class="qlist" id="qlist"></div><iframe class="cat-frame auto-h" id="cat-frame" title="Каталоги" hidden></iframe><div class="cat-load" id="cat-load" role="status" aria-live="polite" hidden><span class="spin big"></span><div id="cat-load-t"></div></div></div>
    <div class="npg-panel" id="p-rhist"><div class="qhead" id="rhead"></div><div class="qlist" id="rlist"></div></div>
    <div class="npg-panel" id="p-rstn"><div class="qhead" id="rshead"></div><div class="qlist" id="rslist"></div></div>
    <div class="npg-panel" id="p-about"><div class="ab" id="about"></div></div>
    <div class="npg-toast" id="npg-toast" role="status" aria-live="polite" hidden><span class="spin" id="npg-toast-i" hidden></span><span id="npg-toast-t"></span></div>
  </section>
</div>

<script>
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
var ICON_PLAY='<svg viewBox="0 0 24 24"><polygon points="7 4 20 12 7 20 7 4" fill="currentColor"/></svg>';
var ICON_PAUSE='<svg viewBox="0 0 24 24"><rect x="6" y="4" width="4" height="16" rx="1" fill="currentColor"/><rect x="14" y="4" width="4" height="16" rx="1" fill="currentColor"/></svg>';
$('npg-pause').innerHTML=ICON_PLAY;

var VOL={v:null,t:0,u:1,s:1,m:100};   /* громкость ресивера (из ответа команды или опроса); u — показание на дисплее за 1 ед., s — шаг в ед., m — максимум */
function showVol(){var t='\u2014';
  if(VOL.v!==null&&VOL.dz!=null){   /* Pioneer / Denon: сырое значение → дБ, как на дисплее ресивера */
    var db=(VOL.v-VOL.dz)*(VOL.ds||0.5);t=(db>0?'+':db<0?'\u2212':'')+Math.abs(db).toFixed(1).replace('.',',')+' дБ';
  }else if(VOL.v!==null){var x=VOL.v*VOL.u;t=(VOL.u%1?x.toFixed(1):String(x));}
  ['npg-volv','npg-kv'].forEach(function(id){var el=$(id);if(el)el.textContent=t;});}
function setVol(v){if(typeof v==='number'&&!isNaN(v)){VOL.v=v;VOL.t=Date.now();showVol();}}
var S={np:null,key:'',t0:0,pos0:0,dur:0,playing:false,hasTime:false,
       lines:[],synced:false,idx:-1,off:0,noAuto:0,
       cover:'',wanted:'',keyV:'',host:'',polling:false,srvSig:'',rcUntil:0,rcNext:0,coverErr:'',seekHold:0};

function fmt(s){s=Math.max(0,Math.floor(s||0));var m=Math.floor(s/60),x=s%60;
  if(m>=60){var h=Math.floor(m/60);m%=60;return h+':'+(m<10?'0':'')+m+':'+(x<10?'0':'')+x;}
  return m+':'+(x<10?'0':'')+x;}
function fmtOff(o){var t=(Math.round(o*10)/10);return (t>0?'+':'')+t.toFixed(1).replace('.',',')+' \u0441';}
function hash(s){var h=0;for(var i=0;i<s.length;i++){h=(h*31+s.charCodeAt(i))|0;}return (h>>>0).toString(36);}
function withV(u,v){return u+(u.indexOf('?')<0?'?':'&')+'v='+v;}
function enc(x){return encodeURIComponent(x||'');}
function setTxt(id,t){var e=$(id);if(e)e.textContent=t||'';}
function curPos(){
  if(!S.hasTime)return 0;
  var p=S.pos0+(S.playing?(performance.now()-S.t0)/1000:0);
  if(S.dur>0)p=Math.min(p,S.dur);
  return Math.max(0,p);
}

/* ---------------- обложка ---------------- */
function showCover(url){
  var art=$('npg-art'),ph=$('npg-ph');
  if(!url){S.wanted='';S.cover='';art.style.display='none';ph.style.display='';return;}
  if(url===S.cover||url===S.wanted)return;
  S.wanted=url;
  var im=new Image();im.referrerPolicy='no-referrer';
  im.onload=function(){if(url!==S.wanted)return;S.cover=url;S.coverKey=S.key;S.coverErr='';art.src=url;art.style.display='block';ph.style.display='none';};
  /* у нового трека обложки нет (ресивер отдаёт ошибку/пустой ответ) — старую картинку прошлого трека не держим */
  im.onerror=function(){if(url!==S.wanted)return;S.wanted='';S.coverErr=url;
    if(!S.cover||S.coverKey!==S.key){S.cover='';art.style.display='none';ph.style.display='';}};
  im.src=url;
}

/* ---------------- команды ---------------- */
var isWiiM=/^wiim(?:-|$)/.test(window.PAGE_RX||'');
function cmd(c,arg,quiet){
  if(isWiiM&&c==='pause'&&!S.playing)c='play';
  return fetch('/rx/cmd',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:'cmd='+encodeURIComponent(c)+(arg!==undefined?'&arg='+encodeURIComponent(arg):'')+'&ajax=1'})
    .then(function(r){return r.json().catch(function(){return {};});})
    .then(function(j){if(isWiiM&&j.error)toast(j.error,{err:true});if(c!=='seek'&&!quiet)poll();return j;}).catch(function(){});
}

/* ---------------- перемотка ---------------- */
var bar=$('npg-bar'),drag=null;
function barFrac(e){var r=bar.getBoundingClientRect();return Math.max(0,Math.min(1,(e.clientX-r.left)/(r.width||1)));}
function seekTo(sec){
  if(!S.hasTime||!(S.dur>0))return;
  sec=Math.max(0,Math.min(Math.max(0,Math.floor(S.dur)-1),Math.round(sec)));
  S.pos0=sec;S.t0=performance.now();S.seekHold=Date.now()+3000;S.noAuto=0;   /* сразу двигаем бегунок и текст, не ждём ответа ресивера */
  tick(true);
  cmd('seek',String(sec)).then(function(){setTimeout(poll,1500);setTimeout(poll,3500);});
}
bar.addEventListener('pointerdown',function(e){
  if(!S.hasTime||!(S.dur>0))return;
  drag={f:barFrac(e)};try{bar.setPointerCapture(e.pointerId);}catch(x){}
  bar.classList.add('drag');e.preventDefault();tick();
});
bar.addEventListener('pointermove',function(e){if(drag){drag.f=barFrac(e);tick();}});
bar.addEventListener('pointerup',function(e){
  if(!drag)return;var f=barFrac(e);drag=null;bar.classList.remove('drag');seekTo(f*S.dur);
});
bar.addEventListener('pointercancel',function(){drag=null;bar.classList.remove('drag');tick();});
bar.addEventListener('keydown',function(e){
  if(!S.hasTime||!(S.dur>0))return;
  var k=e.key,d=0;
  if(k==='ArrowRight'||k==='ArrowUp')d=5;else if(k==='ArrowLeft'||k==='ArrowDown')d=-5;
  else if(k==='PageUp')d=30;else if(k==='PageDown')d=-30;
  else if(k==='Home'){e.preventDefault();seekTo(0);return;}else return;
  e.preventDefault();seekTo(curPos()+d);
});

/* ---------------- громкость: кнопки −/+ или бесконечная крутилка ---------------- */
(function(){
  var knob=$('npg-knob'),kw=$('npg-kw'),vv=$('npg-volv'),mode=$('npg-vmode'),vdn=$('npg-vdn'),vup=$('npg-vup');
  var STEP=18,rot=0,acc=0,queue=0,busy=false,last=null;   /* 18° = один шаг громкости */
  function show(k){
    kw.hidden=!k;vv.hidden=k;vdn.hidden=k;vup.hidden=k;mode.classList.toggle('on',k);
    try{localStorage.setItem('ok-volknob',k?'1':'0');}catch(e){}   /* тот же ключ, что и на странице Onkyo */
  }
  mode.addEventListener('click',function(){show(kw.hidden);});
  var saved='0';try{saved=localStorage.getItem('ok-volknob')||'0';}catch(e){}
  show(saved==='1');
  var settle=null;
  function settleSoon(){   /* один опрос после того, как крутить перестали — а не по запросу на каждый шаг */
    if(settle)clearTimeout(settle);
    settle=setTimeout(function(){settle=null;if(!busy&&!queue)poll();},1600);
  }
  function pump(){
    if(busy||!queue)return;
    var n=queue,fresh=VOL.v!==null&&Date.now()-VOL.t<5000,p,target=null;
    busy=true;
    if(Math.abs(n)>1&&fresh){            /* накопилось несколько щелчков — один пакет vol_set вместо очереди */
      target=Math.max(0,Math.min(VOL.m||100,VOL.v+n*(VOL.s||1)));queue=0;
      p=cmd('vol_set',String(target),true);
    }else{
      queue+=n>0?-1:1;
      p=cmd(n>0?'vol_up':'vol_down',undefined,true);
    }
    Promise.resolve(p).then(function(j){
      var st=j&&j.state;
      if(st&&!j.queued&&typeof st.volume==='number')setVol(st.volume);
      else if(j&&j.ok&&!j.queued&&target!==null)setVol(target);
      else if(j&&j.ok&&!j.queued&&VOL.v!==null)setVol(Math.max(0,VOL.v+(n>0?1:-1)*(VOL.s||1)));
      else VOL.t=0;                       /* ответ неясный — следующий раз шагаем по одному */
    },function(){VOL.t=0;}).then(function(){busy=false;pump();if(!queue)settleSoon();});
  }
  function turn(deg){
    S.volUntil=Date.now()+1500;
    rot+=deg;acc+=deg;knob.style.transform='rotate('+rot+'deg)';
    while(acc>=STEP){acc-=STEP;queue++;}
    while(acc<=-STEP){acc+=STEP;queue--;}
    if(queue>40)queue=40;if(queue<-40)queue=-40;
    pump();
  }
  function ang(e){var r=knob.getBoundingClientRect();return Math.atan2(e.clientY-(r.top+r.height/2),e.clientX-(r.left+r.width/2))*180/Math.PI;}
  knob.addEventListener('pointerdown',function(e){last=ang(e);try{knob.setPointerCapture(e.pointerId);}catch(x){}e.preventDefault();});
  knob.addEventListener('pointermove',function(e){
    if(last===null)return;
    var a=ang(e),d=a-last;if(d>180)d-=360;if(d<-180)d+=360;   /* переход через ±180° без скачка */
    last=a;turn(d);
  });
  function up(){last=null;}
  knob.addEventListener('pointerup',up);knob.addEventListener('pointercancel',up);
  knob.addEventListener('wheel',function(e){e.preventDefault();turn(e.deltaY<0?STEP:-STEP);},{passive:false});
  knob.addEventListener('keydown',function(e){
    if(e.key==='ArrowUp'||e.key==='ArrowRight'){e.preventDefault();turn(STEP);}
    else if(e.key==='ArrowDown'||e.key==='ArrowLeft'){e.preventDefault();turn(-STEP);}
  });
})();
['npg-shuffle','npg-prev','npg-pause','npg-next','npg-repeat','npg-vdn','npg-vup','npg-mute'].forEach(function(id){
  var el=$(id),isVol=(id==='npg-vdn'||id==='npg-vup');
  el.addEventListener('click',function(e){e.preventDefault();
    var c=el.getAttribute('data-cmd');
    if(isVol){cmd(c,undefined,true).then(function(j){var st=j&&j.state;
      if(st&&!j.queued&&typeof st.volume==='number')setVol(st.volume);});}
    else cmd(c);});
});

/* ---------------- вкладки ---------------- */
var tabs=document.querySelectorAll('.npg-tabs button[data-tab]');
var TABS=['lyrics','rhist','queue','rstn','about'];
var CAT_INIT=__CAT_INIT__;   /* query каталога из /player?cat=… (старые ссылки /browse) */
/* «Каталоги» внутри «Далее»: страница каталога эмулятора. Грузим при первом открытии (а не вместе со страницей) —
   открытие папки синхронизируется с ресивером. Дальше помнит, где вы остановились. */
var catT=null,catW=null,toastT=null,toastBusy=false;
function toast(txt,o){   /* всплывающее уведомление внизу правой панели; o.spin — со значком загрузки, o.ms — автоскрытие */
  o=o||{};var t=$('npg-toast');clearTimeout(toastT);toastBusy=!!o.spin;
  $('npg-toast-i').hidden=!o.spin;$('npg-toast-t').textContent=txt;
  t.className='npg-toast'+(o.err?' err':'');t.hidden=false;
  if(o.ms)toastT=setTimeout(function(){t.hidden=true;toastBusy=false;},o.ms);
}
function toastHide(){clearTimeout(toastT);toastBusy=false;$('npg-toast').hidden=true;}
function catBusy(on,txt){   /* затемнение со спиннером поверх каталога, пока страница каталога грузится (ресивер открывает папку) */
  var o=$('cat-load');clearTimeout(catT);clearTimeout(catW);
  if(!on){o.hidden=true;$('qspin').hidden=true;return;}
  o.style.top=($('qhead').parentNode.offsetHeight||46)+'px';
  $('cat-load-t').textContent=txt||'Загружаю…';
  o.hidden=false;$('qspin').hidden=false;
  catT=setTimeout(function(){$('cat-load-t').textContent='Ресивер открывает папку — это может занять до минуты…';},8000);
  catW=setTimeout(function(){catBusy(false);toast('Каталог долго не отвечает — проверьте ресивер',{err:true,ms:7000});},75000);
}
$('cat-frame').addEventListener('load',function(){catBusy(false);if(toastBusy)toastHide();updEdit();});
function enterCat(){
  var f=$('cat-frame');
  S.qmode='browse';
  if(!f.getAttribute('src')){catBusy(true,'Загружаю каталоги…');toast('Загружаю каталоги…',{spin:true});f.src='/browse?embed=1'+(isWiiM?'&local=1':'')+(window.PAGE_RX?'&rx='+enc(window.PAGE_RX):'')+(CAT_INIT?'&'+CAT_INIT:'');}
  f.hidden=false;$('qlist').hidden=true;
  $('qhead').textContent='Выберите источник, папку или трек';
  updEdit();
}
function catOpen(id){   /* открыть папку каталога (id '0' — корень, все источники) во вкладке */
  var f=$('cat-frame');
  S.qmode='browse';
  catBusy(true,'Открываю папку…');
  f.hidden=false;$('qlist').hidden=true;
  $('qhead').textContent='Выберите источник, папку или трек';
  f.src='/browse?embed=1'+(isWiiM?'&local=1':'')+(window.PAGE_RX?'&rx='+enc(window.PAGE_RX):'')+'&id='+enc(id||'0');
  updEdit();
}
/* путь к папке, из которой играет трек: [{id,title}] от «Корня» до самой папки (кэш на 5 с) */
var QP={t:0,d:null};
function getPath(force){
  if(!S.host)return Promise.resolve(null);
  if(!force&&QP.d&&Date.now()-QP.t<5000)return Promise.resolve(QP.d);
  return fetch('/api/queue/path?host='+enc(S.host),{cache:'no-store'}).then(function(r){return r.json();})
    .then(function(j){QP.d=j;QP.t=Date.now();return j;}).catch(function(){return null;});
}
function pathChain(p){return (p&&p.ok&&p.chain)||[];}
/* ---- мини-меню «Каталоги» ---- */
function menuClose(){var m=$('qmenu');m.hidden=true;$('qbrowse').setAttribute('aria-expanded','false');$('p-queue').classList.remove('menu-open');}
function mItem(label,sub,cls,fn){
  var b=document.createElement('button');b.type='button';b.className='qmi'+(cls?' '+cls:'');b.setAttribute('role','menuitem');
  var t=document.createElement('span');t.className='qml';t.textContent=label;b.appendChild(t);
  if(sub){var sm=document.createElement('small');sm.textContent=sub;b.appendChild(sm);}
  b.onclick=function(){menuClose();fn();};return b;
}
function folderId(){
  try{return new URL($('cat-frame').contentWindow.location.href).searchParams.get('id')||'0';}catch(e){return '0';}
}
function menuBuild(p,loading){
  var m=$('qmenu');m.innerHTML='';
  var br=(S.qmode==='browse');
  var ch=pathChain(p);
  m.appendChild(mItem('🏠 Корень каталогов','все источники','',function(){catOpen('0');}));
  ch.forEach(function(n,i){
    var last=(i===ch.length-1);
    var b=mItem('📁 '+n.title,last?(br?'вы здесь':'играет отсюда'):'',last?'last':'',function(){catOpen(n.id);});
    b.style.paddingLeft=(12+Math.min(i+1,6)*(window.innerWidth<=700?8:12))+'px';m.appendChild(b);
  });
  if(loading){var d=document.createElement('div');d.className='qm-note';d.textContent=br?'Строю путь…':'Ищу папку играющего трека…';m.appendChild(d);}
  else if(!ch.length&&!br){var d2=document.createElement('div');d2.className='qm-note';d2.textContent='Папка играющего трека неизвестна';m.appendChild(d2);}
  if(!isRadio()){
    var sp=document.createElement('div');sp.className='qm-sep';m.appendChild(sp);
    var cur=(S.qmode==='queue');
    m.appendChild(mItem('↩ К очереди','список треков, который играет сейчас'+(cur?' · вы здесь':''),cur?'cur':'',function(){loadQueue(true);}));
  }
}
$('qbrowse').onclick=function(e){
  e.stopPropagation();
  var m=$('qmenu');
  if(!m.hidden){menuClose();return;}
  var br=(S.qmode==='browse');
  menuBuild(br?null:QP.d,br||!QP.d);m.hidden=false;$('qbrowse').setAttribute('aria-expanded','true');$('p-queue').classList.add('menu-open');
  (br?fetch('/api/crumbs?id='+enc(folderId()),{cache:'no-store'}).then(function(r){return r.json();}).catch(function(){return null;})
     :getPath(true)).then(function(p){if(!m.hidden)menuBuild(p,false);});
};
document.addEventListener('click',function(e){var m=$('qmenu');if(m&&!m.hidden&&!m.contains(e.target))menuClose();});
document.addEventListener('keydown',function(e){if(e.key==='Escape')menuClose();});
/* ---- кнопка «Редактировать»: правит теги/имена/удаляет в локальных папках (режим живёт в странице каталога) ---- */
function feInfo(){try{var w=$('cat-frame').contentWindow;if(w&&w.feState)return w.feState();}catch(e){}return null;}
/* ---- кнопка «Плейлист»: только в папках «Локальные файлы»; в режиме плейлиста превращается в «✓ Сохранить» ---- */
function plInfo(){try{var w=$('cat-frame').contentWindow;if(w&&w.plState)return w.plState();}catch(e){}return null;}
function updPl(){
  var b=$('qpl');if(!b)return;
  var st=(S.qmode==='browse'&&!isRadio())?plInfo():null;
  if(!(st&&st.local)){b.hidden=true;return;}
  b.hidden=false;b.classList.toggle('on',!!st.on);
  b.innerHTML=st.on?'&#10003; Сохранить'+(st.n?' ('+st.n+')':''):'&#127925; Плейлист';
  b.title=st.on?'Сохранить плейлист':'Создать или изменить локальный плейлист';
}
$('qpl').onclick=function(){
  var st=plInfo();if(!st)return;
  if(!st.enabled){toast('Включите в настройках локальные плейлисты!',{err:true,ms:6000});return;}
  try{$('cat-frame').contentWindow.plClick();}catch(e){}
  updPl();
};
function updEdit(){
  updPl();
  var b=$('qedit');if(!b)return;
  if(isRadio()){b.hidden=true;return;}
  b.hidden=false;
  var ok=false,on=false,tip='';
  if(S.qmode==='browse'){
    var st=feInfo(),ps=plInfo();ok=!!(st&&st.editable)&&!(ps&&ps.on);on=!!(st&&st.on);
    tip=ok?'Режим редактирования: галочки, теги, переименование, удаление':'Редактирование доступно в папках «Локальные файлы»';
  }else{
    ok=isLocalSrc();
    tip=ok?'Открыть папку играющего трека в режиме редактирования':'Редактирование доступно для локальных файлов';
  }
  b.disabled=!ok;b.classList.toggle('on',on);b.setAttribute('aria-pressed',on?'true':'false');b.title=tip;
}
$('qedit').onclick=function(){
  if(S.qmode==='browse'){
    var st=feInfo();
    if(st&&st.editable){try{$('cat-frame').contentWindow.feSet(!st.on);}catch(e){}updEdit();}
    return;
  }
  if(!isLocalSrc())return;
  try{sessionStorage.setItem('fe-on','1');}catch(e){}
  getPath(true).then(function(p){var ch=pathChain(p);catOpen(ch.length?ch[ch.length-1].id:'0');});
};
window.addEventListener('message',function(e){
  if(e.origin!==location.origin)return;
  if(e.data==='pl-state'){updPl();updEdit();return;}   /* режим плейлиста в каталоге включили/выключили */
  if(e.data==='rx-loading'){   /* в каталоге нажали папку/ссылку/▶ — страница грузится */
    catBusy(true,'Открываю папку…');toast('Открываю папку на ресивере…',{spin:true});return;}
  if(e.data!=='rx-played')return;
  /* из каталога запустили трек → уведомление и сразу обновляем «что играет» */
  toast('\u25b6 Запущено на ресивере',{ms:3500});
  poll();pollSrv();setTimeout(poll,2500);setTimeout(pollSrv,2500);setTimeout(poll,6000);
});
/* ---------------- текст во весь экран ---------------- */
function lyrFull(on){
  var rp=document.querySelector('.npg-right');if(!rp)return;
  if(on===undefined)on=!rp.classList.contains('full');
  rp.classList.toggle('full',on);document.documentElement.style.overflow=on?'hidden':'';
  var b=$('npg-full');if(b){b.title=on?'Свернуть (Esc)':'Текст песни во весь экран (Esc — выйти)';
    b.innerHTML=on?'<svg viewBox="0 0 24 24"><polyline points="9 4 9 9 4 9"/><polyline points="15 4 15 9 20 9"/><polyline points="9 20 9 15 4 15"/><polyline points="15 20 15 15 20 15"/></svg>'
                  :'<svg viewBox="0 0 24 24"><polyline points="4 9 4 4 9 4"/><polyline points="20 9 20 4 15 4"/><polyline points="4 15 4 20 9 20"/><polyline points="20 15 20 20 15 20"/></svg>';}
  try{
    if(on&&rp.requestFullscreen&&!document.fullscreenElement)rp.requestFullscreen().catch(function(){});
    else if(!on&&document.fullscreenElement)document.exitFullscreen().catch(function(){});
  }catch(e){}
  if(S.idx>=0)setTimeout(function(){scrollToLine(S.idx,true);},120);
}
$('npg-full').addEventListener('click',function(){lyrFull();});
document.addEventListener('keydown',function(e){if(e.key==='Escape'){var rp=document.querySelector('.npg-right');if(rp&&rp.classList.contains('full'))lyrFull(false);}});
document.addEventListener('fullscreenchange',function(){var rp=document.querySelector('.npg-right');
  if(!document.fullscreenElement&&rp&&rp.classList.contains('full'))lyrFull(false);});
function openTab(name){
  Array.prototype.forEach.call(tabs,function(x){x.classList.toggle('on',x.getAttribute('data-tab')===name);});
  TABS.forEach(function(t){$('p-'+t).classList.toggle('on',t===name);});
  var rp=document.querySelector('.npg-right');if(rp)rp.classList.toggle('auto-h',name==='queue');
  $('npg-full').hidden=(name!=='lyrics');if(name!=='lyrics'&&rp&&rp.classList.contains('full'))lyrFull(false);
  if(name==='queue'){if(isRadio()||isWiiM)enterCat();else loadQueue();}
  if(name==='rhist')loadRHist();
  if(name==='rstn')loadRStn();
  if(name==='lyrics'&&S.idx>=0)scrollToLine(S.idx,true);
}
Array.prototype.forEach.call(tabs,function(b){
  b.addEventListener('click',function(){openTab(b.getAttribute('data-tab'));});
});
/* радио: «Текст» → «Ротация радио», «Далее» → «Радиостанции» */
function isRadio(){return !!(S.cl&&S.cl.service==='radio');}
/* играет локальный файл (USB / локальная папка / файлы), а не стриминг; трек стриминга, подменённый файлом с USB, сюда не входит */
function isLocalSrc(){var c=S.cl;return !!(c&&c.source!=='usb'&&({usb:1,local:1,file:1,files:1})[c.service]===1);}
function isBook(){var c=S.cl;return !!(c&&c.service==='akniga');}
function applyMode(){
  var r=isRadio(),bk=isBook();
  if(r===S.radioMode&&bk===S.bookMode)return;
  var wasBook=S.bookMode;
  S.radioMode=r;S.bookMode=bk;
  Array.prototype.forEach.call(tabs,function(b){
    var t=b.getAttribute('data-tab');
    if(t==='lyrics')b.hidden=r||bk;
    if(t==='rhist'||t==='rstn')b.hidden=!r;
  });
  var cur=document.querySelector('.npg-tabs button.on');
  var ct=cur?cur.getAttribute('data-tab'):'';
  if(r){if(ct==='lyrics')openTab('rhist');}
  else if(bk){if(ct!=='queue'&&ct!=='about')openTab('queue');}
  else{if(ct==='rhist'||wasBook)openTab('lyrics');else if(ct==='rstn')openTab('queue');}
}

/* ---------------- текст / караоке ---------------- */
var lyr=$('lyr');
['wheel','touchmove','pointerdown'].forEach(function(ev){
  lyr.addEventListener(ev,function(){S.noAuto=Date.now()+4000;},{passive:true});
});
function lyrMsg(t){lyr.className='lyr';lyr.innerHTML='';var d=document.createElement('div');d.className='msg';d.textContent=t;lyr.appendChild(d);
  S.lines=[];S.synced=false;S.idx=-1;$('lyr-offbox').style.visibility='hidden';}
function offKey(){return 'npg-off:'+S.key;}
function loadOff(){S.off=0;try{var v=parseFloat(localStorage.getItem(offKey()));if(!isNaN(v))S.off=v;}catch(e){}$('lyr-off').textContent=fmtOff(S.off);}
function saveOff(){try{if(S.off)localStorage.setItem(offKey(),String(S.off));else localStorage.removeItem(offKey());}catch(e){}$('lyr-off').textContent=fmtOff(S.off);}
$('lyr-m').addEventListener('click',function(){S.off=Math.round((S.off-0.5)*10)/10;saveOff();});
$('lyr-p').addEventListener('click',function(){S.off=Math.round((S.off+0.5)*10)/10;saveOff();});

function renderLyrics(res){
  S.lines=[];S.idx=-1;
  lyr.innerHTML='';
  if(!res||!res.ok){lyrMsg((res&&res.error)||'Не удалось получить текст');setTxt('lyr-src','');return;}
  if(!res.found){lyrMsg('Текст не найден');setTxt('lyr-src','');return;}
  if(res.instrumental){lyrMsg('Инструментал');setTxt('lyr-src','Текст: '+res.source);return;}
  setTxt('lyr-src','Текст: '+res.source+(res.synced?'':' \u00b7 без таймкодов'));
  if(res.synced&&res.synced.length&&S.hasTime){
    S.synced=true;lyr.className='lyr';
    res.synced.forEach(function(p){
      var d=document.createElement('div');var txt=p[1]||'';
      d.className='ln'+(txt?'':' gap');d.textContent=txt||'\u266A';
      lyr.appendChild(d);S.lines.push({t:p[0],txt:txt,el:d});
    });
    $('lyr-offbox').style.visibility='visible';
  }else if(res.plain){
    S.synced=false;lyr.className='lyr plain';
    res.plain.split(/\r?\n/).forEach(function(l){var d=document.createElement('div');d.className='ln';d.textContent=l||'\u00a0';lyr.appendChild(d);});
    $('lyr-offbox').style.visibility='hidden';
  }else{lyrMsg('Текст не найден');}
}
function loadLyrics(np,key,re){
  S.lyrNp=np;
  lyrMsg('Ищу текст…');setTxt('lyr-src','');
  if(!np.title){lyrMsg('Нет названия трека');return;}
  if(np.stream){lyrMsg('Для радио/потока текст недоступен');return;}
  fetch('/api/lyrics?artist='+enc(np.artist)+'&title='+enc(np.title)+'&album='+enc(np.album)+'&duration='+(np.dur||0)+(re?'&refresh=1':''),{cache:'no-store'})
    .then(function(r){return r.json();}).then(function(res){if(key!==S.key)return;renderLyrics(res);tick(true);})
    .catch(function(){if(key!==S.key)return;lyrMsg('Не удалось получить текст');});
}
$('lyr-re').addEventListener('click',function(){if(S.lyrNp&&S.key&&!isRadio())loadLyrics(S.lyrNp,S.key,true);});
function activeIdx(t){
  var a=S.lines,lo=0,hi=a.length-1,r=-1;
  while(lo<=hi){var mid=(lo+hi)>>1;if(a[mid].t<=t){r=mid;lo=mid+1;}else hi=mid-1;}
  return r;
}
function scrollToLine(i,instant){
  if(i<0||!S.lines[i])return;
  var el=S.lines[i].el;
  var top=el.offsetTop-lyr.clientHeight/2+el.offsetHeight/2;
  lyr.scrollTo({top:top,behavior:instant?'auto':'smooth'});
}

/* ---------------- очередь / о музыке ---------------- */
function backRow(){   /* первая строка списка: на уровень выше — в папку, где лежит папка играющего трека */
  var row=document.createElement('div');row.className='qi pl qb';row.setAttribute('role','button');
  var nx=document.createElement('div');nx.className='qx';nx.textContent='↩';
  var tx=document.createElement('div');tx.className='qt';
  var n=document.createElement('div');n.className='qn';n.textContent='Назад';
  var sm=document.createElement('div');sm.className='qs';sm.textContent='к предыдущей папке';
  tx.appendChild(n);tx.appendChild(sm);row.appendChild(nx);row.appendChild(tx);
  getPath().then(function(p){var ch=pathChain(p);
    sm.textContent=ch.length>=2?'в «'+ch[ch.length-2].title+'»':(ch.length===1?'в корень каталогов':'в каталоги');});
  row.onclick=function(){getPath(true).then(function(p){var ch=pathChain(p);catOpen(ch.length>=2?ch[ch.length-2].id:'0');});};
  return row;
}
function loadQueue(force){
  if(S.qmode==='browse'&&!force)return;           /* пользователь листает папки — не перерисовывать */
  S.qmode='queue';$('cat-frame').hidden=true;$('qlist').hidden=false;updEdit();
  if(!S.host){$('qhead').textContent='';$('qlist').innerHTML='';return;}
  if(!$('qlist').children.length){$('qspin').hidden=false;$('qhead').textContent='Загружаю очередь…';}   /* спиннер только при первой загрузке — без мигания при обновлениях */
  fetch('/api/queue?host='+enc(S.host),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    $('qspin').hidden=true;
    var box=$('qlist');box.innerHTML='';var curRow=null;
    if(!j||!j.ok||!j.items||!j.items.length){
      $('qhead').textContent=(j&&j.reason)||'Очередь недоступна для этого источника';return;}
    $('qhead').textContent=(j.title?j.title+' \u00b7 ':'')+(j.total&&j.index>=0?'трек '+(j.index+1)+' из '+j.total:'в списке: '+j.items.length);
    if(!isRadio())box.appendChild(backRow());
    j.items.forEach(function(it){
      var row=document.createElement('div');row.className='qi'+(it.current?' cur':'')+(it.playable&&!it.current?' pl':'');
      if(it.playable&&!it.current)row.onclick=function(){playQueueItem(it,row);};
      var nx=document.createElement('div');nx.className='qx';nx.textContent=it.current?'\u25b6':'';row.appendChild(nx);
      var im=document.createElement('img');im.className='qa color-img';im.alt='';im.referrerPolicy='no-referrer';
      im.onerror=function(){im.style.visibility='hidden';};
      if(it.cover)im.src=it.cover;else im.style.visibility='hidden';
      var tx=document.createElement('div');tx.className='qt';
      var n=document.createElement('div');n.className='qn';n.textContent=it.title||'';
      var s=document.createElement('div');s.className='qs';s.textContent=[it.artist,it.album].filter(Boolean).join(' \u00b7 ');
      tx.appendChild(n);tx.appendChild(s);row.appendChild(im);row.appendChild(tx);
      if(it.duration){var d=document.createElement('div');d.className='qd';d.textContent=fmt(it.duration);row.appendChild(d);}
      box.appendChild(row);
      if(it.current)curRow=row;
    });
    /* список целиком (с первого трека папки) — при смене трека прокручиваем к играющему */
    var ck=(j.title||'')+'|'+(j.index);
    if(curRow&&S.qcur!==ck){S.qcur=ck;box.scrollTop=Math.max(0,curRow.offsetTop-box.clientHeight/2+curRow.offsetHeight/2);}
  }).catch(function(){$('qspin').hidden=true;if(!$('qlist').children.length)$('qhead').textContent='Не удалось загрузить очередь';});
}
function playQueueItem(it,row){
  if(!it.key||row.classList.contains('busy'))return;
  row.classList.add('busy');var hd=$('qhead'),old=hd.textContent;hd.textContent='\u25b6 '+(it.title||'')+' \u2026';
  $('qspin').hidden=false;toast('Запускаю «'+(it.title||'трек')+'»…',{spin:true});
  fetch('/api/queue/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:'key='+enc(it.key)+'&host='+enc(S.host||'')}).then(function(r){return r.json();}).then(function(j){
    row.classList.remove('busy');$('qspin').hidden=true;
    if(j&&j.ok){S.qmode='queue';updEdit();hd.textContent=old;toast('\u25b6 Запущено: '+(it.title||''),{ms:3500});setTimeout(loadQueue,2500);setTimeout(loadQueue,7000);}
    else{hd.textContent='\u26a0 '+((j&&j.error)||'не удалось запустить');toast((j&&j.error)||'Не удалось запустить',{err:true,ms:6000});setTimeout(function(){hd.textContent=old;},6000);}
  }).catch(function(){row.classList.remove('busy');$('qspin').hidden=true;hd.textContent='\u26a0 нет связи с сервером';toast('Нет связи с сервером',{err:true,ms:6000});});
}
/* ---------------- радио: история эфира и станции ---------------- */
function findLink(q){
  var a=document.createElement('a');a.className='btn small ghost';a.textContent='\uD83D\uDD0D Найти';
  a.href='/search?pick=1&q='+enc(String(q).replace(/\s+[-\u2013\u2014]\s+/g,' ').replace(/\s+/g,' ').trim());
  a.title='Открыть поиск с этим названием: останется выбрать площадку';return a;
}
function hhmm(t){var d=new Date(t*1000);return ('0'+d.getHours()).slice(-2)+':'+('0'+d.getMinutes()).slice(-2);}
function loadRHist(){
  if(!S.host)return;
  fetch('/api/radio/now?host='+enc(S.host),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    var box=$('rlist');box.innerHTML='';
    if(!j||!j.ok){$('rhead').textContent=(j&&j.reason)||'История недоступна';return;}
    $('rhead').textContent=j.station+' \u00b7 треков в истории: '+(j.tracks||[]).length;
    var seen='';
    if(j.live){
      var r0=document.createElement('div');r0.className='rh-row live';
      var t0=document.createElement('span');t0.className='rt';t0.textContent='сейчас';
      var n0=document.createElement('span');n0.className='rn';n0.textContent=j.live;
      r0.appendChild(t0);r0.appendChild(n0);r0.appendChild(findLink(j.live));box.appendChild(r0);seen=j.live;
    }
    var first=true;
    (j.tracks||[]).forEach(function(t){
      var name=(t.artist?t.artist+' \u2014 ':'')+t.title;
      if(first&&seen&&(name===seen||(t.artist?t.artist+' - ':'')+t.title===seen)){first=false;return;}  /* тот же, что «сейчас» */
      first=false;
      var row=document.createElement('div');row.className='rh-row';
      var tm=document.createElement('span');tm.className='rt';tm.textContent=hhmm(t.t);
      var n=document.createElement('span');n.className='rn';n.textContent=name;
      row.appendChild(tm);row.appendChild(n);row.appendChild(findLink((t.artist?t.artist+' ':'')+t.title));box.appendChild(row);
    });
    if(!box.children.length)$('rhead').textContent=j.station+' \u00b7 названий треков пока нет (нужно проксирование радио и ICY в потоке)';
  }).catch(function(){});
}
function rsGroup(box,title,count,open,fill,cls){
  var h=document.createElement('div');h.className='rs-h';if(cls)h.style.paddingLeft=cls;
  var wrap=document.createElement('div');wrap.style.display=open?'':'none';
  var filled=false;
  function lab(o){h.textContent=(o?'\u25be ':'\u25b8 ')+title+(count==null?'':' ('+count+')');}
  function run(){if(!filled){filled=true;fill(wrap);}}
  lab(open);if(open)run();
  h.onclick=function(){var o=wrap.style.display==='none';wrap.style.display=o?'':'none';lab(o);if(o)run();};
  box.appendChild(h);box.appendChild(wrap);return wrap;
}
function rsSection(box,title){
  var d=document.createElement('div');d.className='rs-h';d.style.cursor='default';d.style.fontWeight='700';
  d.style.color='var(--text)';d.textContent=title;box.appendChild(d);
}
function rsRow(wrap,name,cur,onclick,fav){
  var row=document.createElement('div');row.className='qi'+(cur?' cur':' pl');
  var nx=document.createElement('div');nx.className='qx';nx.textContent=cur?'\u25b6':'';row.appendChild(nx);
  var tx=document.createElement('div');tx.className='qt';
  var n=document.createElement('div');n.className='qn';n.textContent=name;tx.appendChild(n);row.appendChild(tx);
  if(!cur&&onclick)row.onclick=function(){onclick(row);};
  if(fav){var fb=document.createElement('button');fb.type='button';fb.className='rs-fav';fb.title='\u0412 избранное';
    fb.textContent='\u2B50';fb.onclick=function(e){e.stopPropagation();fav();};row.appendChild(fb);}
  wrap.appendChild(row);
}
/* окно «⭐ В избранное»: выбрать M3U-плейлист (или создать новый) и добавить станцию из каталога vTuner */
var rsfModal=null,rsfCur=null;
function rsfEl(id){return document.getElementById(id);}
function rsfClose(){if(rsfModal)rsfModal.style.display='none';rsfCur=null;}
function rsfSync(){var n=rsfEl('rsf-pl').value==='__new__';rsfEl('rsf-new-wrap').style.display=n?'block':'none';if(n)rsfEl('rsf-new').focus();}
function rsfBuild(){
  rsfModal=document.createElement('div');rsfModal.className='rsf-modal';rsfModal.style.display='none';
  rsfModal.innerHTML='<div class="rsf-box" role="dialog" aria-modal="true"><h3>\u2B50 В избранное</h3><div class="rsf-name" id="rsf-name"></div>'
    +'<label for="rsf-pl">В какой плейлист добавить</label><select id="rsf-pl"></select>'
    +'<div id="rsf-new-wrap" style="display:none"><label for="rsf-new">Название нового плейлиста</label>'
    +'<input id="rsf-new" placeholder="Например: Jazz" maxlength="80"></div>'
    +'<div class="rsf-row"><button type="button" id="rsf-ok">Добавить</button><button type="button" class="ghost" id="rsf-cancel">Отмена</button></div></div>';
  document.body.appendChild(rsfModal);
  rsfModal.addEventListener('click',function(e){if(e.target===rsfModal)rsfClose();});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&rsfModal.style.display!=='none')rsfClose();});
  rsfEl('rsf-cancel').onclick=rsfClose;rsfEl('rsf-pl').onchange=rsfSync;rsfEl('rsf-ok').onclick=rsfSubmit;
  rsfEl('rsf-new').addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();rsfSubmit();}});
}
function rsfLs(k,v){try{if(v===undefined)return localStorage.getItem(k)||'';localStorage.setItem(k,v);}catch(e){return '';}}
function rsfOpen(st){
  if(!rsfModal)rsfBuild();
  rsfCur=st;rsfEl('rsf-name').textContent=st.name;
  var sel=rsfEl('rsf-pl');sel.innerHTML='<option value="">Загружаю список\u2026</option>';rsfModal.style.display='flex';
  fetch('/api/vtuner/playlists',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    var pls=(j&&j.playlists)||[],last=rsfLs('vt-last-pl'),h='';
    pls.forEach(function(p){h+='<option value="'+p.id.replace(/"/g,'&quot;')+'">'+p.title.replace(/&/g,'&amp;').replace(/</g,'&lt;')+' ('+p.count+')</option>';});
    h+='<option value="__new__">\u2795 Создать новый плейлист\u2026</option>';
    sel.innerHTML=h;
    var has=pls.some(function(p){return p.id===last;});
    sel.value=has?last:(pls.length?pls[0].id:'__new__');rsfSync();
  }).catch(function(){sel.innerHTML='<option value="__new__">\u2795 Создать новый плейлист\u2026</option>';rsfSync();});
}
function rsfSubmit(){
  if(!rsfCur)return;
  var v=rsfEl('rsf-pl').value,nt=rsfEl('rsf-new').value.trim(),
      body='id='+enc(rsfCur.id)+'&k='+enc(rsfCur.k)+'&name='+enc(rsfCur.name);
  if(v==='__new__'){if(!nt){rsfEl('rsf-new').focus();return;}body+='&new_title='+enc(nt);}
  else if(v){body+='&pid='+enc(v);}
  else return;
  var btn=rsfEl('rsf-ok');btn.disabled=true;toast('Добавляю\u2026',{spin:true});
  fetch('/api/vtuner/fav',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body})
    .then(function(r){return r.json();}).then(function(d){
      if(d&&d.ok){if(d.pid)rsfLs('vt-last-pl',d.pid);toast('\u2B50 '+(d.message||'Добавлено'),{ms:4000});rsfClose();}
      else toast((d&&d.error)||'Не удалось добавить',{err:true,ms:7000});
    }).catch(function(){toast('Нет связи с сервером',{err:true,ms:7000});}).then(function(){btn.disabled=false;});
}
function rsMsg(wrap,t){var d=document.createElement('div');d.className='rs-h';d.style.cursor='default';d.textContent=t;wrap.appendChild(d);}
function rsVt(by,path){
  return fetch('/api/radio/vt?by='+enc(by)+(path?'&path='+enc(path):''),{cache:'no-store'}).then(function(r){return r.json();});
}
/* один уровень дерева vTuner: папки (группы/категории/«Страницы») и станции со ▶ и ⭐ */
function rsVtLevel(wrap,by,path,depth){
  wrap.innerHTML='';rsMsg(wrap,'Загрузка\u2026');
  rsVt(by,path).then(function(j){
    wrap.innerHTML='';
    if(!j||!j.ok){rsMsg(wrap,(j&&j.error)||'Не удалось загрузить');return;}
    if(!j.folders.length&&!j.stations.length){rsMsg(wrap,'Пусто');return;}
    j.folders.forEach(function(f){
      rsGroup(wrap,f.title,null,false,function(w){rsVtLevel(w,by,f.path,depth+1);},(16+14*depth)+'px');
    });
    j.stations.forEach(function(st){
      rsRow(wrap,st.bitrate?st.name+' \u00b7 '+st.bitrate+'k':st.name,false,function(row){playVt(st,row);},function(){rsfOpen(st);});
    });
  }).catch(function(){wrap.innerHTML='';rsMsg(wrap,'нет связи с сервером');});
}
function loadRStn(){
  fetch('/api/radio/stations?host='+enc(S.host||''),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    var box=$('rslist');box.innerHTML='';
    if(!j||!j.ok){$('rshead').textContent=(j&&j.reason)||'Список станций недоступен';return;}
    $('rshead').textContent='Каталог \u00ab\u0420\u0430\u0434\u0438\u043e\u00bb \u00b7 плейлистов: '+j.playlists.length;
    function plGroup(pl,open){
      rsGroup(box,pl.title,pl.stations.length,open,function(wrap){
        pl.stations.forEach(function(st){
          var cur=(pl.id===j.cur_pid)&&st.i===j.cur_idx;
          rsRow(wrap,st.name,cur,function(row){playStation(pl.id,st.i,st.name,row);});
        });
      });
    }
    /* vTuner: недавние первыми, затем каталог */
    rsSection(box,'\uD83D\uDCFB vTuner');
    if(j.vt_recent)plGroup(j.vt_recent,j.vt_recent.id===j.cur_pid);
    [['Format','Жанры'],['Location','Страны'],['Language','Языки']].forEach(function(b){
      rsGroup(box,b[1],null,false,function(wrap){rsVtLevel(wrap,b[0],'',1);});
    });
    /* Избранное: M3U-плейлисты */
    rsSection(box,'\u2B50 Избранное');
    j.playlists.forEach(function(pl){plGroup(pl,pl.id===j.cur_pid||j.playlists.length===1);});
  }).catch(function(){});
}
function playVt(st,row){
  if(row.classList.contains('busy'))return;
  row.classList.add('busy');var hd=$('rshead'),old=hd.textContent;hd.textContent='\u25b6 '+st.name+' \u2026';
  fetch('/api/vtuner/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:'id='+enc(st.id)+'&k='+enc(st.k)+'&name='+enc(st.name)}).then(function(r){return r.json();}).then(function(j){
    row.classList.remove('busy');
    if(j&&j.ok){hd.textContent=old;setTimeout(pollSrv,1500);}
    else{hd.textContent='\u26a0 '+((j&&j.error)||'не удалось запустить');setTimeout(function(){hd.textContent=old;},6000);}
  }).catch(function(){row.classList.remove('busy');hd.textContent='\u26a0 нет связи с сервером';});
}
function playStation(pid,idx,name,row){
  if(row.classList.contains('busy'))return;
  row.classList.add('busy');var hd=$('rshead'),old=hd.textContent;hd.textContent='\u25b6 '+name+' \u2026';
  fetch('/api/radio/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body:'pid='+enc(pid)+'&idx='+idx}).then(function(r){return r.json();}).then(function(j){
    row.classList.remove('busy');
    if(j&&j.ok){setTimeout(loadRStn,2500);setTimeout(loadRStn,7000);setTimeout(pollSrv,1500);}
    else{hd.textContent='\u26a0 '+((j&&j.error)||'не удалось запустить');setTimeout(function(){hd.textContent=old;},6000);}
  }).catch(function(){row.classList.remove('busy');hd.textContent='\u26a0 нет связи с сервером';});
}
setInterval(function(){if(document.hidden||!isRadio())return;
  var on=document.querySelector('.npg-panel.on');if(on&&on.id==='p-rhist')loadRHist();},15000);
function renderAbout(j){
  var rows=[['Название',j.title],['Исполнитель',j.artist],['Альбом',j.album],['Формат',j.quality],
            ['Длительность',S.hasTime&&S.dur?fmt(S.dur):''],['Источник',j.source],
            ['Ресивер',[j.model,j.host].filter(Boolean).join(' \u00b7 ')],
            ['Состояние',j.playing===true?'Играет':(j.playing===false?'Пауза':'')],
            ['Обложка',[j.cover_why,S.coverErr?'не загрузилась: '+S.coverErr:''].filter(Boolean).join(' \u00b7 ')]];
  var box=$('about');box.innerHTML='';
  rows.forEach(function(r){if(!r[1])return;var d=document.createElement('div');
    var a=document.createElement('span');a.textContent=r[0];var b=document.createElement('span');b.textContent=r[1];
    d.appendChild(a);d.appendChild(b);box.appendChild(d);});
}

/* ---------------- опрос ресивера ---------------- */
function poll(){
  if(S.polling||Date.now()<(S.volUntil||0))return;   /* пока крутят громкость — не занимаем ресивер опросом */S.polling=true;var ts=performance.now();
  fetch('/api/nowplaying',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    S.polling=false;var tr=performance.now();
    if(isWiiM&&j&&j.found){location.reload();return;}
    if(isWiiM&&(!j||!j.online)){
      S.playing=false;S.hasTime=false;S.host='';S.np=null;S.key='';showCover('');
      VOL.v=null;showVol();S.cl=null;S.lines=[];S.synced=false;
      $('npg-mute').classList.remove('on');$('npg-waves').style.display='';$('npg-x').style.display='none';
      $('npg-fill').style.width='0';$('npg-thumb').style.left='0';setTxt('lyr-src','');
      setTxt('npg-title','WiiM не в сети');setTxt('npg-artist','');setTxt('npg-album','');
      setTxt('npg-dev','Проверьте подключение или задайте IP через ⚙');
      $('npg-pause').innerHTML=ICON_PLAY;$('npg-badge').style.visibility='hidden';
      $('npg-dur').textContent='--:--';bar.classList.add('off');lyrMsg('Нет воспроизведения');return;
    }
    if(!j||!j.online){setTxt('npg-title',j&&j.disabled?'Удалённое управление выключено':'Ресивер не в сети');
      setTxt('npg-artist','');setTxt('npg-album','');$('npg-badge').style.visibility='hidden';S.playing=false;return;}
    if(j.busy)return;
    applyNp(j,tr-ts,tr);
    if(!S.srvInit){S.srvInit=1;pollSrv();}   /* без снимка: данные об источнике — сразу, не ждём 2-секундного таймера */
  }).catch(function(){S.polling=false;});
}
function applyNp(j,rtt,tr){
  S.np=j;S.host=j.host||S.host;
  if(j.vol_unit)VOL.u=j.vol_unit;if(j.vol_step)VOL.s=j.vol_step;if(j.vol_max)VOL.m=j.vol_max;
  VOL.dz=(typeof j.vol_db_zero==='number')?j.vol_db_zero:null;VOL.ds=j.vol_db_step||0.5;
  updPower(j.power);
  if(typeof j.volume==='number')setVol(j.volume);else showVol();
  var hasT=(j.pos!==null&&j.pos!==undefined&&j.dur>0&&!j.stream);
  S.hasTime=hasT;S.dur=hasT?j.dur:0;S.playing=(j.playing===true);
  if(hasT&&Date.now()>=S.seekHold){syncClock(j,(j.pos_age||0)+rtt/2000,tr);}
  bar.classList.toggle('off',!hasT);
  setTxt('npg-title',j.title||'\u2014');setTxt('npg-artist',j.artist);setTxt('npg-album',j.album?(j.year?j.year+', '+j.album:j.album):'');
  var b=$('npg-badge');if(j.quality){b.textContent=j.quality;b.style.visibility='visible';}else b.style.visibility='hidden';
  setTxt('npg-dev',[j.model,j.host,j.source].filter(Boolean).join(' \u00b7 ')+(j.snapshot?' \u00b7 обновляется\u2026':''));
  $('npg').classList.toggle('snap',!!j.snapshot);   /* первый кадр из снимка сервера — пока ресивер не подтвердил */
  $('npg-dur').textContent=hasT?fmt(S.dur):'--:--';
  $('npg-pause').innerHTML=S.playing?ICON_PAUSE:ICON_PLAY;
  var show=(j.playing!==null&&j.playing!==undefined&&!j.stream);
  var sh=$('npg-shuffle'),rp=$('npg-repeat');
  sh.style.visibility=show?'visible':'hidden';sh.classList.toggle('on',!!(j.shuffle&&j.shuffle!=='-'));
  rp.style.visibility=show?'visible':'hidden';rp.classList.toggle('on',!!(j.repeat&&j.repeat!=='-'));
  $('npg-one').style.display=(j.repeat==='1')?'':'none';
  var mu=!!j.mute;$('npg-mute').classList.toggle('on',mu);$('npg-waves').style.display=mu?'none':'';$('npg-x').style.display=mu?'':'none';
  $('npg-mute').title=mu?'Вернуть звук':'Без звука';
  renderAbout(j);updFind();

  /* смена трека → заново: текст, очередь, обложка */
  var key=[j.title,j.artist,j.album,Math.round(j.dur||0)].join('|');
  var changed=(key!==S.key);
  if(changed){S.key=key;S.keyV=hash(key+Date.now());loadOff();if(!isRadio()&&!isBook())loadLyrics(j,key);
    if($('p-queue').classList.contains('on'))loadQueue();
    if($('p-rhist').classList.contains('on'))setTimeout(loadRHist,1500);}
  var base=j.cover||'',fromSrv=(j.cover_src==='server');
  showCover(base?(fromSrv?base:withV(base,S.keyV)):'');
  if(changed&&base&&!fromSrv){S.rcUntil=Date.now()+60000;S.rcNext=Date.now()+1800;}
  /* обложка идёт от самого ресивера: онлайн-потоки он подтягивает с задержкой → повторяем проверку,
     пока не придёт обложка с сервера (cover_src=server) или не пройдёт минута после смены трека */
  else if(base&&!fromSrv&&Date.now()<(S.rcUntil||0)&&Date.now()>=(S.rcNext||0)){
    S.rcNext=Date.now()+4000;showCover(withV(base,hash(key+Date.now())));}
  if(fromSrv)S.rcUntil=0;
}
/* ---------------- 💾 «Дослушать»: список папки, из которой играет трек ---------------- */
var SV={key:''};
function updSave(){
  var box=$('npg-save'),cl=S.cl;if(!box)return;
  var bad={radio:1,net:1,usb:1,local:1,file:1,files:1};
  var ok=!!(cl&&cl.track_id&&cl.service&&!bad[cl.service]&&!/flow|wave/i.test((cl.path||'')+' '+cl.track_id));   /* Flow и волны — без кнопки */
  box.style.display=ok?'':'none';
  var key=ok?cl.service+'|'+cl.track_id:'';
  if(key!==SV.key){SV.key=key;$('npg-save-msg').textContent='';}   /* новый трек — старое сообщение убираем */
}
/* ---------------- питание ресивера ---------------- */
var PW={state:null};
function updPower(p){
  var b=$('npg-power');if(!b)return;PW.state=(p===true||p===false)?p:null;
  b.classList.toggle('on',p===true);b.classList.toggle('off',p===false);
  b.title=p===true?'Ресивер включён — нажмите, чтобы выключить (в режим ожидания)':
    (p===false?'Ресивер в режиме ожидания — нажмите, чтобы включить':'Питание ресивера: включить / выключить');
}
$('npg-power').onclick=function(){
  var off=PW.state===true;
  if(off&&!confirm('Выключить ресивер (перевести в режим ожидания)?'))return;
  updPower(!off);
  cmd(off?'power_off':'power_on').then(function(){setTimeout(poll,2500);});
};
/* ---------------- 🌙 таймер сна (ресивер выключится сам) ---------------- */
var SL={min:0,until:0};
function updSleep(){
  var box=$('npg-sleep');if(!box)return;
  /* сон есть у всех марок; у старых Pioneer — если модель ответила на ?SAB (sleep_ok не false) */
  box.style.display=(S.host&&!(S.np&&S.np.sleep_ok===false))?'':'none';
  var left=SL.until?Math.max(0,Math.ceil((SL.until-Date.now())/60000)):0;
  if(SL.until&&!left)SL.until=0;
  $('npg-sleep-lbl').textContent=left?left+' мин':'';
  $('npg-sleep-btn').classList.toggle('on',!!left);
}
$('npg-sleep-btn').onclick=function(e){
  e.stopPropagation();var m=$('npg-sleep-menu'),open=m.hidden;m.hidden=!open;this.setAttribute('aria-expanded',open?'true':'false');
};
Array.prototype.forEach.call(document.querySelectorAll('#npg-sleep-menu button'),function(b){
  b.onclick=function(e){
    e.stopPropagation();var mins=+b.getAttribute('data-m');$('npg-sleep-menu').hidden=true;
    cmd('sleep',String(mins),true).then(function(j){
      var ok=!j||j.ok!==false;
      if(ok&&j&&typeof j.sleep==='number')mins=j.sleep;   /* ресивер мог округлить (Yamaha: 30/60/90/120, Pioneer: 30/60/90) */
      SL.until=ok&&mins?Date.now()+mins*60000:0;
      $('npg-save-msg').textContent=ok?(mins?'🌙 Ресивер выключится через '+mins+' мин':'Таймер сна выключен'):((j&&j.error)||'Ресивер не принял команду');
      updSleep();
    });
  };
});
document.addEventListener('click',function(){var m=$('npg-sleep-menu');if(m&&!m.hidden){m.hidden=true;$('npg-sleep-btn').setAttribute('aria-expanded','false');}});
setInterval(updSleep,15000);
$('npg-save-btn').onclick=function(){
  var b=this,m=$('npg-save-msg');if(b.disabled||!S.host)return;
  b.disabled=true;m.textContent='Сохраняю…';
  fetch('/api/queue/save',{method:'POST',cache:'no-store',
    headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body:'host='+enc(S.host)})
    .then(function(r){return r.json();})
    .then(function(j){b.disabled=false;
      m.textContent=(j&&j.ok)?'Сохранено: '+j.count+' тр. — «Недослушанное»':((j&&j.error)||'Не удалось сохранить');})
    .catch(function(){b.disabled=false;m.textContent='Ошибка связи';});
};
/* ---------------- скачать трек / альбом (только для стримингов) ---------------- */
var DL=__DL_CFG__;
function updDl(){
  var box=$('npg-dl'),cl=S.cl,fm=cl&&DL.sites?DL.sites[cl.service]:null;
  if(!box)return;
  var usb=$('npg-usb'),fromUsb=!!(cl&&cl.source==='usb');
  if(usb)usb.style.display=fromUsb?'':'none';
  if(fromUsb){box.style.display='none';return;}   /* трек уже на накопителе — скачивать нечего */
  if(!cl||!fm||!cl.track_id){box.style.display='none';return;}
  box.style.display='';
  var sel=$('npg-dl-fmt'),sig=fm.map(function(f){return f.id;}).join('|');
  if(sel.getAttribute('data-sig')!==sig){
    sel.innerHTML='';fm.forEach(function(f){var o=document.createElement('option');o.value=f.id;o.textContent=f.label;sel.appendChild(o);});
    sel.setAttribute('data-sig',sig);
  }
  sel.style.display=fm.length>1?'':'none';
  var ak=(cl.service==='akniga'),what=$('npg-dl-what');
  var opts=ak?[['book','Книга']]:[['track','Трек']];
  if(!ak&&cl.service!=='drivemusic'&&cl.service!=='zaycev')opts.push(['album_of_track','Альбом']);
  if(!ak)opts.push(['playlist','Плейлист']);
  var wsig=opts.map(function(o){return o[0];}).join('|');
  if(what.getAttribute('data-sig')!==wsig){
    var keep=what.value;what.innerHTML='';
    opts.forEach(function(o){var e=document.createElement('option');e.value=o[0];e.textContent=o[1];what.appendChild(e);});
    what.setAttribute('data-sig',wsig);if(keep)what.value=keep;if(!what.value)what.selectedIndex=0;
  }
  what.style.display=opts.length>1?'':'none';
  $('npg-dl-track').textContent=ak?'⬇ Книга':'⬇ Скачать';
  /* без папки на сервере: трек качается на этот компьютер, альбом/плейлист/книга — только в хранилище сервера */
  var off=!DL.enabled;
  ['npg-dl-what','npg-dl-fmt','npg-dl-track'].forEach(function(id){var e=$(id);e.disabled=false;
    e.title=(id==='npg-dl-fmt'?'Формат':(id==='npg-dl-what'?(off?'Альбом и плейлист — только при заданной папке в Настройки → Загрузки':'Что скачать'):''));});
}
/* заголовок страницы: «Воспроизведение — <что именно>» */
var SRC_NAMES={deezer:'Deezer',yandex:'Яндекс.Музыка',kion:'КИОН Музыка',zvuk:'Звук',drivemusic:'DriveMusic',
  promodj:'PromoDJ',zaycev:'Zaycev.net',akniga:'akniga.org',usb:'Локальные файлы',net:'Сетевая папка',local:'Локальные файлы',
  file:'Локальные файлы',files:'Локальные файлы'};
function updHead(){
  var h=document.querySelector('.pagehead h1');if(!h)return;
  var cl=S.cl,np=S.np||{},what='';
  if(cl&&cl.service){
    if(cl.source==='usb')what='USB';
    else if(cl.service==='radio')what=cl.station||'Радио';
    else what=SRC_NAMES[cl.service]||cl.service;
  }
  if(S.headBase===undefined)S.headBase=h.textContent||'Воспроизведение';   /* вкладка ресивера: его название */
  if(what!==S.headWhat){S.headWhat=what;h.textContent=S.headBase+(what?' \u2014 '+what:'');}
}
/* мини-поиск: не для радио; ищет только на площадке, откуда играет текущий трек
   (для трека, подменённого файлом с USB, — на его родной площадке); ▶ запускает найденное на ресивере */
var FIND_SITES={deezer:1,drivemusic:1,yandex:1,kion:1,zvuk:1,zaycev:1};
var FS={site:'',t:0,seq:0};
function updFind(){
  var box=$('npg-find');if(!box)return;
  var cl=S.cl,np=S.np||{};
  var site=(cl&&cl.service)||'';
  var loc=isLocalSrc();
  if(!loc&&(!site||site==='radio'||np.stream||!FIND_SITES[site])){box.style.display='none';return;}
  box.style.display='';
  var key=loc?'__local':site;
  if(FS.site!==key){
    FS.site=key;$('fs-q').value='';$('fs-list').innerHTML='';$('fs-st').textContent='';
    $('fs-head').textContent=loc?'\uD83D\uDD0D Поиск в локальных файлах':'\uD83D\uDD0D Поиск на площадке: '+(SRC_NAMES[site]||site);
    $('fs-q').placeholder=loc?'Исполнитель, трек или папка':'Исполнитель или трек';
  }
}
function fsMsg(t){var l=$('fs-list');l.innerHTML='';var d=document.createElement('div');d.className='fs-msg';d.textContent=t;l.appendChild(d);}
function fsRun(){
  var q=$('fs-q').value.trim(),site=FS.site;
  if(q.length<2){$('fs-list').innerHTML='';$('fs-st').textContent='';return;}
  var my=++FS.seq;$('fs-st').textContent='\u2026';
  fetch(site==='__local'?'/api/files/search?q='+enc(q):'/api/search/tracks?site='+enc(site)+'&q='+enc(q),{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    if(my!==FS.seq)return;$('fs-st').textContent='';
    if(!j||!j.ok){fsMsg((j&&j.error)||'Ошибка поиска');return;}
    var l=$('fs-list');l.innerHTML='';
    if(!j.tracks.length){fsMsg('Ничего не найдено');return;}
    j.tracks.forEach(function(t){
      var row=document.createElement('div');row.className='fs-row';
      var n=document.createElement('div');n.className='fn';n.textContent=t.title;
      if(t.artist||t.album){var sm=document.createElement('small');sm.textContent=[t.artist,t.album].filter(Boolean).join(' \u00b7 ');n.appendChild(sm);}
      var b=document.createElement('button');b.type='button';b.className='small acc';b.textContent='\u25b6';b.title='Играть на ресивере';
      if(site==='__local'&&t.folder){var sm2=n.querySelector('small');if(!sm2){sm2=document.createElement('small');n.appendChild(sm2);}sm2.textContent=[t.artist,t.folder].filter(Boolean).join(' \u00b7 ');}
      b.onclick=function(){fsPlay(t,b,j.tracks);};
      if(site!=='__local'&&t.art){var art=document.createElement('span');art.className='s-art';art.textContent='\u266a';
        var im=document.createElement('img');im.loading='lazy';im.alt='';im.referrerPolicy='no-referrer';var fb='/api/art?kind=track&name='+enc(t.title||'')+'&artist='+enc(t.artist||'');
        im.onerror=function(){if(fb&&this.getAttribute('src')!==fb){this.src=fb;fb='';}else this.remove();};im.src=t.art;art.appendChild(im);row.appendChild(art);}
      row.appendChild(n);row.appendChild(b);l.appendChild(row);
    });
  }).catch(function(){if(my===FS.seq){$('fs-st').textContent='';fsMsg('Нет связи с сервером');}});
}
function fsPlay(t,btn,tracks){
  if(btn.disabled)return;btn.disabled=true;var old=btn.textContent;btn.textContent='\u2026';
  if(FS.site==='__local'){   /* локальный файл: запускаем тем же способом, что ▶ в каталоге */
    fetch('/api/files/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'cid='+enc(t.id)+(tracks&&tracks.includes(t)?'&search_tracks='+enc(JSON.stringify(tracks.slice(tracks.indexOf(t),tracks.indexOf(t)+300))):'')})
      .then(function(r){return r.json();}).then(function(j){btn.disabled=false;
        if(j&&j.ok){btn.textContent='\u2713';setTimeout(function(){btn.textContent=old;},2500);toast('\u25b6 Запущено: '+(t.title||''),{ms:3500});setTimeout(pollSrv,1500);setTimeout(poll,3000);}
        else{btn.textContent=old;fsMsg('\u26a0 '+((j&&j.error)||'не удалось запустить'));}
      }).catch(function(){btn.disabled=false;btn.textContent=old;fsMsg('\u26a0 нет связи с сервером');});
    return;
  }
  var f={site:FS.site,type:'track',track_id:t.id,title:(t.artist?t.artist+' \u2014 ':'')+t.title,artist:t.artist,
    duration:t.duration||0,query:$('fs-q').value.trim(),page_url:t.page_url||'',album:t.album||'',name:t.title,album_id:t.album_id||''};
  if(tracks&&tracks.includes(t))f.search_tracks=JSON.stringify(tracks.slice(tracks.indexOf(t),tracks.indexOf(t)+300));
  var body=Object.keys(f).map(function(k){return enc(k)+'='+enc(f[k]);}).join('&');
  fetch('/search/play',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body})
    .then(function(r){return r.json();}).then(function(j){
      btn.disabled=false;
      if(j&&j.ok){btn.textContent='\u2713';setTimeout(function(){btn.textContent=old;},2500);setTimeout(pollSrv,1500);}
      else{btn.textContent=old;$('fs-st').textContent='\u26a0';$('fs-st').title=(j&&j.error)||'не удалось запустить';fsMsg('\u26a0 '+((j&&j.error)||'не удалось запустить'));}
    }).catch(function(){btn.disabled=false;btn.textContent=old;fsMsg('\u26a0 нет связи с сервером');});
}
(function(){var q=$('fs-q');if(!q)return;
  q.addEventListener('input',function(){clearTimeout(FS.t);FS.t=setTimeout(fsRun,450);});
  q.addEventListener('keydown',function(e){if(e.key==='Enter'){clearTimeout(FS.t);fsRun();}});})();
function dlGo(){
  var cl=S.cl,np=S.np||{};if(!cl||!window.rxDownload)return;
  var kind=($('npg-dl-what')||{}).value||'track';
  var p={kind:kind,site:cl.service,id:cl.track_id,fmt:($('npg-dl-fmt')||{}).value||'',ip:cl.ip||S.host||''};
  if(cl.service==='akniga'){p.kind='book';p.title=np.album||np.title||cl.title||'';}
  else if(kind==='track'){p.artist=np.artist||'';p.title=np.title||cl.title||'';p.album=np.album||'';}
  else if(kind==='playlist'){p.title='';}
  else{p.title=np.album||np.title||cl.title||'';}
  window.rxDownload(p);
}
$('npg-dl-track').addEventListener('click',function(){dlGo();});

/* лёгкая проверка (без запросов к ресиверу): ресивер взял новый поток с нашего сервера → сразу опрашиваем */
function pollSrv(){
  if(!S.host)return;
  fetch('/api/now',{cache:'no-store'}).then(function(r){return r.json();}).then(function(d){
    var cl=null,list=(d&&d.clients)||[];
    for(var i=0;i<list.length;i++){if(list[i].ip===S.host){cl=list[i];break;}}
    S.cl=cl;updDl();updSave();updSleep();updFind();applyMode();updHead();updEdit();
    var sig=cl?[cl.title,cl.track_id].join('|'):'';
    if(sig&&sig!==S.srvSig){var first=(S.srvSig==='');S.srvSig=sig;
      if(!first){poll();setTimeout(poll,2500);setTimeout(poll,6000);}}
    else if(!cl){S.srvSig='';}
  }).catch(function(){});
}

/* ---------------- 10 раз в секунду: прогресс и подсветка строки ---------------- */
/* Ресивер отдаёт позицию целыми секундами: настоящее время где-то в [pos, pos+1). Пока наши часы внутри этого
   окна — не трогаем их (иначе текст отстаёт и дёргается), вышли за край — подтягиваем к краю. */
function syncClock(j,lag,tr){
  var lo=j.pos+lag,p=lo;
  if(Number.isInteger(j.pos)&&S.playing){
    var est=S.pos0+(tr-S.t0)/1000;
    p=Math.max(lo,Math.min(lo+1,est));
  }
  S.pos0=p;S.t0=tr;
}
function tick(force){
  var pos=curPos();
  if(S.hasTime&&S.dur>0){
    var shown=drag?drag.f*S.dur:pos,pct=Math.min(100,shown/S.dur*100)+'%';
    $('npg-fill').style.width=pct;$('npg-thumb').style.left=pct;
    $('npg-pos').textContent=fmt(shown);
    bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax',String(Math.round(S.dur)));bar.setAttribute('aria-valuenow',String(Math.round(shown)));
  }else{$('npg-fill').style.width='0';$('npg-thumb').style.left='0';$('npg-pos').textContent='--:--';}
  if(!S.synced||!S.lines.length)return;
  var t=pos-S.off;
  var i=activeIdx(t);
  if(i!==S.idx||force){
    S.idx=i;
    for(var k=0;k<S.lines.length;k++){S.lines[k].el.classList.toggle('on',k===i);}
    if(i>=0&&Date.now()>S.noAuto)scrollToLine(i,false);
  }
  if(i>=0){
    var cur=S.lines[i],nxt=S.lines[i+1];
    var gap=nxt?(nxt.t-cur.t):Math.max(2,(S.dur||cur.t+4)-cur.t);
    var span=Math.min(Math.max(gap,0.5),Math.max(1.5,cur.txt.length*0.12));
    var p=Math.max(0,Math.min(1,(t-cur.t)/span));
    cur.el.style.setProperty('--p',(p*100).toFixed(1)+'%');
  }
}

if(CAT_INIT){openTab('queue');enterCat();}   /* пришли по ссылке на конкретную папку каталога */
/* мгновенная первая отрисовка из последнего снимка сервера (трек, обложка, позиция, текст), дальше — живой опрос ресивера */
var NP0=__NP_INIT__;
if(NP0){try{applyNp(NP0,0,performance.now());}catch(e){}pollSrv();}
poll();
setInterval(poll,3000);
setInterval(pollSrv,2000);
setInterval(tick,100);
document.addEventListener('visibilitychange',function(){if(!document.hidden)poll();});
window.addEventListener('resize',function(){if(S.idx>=0)scrollToLine(S.idx,true);});
})();
</script>
"""
