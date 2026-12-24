"""Local WiiM control. API reference mjcumming/pywiim ee336919 (MIT).
Only fixed commands to private LAN devices. No cloud login or redirects.
"""
import http.client
import json
import re
import ssl
import time
from ipaddress import IPv4Address, IPv4Network
from urllib.parse import quote

_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12")))
_MODES = {"0":"Ожидание","1":"AirPlay","2":"DLNA","3":"Сеть","4":"Line In","5":"Bluetooth",
          "6":"Optical","10":"Сеть","11":"USB","20":"Сеть","31":"Spotify","36":"Qobuz",
          "40":"Line In","41":"Bluetooth","43":"Optical","49":"HDMI","60":"Line In","47":"Line In 2","51":"USB","44":"RCA","34":"Lyrion","99":"Мультирум"}
_protocol = {}
_cache = {}

def lan(ip):
    try:
        addr = IPv4Address(ip)
        return any(addr in net for net in _NETWORKS)
    except ValueError:
        return False

def devices(found, cfg):
    enabled = cfg.get("wiim", True) not in (False,0,"0","false","off")
    manual = str(cfg.get("wiim_ip") or "").strip()
    if enabled and lan(manual):
        found.setdefault("dlna-"+manual,dict(ip=manual,name="WiiM",manual=True))
    for key,d in list(found.items()):
        text = " ".join(str(d.get(k,"")) for k in ("name","model","manufacturer")).lower()
        if lan(d["ip"]) and ("wiim" in text or d["ip"] == manual):
            if enabled:
                found[key] = dict(d,wiim=True)
            else:
                found.pop(key)
    return found

def _request(ip, cmd, secure):
    if not lan(ip):
        raise ValueError("Нужен локальный IPv4")
    # Local players present a self-signed certificate. No credentials sent.
    con = (http.client.HTTPSConnection(ip,timeout=2,context=ssl._create_unverified_context())
           if secure else http.client.HTTPConnection(ip,timeout=2))
    try:
        con.request("GET","/httpapi.asp?command="+cmd,headers={"Connection":"close"})
        res=con.getresponse()
        raw=res.read(65536).decode("utf-8","replace").strip()
        if res.status != 200 or not raw or raw.startswith("<"):
            raise ValueError("WiiM HTTP "+str(res.status))
        return raw
    finally:
        con.close()

def _text(v):
    s=str(v or "")
    if len(s)>=4 and re.fullmatch(r"(?:[a-fA-F0-9]{2})+",s):
        try:
            t=bytes.fromhex(s).decode().strip("\0")
            if t and t.isprintable():
                return t
        except UnicodeError:
            pass
    return s[:512]

def status(ip, force=False):
    ts, old = _cache.get(ip,(0,None))
    if not force and time.monotonic()-ts < (1.4 if old else 12):
        return old
    first=_protocol.get(ip,True)
    for secure in (first,not first):
        try:
            x=json.loads(_request(ip,"getPlayerStatusEx",secure))
            if not isinstance(x,dict) or not any(k in x for k in ("vol","status","mode")):
                continue
            def num(k):
                try: return max(0,int(x[k]))
                except (KeyError,ValueError,TypeError): return None
            mode=str(x.get("mode",""))
            data=dict(source=_MODES.get(mode,"WiiM"),title=_text(x.get("Title") or x.get("title")),
                      artist=_text(x.get("Artist") or x.get("artist")),album=_text(x.get("Album")),
                      volume=num("vol"),mute=str(x.get("mute")).lower() in ("1","true"),
                      state={"play":"PLAYING","playing":"PLAYING","pause":"PAUSED_PLAYBACK",
                             "paused":"PAUSED_PLAYBACK","stop":"STOPPED","idle":"STOPPED"}.get(str(x.get("status")).lower(),""),
                      pos=(num("curpos") or 0)//1000,dur=(num("totlen") or 0)//1000)
            from .wiim_queue import wave
            data["wave"]=wave(*(x.get(k) for k in ("uri","url","track_uri","play_url","CurrentURI")))
            data["loop"]=num("loop")
            art=_text(x.get("picurl") or x.get("albumArtURI") or x.get("cover"))
            if art.startswith(("http://","https://")):
                data["art"]=art
            _protocol[ip]=secure
            _cache[ip]=(time.monotonic(),data)
            return data
        except (OSError,http.client.HTTPException,ValueError):
            continue
    _cache[ip]=(time.monotonic(),None)
    return None

def send(ip,cmd,arg=None):
    if cmd in ("play","pause","stop","next","prev","resume"):
        suffix=cmd
    elif cmd in ("vol_up","vol_down","mute_toggle"):
        state=status(ip,True)
        if not state or state["volume"] is None:
            return False
        return send(ip,"mute",int(not state["mute"])) if cmd=="mute_toggle" else send(ip,"vol_set",state["volume"]+(1 if cmd=="vol_up" else -1))
    elif cmd=="vol_set":
        suffix="vol:"+str(max(0,min(100,int(arg))))
    elif cmd=="mute" and str(arg) in ("0","1"):
        suffix="mute:"+str(arg)
    elif cmd=="seek":
        suffix="seek:"+str(max(0,min(86400,int(arg))))
    elif cmd=="input" and arg in ("wifi","bluetooth","line-in","optical","hdmi","usb"):
        suffix="switchmode:"+arg
    elif cmd=="preset" and 1<=int(arg)<=12:
        suffix=None
    else:
        return False
    return _write(ip,"setPlayerCmd:"+suffix if suffix else "MCUKeyShortClick:"+str(int(arg)))

def play_url(ip,url):
    return _write(ip,"setPlayerCmd:play:"+quote(url,safe=""))

def _write(ip,command):
    if ip not in _protocol and not status(ip):
        return False
    try:
        reply=_request(ip,command,_protocol[ip])
        _cache.pop(ip,None)
        return reply.strip('"').upper() in ("OK","SUCCESS","TRUE")
    except (OSError,http.client.HTTPException,ValueError):
        return False


def metadata(item, state):
    """Keep local tags when LinkPlay reports the stream address or placeholder strings."""
    from urllib.parse import unquote
    result={}
    for key in ('title','artist','album'):
        for data in (state,item):
            text=str(data.get(key) or '').strip()
            raw=unquote(text).strip().lower()
            if raw in ('','unknown','unknown artist','unknown album','unknown title','unknown track',
                       'unknown - unknown','unknown — unknown','null','(null)','n/a','-','—','неизвестно'):
                continue
            if re.match(r'^(?:https?://|/stream/|x-rincon-mp3radio:)',raw):
                continue
            result[key]=text
            break
        else:result[key]=''
    return result
