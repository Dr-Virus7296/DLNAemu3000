"""Embedded in the existing WiiM remote, including the Android WebView."""
HTML="""
<style>
#wr .okctl{min-width:0}#wr .okctl>*{max-width:100%}#wr .okctl input[type=number]{width:88px}
#wr .okctl input[type=text],#wr .okctl input[type=url]{min-width:120px;flex:1}
#wr .oktabs button.on{background:var(--acc)!important;color:var(--acc-fg)!important}
#wr .oktabs button:not(.on){background:var(--card2)!important;color:var(--text)!important}
#wr :focus-visible{outline:2px solid var(--acc);outline-offset:3px}
#wr .wr-band{display:grid;grid-template-columns:32px 1.4fr repeat(3,1fr);gap:5px;margin:6px 0;align-items:center}
#wr .wr-band>*{min-width:0;width:100%;padding:6px 3px}
#wr .wr-value{overflow-wrap:anywhere;white-space:pre-wrap;max-width:100%;font-size:13px}
#wr .wr-item{display:flex;align-items:center;gap:6px;flex-wrap:wrap;border-top:1px solid var(--line);padding:8px 0}
#wr .wr-item span{flex:1 1 130px;overflow-wrap:anywhere}
#wr summary{cursor:pointer}#wr details{padding:10px 0}
#wr button:disabled{opacity:.42;cursor:not-allowed}
#wr-note{margin:8px 0;min-height:1em}#wr-note.warn{color:var(--acc)}
</style>
<div id="wr" class="card" hidden>
<h3 style="margin:0 0 12px">Управление WiiM</h3>
<div id="wr-tabs" class="oktabs"></div>
<div class="ok-head"><span class="ttl" id="wr-head"></span><button type="button" class="ghost small" id="wr-refresh">Обновить</button></div>
<div id="wr-note" role="status" class="muted"></div>
<div id="wr-content"></div>
</div>
"""

