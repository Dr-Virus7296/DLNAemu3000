"""Capabilities and validated operations shared by desktop, Android WebView and TV."""
import asyncio, json, re, time, dataclasses, secrets, threading
from urllib.parse import quote,urlsplit
from . import wiim,wiim_queue as queue,appapi
from .wiim_api.api.base import ApiResponse
from .wiim_api.api import eq,peq,ble_remote,bluetooth,dlna_out,subwoofer,timer,playback

class Client(eq.EQAPI,peq.PEQAPI,ble_remote.BleRemoteAPI,bluetooth.BluetoothAPI,
             dlna_out.DlnaOutAPI,subwoofer.SubwooferAPI,timer.TimerAPI,playback.PlaybackAPI):
    def __init__(self,ip):
        self.ip=self.host=self._host=ip
    def raw(self,cmd):
        if not wiim.lan(self.ip) or self.ip not in wiim._protocol:
            raise ValueError("Нет подключения к локальному API WiiM")
        cmd=quote(cmd,safe=":%,=+/@")
        raw=wiim._request(self.ip,cmd,wiim._protocol[self.ip])
        if raw.lower().strip('"') in ('unknown','unknown command','failed','error','invalid','not support','not supported','null','false','fail'):
            raise ValueError("Команда не поддерживается")
        try: obj=json.loads(raw)
        except ValueError:obj=None
        if isinstance(obj,dict) and (obj.get('error') or str(obj.get('status','')).lower() in ('error','failed','fail') or str(obj.get('code','')).startswith('-')):
            raise ValueError('Устройство отклонило команду')
        return ApiResponse(obj if isinstance(obj,(dict,list)) else None,raw)
    async def _request(self,endpoint,**kwargs):
        if not endpoint.startswith('/httpapi.asp?command='):raise ValueError()
        return self.raw(endpoint.split('=',1)[1])
    def read(self,cmd):
        r=self.raw(cmd)
        return r.parsed if r.parsed is not None else r.raw
    def write(self,cmd):
        r=self.raw(cmd)
        if r.parsed is None and r.raw.strip('"').lower() not in ('ok','success','true','1','0'):
            raise ValueError('Устройство не подтвердило команду')
        return True

def simple(obj):
    if dataclasses.is_dataclass(obj):
        return {f.name:simple(getattr(obj,f.name)) for f in dataclasses.fields(obj) if not f.name.startswith('_')}
    if hasattr(obj,'items'):
        return {str(k):simple(v) for k,v in obj.items() if not re.search('password|token|key|ssid|cookie|secret|url|uart|authorization|^mac$',str(k),re.I)}
    if isinstance(obj,(list,tuple)):return [simple(v) for v in obj]
    return obj if isinstance(obj,(int,float,bool,type(None))) else str(obj)[:260]

def bluetooth_list(raw):
    if isinstance(raw,dict):
        raw=raw.get('list') or raw.get('bt_device') or []
    devices=[]
    for entry in raw if isinstance(raw,list) else []:
        if not isinstance(entry,dict):continue
        mac=next((str(entry[k]) for k in ('mac','ad','MAC','address','bt_mac','mac_addr') if entry.get(k)),'').replace('-',':')
        if re.fullmatch(r'(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}',mac):
            devices.append(dict(mac=mac,name=str(entry.get('name') or entry.get('bt_name') or mac)[:100]))
    return devices

def run(coro):
    return asyncio.run(coro)

def bounded(v,lo,hi):
    n=int(v)
    if not lo<=n<=hi:raise ValueError("Значение вне диапазона")
    return n

def name(s):
    if not isinstance(s,str) or not re.fullmatch(r"[\w ()+.,/-]{1,80}",s):raise ValueError("Проверьте название")
    return s

def url(s):
    if len(s)>2048 or any(c.isspace() for c in s) or urlsplit(s).scheme not in ('http','https') or not urlsplit(s).hostname:
        raise ValueError('Нужен HTTP(S) адрес')
    if queue.wave(s):raise ValueError(queue.LOCKED)
    return s

