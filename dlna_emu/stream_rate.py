"""Bounded audio header inspection. Never read more data from the source."""
import re

_MIME={'mpeg':'MP3','mp3':'MP3','flac':'FLAC','x-flac':'FLAC','wav':'WAV','x-wav':'WAV',
       'aac':'AAC','aacp':'AAC','mp4':'M4A','x-m4a':'M4A','ogg':'Ogg','opus':'Opus'}
_RATES=(0,32,40,48,56,64,80,96,112,128,160,192,224,256,320)
_LOW=(0,8,16,24,32,40,48,56,64,80,96,112,128,144,160)
_AAC=(96000,88200,64000,48000,44100,32000,24000,22050,16000,12000,11025,8000,7350)

def mp3(b,i):
    if i+4>len(b) or b[i]!=255 or b[i+1]&0xe6!=0xe2:return None
    v=(b[i+1]>>3)&3
    k=b[i+2]>>4
    s=(b[i+2]>>2)&3
    if v==1 or s==3 or k in (0,15):return None
    hz=(44100,48000,32000)[s]//{3:1,2:2,0:4}[v]
    br=(_RATES if v==3 else _LOW)[k]
    samples=1152 if v==3 else 576
    return br, samples*125*br//hz+((b[i+2]>>1)&1),hz,samples

def detect(b,total):
    if b.startswith(b'fLaC') and len(b)>=42 and (b[4]&127)==0:
        word=int.from_bytes(b[18:26],'big')
        hz=word>>44
        samples=word&((1<<36)-1)
        return 'FLAC',total*hz/125/samples if total and hz and samples else 0,True
    if b.startswith(b'RIFF') and b[8:12]==b'WAVE' and b[12:16]==b'fmt ':
        return 'WAV',int.from_bytes(b[28:32],'little')/125,False
    if b.startswith(b'OggS'):
        if b'OpusHead' in b:return 'Opus',0,False
        if b'\x01vorbis' in b:return 'Vorbis',0,False
    if b[4:8]==b'ftyp':return 'M4A',0,False
    start=b.find(b'\xff')
    if start<0:return None
    for i in range(start,min(len(b)-7,start+2048)):
        if b[i]!=255:continue
        frame=mp3(b,i)
        if frame:
            rate,size,hz,samples=frame
            tag=b.find(b'Xing',i,i+min(size,48))
            if tag<0:tag=b.find(b'Info',i,i+min(size,48))
            if tag>=0 and tag+16<=len(b):
                flags=int.from_bytes(b[tag+4:tag+8],'big')
                count=int.from_bytes(b[tag+8:tag+12],'big') if flags&1 else 0
                length=int.from_bytes(b[tag+12:tag+16],'big') if flags&2 else total
                if count and length:
                    return 'MP3',length*hz/125/count/samples,True
            rates=[]
            pos=i
            while len(rates)<12:
                f=mp3(b,pos)
                if not f or f[2]!=hz:break
                rates.append(f[0])
                pos+=f[1]
            if len(rates)>=2:return 'MP3',sum(rates)/len(rates),len(set(rates))>1
        if b[i+1]&0xf6==0xf0:
            pos=i
            secs=0
            frames=0
            while pos+7<=len(b) and b[pos]==255 and b[pos+1]&0xf6==0xf0:
                idx=(b[pos+2]>>2)&15
                size=((b[pos+3]&3)<<11)+(b[pos+4]<<3)+(b[pos+5]>>5)
                if idx>=len(_AAC) or size<7:break
                secs+=1024*(1+(b[pos+6]&3))/_AAC[idx]
                pos+=size
                frames+=1
            if frames>=3:return 'AAC',(pos-i)/125/secs,True
    return None

class Probe:
    def __init__(self,raw,tree,ip,entry,publish):
        self.publish=publish
        lines=raw.decode('latin1').split('\r\n')
        h={k.lower():v.strip() for k,_,v in (line.partition(':') for line in lines[1:])}
        self.done=True
        if not re.match(r'HTTP/\S+ (200|206) ',lines[0]):return
        mime=h.get('content-type','').split(';')[0].strip().lower()
        if not mime.startswith('audio/') and mime!='application/octet-stream':return
        codec=_MIME.get(mime.split('/')[-1],'')
        cr=re.fullmatch(r'bytes (\d+)-\d+/(\d+|\*)',h.get('content-range',''),re.I)
        if ' 206 ' in lines[0] and not cr:return
        self.total=(int(cr[2]) if cr[2]!='*' else 0) if cr else int(h.get('content-length') or 0)
        self.duration=0
        if self.total and entry.get('track_id') and not entry.get('path') and tree:
            try:
                tr=tree.find_current_track(entry['service'],entry['track_id'],ip) or {}
                self.duration=float(tr.get('duration') or 0)
            except Exception:pass
        self.report(codec,0,True)
        if cr and int(cr[1]):return
        self.done=False
        self.buf=bytearray()
        self.skip=0
        self.tag=False

    def report(self,codec,rate,avg):
        if self.total and self.duration>0 and (not rate or (avg and codec=='AAC')):
            rate=self.total/125/self.duration
            avg=True
        self.publish(codec,round(rate) if 1<=rate<=100000 else 0,avg)

    def feed(self,data):
        if self.done:return
        view=memoryview(data)
        while view:
            if self.skip:
                n=min(self.skip,len(view))
                self.skip-=n
                view=view[n:]
                if not view:return
            n=min(len(view),16384-len(self.buf))
            self.buf.extend(view[:n])
            view=view[n:]
            if not self.tag and len(self.buf)>=10 and self.buf.startswith(b'ID3'):
                self.tag=True
                size=10
                for i,x in enumerate(self.buf[6:10]):size+=(x&127)<<(7*(3-i))
                self.skip=max(0,size-len(self.buf))
                del self.buf[:size]
                continue
            if len(self.buf)<4096 and not (self.buf.startswith(b'fLaC') and len(self.buf)>=42):return
            result=detect(self.buf,self.total)
            if result or len(self.buf)>=16384:
                self.done=True
                self.buf.clear()
                if result:self.report(*result)
            return