JS=r"""
const wr=document.getElementById('wr'), area=document.getElementById('wr-content'), note=document.getElementById('wr-note');
let tab='queue', target='server', source='', protectedStream=true, nativeQueue=false, generation=0, working=false, current='', lastRev='';
const pages={queue:'Очередь',eq:'Эквалайзер',peq:'PEQ',room:'RoomFit',audio:'Звук',io:'Входы и выходы',sub:'Сабвуфер',bt:'Bluetooth',multi:'Мультирум',dlna:'DLNA Out',timer:'Таймеры',ble:'Пульт WiiM',system:'Устройство',firmware:'Прошивка',diag:'Диагностика'};
function elem(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n}
function button(text,fn){const b=elem('button',text);b.type='button';b.onclick=fn;return b}
function input(type,value,placeholder){const n=elem('input');n.type=type;n.value=value==null?'':value;n.placeholder=placeholder||'';return n}
function num(v,lo,hi,step=1){const n=input('number',v);n.min=lo;n.max=hi;n.step=step;return n}
function select(entries,value){const s=elem('select');for(const [k,t] of Object.entries(entries))s.add(new Option(t,k));if(value!=null)s.value=String(value);return s}
function names(arr){return Object.fromEntries((arr||[]).map(t=>[t,t]))}
function row(title,...nodes){const r=elem('div',null,'okrow'),c=elem('div',null,'okctl');r.append(elem('span',title,'lbl'),c);c.append(...nodes);area.append(r);return c}
function tip(text){area.append(elem('p',text,'muted'))}
function status(text,warn=false){note.textContent=text;note.classList.toggle('warn',warn)}
function detail(data,label='Данные устройства'){
 const z=elem('details');z.append(elem('summary',label),elem('div',JSON.stringify(data,null,2),'wr-value'));area.append(z)
}
let playingSource='';
function livePanel(x,dev){
 playingSource=x.data?.source||'Нет данных';
 const active=document.getElementById('wr-playing-source');
 if(active)active.textContent=playingSource;
 wr.hidden=!(dev&&dev.wiim);
 const lock=!!x.locked||!x.native, cap=!!x.queue;
 if(current!==key||protectedStream!==lock||cap!==nativeQueue){
  const first=current!==key;current=key;protectedStream=lock;nativeQueue=cap;
  if(first){source='';target='server';tab='queue'}
  if(first||tab==='queue'||tab==='io')show(tab)
 }
}
async function rpc(op,value='',args={},chosen=key){
 const params={...args,op,value,rx:chosen,source};
 const r=await fetch('/wiim/remote',{method:'POST',headers:{'X-DLNA-Remote':'1'},body:new URLSearchParams(params)});
 const x=await r.json();if(!x.ok)throw Error(x.error||'Ошибка WiiM');
 if(x.confirm){
  if(chosen!==key||!window.confirm((op==='install'?'Установить обновление прошивки? Не отключайте питание.':op==='reboot'?'Перезагрузить WiiM?':'Подтвердить удаление?')+' '+chosen.slice(5)))throw Error('Отменено');
  return rpc(op,value,{...args,confirm:x.confirm},chosen)
 }
 return x.result
}
async function act(op,v='',args={},again=true){
 if(working)return;
 const gen=generation;working=true;status('Выполняется…');
 try{
  const result=await rpc(op,v,args);
  if(gen!==generation)return;
  if(again){await show(tab);if(!note.classList.contains('warn'))status('Команда отправлена')}
  else{status('Ответ получен');if(op==='scanBT')bluetooth(result);else detail(result,'Результат операции').open=true}
  refresh()
 }catch(e){if(gen===generation)status(e.message,true)}
 finally{working=false}
}
function toggle(label,op,val){const pair=elem('div',null,'seg');for(const [n,t] of [[1,'Вкл'],[0,'Выкл']]){
 const b=button(t,()=>act(op,n));if(val!=null&&Number(val)===n)b.classList.add('on');pair.append(b)
}row(label,pair)}
function apply(label,op,n){row(label,n,button('Применить',()=>{if(!n.value||!n.checkValidity())return status('Проверьте значение',true);act(op,n.value)}))}
function bands(p,side){
 area.append(elem('h4',side));
 const hdr=elem('div',null,'wr-band');for(const s of ['№','Тип','Гц','Q','дБ'])hdr.append(elem('span',s,'muted'));area.append(hdr);
 return p.map((b,i)=>{
  const r=elem('div',null,'wr-band'), controls=[select({'-1':'Выкл',0:'НЧ',1:'Пик',2:'ВЧ'},b.mode),num(b.frequency,10,22000,0.1),num(b.q,.01,24,.01),num(b.gain,-12,12,.1)];
  r.append(elem('span',i+1),...controls);area.append(r);return controls
 })
}
function bluetooth(list){
 for(const b of list||[]){
  const mac=b.mac||b.address||b.mac_addr||b.bt_mac||b.MAC;
  if(mac)row(b.name||b.bt_name||mac,button('Подключить',()=>act('connect',mac)))
 }
}
function queuePanel(x){
 if(protectedStream){tip('Во время «Моей волны» и Deezer Flow очередь защищена. При отсутствии связи редактирование также недоступно.');return}
 if(!nativeQueue)target='server';
 const pick=select(nativeQueue?{server:'DLNA EMU',native:'WiiM · PlayQueue'}:{server:'DLNA EMU'},target);
 pick.onchange=()=>{target=pick.value;show(tab)};row('Очередь',pick);
 if(!nativeQueue)tip('Сервис PlayQueue не обнаружен. Доступна очередь DLNA EMU.');
 if(!x)return;
 const rev=x.rev;
 function edit(action,index=-1,extra={}){act('queue','',{rev,target,action,index,...extra})}
 if(target==='server')tip('При переходе на другой трек сервер продолжит этот список. Очистка оставит текущий трек.');
 else tip('Изменения относятся к собственной очереди WiiM. Для запуска выберите трек в списке.');
 if(x.items.length)row('Список',button('Очистить',()=>edit('clear')));
 else tip('Очередь пуста.');
 if(target==='native'){
  const url=input('url','','https://…');row('Ссылка на трек',url,button('Следующим',()=>edit('next',-1,{url:url.value})),button('В конец',()=>edit('add',-1,{url:url.value})))
 }
 if(x.items.length||target==='native'){
  const picker=elem('details');picker.append(elem('summary','Добавить из каталога'));area.append(picker);
  const stack=[];let serial=0;
  async function browse(id='0',start=0){
   const seq=++serial;
   while(picker.children.length>1)picker.lastChild.remove();
   try{
    const j=await (await fetch('/api/wiim/browse?'+new URLSearchParams({id,start}))).json();
    if(seq!==serial)return;
    if(stack.length)picker.append(button('↩ Назад',()=>browse(...stack.pop())));
    if(!j.ok)throw Error(j.error);
    function go(oid,s){stack.push([id,start]);browse(oid,s)}
    for(const f of j.folders)if(!f.wave&&!/(?:^|:)(wave|flow)/i.test(f.id))picker.append(button('📁 '+f.title,()=>go(f.id,0)));
    for(const t of j.tracks){
     const r=elem('div',null,'wr-item'),a={id:t.id,parent:j.id};
     r.append(elem('span',t.full||t.title),button('Следующим',()=>edit('next',-1,a)),button('В конец',()=>edit('add',-1,a)));picker.append(r)
    }
    if(j.count&&j.start+j.count<j.total)picker.append(button('Дальше →',()=>go(id,j.start+j.count)))
   }catch(e){picker.append(elem('p',e.message))}
  }
  picker.ontoggle=()=>{if(picker.open)browse()}
 }
 x.items.forEach((t,i)=>{
  const r=elem('div',null,'wr-item');r.append(elem('span',(i===x.index?'▶ ':'')+(i+1)+'. '+t));
  if(i!==x.index)r.append(button('Играть',()=>edit('play',i)),button('Удалить',()=>edit('delete',i)));area.append(r)
 });
}
function renderPanel(x){
 if(['eq','peq'].includes(tab)){
  const src=select({'':'Текущий вход',wifi:'Сеть (Ethernet / Wi-Fi)',bluetooth:'Bluetooth','line-in':'Line In',optical:'Optical',usb:'USB',hdmi:'HDMI'},source);
  src.onchange=()=>{source=src.value;show(tab)};row('Вход для полос',src)
 }
 if(!Object.keys(x).length&& !['system','firmware','io','timer','bt','diag'].includes(tab)){tip('Плеер не подтвердил поддержку этого раздела.');return}
 switch(tab){
 case 'eq':{
  if(!source){
   if(x.enabled!=null||x.presets?.length)toggle('Эквалайзер','eqOn',x.enabled);
   if(x.presets?.length)apply('Профиль','eqPreset',select(names(x.presets)))
  }
  if(x.graphic?.bands?.length===10){
   const sliders=x.graphic.bands.map((b,i)=>{
    const v=input('range',b.gain);v.min=-12;v.max=12;v.step=.1;const t=elem('span',v.value+' дБ','okval');v.oninput=()=>t.textContent=v.value+' дБ';
    row(['31 Гц','63 Гц','125 Гц','250 Гц','500 Гц','1 кГц','2 кГц','4 кГц','8 кГц','16 кГц'][i],v,t);return v
   });
   row('10 полос',button('Применить',()=>act('graphic',JSON.stringify(sliders.map(v=>+v.value)))),button('По нулям',()=>sliders.forEach(v=>{v.value=0;v.oninput()})))
  }else tip('WiiM не вернул 10 полос Eq10HP для этого входа.');
  break}
 case 'peq':{
  const p=x.peq;if(!p?.bands?.length&&!p?.bands_l?.length){tip('Нет данных PEQ для этого входа.');break}
  toggle('PEQ','peqOn',p.enabled);
  const profiles=x.profiles||{},custom=profiles.custom||[],all=[...custom,...(profiles.preset||[])];
  if(all.length)apply('Загрузить','load',select(names(all)));
  const lr=p.bands_l?.length===10&&p.bands_r?.length===10;
  const sets=lr?[bands(p.bands_l,'Левый'),bands(p.bands_r,'Правый')]:[bands(p.bands,'Стерео')];
  row('Настройка',button('Применить полосы',()=>act('peq',JSON.stringify(sets.map(set=>set.map(fields=>fields.map(n=>+n.value)))))));
  apply('Сохранить текущий PEQ','save',input('text','','Новое имя'));
  if(custom.length){const old=select(names(custom)),n=input('text','','Новое имя');row('Мои профили',old,n,button('Переименовать',()=>act('rename',old.value,{new:n.value})),button('Удалить',()=>act('delete',old.value)))}
  break}
 case 'room':
  if(x.rooms?.length)apply('RoomFit','room',select({Off:'Выключить',...names(x.rooms)},x.room?.name||'Off'));
  else tip('Нет сохранённых профилей RoomFit. Измерение выполните в WiiM Home.');break;
 case 'audio':
  if(x.balance!=null)apply('Баланс, −100…100','balance',num(Math.round(Number(x.balance.balance??x.balance)*100),-100,100));
  if(x.mode!=null)apply('Каналы','mode',select({0:'Стерео',1:'Левый',2:'Правый',3:'Моно'},x.mode.mode??x.mode));
  if(x.spdif!=null)apply('Задержка SPDIF, мс','delay',num(0,0,3000));
  if(x.filters!=null||x.filter!=null)apply('Фильтр ЦАП · индекс','filter',num(x.filter?.index??x.filter,0,64));
  detail(x).open=true;break;
 case 'io':{
  const playing=elem('strong',playingSource);playing.id='wr-playing-source';
  row('Текущий источник',playing);
  tip('Сетевой вход работает по кабелю и по Wi-Fi. Выбор входа не меняет подключение к сети.');
  apply('Сменить вход','input',select({'':'Выберите аудиовход',wifi:'Сеть (Ethernet / Wi-Fi)',bluetooth:'Bluetooth','line-in':'Line In','line-in-2':'Line In 2',usb:'USB',hdmi:'HDMI',optical:'Optical',coaxial:'Coaxial'}));
  if(x.out!=null||x.outputs!=null)apply('Выход','out',select({0:'Line Out',1:'Optical',2:'AUX',3:'Coaxial',4:'Bluetooth / наушники',7:'HDMI / колонки',8:'USB'},x.out?.hardware));
  tip('Доступные разъёмы зависят от модели. Сверьте с данными устройства.');
  if(!protectedStream){
   apply('Режим WiiM','loop',select({4:'По порядку',0:'Повтор списка',1:'Повтор трека',3:'Случайно',2:'Случайно с повтором'},4));
   const u=input('url','','Адрес аудио или M3U');row('Воспроизвести',u,...[['media','Трек'],['playlist','M3U'],['notification','Оповещение']].map(([a,b])=>button(b,()=>act(a,u.value))))
  }
  detail(x);break}
 case 'sub':{
  const s=x.sub;if(!s){tip('Сабвуфер не обнаружен');break}
  toggle('Сабвуфер','subOn',s.enabled);apply('Кроссовер, Гц','subHz',num(s.crossover,30,250));apply('Фаза','phase',select({0:'0°',180:'180°'},s.phase));
  apply('Уровень, дБ','level',num(s.level,-15,15));apply('Задержка, мс','subDelay',num(s.sub_delay,-200,200));
  toggle('Фильтр сабвуфера','subFilter',s.sub_filter_enabled);toggle('Бас основных колонок','mainBass',!s.main_filter_enabled);break}
 case 'bt':
  row('Bluetooth',button('Искать устройства',()=>act('scanBT','',{},false)),button('Отключить',()=>act('disconnect')));
  bluetooth(x.history?.list||x.history?.bt_device||(Array.isArray(x.history)?x.history:[]));
  apply('Подключить по MAC','connect',input('text','','AA:BB:CC:DD:EE:FF'));detail(x);break;
 case 'multi':
  tip('Чтобы собрать группу, на каждом дополнительном плеере выберите один и тот же главный WiiM.');
  if(Object.keys(x.players||{}).length)apply('Присоединиться к','join',select(x.players));
  else tip('Другие WiiM не найдены.');
  for(const s of x.group?.slave_list||[])row(s.name||s.ip,button('Исключить',()=>act('kick',s.ip)));
  row('Группа',button('Выйти из группы',()=>act('leave')));detail(x);break;
 case 'dlna':
  if(x.active!=null)toggle('DLNA Out','cast',x.active);
  for(const d of x.renderers||[])row(d.name,button(d.selected?'Отключить':'Передавать',()=>act(d.selected?'disable':'enable',d.id)));
  if(!x.renderers?.length)tip('Нет доступных устройств вывода.');break;
 case 'timer':{
  row('Сон',elem('span',x.sleep?Math.ceil(x.sleep/60)+' мин':'—'),button('Отменить',()=>act('cancel')));
  apply('Через сколько минут','sleep',num(30,1,1440));
  const slot=select({0:'1',1:'2',2:'3'}),clock=input('time','07:00'),period=select({1:'Один раз',2:'Каждый день',3:'Еженедельно',4:'Маска недели',5:'Ежемесячно'},2),day=input('text','','День или маска'),link=input('url','','Ссылка на аудио'),operation=select({1:'Играть',2:'Остановить'});
  row('Будильник · время UTC',slot,clock,period,day);row('Действие',operation,link);
  tip('Время указывается в UTC. Для недели день 00–06 с воскресенья, для месяца 01–31, маска всех дней 7F.');
  row('Будильники',button('Записать в слот',()=>act('alarm',slot.value,{clock:clock.value.replace(':','')+'00',day:day.value,link:link.value,trigger:period.value,operation:operation.value})),button('Удалить',()=>act('alarmDelete',slot.value)),button('Остановить',()=>act('alarmStop')));
  detail(x.alarms||[],'Записанные будильники').open=true;break}
 case 'ble':
  if(x.remote){row('Пульт',elem('span',x.remote.name||'WiiM'));row('Батарея',elem('span',x.remote.battery==null?'—':x.remote.battery+' %'));detail(x.remote).open=true}
  if(x.step!=null)apply('Шаг громкости','step',num(x.step,1,5));break;
 case 'system':
  if(x.led!=null){toggle('Индикатор','led');apply('Яркость LED, %','bright',num(50,0,100))}
  if(x.trigger!=null)toggle('Trigger Out','trigger');
  if(x.display){const off=select({0:'Включён',1:'Выключен'},x.display.disable),auto=select({0:'Вручную',1:'Авто'},x.display.auto_sense_enable),b=num(x.display.default_bright||50,1,100);row('Экран · яркость',off,auto,b,button('Применить',()=>act('display',b.value,{off:off.value,auto:auto.value})))}
  if(x.standby!=null)apply('Ожидание, секунды','standby',num(x.standby.idleInterval,0,7200));
  row('Система',button('Синхронизировать часы',()=>act('sync')),button('Перезагрузить WiiM',()=>act('reboot','',{},false)));detail(x);break;
 case 'firmware':
  tip('Проверка обновлений выполняется на самом WiiM. Во время установки не отключайте питание.');
  detail(x,'Текущая версия').open=true;
  row('Прошивка',...[['updateCheck','Проверить'],['updateDownload','Загрузка'],['updateProgress','Установка, %'],['install','Установить обновление']].map(([k,t])=>button(t,()=>act(k,'',{},false))));break;
 case 'diag':detail(x,'Состояние и сеть').open=true;break
 }
}
async function show(id){
 tab=id;const gen=++generation;
 document.querySelectorAll('#wr-tabs button').forEach(b=>b.classList.toggle('on',b.dataset.id===tab));
 document.getElementById('wr-head').textContent=pages[tab];area.replaceChildren();status('Опрос WiiM…');
 if(tab==='queue'&&protectedStream){status('');queuePanel();return}
 try{
 const x=tab==='queue'?await rpc('queue','',{target,action:'list'}):await rpc('read','',{tab});
 if(gen!==generation)return;
 status('');if(tab==='queue')queuePanel(x);else renderPanel(x)
 }catch(e){if(gen===generation){status(e.message,true);if(tab==='queue')queuePanel()}}
}
for(const [id,title] of Object.entries(pages)){
 const b=button(title,()=>show(id));b.dataset.id=id;document.getElementById('wr-tabs').append(b)
}
document.getElementById('wr-refresh').onclick=()=>show(tab);
"""
