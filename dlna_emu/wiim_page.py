"""Receiver settings use the shared Yamaha layout and global skin."""
from .yamaha_page import _row
from . import wiim_panel,wiim_queue

def live(key):
    from . import appapi,wiim,renderer_control as rc
    devices=appapi._players()
    listing=[dict(id=k,name=d["name"],ip=d["ip"],wiim=bool(d.get("wiim"))) for k,d in devices.items()
             if d.get("wiim") or k==key]
    if not key and listing:
        key=listing[0]["id"]
    d=devices.get(key)
    out=dict(ok=bool(d),devices=listing,id=key)
    if not d:
        return out
    info=wiim.status(d["ip"]) if d.get("wiim") else None
    if not info and d.get("avt_url"):
        info=rc.position_info(d["ip"])
    if d.get("wiim"):
        hb=appapi.hub_for(key)
        with hb.guard:
            if info:
                item=hb.items[hb.index] if 0<=hb.index<len(hb.items) else {}
                info=dict(info,**wiim.metadata(item,info))
            out.update(locked=wiim_queue.locked(hb) or bool((info or {}).get("wave")),queue=bool(d.get("queue_url")))
    out.update(data=info or {},online=bool(info),native=bool(info and "volume" in info))
    return out

def command(form):
    from . import appapi,renderer_control as rc
    key=form.get("rx","")
    if form.get("cmd")=="scan":
        rc._discover_once(2)
        return {"ok":True}
    if key not in appapi._players():
        return {"ok":False,"error":"Выберите доступный плеер"}
    if form.get("cmd") == "track":
        return appapi.hub_for(key).action("play",dict(kind="browse",id=form.get("id"),parent=form.get("parent"),
                                                       title=form.get("title"),url=form.get("url")))
    return appapi.hub_for(key).action("cmd",form)

def body():
    def btn(cmd,text,arg="",style=""):
        return f'<button type="button" class="{style}" data-cmd="{cmd}" data-arg="{arg}">{text}</button>'
    select='<select id="wm-player" aria-label="Плеер"></select>'
    volume=btn("vol_down","−")+'<span class="okval" id="wm-vol">—</span>'+btn("vol_up","+")
    volume+='<input id="wm-range" aria-label="Громкость" type="range" min="0" max="100" disabled>'
    pad="".join(btn(k,t,style="acc" if k=="play" else "") for k,t in
                (("prev","⏮"),("play","▶"),("pause","⏸"),("stop","⏹"),("next","⏭")))
    inputs="".join(btn("input",t,k) for k,t in (("wifi","Сеть"),("bluetooth","Bluetooth"),("line-in","Line In")))
    presets="".join(btn("preset",str(i),i) for i in range(1,13))
    from .webui import _OK_CSS
    return _OK_CSS + f"""
<style>
#wm .oktabs button:not(.on){{background:var(--card2)!important;color:var(--text)!important}}
#wm .oktabs button.on,#wm .seg button.on{{background:var(--acc)!important;color:var(--acc-fg)!important}}
#wm .seg button:not(.on){{background:transparent!important;color:var(--text)!important}}
#wm-files button{{text-align:left;margin-top:6px;max-width:100%;overflow-wrap:anywhere}}
#wm-player{{min-width:0;max-width:100%}}
#wm summary{{cursor:pointer}}
#wm-path{{margin-top:12px}}
</style>
<div id="wm">
<div class="card">
  <h2>WiiM / DLNA</h2>
  <a id="wm-back" class="btn ghost" href="/player?rx=wiim">← Воспроизведение</a>
  <div class="ok-head"><span class="ttl" id="wm-name">Поиск устройств…</span>
    <span class="muted" id="wm-ip"></span><span id="wm-state" class="badge">—</span></div>
  <div class="muted" id="wm-meta"></div>
  {_row("Плеер",select+btn("scan","⟳ Найти","", "ghost"))}
  {_row("Громкость",volume)}
  {_row("Без звука",'<div class="seg">'+btn("mute","Вкл","1")+btn("mute","Выкл","0")+'</div>')}
  <div class="muted okmsg" id="wm-msg" role="status"></div>
</div>
<div class="card">
  <h3 style="margin:0 0 12px">Пульт</h3>
  <div class="oktabs"><button class="on" type="button">Плеер</button><button type="button">Источник</button><button type="button">Пресеты</button></div>
  <div class="okpane on"><div class="okpad five">{pad}</div>
    {_row("Позиция",'<span class="okval" id="wm-time">—</span><input type="range" id="wm-seek" aria-label="Позиция" min="0" disabled>')}
  </div>
  <div class="okpane"><p class="muted">Входы WiiM Mini. Переключение останавливает текущую очередь сервера.</p>
    <div class="okpad">{inputs}</div></div>
  <div class="okpane"><p class="muted">Запуск по номеру, сохранённому в WiiM Home.</p><div class="okpad">{presets}</div></div>
</div>
{wiim_panel.HTML}
<details class="card"><summary>Каталоги сервера</summary>
  <div class="okctl" id="wm-path"></div><div id="wm-files"></div>
</details></div>""" + _JS