def vals(c,source):
    out={}
    def get(key,fn):
        try:
            v=c.read(fn) if isinstance(fn,str) else run(fn())
            if v is not None and v!='OK':out[key]=v
        except Exception:pass
    return out,get

READS={
 'audio':{'balance':'getChannelBalance','mode':'getChannelMode','spdif':'getSpdifOutSampleRate','filters':'getDigitalFilterTypeSupportList','filter':'getDigitalFilterType'},
 'io':{'inputs':'getAudioInputCapbility','outputs':'getSoundCardModeSupportList','out':'getNewAudioOutputHardwareMode'},
 'system':{'led':'LED_SWITCH_GET','display':'getLightOperationBrightConfig','trigger':'getTriggeroutStatus','standby':'getPowerModeTime'},
 'multi':{'group':'multiroom:getSlaveList'},
 'firmware':{'version':'getFirmwareVersion'},
 'bt':{'pair':'getbtpairstatus','history':'getbthistory'},
}
RANGES={
 'balance':('setChannelBalance:',-100,100),'mode':('setChannelMode:',0,3),'delay':('setSpdifOutSwitchDelayMs:',0,3000),
 'filter':('setDigitalFilterType:',0,64),'led':('LED_SWITCH_SET:',0,1),'bright':('setLEDBrightness:',0,100),
 'trigger':('setTriggeroutStatus:',0,1),'loop':('setPlayerCmd:loopmode:',0,4),
 'out':('setAudioOutputHardwareMode:',0,8)}
METHODS={
 'subOn':('set_subwoofer_enabled',0,1),'subHz':('set_subwoofer_crossover',30,250),
 'phase':('set_subwoofer_phase',0,180),'level':('set_subwoofer_level',-15,15),
 'subDelay':('set_subwoofer_delay',-200,200),'mainBass':('set_main_speaker_bass',0,1),'subFilter':('set_subwoofer_filter',0,1),
 'sleep':('set_sleep_timer',1,1440),'step':('set_remote_volume_step',1,5),'eqOn':('set_eq_enabled',0,1),
 'cast':('set_dlna_out_active',0,1),'alarmDelete':('delete_alarm',0,2)}
SOURCE=('wifi','line-in','bluetooth','usb','hdmi','optical','line-in-2','coaxial')
def panel(c,d,h,tab,src):
    out,get=vals(c,src)
    for k,v in READS.get(tab,{}).items():get(k,v)
    if tab=='eq':
        get('presets',c.get_eq_presets);get('enabled',c.get_eq_status)
        get('graphic',lambda:c.get_graphic_eq_bands(src))
    elif tab=='peq':
        get('peq',lambda:c.get_peq_bands(src))
        if out.get('peq'):get('profiles',c.get_peq_preset_list)
    elif tab=='room':
        get('rooms',c.get_room_correction_profiles)
        if out.get('rooms'):get('room',c.get_room_correction)
    elif tab=='sub':get('sub',c.get_subwoofer_status)
    elif tab=='timer':
        get('sleep',c.get_sleep_timer);get('alarms',c.get_alarms)
    elif tab=='dlna':
        get('active',c.get_dlna_out_active);get('renderers',c.get_dlna_renderers)
    elif tab=='ble':
        get('step',c.get_remote_volume_step)
        try:out['remote']=ble_remote.build_ble_remote_state(run(c.get_ble_remote_identity()))
        except Exception:pass
    elif tab=='multi':
        out['players']={x['ip']:x['name'] for x in appapi._players().values() if x.get('wiim') and x['ip']!=c.ip}
    elif tab=='diag':
        out['ip']=c.ip;out['name']=d['name'];out['PlayQueue']=bool(d.get('queue_url'))
        for key in ('getStatusEx','getDeviceInfo'):
            try:
                info=c.read(key)
                if isinstance(info,dict):
                    out.update({k:v for k,v in info.items() if k.lower() in ('model','project','firmware','hardware','release','language','rssi','wifichannel','netstat','version','device','build','platform','builddate','internet','upnp_version','wmrm_version')})
            except Exception:pass
        out['state']=wiim.status(c.ip)
    if tab=='bt':
        history=bluetooth_list(out.pop('history',[]))
        return dict(simple(out),history=history)
    return simple(out)

