"""One ordered search session per receiver. Native folder navigation or AVTransport."""
import html
import threading
import time
from urllib.parse import urlsplit
from . import renderer_control as rc

_active={}
_guard=threading.RLock()


def run(tree,mgr,site,q,index=0):
    from . import webui as w
    host=getattr(mgr.active,'host','')
    if not host or not q.get('ok'):
        return dict(ok=False,error=q.get('error') or 'Ресивер недоступен')
    entries=q['items']
    parent='searchqueue'
    mime='audio/mpeg'
    cl=getattr(tree,site,None)
    if site=='deezer':
        mime=cl.preferred_mime() if hasattr(cl,'preferred_mime') else 'audio/flac'
    elif getattr(cl,'quality','') in ('flac','lossless'):
        mime='audio/flac'
    tracks=[]
    for e in entries:
        tid=e['tid']
        oid=f'{site}:tr:{tid}'
        if site=='files':
            from .files_lib import mime_for
            oid=tid
            mime=mime_for(tid)
        tracks.append(dict(oid=oid,url=tree.base_url+e['stream'],title=e['title'],artist=e['artist'],
                           duration=e['duration'],album=e['album'],mime=mime))
    name='Результаты поиска'
    with _guard:
        _active.pop(host,None)
        tree.search_queues[host]=(name,tracks)
    tree.bump_update_id()
    tr=tracks[index]
    title=label(tr)
    res=w._play_on_receiver(mgr,parent,title,tr['url'],index,allow_upnp=False)
    if not res.get('ok'):
        res=mgr.play_url(tr['url'],title=title)
        if res.get('ok') and len(tracks)>1:
            control=res.get('control') or getattr(mgr,'_renderer_control','')
            if not control:
                control=(rc.get_renderer(host) or {}).get('avt_url','')
            if control and urlsplit(control).hostname==host:
                session=Direct(mgr,host,control,tracks,index)
                with _guard:_active[host]=session
                threading.Thread(target=session.watch,daemon=True).start()
            else:
                res=dict(res,note='Нет адреса AVTransport для автоперехода')
    if res.get('ok'):
        tree.remember_web_list(site,name,tracks,host)
        w._set_web_ctx(mgr,site,parent,'0')
    return dict(res,title=title)


def label(t):
    return ' — '.join(v for v in (t['artist'],t['title']) if v)


def command(mgr,cmd):
    host=getattr(mgr.active,'host','')
    with _guard:
        s=_active.get(host)
        if not s or mgr is not s.mgr:return None
        if cmd in ('stop','power_off','input','standby'):
            _active.pop(host,None)
        elif cmd in ('next','prev','previous'):
            return s.move(1 if cmd=='next' else -1)
    return None


class Direct:
    def __init__(self,mgr,host,control,tracks,index):
        self.mgr,self.host,self.control,self.tracks=mgr,host,control,tracks
        self.index=index
        self.reset()

    def reset(self):
        self.played=False
        self.near_end=False
        self.started=time.monotonic()

    def move(self,step):
        from .onkyo import _soap_play
        j=self.index+step
        if not 0<=j<len(self.tracks):return dict(ok=False,error='Нет трека в очереди')
        t=self.tracks[j]
        res=_soap_play(self.control,t['url'],title=label(t))
        if res.get('ok'):
            self.index=j
            self.reset()
        return res

    def poll(self):
        if getattr(self.mgr.active,'host','')!=self.host:return False
        i=self.index
        def ask(action):
            ok,xml=rc._soap(self.control,'AVTransport',action,'<InstanceID>0</InstanceID>')
            if not ok:raise OSError(action)
            return xml
        state=rc._tag(ask('GetTransportInfo'),'CurrentTransportState')
        pos=ask('GetPositionInfo')
        uri=html.unescape(rc._tag(pos,'TrackURI'))
        with _guard:
            if _active.get(self.host) is not self:return False
            if self.index!=i:return True
            track=self.tracks[i]
            if uri and uri not in ('NOT_IMPLEMENTED',track['url']):return False
            if state=='PLAYING':
                self.played=True
                dur=rc._hms_sec(rc._tag(pos,'TrackDuration')) or track['duration']
                elapsed=rc._hms_sec(rc._tag(pos,'RelTime'))
                self.near_end=bool(dur and elapsed is not None and elapsed>=max(1,dur-4))
            elif state in ('STOPPED','NO_MEDIA_PRESENT'):
                if not self.played:return time.monotonic()-self.started<12
                if not self.near_end:return False
                return bool(self.move(1).get('ok'))
            elif state.startswith('PAUSED'):
                self.near_end=False
            return True

    def watch(self):
        errors=0
        try:
            while True:
                time.sleep(1)
                with _guard:
                    if _active.get(self.host) is not self:return
                try:
                    if not self.poll():return
                    errors=0
                except (OSError,ValueError):
                    errors+=1
                    if errors>=4:return
        finally:
            with _guard:
                if _active.get(self.host) is self:_active.pop(self.host,None)

def resume(tree,mgr,index):
    host=getattr(mgr.active,'host','')
    queue=tree.search_queues.get(host)
    if not queue or not 0<=index<len(queue[1]):
        return dict(ok=False,error='Очередь изменилась')
    tracks=queue[1]
    with _guard:
        s=_active.get(host)
        if s and s.tracks is tracks:return s.move(index-s.index)
    from . import webui as w
    t=tracks[index]
    return w._play_on_receiver(mgr,'searchqueue',label(t),t['url'],index,allow_upnp=False)