_JS=r"""
<script>
(function(){
const root=document.getElementById('wm'), el=id=>document.getElementById('wm-'+id);
const tabs=root.querySelectorAll('.oktabs button'),panes=root.querySelectorAll('.okpane');
tabs.forEach((b,i)=>b.onclick=()=>{tabs.forEach((t,j)=>t.classList.toggle('on',i===j));panes.forEach((p,j)=>p.classList.toggle('on',i===j))});
let key=new URLSearchParams(location.search).get('rx')||'',pending=false,seq=0,reading=false;
let fmt=s=>Math.floor(s/60)+':'+String(s%60).padStart(2,'0');
function render(x){
 const list=el('player'),d=x.data||{},dev=x.devices.find(t=>t.id===x.id);
 if(list.dataset.sig!==JSON.stringify(x.devices)){
  list.dataset.sig=JSON.stringify(x.devices);list.replaceChildren(...x.devices.map(t=>new Option(t.name+' · '+t.ip,t.id)));
 }
 key=x.id;list.value=key;livePanel(x,dev);
 el('back').href=dev&&dev.wiim?'/player?rx=wiim-'+dev.ip:'/player?rx=wiim';
 el('name').textContent=dev?dev.name:'Плеер не найден';el('ip').textContent=dev?dev.ip:'';
 el('state').textContent=x.online?({PLAYING:'Играет',PAUSED_PLAYBACK:'Пауза',STOPPED:'Стоп'}[d.state]||'В сети'):'Нет связи';
 el('meta').textContent=dev?[d.source,d.artist,d.title,d.mute?'Без звука':'',!x.native&&dev.wiim?'API WiiM недоступен':''].filter(Boolean).join(' · '):'Проверьте сеть или задайте IP в настройках ресиверов.';
 el('vol').textContent=d.volume==null?'—':d.volume;
 for(const [id,value,max] of [['range',d.volume,100],['seek',d.pos,d.dur]]){
  const r=el(id);r.disabled=value==null||!max;
  if(!r.disabled && !r.matches(':active')){r.max=max;r.value=value}
 }
 el('time').textContent=d.dur?fmt(d.pos||0)+' / '+fmt(d.dur):'—';
 root.querySelectorAll('[data-cmd]').forEach(b=>{
  const c=b.dataset.cmd;
  b.disabled=c!=='scan'&&(!dev||(!x.native&&['input','preset'].includes(c)));
  if(c==='mute'){b.disabled=!x.native;b.classList.toggle('on',x.native&&Number(b.dataset.arg)===Number(d.mute))}
  if(c==='input'||c==='mute_toggle') b.classList.toggle('acc',c==='input'?b.textContent===d.source:!!d.mute)
 });
}
async function refresh(){
 if(pending||reading||document.hidden)return;
 const token=seq;reading=true;
 try{const x=await (await fetch('/api/wiim/live?rx='+encodeURIComponent(key),{cache:'no-store'})).json();
 if(token===seq)render(x)}catch(e){el('state').textContent='Нет связи'}finally{reading=false;if(token!==seq)refresh()}
}
async function send(cmd,arg,extra={}){
 if(pending)return;pending=true;seq++;el('msg').textContent=cmd==='scan'?'Поиск плееров…':'';
 try{const r=await fetch('/wiim/cmd',{method:'POST',headers:{'X-DLNA-Remote':'1'},body:new URLSearchParams({...extra,rx:key,cmd,arg})});
 const x=await r.json();el('msg').textContent=x.ok?'':x.error||'Команда отклонена';
 }catch(e){el('msg').textContent='Ошибка связи'}finally{pending=false;refresh()}
}
root.querySelectorAll('[data-cmd]').forEach(b=>b.onclick=()=>send(b.dataset.cmd,b.dataset.arg));
el('player').onchange=e=>{key=e.target.value;seq++;livePanel({},null);refresh()};
el('range').onchange=e=>send('vol_set',e.target.value);
el('seek').onchange=e=>send('seek',e.target.value);
const historyStack=[];
function button(parent,label,fn){
 const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=fn;parent.appendChild(b);
}
async function load(id,start=0){
 const path=el('path'),files=el('files');files.textContent='Загрузка…';path.replaceChildren();
 try{
 const x=await (await fetch('/api/wiim/browse?'+new URLSearchParams({id,start}))).json();
 if(historyStack.length)button(path,'↩ Назад',()=>load(...historyStack.pop()));
 if(!x.ok){files.textContent=x.error;return}
 path.append(document.createTextNode(x.title));
 if(start>0)button(path,'←',()=>load(id,Math.max(0,start-(load.size||50))));
 if(x.count&&start+x.count<x.total){load.size=x.count;button(path,'→',()=>load(id,start+x.count))}
 files.textContent='';
 function row(label,fn){
  const box=document.createElement('div');box.className='okctl';button(box,label,fn);files.appendChild(box)
 }
 function play(t){send('track','',{id:t.wave_id||t.id,parent:x.id,title:t.full||t.title,url:t.wave_url||t.url||''})}
 for(const f of x.folders)row((f.wave?'▶ ':'📁 ')+f.title,()=>{if(f.wave)return play(f);historyStack.push([id,start]);load(f.id)});
 for(const t of x.tracks)row('▶ '+(t.full||t.title),()=>play(t));
 if(!files.childElementCount)files.textContent='Папка пуста'
 }catch(e){files.textContent='Каталог недоступен';if(!path.childElementCount)button(path,'В начало',()=>load('0'))}
}
root.querySelector('#wm-path').parentElement.ontoggle=e=>{if(e.target.open&&!el('files').childElementCount)load('0')};
const livePanel=(function(){
""" + wiim_panel.JS + r"""
return livePanel
})();
refresh();setInterval(refresh,3000)
})();
</script>"""