def controls(c,d,h,f):
    op=f['op']; v=f.get('value','');src=f.get('source') or None
    if src and src not in SOURCE:raise ValueError('Неизвестный вход')
    if op=='read':return panel(c,d,h,f['tab'],src)
    if op=='queue':return queue.run(h,d,dict(f,op=f['action']))
    if op in ('loop','media','playlist','notification'):
        queue.check(h,d)
    if op in RANGES:
        prefix,lo,hi=RANGES[op]; n=bounded(v,lo,hi)
        if op=='out' and n not in (0,1,2,3,4,7,8):raise ValueError()
        c.write(prefix+(f"{n/100:g}" if op=='balance' else str(n)))
    elif op in METHODS:
        method,lo,hi=METHODS[op]; n=bounded(v,lo,hi)
        run(getattr(c,method)(n*60 if op=='sleep' else bool(n) if hi==1 else n))
    elif op=='input' and v in SOURCE:c.write('setPlayerCmd:switchmode:'+v)
    elif op in ('media','playlist','notification'):
        run({'media':c.play_url,'playlist':c.play_playlist,'notification':c.play_notification}[op](url(v)))
    elif op=='eqPreset':
        opts=run(c.get_eq_presets())
        if v not in opts:raise ValueError("Обновите список пресетов")
        run(c.set_eq_preset(name(v),opts))
    elif op=='graphic':
        gains=json.loads(v)
        if len(gains)!=10 or any(not -12<=float(n)<=12 for n in gains):raise ValueError()
        run(c.set_graphic_eq_bands([peq.GraphicEQBand(k,float(n)) for k,n in zip(peq.GEQ_BAND_NAMES,gains)],source_name=src))
    elif op=='peq':
        def bands(a):
            if len(a)!=10:raise ValueError('Нужны десять полос')
            return [peq.PEQBand(chr(97+i),int(m),float(freq),float(q),float(gain)) for i,(m,freq,q,gain) in enumerate(a)]
        data=json.loads(v)
        if len(data)==2:run(c.set_peq_bands_lr(bands(data[0]),bands(data[1]),source_name=src))
        else:run(c.set_peq_bands(bands(data[0]),source_name=src))
    elif op=='peqOn':run(c.set_peq_enabled(bool(bounded(v,0,1)),src))
    elif op=='save':run(c.save_peq(name(v),src))
    elif op=='load':run(c.load_peq(name(v),src))
    elif op=='delete':run(c.delete_peq(name(v)))
    elif op=='rename':run(c.rename_peq(name(v),name(f['new'])))
    elif op=='room':run(c.set_room_correction(name(v)))
    elif op=='scanBT':return bluetooth_list(run(c.scan_for_bluetooth_devices(4)))
    elif op=='connect':run(c.connect_bluetooth_device(v))
    elif op=='disconnect':run(c.disconnect_bluetooth_device())
    elif op in ('enable','disable'):
        if v not in [str(item.id) for item in run(c.get_dlna_renderers()) or []]:raise ValueError('Обновите список плееров')
        run((c.enable_dlna_renderer if op=='enable' else c.disable_dlna_renderer)(v))
    elif op=='join':
        peers=[x['ip'] for x in appapi._players().values() if x.get('wiim') and x['ip']!=c.ip]
        if v not in peers:raise ValueError('Выберите другой WiiM')
        if not wiim.status(v):raise ValueError('Главный плеер недоступен')
        master=Client(v).read('getStatusEx')
        uuid=master.get('uuid','') if isinstance(master,dict) else ''
        c.write('multiroom:JoinGroup:IP='+v+':uuid='+uuid if re.fullmatch('[a-zA-Z0-9_-]+',uuid) else 'ConnectMasterAp:JoinGroupMaster:eth'+v+':wifi0.0.0.0')
    elif op=='leave':c.write('multiroom:Ungroup')
    elif op=='kick':
        group=c.read('multiroom:getSlaveList')
        if not wiim.lan(v) or not any(x.get('ip')==v for x in group.get('slave_list',[])):raise ValueError()
        c.write('multiroom:SlaveKickout:'+v)
    elif op=='cancel':run(c.cancel_sleep_timer())
    elif op=='alarmStop':run(c.stop_current_alarm())
    elif op=='alarm':
        if not re.fullmatch('(?:[01][0-9]|2[0-3])[0-5][0-9]00',f['clock']):raise ValueError()
        trigger=bounded(f['trigger'],1,5)
        day=f.get('day') or None
        if trigger>=3 and (not day or not re.fullmatch('[0-9A-Fa-f]{2}',day)):raise ValueError('Укажите день или маску')
        path=f.get('link','')
        run(c.set_alarm(bounded(v,0,2),trigger,bounded(f['operation'],1,2),f['clock'],day,quote(url(path),safe='') if path else None))
    elif op=='sync':c.write('timeSync:'+str(int(time.time())))
    elif op=='display':
        data=dict(default_bright=bounded(v,1,100),disable=bounded(f['off'],0,1),auto_sense_enable=bounded(f['auto'],0,1))
        c.write('setLightOperationBrightConfig:'+quote(json.dumps(data,separators=(',',':')),safe=''))
    elif op=='standby':
        c.write('setPowerModeTime:'+quote(json.dumps({'idleInterval':str(bounded(v,0,7200))}),safe=''))
    elif op=='reboot':c.write('StartRebootTime:1')
    elif op in ('updateCheck','updateDownload','updateProgress','install'):
        command={'updateCheck':'getMvRemoteUpdateStartCheck','updateDownload':'getMvRemoteUpdateStatus','updateProgress':'getMvRomBurnPrecent','install':'getMvRemoteUpdateStart'}[op]
        return simple(c.read(command))
    else:raise ValueError("Команда не поддерживается")
    if op in ('media','playlist','input','join'):
        h.auto=h.last_playing=False
        h.items,h.index,h.caption=[],-1,''
    wiim._cache.pop(c.ip,None)
    h._wake.set()
    return True

