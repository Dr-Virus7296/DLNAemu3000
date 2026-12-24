"""Server and LinkPlay queues. The per-renderer hub lock also serializes track changes."""
import re
import hashlib
from urllib.parse import urlsplit,unquote,quote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from .wiim_api import playqueue as pq

LOCKED="Во время «Моей волны» и Flow управление очередью отключено"
def wave(*values):
    return any(re.search(r'(?:^|[:/])(?:wave|flow(?:cfg|slot)?|deezer_flow|yandex-wave|kion-wave)(?:$|[/:?#])|[?&]dlna_wave=1(?:&|$)',unquote(str(x or '')).lower()) for x in values)

def locked(h):
    if h.brand.startswith("dlna-"):
        from .server import get_active_clients
        if any(c.get("wave") and c.get("ip")==h.brand[5:] for c in get_active_clients()):
            return True
    if not 0<=h.index<len(h.items):
        return False
    it=h.items[h.index]
    return bool(it.get("wave") or wave(it.get("stream")))

def mark(q,*ids):
    if q.get("ok") and wave(*ids):
        for item in q["items"]:
            item["wave"]=True
    return q

def service(d,action,**kw):
    from . import renderer_control as rc
    url=d.get('queue_url','')
    if not url or urlsplit(url).hostname!=d['ip'] or urlsplit(url).scheme not in ('http','https'):
        raise ValueError("Устройство не объявило сервис PlayQueue через UPnP")
    body=''.join(f'<{k}>{escape(str(v))}</{k}>' for k,v in kw.items())
    ok,xml=rc._soap(url,d['queue_ns'],action,body)
    if not ok: raise ValueError("WiiM отклонил "+action)
    root=ET.fromstring(xml)
    return {e.tag.split('}')[-1]:e.text or '' for e in root.iter()}

def listing(d,h,native):
    if locked(h):raise ValueError(LOCKED)
    if native:
        context=service(d,"BrowseQueue",QueueName=pq.CURRENT_QUEUE).get('QueueContext','')
        root=ET.fromstring(context)
        tracks=root.find('Tracks')
        items=pq.parse_queue_context(context)
        if tracks is None or len(items)!=len(list(tracks)):
            raise ValueError('Не удалось однозначно определить позиции в очереди')
        index=int(service(d,'GetQueueIndex',QueueName=pq.CURRENT_QUEUE)['CurrentIndex'])-1
        if wave(context) or any(wave(it['media_content_id']) for it in items):raise ValueError(LOCKED)
        urls=[it['media_content_id'] for it in items]
    else:
        items,index=h.items,h.index
        urls=[it['stream'] for it in items]
    rev=hashlib.sha256(repr((native,index,urls)).encode()).hexdigest()[:20]
    return dict(rev=rev,index=index,items=[it.get("title") or "Трек "+str(i+1) for i,it in enumerate(items)])

def check(h,d):
    from . import wiim
    if locked(h):raise ValueError(LOCKED)
    s=wiim.status(d["ip"],True)
    if not s:raise ValueError("Не удалось проверить источник воспроизведения")
    if s.get('wave'):raise ValueError(LOCKED)

def run(h,d,f):
    native=f.get('target')=='native'
    op=f.get('op')
    with h.guard:
        check(h,d)
        data=listing(d,h,native)
        if op=='list':return data
        if f.get('rev')!=data['rev']:raise ValueError("Очередь изменилась. Обновите список")
        ix=int(f.get('index',-1))
        cur=data["index"]
        total=len(data["items"])
        if op in ('delete','play') and not 0<=ix<total:raise ValueError('Выберите трек')
        if op=='delete' and ix==cur:raise ValueError('Нельзя удалить текущий трек')
        if op in ('next','add'):
            from . import webui as w,local_play
            if wave(f.get("parent"),f.get("id"),f.get("url")):raise ValueError(LOCKED)
            if f.get('url'):
                url=f['url']
                if len(url)>2048 or urlsplit(url).scheme not in ('http','https') or not urlsplit(url).hostname or any(c.isspace() for c in url):
                    raise ValueError('Нужен HTTP(S) адрес трека')
                if not native:raise ValueError('Для очереди сервера выберите трек из каталога')
                title='Трек по ссылке'
            else:
                available=local_play._folder(f["parent"])
                if not any(t["id"]==f["id"] for t in available):raise ValueError("Трек не найден в папке")
                q=local_play._from_folder("",available,f["id"])
                if not q.get('ok'):raise ValueError('Трек не найден')
                it=q['items'][q['index']]
                if it.get('wave') or wave(it['stream']) or it.get('live'):raise ValueError(LOCKED)
                cfg=w._cfg().get("server") or {}
                ip=w._STATE.get("announce_ip") or cfg.get("announce_ip")
                if not ip or not it["stream"].startswith('/stream/'):raise ValueError('Нет адреса потока')
                url=f"http://{ip}:{int(cfg.get('port') or 8200)}"+quote(it['stream'],safe="/%?=&:,+-._~")
                title=it['title']
            check(h,d)
            if native and listing(d,h,True)['rev']!=data['rev']:raise ValueError('Очередь изменилась')
            if op=='next' and not 0<=cur<total:raise ValueError('Нет текущего трека')
            pos=cur+1 if op=='next' else total
            if native:
                service(d,'AppendTracksInQueueEx',QueueContext=pq.build_track_playlist(url,title=title),
                        Direction=1,StartIndex=pos,Play=0,Action="")
            else:
                if cur<0:raise ValueError("Сначала запустите трек из каталога")
                if len(h.items)>=local_play.MAX_QUEUE:raise ValueError("Очередь заполнена")
                h.items=h.items[:pos]+[it]+h.items[pos:]
        elif native:
            args=dict(QueueName=pq.CURRENT_QUEUE)
            if op=='delete':service(d,'RemoveTracksInQueue',**args,RangStart=ix+1,RangEnd=ix+1,Action='')
            elif op=='clear':service(d,'DeleteQueue',**args)
            elif op=='play':
                service(d,'PlayQueueWithIndex',**args,Index=ix+1)
                h.items,h.index,h.caption=[], -1,''
                h.auto=h.last_playing=False
            else:raise ValueError("Неизвестная команда")
        elif op=='delete':
            h.items=h.items[:ix]+h.items[ix+1:]
            if ix<cur:h.index-=1
        elif op=='clear':
            if cur>=0:h.items,h.index=[h.items[cur]],0
            h.auto=False
        elif op=='play':
            result=h._start_at(d,h.items,ix,h.caption)
            if not result.get("ok"):raise ValueError(result.get("error"))
        else:raise ValueError("Неизвестная команда")
        h._wake.set()
        return dict(done=True)