# The regular receiver template supplies the layout, skin, lyrics, queue, cover and dial.
def targets():
    from .appapi import _players
    return {"wiim-"+d["ip"]:d for d in _players().values() if d.get("wiim")}

def player(rx, qs):
    import json
    from . import webui as w
    from .player_page import PLAYER_BODY
    devices=targets()
    if rx=="wiim" and devices:
        rx=next(iter(devices))
    d=devices.get(rx)
    label=(d["name"] if d else "WiiM").strip()
    if "wiim" not in label.lower():
        label="WiiM · "+label
    key="dlna-"+rx[5:] if rx.startswith("wiim-") else ""
    def js(v):
        return json.dumps(v,ensure_ascii=False).replace("<",r"\u003c")
    gear="/wiim/settings"+("?rx="+key if key else "")
    prefix=('<script>window.PAGE_RX='+js(rx)+';try{localStorage.setItem("dlna-out","rx:"+window.PAGE_RX)}catch(e){}</script>'
            '<style>#npg-power,#npg .npg-sep,#npg-sleep,#npg-save{display:none!important}'
            '#npg-repeat,#npg-shuffle{visibility:hidden!important}</style>')
    body=(PLAYER_BODY.replace("__DL_CFG__",js(dict(enabled=w._dl_enabled(),sites=w._dl_sites())))
          .replace("__NP_INIT__","null").replace("__RX_SETTINGS__",gear)
          .replace("__CAT_INIT__",js((qs.get("cat") or [""])[0])))
    return w._page(label,prefix+body,active="player:"+rx)

def snapshot(rx):
    from . import appapi,wiim,renderer_control as rc
    devices=targets()
    d=devices.get(rx)
    if not d:
        return dict(online=False,found=bool(rx=="wiim" and devices))
    key="dlna-"+d["ip"]
    hb=appapi.hub_for(key)
    info=wiim.status(d["ip"])
    if not info and d.get("avt_url"):
        info=rc.position_info(d["ip"])
    if not info:
        return dict(online=False)
    snap=hb._compose()
    with hb.guard:
        item=hb.items[hb.index] if 0<=hb.index<len(hb.items) else {}
        snap.update(wiim.metadata(item,info))
    for field in ("volume","mute","source","pos","dur"):
        if info.get(field) not in ("",None):
            snap[field]=info[field]
    snap.update(online=True,playing=info.get("state")=="PLAYING",vol_unit=1,vol_step=1,vol_max=100,
                cover_src="server",host=d["ip"],model=d["name"])
    if not snap.get("cover") and info.get("art"):
        snap["cover"]=info["art"]
    if not snap.get("title"):
        snap["title"]="WiiM · "+(info.get("source") or "Готов к воспроизведению")
    return snap

def playback(rx,path,form):
    from . import appapi,local_play
    d=targets().get(rx)
    if not d:
        return {"ok":False,"error":"WiiM недоступен. Проверьте подключение в настройках плеера."}
    hb=appapi.hub_for("dlna-"+d["ip"])
    if path=="/rx/cmd":
        return hb.action("cmd",form)
    if path=="/api/queue/play":
        return hb.action("play",dict(kind="queue",key=form.get("key")))
    if path=="/api/radio/play":
        return hb.action("play",dict(kind="radio",pid=form.get("pid"),idx=form.get("idx")))
    if path in ("/browse/play","/search/play","/api/files/play"):
        q=local_play.resolve_web(path,form)
        if not q.get("ok"):
            return q
        with hb.guard:
            res=hb._start_at(d,q["items"],q["index"],q.get("title",""))
            if res.get("ok"):
                res["title"]=q["items"][q["index"]]["title"]
            return res
    return {"ok":False,"error":"Эта функция недоступна на WiiM"}