_confirm={}
_mutex=threading.Lock()
def handle(form):
    try:
        key=form['rx'];op=form['op']
        d=appapi._players().get(key)
        if not d or not d.get('wiim'):raise ValueError('Выберите доступный WiiM')
        if op=="queue" and queue.locked(appapi.hub_for(key)):raise ValueError(queue.LOCKED)
        if op in ('reboot','install','delete','alarmDelete') or (op=='queue' and form.get('action')=='clear'):
            with _mutex:
                k=(key,op)
                token,until=_confirm.pop(k,('',0))
                if not token or form.get('confirm')!=token or time.monotonic()>until:
                    token=secrets.token_urlsafe(18)
                    _confirm[k]=(token,time.monotonic()+45)
                    return dict(ok=True,confirm=token)
        if not wiim.status(d['ip']):raise ValueError('Нет ответа от WiiM')
        c=Client(d['ip']); h=appapi.hub_for(key)
        if op in ('read','scanBT','queue'):
            result=controls(c,d,h,form)
        else:
            with h.guard:result=controls(c,d,h,form)
        return dict(ok=True,result=result)
    except ValueError as exc:
        return dict(ok=False,error=str(exc) if re.match('[А-ЯЁ]',str(exc)) else 'Проверьте параметры команды')
    except Exception:
        return dict(ok=False,error='WiiM не подтвердил операцию. Проверьте поддержку функции и подключение.')
