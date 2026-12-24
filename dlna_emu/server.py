"""HTTP + UPnP SOAP MediaServer."""

from __future__ import annotations

import logging
import os
import hashlib
import http.client
import re
import secrets
import socket
import threading
import time
import traceback
import uuid as uuid_lib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import unquote, urlparse
from xml.sax.saxutils import escape

from .content import ContentTree
from .deezer_client import DeezerClient
from .drivemusic_client import DriveMusicClient
from .zaycev_client import ZaycevClient
from . import radio_proxy
from . import translit as _translit
from . import tagstream as _tagstream
from . import transcode as _transcode
from .akniga_client import AknigaClient
from .promodj_client import PromoDjClient
from .radio_m3u import RadioLibrary
from .ssdp import SSDPServer
from .yandex_client import YandexMusicClient
from .zvuk_client import ZvukClient
from .kion_client import KionMusicClient

log = logging.getLogger("dlna_emu.server")
trace_log = logging.getLogger("dlna_emu.trace")

# Флаги трассировки DLNA-трафика от ресивера (переопределяются из config.yaml
# при старте и на лету из webui при сохранении настроек).
_TRACE_CFG = {"enabled": True, "covers": False}


def _human(s: str, max_len: int = 0) -> str:
    """Для логов: percent-encoding → нормальный UTF-8 (русский в консоли читаемый).

    Пути/oid приходят как files:%2Ftmp%2F...%D1%80%D0%BE%D0%BA... — в логе хотим
    files:/tmp/.../рок/...  Повторяем unquote на случай двойного кодирования.
    """
    if not s:
        return s
    try:
        out = s
        for _ in range(3):
            nxt = unquote(out)
            if nxt == out:
                break
            out = nxt
        if max_len and len(out) > max_len:
            return out[: max_len - 1] + "…"
        return out
    except Exception:
        return s

# IP устройства -> {service, track, ts, title, cover, streaming}
ACTIVE_CLIENTS: dict = {}
_ACTIVE_LOCK = __import__("threading").Lock()
_ACTIVE_TTL = 300  # сек без активного потока
# Поток запроса: HEAD не считаем прослушиванием; stats.conn_end — только если
# этот запрос действительно начал сессию (404/пробы не должны закрывать чужую).
_REQ = __import__("threading").local()
_pending_streams = {}
_pending_lock = threading.Lock()


def checked_push(manager, url, title, timeout=5):
    """Match the selected renderer and resource, ignoring metadata probes."""
    host = getattr(getattr(manager, "active", None), "host", "")
    if not host:
        return manager.play_url(url, title=title)
    key = (host, unquote(urlparse(url).path))
    event = threading.Event()
    with _pending_lock:
        _pending_streams[key] = event
    try:
        result = manager.play_url(url, title=title)
        if result.get("ok") and not event.wait(timeout):
            log.warning("UPnP: %s не запросил аудио %s", host, key[1])
            return {"ok": False, "error": "Onkyo принял команду, но не запросил аудио. Проверьте вход Music Server."}
        return result
    except Exception as exc:
        log.warning("UPnP: %s", exc)
        return {"ok": False, "error": str(exc)}
    finally:
        with _pending_lock:
            _pending_streams.pop(key, None)
_KEEPALIVE_INTERVAL = 30
_KEEPALIVE_STARTED = False


# Открытые «полные» потоки книг akniga: ip ресивера -> upstream-ответ (см. _stream_akniga_full)
_AK_FULL_ACTIVE: dict = {}
_AK_FULL_LOCK = threading.Lock()

# Какую радиостанцию слушает каждый ресивер: ip -> (pid, index, ts).
# Живёт, пока ресивер не запросит другой поток (радио играет часами).
RADIO_PLAYING: dict = {}
# Когда ресивер последний раз открывал список радио: ip -> ts.
# Обложки, пришедшие сразу после этого, — для списка станций (ждать название трека не нужно).
RADIO_LIST_BROWSED: dict = {}
_RADIO_PLAYING_TTL = 12 * 3600


def _cover_for(service: str, track_id: str) -> str:
    """Относительный /cover/... путь на DLNA-порту."""
    if not service or not track_id:
        return ""
    svc = service.lower()
    tid = str(track_id)
    if svc == "radio":
        parts = tid.split(":")
        if len(parts) >= 3:
            return f"/cover/radio/{parts[1]}/{parts[2]}"
        return ""
    if svc in ("yandex", "kion", "zvuk", "deezer", "drivemusic", "promodj", "zaycev"):
        return f"/cover/{svc}/{tid}"
    if svc == "akniga":
        return f"/cover/akniga/{tid.split(':')[0]}"
    if svc in ("file", "local", "usb"):
        # track_id = относительный/полный путь — обложка через /cover/file|local/
        kind = "file" if svc in ("file", "usb") else "local"
        return f"/cover/{kind}/{tid}"
    if svc == "net":
        return ""  # net covers через /cover/file не всегда есть
    return ""


def radio_is_playing(pid: str, index: int) -> bool:
    now = time.time()
    with _ACTIVE_LOCK:
        for ip, (p, i, ts) in list(RADIO_PLAYING.items()):
            if now - ts > _RADIO_PLAYING_TTL:
                del RADIO_PLAYING[ip]
            elif p == pid and i == index:
                return True
    return False


def _safe(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        log.debug("title fetch: %s", e)


def update_active_client(ip: str, service: str, title: str, track_id: str = "",
                         cover: str = "", streaming: bool = True,
                         path: str = "", station_url: str = "", extra: Optional[dict] = None) -> None:
    if not ip:
        return
    try:
        if not getattr(_REQ, "head", False):
            from . import stats as _stats
            st = _stats.get_stats()
            if st is not None:
                st.start(ip, service, title, track_id, path=path, station_url=station_url)
                _REQ.started = True
    except Exception as e:  # noqa: BLE001
        log.debug("stats.start: %s", e)
    if service != "radio":
        with _ACTIVE_LOCK:
            RADIO_PLAYING.pop(ip, None)
    cov = cover or _cover_for(service, track_id)
    with _ACTIVE_LOCK:
        prev = ACTIVE_CLIENTS.get(ip) or {}
        ACTIVE_CLIENTS[ip] = {
            "service": service,
            "title": title or track_id or "?",
            "track_id": track_id,
            "path": path or "",
            "cover": cov or prev.get("cover") or "",
            "wave": bool(getattr(_REQ,"is_wave",False)),
            "streaming": bool(streaming),
            "ts": time.time(),
            # когда ресивер взял ЭТОТ трек (не обновляется, пока track_id тот же)
            "since": prev.get("since", time.time()) if (prev.get("track_id") == track_id
                                                       and prev.get("service") == service) else time.time(),
        }
        entry=ACTIVE_CLIENTS[ip]
        if (track_id and service==prev.get("service") and track_id==prev.get("track_id")
                and entry["path"]==prev.get("path") and service!="radio"):
            for field in ("audio_format","bitrate_kbps","bitrate_estimated"):
                if field in prev:entry[field]=prev[field]
        _REQ.rate_entry=entry
        if extra:                                           # напр. source=usb: трек подменён файлом с накопителя
            ACTIVE_CLIENTS[ip].update(extra)
    _ensure_keepalive()


def end_active_stream(ip: str) -> None:
    if not ip:
        return
    try:
        if getattr(_REQ, "started", False):
            from . import stats as _stats
            st = _stats.get_stats()
            if st is not None:
                st.conn_end(ip)
            _REQ.started = False
    except Exception as e:  # noqa: BLE001
        log.debug("stats.conn_end: %s", e)
    with _ACTIVE_LOCK:
        info = ACTIVE_CLIENTS.get(ip)
        if info:
            info["streaming"] = False
            info["ts"] = time.time()


def _keepalive_loop() -> None:
    while True:
        try:
            time.sleep(_KEEPALIVE_INTERVAL)
            now = time.time()
            with _ACTIVE_LOCK:
                for ip, info in list(ACTIVE_CLIENTS.items()):
                    if info.get("streaming"):
                        info["ts"] = now
                    elif now - info.get("ts", 0) > _ACTIVE_TTL:
                        del ACTIVE_CLIENTS[ip]
        except Exception:
            pass


def _ensure_keepalive() -> None:
    global _KEEPALIVE_STARTED
    if _KEEPALIVE_STARTED:
        return
    _KEEPALIVE_STARTED = True
    th = __import__("threading").Thread(
        target=_keepalive_loop, name="client-keepalive", daemon=True
    )
    th.start()


def get_active_clients() -> list:
    now = time.time()
    with _ACTIVE_LOCK:
        dead = [
            k for k, v in ACTIVE_CLIENTS.items()
            if (not v.get("streaming")) and (now - v.get("ts", 0) > _ACTIVE_TTL)
        ]
        for k in dead:
            del ACTIVE_CLIENTS[k]
        return [
            {"ip": ip, **info}
            for ip, info in sorted(ACTIVE_CLIENTS.items(), key=lambda x: -x[1].get("ts", 0))
        ]


def detect_lan_ip(prefer: Optional[str] = None) -> str:
    if prefer:
        return prefer
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _xml_arg(body: str, name: str) -> Optional[str]:
    m = re.search(rf"<{name}[^>]*>([^<]*)</{name}>", body)
    return m.group(1) if m else None


def _extract_search_query(criteria: str) -> str:
    """Вытащить строку поиска из UPnP SearchCriteria."""
    if not criteria:
        return ""
    c = (
        criteria.replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    ).strip()
    if c in ("*", ""):
        return ""
    matches = re.findall(r'contains\s+"([^"]*)"', c, re.IGNORECASE)
    for m in reversed(matches):
        if m.strip():
            return m.strip()
    matches = re.findall(
        r'(?:dc:title|upnp:artist|upnp:album)\s*=\s*"([^"]*)"',
        c, re.IGNORECASE,
    )
    for m in reversed(matches):
        if m.strip():
            return m.strip()
    fallback = re.findall(r'"([^"]*)"', c)
    for m in fallback:
        m = m.strip()
        if m and not m.startswith("object."):
            return m
    return ""


# Старые DLNA-клиенты могут не переваривать длинные ObjectID (а у файлов это весь путь в %XX).
# Наружу по DLNA отдаём короткие, внутри эмулятора (веб, API) ID остаются прежними.
_SHORT_IDS: dict = {}
_LONG_ID_RE = re.compile(r'\b(id|parentID)="(files?:[^"]*)"')


def _shorten_ids(didl: str) -> str:
    def fix(m):
        long_id = m.group(2)
        kind = "d" if long_id.startswith("files:") else "f"
        short = kind + "-" + hashlib.md5(long_id.encode("utf-8")).hexdigest()[:16]
        _SHORT_IDS[short] = long_id
        return f'{m.group(1)}="{short}"'
    return _LONG_ID_RE.sub(fix, didl)


# Перекодирование стримингов и радио: эмулятор берёт поток у самого себя и при необходимости гонит через ffmpeg.
# Заголовок с одноразовым ключом помечает такой внутренний запрос и несёт IP настоящего плеера.
_INTERNAL_HDR = "X-Dlna-Emu-Internal"
_INTERNAL_KEY = secrets.token_hex(16)


# BridgeCo accepts short ASCII resource URLs. Keep the original encoded
# path server-side, still checked by FilesLibrary on every request.
from collections import OrderedDict
_BRIDGE_FILES = OrderedDict()
_BRIDGE_LOCK = threading.Lock()

def _bridge_resource(m):
    from urllib.parse import unquote
    rel = m["rel"]
    if rel.endswith(("/tc.flac","/tc.mp3")):
        return m[0]
    ext = os.path.splitext(unquote(rel))[1].lower()
    from .files_lib import AUDIO_EXT
    if ext not in AUDIO_EXT:
        return m[0]
    key = hashlib.sha256(rel.encode()).hexdigest()[:32] + ext
    with _BRIDGE_LOCK:
        _BRIDGE_FILES[key] = rel
        _BRIDGE_FILES.move_to_end(key)
        if len(_BRIDGE_FILES) > 32768:
            _BRIDGE_FILES.popitem(last=False)
    return m["head"].replace(' duration="0:00:00.000"', '') + '/stream/bridge/' + key + '</res>'


def _bridge_didl(xml, ua):
    if 'bridgeco-dmp' not in ua.lower():
        return xml
    return re.sub(r'(?P<head><res [^>]+>https?://[^/<>]+)/stream/(?:file|local)/(?P<rel>[^<>?]+)</res>',
                  _bridge_resource, xml)


class DLNAHandler(BaseHTTPRequestHandler):
    server_version = "DLNA-emu/0.1"
    protocol_version = "HTTP/1.1"

    # Обрыв соединения клиентом. Windows даёт ConnectionAbortedError
    # (WinError 10053/10054), Linux — BrokenPipeError/ConnectionResetError.
    # Ловим всё, чтобы не валить в лог трейсбек на каждый "next".
    _CONN_ERRORS = (
        BrokenPipeError,
        ConnectionResetError,
        ConnectionAbortedError,
        TimeoutError,
        OSError,
    )

    def log_message(self, fmt, *args):
        log.debug("%s - " + fmt, self.address_string(), *args)

    def _trace(self, method: str, extra: str = "", cover: bool = False) -> None:
        """Логировать запрос от DLNA-ресивера в dlna_emu.trace.

        cover=True (или /cover/*) — пишем на DEBUG, чтобы не забивать
        INFO-вид картинками обложек. Включить в INFO можно флагом
        trace.covers: true в конфиге или в web-панели.
        """
        if not _TRACE_CFG.get("enabled"):
            return
        ip = self.client_address[0] if self.client_address else "?"
        if cover and not _TRACE_CFG.get("covers"):
            trace_log.debug("[%s] %s %s", ip, method, _human(self.path))
            return

        soap = (
            self.headers.get("SOAPACTION")
            or self.headers.get("SoapAction")
            or ""
        ).strip('"')
        rng = self.headers.get("Range") or ""
        ua = self.headers.get("User-Agent") or ""
        bits = []
        if soap:
            bits.append(f"SOAP={soap}")
        if rng:
            bits.append(f"Range={rng}")
        if ua:
            bits.append(f"UA={ua[:60]}")
        tail = (" | " + " ".join(bits)) if bits else ""
        pretty_path = _human(self.path)
        if extra:
            trace_log.info("[%s] %s %s %s%s", ip, method, pretty_path, extra, tail)
        else:
            trace_log.info("[%s] %s %s%s", ip, method, pretty_path, tail)

    def _send(self, code: int, body: bytes, content_type: str = "text/xml; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("EXT", "")
        self.end_headers()
        if self.command != "HEAD":
            self._write_audio(body)

    # ---------- Range helpers -----------------------------------------

    def _parse_range(self, total: int):
        """Разобрать Range: bytes=X-Y. → (start, end, partial) или None (416)."""
        h = self.headers.get("Range") or ""
        if not h.startswith("bytes="):
            return 0, total - 1, False
        m = re.match(r"bytes=(\d*)-(\d*)", h)
        if not m:
            return 0, total - 1, False
        s, e = m.group(1), m.group(2)
        if not s and not e:
            return 0, total - 1, False
        if s and not e:
            start = int(s)
            end = total - 1
        elif not s and e:
            n = int(e)
            start = max(0, total - n)
            end = total - 1
        else:
            start = int(s)
            end = min(int(e), total - 1)
        if start > end or start >= total:
            return None
        return start, end, True

    def _serve_bytes_with_range(self, body: bytes, mime: str) -> None:
        """Отдать байты с Content-Length и поддержкой Range (перемотка)."""
        total = len(body)
        rng = self._parse_range(total) if total else (0, -1, False)
        if rng is None:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{total}")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        start, end, partial = rng
        chunk = body[start : end + 1] if total else b""
        try:
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self._write_audio(chunk)
        except self._CONN_ERRORS:
            log.debug("range send: client aborted")

    # ---------- транслит тегов внутри аудиопотока ---------------------

    _TAGFILTER_PATH_RE = re.compile(r"^/stream/(?!radio/)")

    _rate_probe = None

    def _prepare_rate(self):
        entry=getattr(_REQ,"rate_entry",None)
        if self.command!="GET" or entry is None or self._tc_internal:return
        from .stream_rate import Probe
        ip=self.client_address[0]
        def publish(codec,rate,avg):
            with _ACTIVE_LOCK:
                if ACTIVE_CLIENTS.get(ip) is not entry:return
                if codec:entry["audio_format"]=codec
                if rate and not (avg and entry.get("bitrate_estimated") is False):
                    entry.update(bitrate_kbps=rate,bitrate_estimated=avg)
        raw=b"".join(getattr(self,"_headers_buffer",[]) or [])
        self._rate_probe=Probe(raw,getattr(self.server,"tree",None),ip,entry,publish)

    def _write_audio(self,data):
        probe=self._rate_probe
        if probe is not None and not probe.done:
            try:probe.feed(data)
            except Exception:
                self._rate_probe=None
                log.debug("audio header unavailable",exc_info=True)
        return self.wfile.write(data)

    def end_headers(self):
        """Если включён транслит — тело аудиопотока пойдёт через TagStreamFilter (см. tagstream.py):
        теги артист/трек/альбом внутри файла (ID3/FLAC/M4A) подменяются латиницей, размер потока не меняется."""
        self._tag_filter_teardown()                         # второй ответ в том же запросе — без двойной обёртки
        self._rate_probe=None
        try:self._prepare_rate()
        except Exception:log.debug("audio rate unavailable",exc_info=True)
        filt = None
        try:
            filt = self._tag_filter_prepare()
        except Exception as e:                              # noqa: BLE001
            log.debug("tag filter prepare: %s", e)
        super().end_headers()                               # заголовки уходят в сырой wfile
        if filt is not None:
            self._tag_raw_wfile = self.wfile
            self.wfile = filt

    def _tag_filter_prepare(self):
        if self.command != "GET" or not _translit.is_enabled():
            return None
        path = urlparse(self.path).path
        if not self._TAGFILTER_PATH_RE.match(path):
            return None
        raw = b"".join(getattr(self, "_headers_buffer", []) or []).decode("latin-1", "replace")
        lines = raw.split("\r\n")
        m = re.match(r"HTTP/\d\.\d (\d{3})", lines[0] if lines else "")
        if not m or int(m.group(1)) not in (200, 206):
            return None
        hdr = {}
        for ln in lines[1:]:
            k, sep, v = ln.partition(":")
            if sep:
                hdr[k.strip().lower()] = v.strip()
        if hdr.get("content-encoding"):
            return None
        ctype = (hdr.get("content-type") or "").lower()
        if ctype.startswith(("text/", "image/")):
            return None
        chunked = "chunked" in (hdr.get("transfer-encoding") or "").lower()
        try:
            clen = int(hdr["content-length"]) if "content-length" in hdr else None
        except ValueError:
            clen = None
        start, total = 0, clen
        cr = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", hdr.get("content-range") or "")
        if cr:
            start = int(cr.group(1))
            total = int(cr.group(3)) if cr.group(3) != "*" else None
        if chunked:
            clen = None
        filt = _tagstream.TagStreamFilter(start=start, total=total, body_len=clen)
        return _tagstream.FilteredWriter(self.wfile, filt, chunked, label=path)

    def _tag_filter_teardown(self) -> None:
        w = self.wfile
        if isinstance(w, _tagstream.FilteredWriter):
            try:
                w.finish()
            except Exception:                               # noqa: BLE001
                pass                                        # клиент уже ушёл
            finally:
                self.wfile = getattr(self, "_tag_raw_wfile", None) or w._raw

    # ---------- HTTP verb handling ------------------------------------

    _tc_internal = False

    def do_HEAD(self):
        self.do_GET(head_only=True)

    def do_GET(self, head_only: bool = False):
        key, _, real_ip = (self.headers.get(_INTERNAL_HDR) or "").partition(" ")
        self._tc_internal = key == _INTERNAL_KEY
        if self._tc_internal and real_ip:
            self.client_address = (real_ip, self.client_address[1])
        path = urlparse(self.path).path
        client_ip = self.client_address[0] if self.client_address else ""
        is_stream = (not head_only) and path.startswith("/stream/")
        if is_stream and not self._tc_internal:
            with _pending_lock:
                pending = _pending_streams.get((client_ip, unquote(path)))
                if pending is not None:
                    pending.set()
        _REQ.is_wave = path.startswith(("/stream/deezer_flow/", "/stream/yandex-wave/")) or "dlna_wave=1" in urlparse(self.path).query.split("&")
        _REQ.rate_entry = None
        _REQ.head = bool(head_only)
        _REQ.started = False
        try:
            return self._do_GET_impl(head_only=head_only)
        finally:
            self._tag_filter_teardown()
            if is_stream and client_ip and not self._tc_internal:
                try:
                    end_active_stream(client_ip)
                except Exception:
                    pass

    _tc_force: Optional[str] = None      # 'flac' | 'mp3' — ссылка вида /stream/file/<путь>/tc.flac

    def _do_GET_impl(self, head_only: bool = False):
        path = urlparse(self.path).path
        self._tc_force = None
        _m_tc = _transcode.URL_SUFFIX_RE.match(path)
        if _m_tc and _m_tc.group("base").startswith("/stream/"):
            path = _m_tc.group("base")
            self._tc_force = _m_tc.group("kind")
        self._trace("HEAD" if head_only else "GET",
                    cover=path.startswith("/cover/"))
        if path in ("/", "/description.xml", "/DeviceDescription.xml"):
            body = self.server.description_xml.encode("utf-8")  # type: ignore
            self._send(200, body)
            return
        if path == "/ContentDirectory.xml":
            self._send(200, CONTENT_DIRECTORY_SCPD.encode("utf-8"))
            return
        if path == "/ConnectionManager.xml":
            self._send(200, CONNECTION_MANAGER_SCPD.encode("utf-8"))
            return

        m = re.match(r"^/cover/radio/([^/]+)/(\d+)(?:\.(?:jpe?g|png))?$", path)
        if m:
            ip = self.client_address[0] if self.client_address else ""
            listing = time.time() - RADIO_LIST_BROWSED.get(ip, 0.0) < 3.0
            self._serve_cover("radio", f"{m.group(1)}/{m.group(2)}", dynamic=True,
                              radio_wait=0.0 if listing else 5.0)
            return

        m = re.match(r"^/cover/(deezer|drivemusic|yandex|akniga|zvuk|kion|zaycev)/(?:a(\d+)/)?(\d+)(?:\.(?:jpe?g|png))?$", path)
        if m:
            self._serve_cover(m.group(1), m.group(3), acc=int(m.group(2) or 0))
            return

        m = re.match(r"^/cover/net/(.+)$", path)
        if m:
            self._serve_cover("net", unquote(m.group(1)))
            return

        m = re.match(r"^/cover/(file|local)/(.+)$", path)
        if m:
            ident = m.group(2)
            # albumArtURI часто с суффиксом .jpg
            if ident.lower().endswith((".jpg", ".jpeg", ".png")):
                base = ident.rsplit(".", 1)[0]
                # если это audio.ext.jpg — убрать только .jpg
                if base.lower().endswith((
                    ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".wma",
                )):
                    ident = base
            self._serve_cover(m.group(1), ident)
            return

        # Радио, файлы, flow/wave — не папки «Текущего плейлиста»: если ресивер начал
        # играть их, прежняя играющая папка больше не играет (список при возврате подрежется).
        # HEAD/пробы не считаем — только реальный GET.
        if not head_only and re.match(
                r"^/stream/(?:radio|deezer_flow|yandex-wave|net|file|local)/", path):
            try:
                tree = getattr(self.server, "tree", None)
                if tree and hasattr(tree, "release_playing"):
                    tree.release_playing(self.client_address[0] if self.client_address else "")
            except Exception:
                pass

        # A renderer probes the resource before playback. Do not fetch the song
        # or advance the active queue for this request.
        if head_only and re.fullmatch(r"/stream/drivemusic/[0-9]+", path):
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        if self._try_usb_substitute(path, head_only):
            return

        if not head_only and self._transcode_remote(path):
            return

        m = re.match(r"^/stream/radio/([^/]+)/(\d+)$", path)
        if m:
            self._stream_radio(unquote(m.group(1)), int(m.group(2)))
            return

        m = re.match(r"^/stream/vt/(\d{1,9})/([0-9a-fA-F]{16,128})$", path)
        if m:
            self._stream_vtuner(m.group(1), m.group(2))
            return

        m = re.match(r"^/stream/deezer/(?:a(\d+)/)?(\d+)$", path)
        if m:
            with self._account("deezer", m.group(1)):
                self._stream_deezer(m.group(2))
            return

        # Flow-слот: /stream/deezer_flow/<config>/<index> — догрузка по 3 трека
        m = re.match(r"^/stream/deezer_flow/([^/]+)/(\d+)$", path)
        if m:
            self._stream_deezer_flow(unquote(m.group(1)), int(m.group(2)))
            return

        m = re.match(r"^/stream/drivemusic/(\d+)$", path)
        if m:
            self._stream_drivemusic(m.group(1))
            return

        m = re.match(r"^/stream/akniga/(\d+)/(\d+)$", path)
        if m:
            self._akniga_learn(m.group(1), f"akniga:ch:{m.group(1)}:{m.group(2)}")
            self._stream_akniga(m.group(1), int(m.group(2)))
            return

        m = re.match(r"^/stream/akniga/(\d+)$", path)
        if m:
            self._akniga_learn(m.group(1), f"akniga:ch:{m.group(1)}:all")
            self._stream_akniga_full(m.group(1))
            return

        m = re.match(r"^/stream/yandex/(?:a(\d+)/)?((?:[0-9]+|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}))$", path)
        if m:
            with self._account("yandex", m.group(1)):
                self._stream_yandex(m.group(2))
            return

        m = re.match(r"^/stream/yandex-wave/(.+)$", path)
        if m:
            self._stream_yandex_wave(unquote(m.group(1)))
            return

        m = re.match(r"^/stream/zvuk/(?:a(\d+)/)?(\d+)$", path)
        if m:
            with self._account("zvuk", m.group(1)):
                self._stream_zvuk(m.group(2))
            return

        m = re.match(r"^/stream/kion/(?:a(\d+)/)?(\d+)$", path)
        if m:
            with self._account("kion", m.group(1)):
                self._stream_kion(m.group(2))
            return

        m = re.match(r"^/stream/promodj/(\d+)$", path)
        if m:
            self._stream_promodj(m.group(1))
            return

        m = re.match(r"^/stream/zaycev/(\d+)$", path)
        if m:
            self._stream_zaycev(m.group(1))
            return

        m = re.match(r"^/stream/net/([0-9a-f]{8})/(.+)$", path)
        if m:
            self._stream_net(m.group(1), m.group(2))
            return

        if path.startswith("/stream/bridge/"):
            with _BRIDGE_LOCK:
                encoded = _BRIDGE_FILES.get(path[len("/stream/bridge/"):])
            if not encoded:
                self._send(404, b"Refresh DLNA folder", "text/plain")
                return
            self._stream_local_path(encoded)
            return
        m = re.match(r"^/stream/file/(.+)$", path)
        if m:
            self._stream_local_path(m.group(1))
            return

        m = re.match(r"^/stream/local/(.+)$", path)
        if m:
            self._stream_local_path(m.group(1))
            return

        self._send(404, b"Not found", "text/plain")

    @staticmethod
    def _reconcile(tree, didl: str) -> str:
        """Заявлять в списке формат, который реально отдастся (FLAC или MP3)."""
        try:
            if hasattr(tree, "reconcile_formats"):
                return tree.reconcile_formats(didl)
        except Exception as e:
            log.debug("reconcile_formats: %s", e)
        return didl

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        text = body.decode("utf-8", errors="replace")
        soap_action = (
            self.headers.get("SOAPACTION")
            or self.headers.get("SoapAction")
            or ""
        ).strip('"')

        # Разбираем самые интересные поля, чтобы в логе было видно,
        # что именно запросил ресивер.
        action_name = (
            soap_action.split("#")[-1] if "#" in soap_action else soap_action
        ).strip()
        extra = action_name
        if action_name == "Browse":
            oid = _xml_arg(text, "ObjectID") or "?"
            flag = _xml_arg(text, "BrowseFlag") or "?"
            idx = _xml_arg(text, "StartingIndex") or "0"
            cnt = _xml_arg(text, "RequestedCount") or "0"
            extra = f"Browse oid={_human(oid)!r} flag={flag} start={idx} count={cnt}"
        elif action_name == "Search":
            oid = _xml_arg(text, "ContainerID") or "?"
            crit = _xml_arg(text, "SearchCriteria") or ""
            extra = f"Search cid={_human(oid)!r} criteria={_human(crit, 150)!r}"
        self._trace("POST", extra)
        self._soap_started = time.monotonic()

        if "ContentDirectory" in path or "ContentDirectory" in soap_action:
            self._content_directory(soap_action, text)
            return
        if "ConnectionManager" in path or "ConnectionManager" in soap_action:
            self._connection_manager(soap_action)
            return
        self._send(404, b"Not found", "text/plain")

    # ---------- GENA (event subscription) ----------

    def do_SUBSCRIBE(self):
        sid = f"uuid:{self.server.device_uuid}:{int(time.time())}"  # type: ignore
        self.send_response(200)
        self.send_header("SID", sid)
        self.send_header("TIMEOUT", "Second-1800")
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_UNSUBSCRIBE(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_NOTIFY(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    # ---------- Streaming ----------------------------------------------

    def _serve_cover(self, kind: str, ident: str, acc: int = 0, dynamic: bool = False,
                     radio_wait: float = 0.0):
        """Обложка трека: локальный файл (тег/folder.jpg) или стриминг."""
        svc = getattr(self.server, "covers", None)
        pool = getattr(self.server, kind, None) if acc else None
        # ?hq=1 — крупная обложка для экранов телефона/браузера (ресиверу — как раньше, маленькая)
        hq = "hq=1" in (urlparse(self.path).query or "").split("&")
        if pool is not None and hasattr(pool, "use"):
            with pool.use(acc):
                res = svc.get(kind, ident, hq=hq) if svc else None
        elif kind == "radio":
            res = svc.get(kind, ident, radio_wait=radio_wait) if svc else None
        else:
            res = svc.get(kind, ident, hq=hq) if svc else None
        if not res:
            self._send(404, b"no cover", "text/plain")
            return
        data, mime = res
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store" if dynamic else "public, max-age=86400")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except self._CONN_ERRORS:
            log.debug("cover: client aborted")

    def _account(self, service: str, idx):
        """Контекст нужного аккаунта (из /stream/<svc>/aN/<id>) на время обработки запроса."""
        import contextlib
        if idx is None:
            return contextlib.nullcontext()
        tree = getattr(self.server, "tree", None)
        if tree is not None and hasattr(tree, "account_scope"):
            return tree.account_scope(service, int(idx))
        return contextlib.nullcontext()

    # ---------- подмена потока стриминга файлом с USB ----------------------

    _USB_STREAM_RE = re.compile(r"^/stream/(deezer|yandex|zvuk|kion|drivemusic|zaycev|promodj)/(?:a(\d+)/)?(\d+)$")

    def _try_usb_substitute(self, path: str, head_only: bool) -> bool:
        """Ресивер просит трек площадки (/stream/<площадка>/<id>) — если он есть на USB, отдаём файл оттуда.
        URL, заголовки и поведение для ресивера те же, что у стриминга: он не знает о подмене.

        Два этапа: (1) решение «есть ли файл» — любая ошибка здесь безопасна, играет площадка;
        (2) отправка — после первого байта ответа к площадке возвращаться НЕЛЬЗЯ (второй HTTP-ответ в тот же
        сокет ломает поток и ресивер останавливается), поэтому дальше всегда True, а сбой пишется в лог."""
        m = self._USB_STREAM_RE.match(path)
        usb = getattr(self.server, "usb", None)
        if not m or usb is None:
            return False
        site, tid = m.group(1), m.group(3)
        ip = self.client_address[0] if self.client_address else ""
        try:
            if not usb.enabled():
                return False
            t0 = time.time()
            rec = usb.lookup(site, tid, ip)
            dt = time.time() - t0
            if dt > 0.7:
                log.info("USB: поиск файла для %s/%s занял %.1f с (ресивер всё это время ждёт ответа)", site, tid, dt)
            if not head_only:
                usb.prefetch(site, tid, ip)                 # пока играет этот — готовим следующий
            if not rec or not os.path.isfile(rec["path"]):
                if not head_only:
                    log.info("USB: для %s/%s файла на накопителе нет — играет площадка", site, tid)
                return False
            if not head_only:
                label = (f"{rec.get('artist_raw') or rec.get('a')} — {rec.get('title_raw') or rec.get('t')}").strip(" —")
                tree = getattr(self.server, "tree", None)
                update_active_client(ip, site, label, tid, path=rec["path"],
                                     extra={"source": "usb", "usb_path": rec["path"]})
                try:
                    if tree and hasattr(tree, "advance_current"):
                        tree.advance_current(site, f"{site}:tr:{tid}", client_ip=ip)
                    if site == "yandex" and tree and hasattr(tree, "on_yandex_track_playing"):
                        tree.on_yandex_track_playing(tid)
                except Exception as e:                      # noqa: BLE001
                    log.debug("usb substitute bookkeeping: %s", e)
                log.info("USB вместо %s/%s: %s (Range=%s)", site, tid, os.path.basename(rec["path"]),
                         self.headers.get("Range") or "-")
        except Exception as e:                              # noqa: BLE001
            log.warning("usb substitute %s: %s — играет площадка", path, e)
            return False
        # ---- этап 2: решение принято, назад к площадке дороги нет ----
        try:
            return self._send_usb_file(rec["path"], ip, f"{site}/{tid}")
        except Exception:                                   # noqa: BLE001
            log.exception("USB-стрим %s/%s: сбой при отправке", site, tid)
            return True

    def _send_usb_file(self, path: str, client_ip: str, tag: str = "") -> bool:
        """Отдать файл с USB. False — файл не открылся ДО отправки заголовков (можно играть площадку);
        True — ответ начат/отдан (дальше только лог)."""
        from .files_lib import mime_for
        _kind = None if self._tc_internal else (
            self._tc_force or _transcode.get().decide(client_ip, os.path.basename(path), path))
        if _kind and self._serve_transcoded(lambda: _transcode.get().open(path, _kind), _kind, tag or path, client_ip):
            return True
        try:
            size = os.path.getsize(path)
            fh = open(path, "rb")
        except OSError as e:
            log.warning("USB-стрим %s: не открылся %s: %r — играет площадка", tag, os.path.basename(path), e)
            return False
        with fh:
            rng = self._parse_range(size)
            if rng is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return True
            start, end, partial = rng
            length = end - start + 1
            try:
                self.send_response(206 if partial else 200)
                self.send_header("Content-Type", mime_for(path))
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Connection", "close")
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                return True
            if self.command == "HEAD":
                return True
            sent = 0
            err = None
            t0 = time.time()
            try:
                fh.seek(start)
                left = length
                while left > 0:
                    chunk = fh.read(min(64 * 1024, left))
                    if not chunk:
                        break                               # файл «закончился» раньше размера — см. предупреждение ниже
                    self._write_audio(chunk)
                    sent += len(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as e:
                err = ("rx", e)                             # ресивер сам закрыл соединение
            except OSError as e:                            # EIO/таймаут: чаще всего чтение USB или запись в сокет
                err = ("os", e)
            finally:
                try:
                    from . import stats as _stats
                    _st = _stats.get_stats()
                    if _st is not None and client_ip and not partial:
                        _st.progress(client_ip, sent, size)
                except Exception:                           # noqa: BLE001
                    pass
            pct = int(100 * sent / length) if length else 100
            rng_h = self.headers.get("Range") or "-"
            if err and err[0] == "rx":
                log.info("USB-стрим %s: ресивер закрыл соединение на %d%% (%d из %d Б, %.1f с, Range=%s)",
                         tag, pct, sent, length, time.time() - t0, rng_h)
            elif err:
                log.warning("USB-стрим %s: ОШИБКА на %d%% (%d из %d Б): %r — поток оборван, ресивер остановится",
                            tag, pct, sent, length, err[1])
            elif sent < length:
                log.warning("USB-стрим %s: файл отдан не полностью: %d из %d Б (читалось с USB, Range=%s)",
                            tag, sent, length, rng_h)
            else:
                log.info("USB-стрим %s: отдан целиком %d Б за %.1f с (Range=%s)", tag, sent, time.time() - t0, rng_h)
            return True

    def _serve_transcoded(self, opener, kind: str, tag: str, client_ip: str = "") -> bool:
        """Отдать трек, перекодированный ffmpeg «на лету» (kind: 'flac' | 'mp3').

        False — перекодировать не удалось ДО отправки заголовков (нет ffmpeg, он ничего не отдал):
        вызывающий отдаёт файл как есть. True — ответ отдан или начат. Длина заранее неизвестна, поэтому
        chunked без Range (перемотки у такого потока нет)."""
        tc = _transcode.get()
        mime = _transcode.MIME.get(kind, "application/octet-stream")
        if not tc.ffmpeg:
            log.error("перекодирование «%s» → %s: ffmpeg не найден — отдаём как есть "
                      "(Настройки → Сервер → путь к ffmpeg)", tag, kind)
            return False
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "none")
            self.send_header("Connection", "close")
            self.end_headers()
            return True
        proc = opener()
        if not proc or not proc.stdout:
            return False

        def _kill() -> None:
            try:
                proc.kill()
            except Exception:                               # noqa: BLE001
                pass
            try:
                proc.wait(timeout=2)
            except Exception:                               # noqa: BLE001
                pass

        try:
            first = proc.stdout.read1(64 * 1024)
        except Exception:                                   # noqa: BLE001
            first = b""
        if not first:
            _kill()
            log.warning("перекодирование «%s» → %s: ffmpeg ничего не отдал (формат не читается?) — отдаём как есть",
                        tag, kind)
            return False
        sent = 0
        t0 = time.time()
        log.info("перекодирование «%s» → %s для %s", tag, kind.upper(), client_ip or "?")
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            chunk = first
            while chunk:
                self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                self._write_audio(chunk)
                self.wfile.write(b"\r\n")
                sent += len(chunk)
                chunk = proc.stdout.read1(64 * 1024)
            self.wfile.write(b"0\r\n\r\n")
            log.info("перекодирование «%s»: отдано %d Б за %.1f с", tag, sent, time.time() - t0)
        except self._CONN_ERRORS:
            log.info("перекодирование «%s»: ресивер закрыл соединение (%d Б, %.1f с)", tag, sent, time.time() - t0)
        except Exception as e:                              # noqa: BLE001
            log.warning("перекодирование «%s»: %s", tag, e)
        finally:
            _kill()
        return True

    _DIDL_RES_RE = re.compile(r'<res protocolInfo="[^"]*"([^>]*)>([^<]*)</res>')
    _TC_URL_RE = re.compile(r"^(?P<host>https?://[^/]+)(?P<path>/stream/(?P<kind>file|local|net)/(?P<rest>.+))$")
    TC_DIDL_BUDGET = 3.0     # сек на проверку кодеков (m4a / ogg / wma …) при открытии одной папки

    def _transcode_remote(self, path: str) -> bool:
        """Перекодирование всего, что не лежит в файлах (стриминги, радио, аудиокниги), по тем же
        настройкам и списку IP. False — перекодировать нечего, запрос идёт обычным путём."""
        tc = _transcode.get()
        if self._tc_internal or not tc.active or not tc.ffmpeg or not path.startswith("/stream/"):
            return False
        if path.startswith(("/stream/file/", "/stream/local/", "/stream/net/")):
            return False                                    # у них своя проверка
        ip = self.client_address[0]
        need_flac = tc.flac and tc._device_ok(tc.flac_devices, ip)
        need_mp3 = tc.mp3 and tc._device_ok(tc.mp3_devices, ip)
        rng = self.headers.get("Range") or ""
        if not (need_flac or need_mp3) or (rng and not rng.startswith("bytes=0-")):
            return False

        host, port = self.server.server_address[:2]
        conn = http.client.HTTPConnection("127.0.0.1" if host in ("", "0.0.0.0") else host, port, timeout=120)
        try:
            hdrs = {_INTERNAL_HDR: f"{_INTERNAL_KEY} {ip}",
                    "User-Agent": self.headers.get("User-Agent") or ""}
            conn.request("GET", self.path, headers=hdrs)
            resp = conn.getresponse()
            ctype = (resp.getheader("Content-Type") or "").lower()
            if resp.status != 200 or ctype.startswith(("text/", "application/vnd.apple")):
                return False
            head = resp.read(16)
            b0, b1 = (head + b"\0\0")[:2]
            mp4 = head[4:8] == b"ftyp"
            adts = b0 == 0xFF and (b1 & 0xF6) == 0xF0
            other = mp4 or adts or head.startswith((b"OggS", b"RIFF", b"FORM"))
            native = not other and (
                head.startswith((b"fLaC", b"ID3")) or (b0 == 0xFF and (b1 & 0xE6) == 0xE2)
                or "mpeg" in ctype or "flac" in ctype)
            live = path.startswith(("/stream/radio/", "/stream/vt/"))

            class _Replay:                                  # прочитанное начало + остаток ответа
                buf = head

                def read(self, n=-1):
                    if self.buf:
                        out, self.buf = self.buf, b""
                        return out
                    return resp.read(n)

                def close(self):
                    resp.close()

            if native:
                if live or self.headers.get("Icy-MetaData"):
                    return False                            # обычный путь: с названиями треков радио
                self.send_response(200)
                self.send_header("Content-Type", ctype or "audio/mpeg")
                length = resp.getheader("Content-Length")
                if length:
                    self.send_header("Content-Length", length)
                self.send_header("Connection", "close")
                self.end_headers()
                reader = _Replay()
                try:
                    while True:
                        chunk = reader.read(64 * 1024)
                        if not chunk:
                            break
                        self._write_audio(chunk)
                except self._CONN_ERRORS:
                    pass
                return True

            if live:
                # эфир бесконечный: идёт в ffmpeg напрямую
                if not (need_mp3 and (adts or "aac" in ctype or "ogg" in ctype)):
                    return False
                return self._serve_transcoded(
                    lambda: tc.open_from_reader(_Replay(), _transcode.KIND_MP3), _transcode.KIND_MP3, path, ip)

            # обычный трек: сначала целиком во временный файл — так читается любой контейнер
            tmp = tc.net_file("cloud" + path, _Replay)
            if not tmp:
                return False
            cls = _transcode.classify_codec(tc.probe(tmp)[0])
            kind = (_transcode.KIND_FLAC if cls == "lossless" and need_flac else
                    _transcode.KIND_MP3 if cls == "lossy" and need_mp3 else None)
            if not kind:
                return False
            return self._serve_transcoded(lambda: tc.open(tmp, kind), kind, path, ip)
        except self._CONN_ERRORS:
            return False
        except Exception as e:                              # noqa: BLE001
            log.warning("перекодирование %s: %s", path, e)
            return False
        finally:
            conn.close()

    def _transcode_didl(self, didl: str) -> str:
        """Заявить ресиверу то, что он реально получит: у треков, которые мы перекодируем для этого
        устройства, в списке — audio/flac или audio/mpeg и ссылка вида …/tc.flac (ресиверы, выбирающие
        декодер по расширению ссылки, не увидят «.m4a»). Сам поток перекодируется и без этого — по IP."""
        tc = _transcode.get()
        if not didl or not tc.active or "/stream/" not in didl:
            return didl
        ip = self.client_address[0] if self.client_address else ""
        deadline = time.time() + self.TC_DIDL_BUDGET
        late: list = []

        def fix(m: "re.Match") -> str:
            import html as _html
            url = _html.unescape(m.group(2))
            um = self._TC_URL_RE.match(url)
            if not um or url.endswith(("/tc.flac", "/tc.mp3")):
                return m.group(0)
            kind_src = um.group("kind")
            name = unquote(um.group("rest"))
            path = ""
            if kind_src in ("file", "local"):
                p = self._resolve_local_file(um.group("rest"))
                path = str(p) if p else ""
            ext_probe = bool(path) and time.time() < deadline
            if kind_src == "net":
                sid, _, nrel = um.group("rest").partition("/")
                try:
                    from .netstorage import norm_rel
                    nrel = norm_rel(unquote(nrel))
                except Exception:                           # noqa: BLE001
                    nrel = unquote(nrel)
                kind = tc.decide_net(ip, nrel, f"{sid}/{nrel}")
            else:
                kind = tc.decide(ip, name, path, probe=ext_probe)
            if path and not ext_probe and os.path.splitext(name)[1].lower() in _transcode.EXT_PROBE:
                late.append(path)                           # не успели — проверим в фоне, в следующий раз будет точнее
            if not kind:
                return m.group(0)
            if kind == _transcode.KIND_FLAC:
                proto = "http-get:*:audio/flac:DLNA.ORG_PN=FLAC;DLNA.ORG_OP=00;DLNA.ORG_CI=1"
            else:
                proto = "http-get:*:audio/mpeg:DLNA.ORG_PN=MP3;DLNA.ORG_OP=00;DLNA.ORG_CI=1"
            new_url = escape(url + "/tc." + kind)
            return f'<res protocolInfo="{proto}"{m.group(1)}>{new_url}</res>'

        out = self._DIDL_RES_RE.sub(fix, didl)
        if late:
            def warm(paths=tuple(late)) -> None:
                for p in paths:
                    try:
                        tc.probe(p)
                    except Exception:                       # noqa: BLE001
                        pass
            threading.Thread(target=warm, name="tc-warm", daemon=True).start()
        return out

    def _stream_radio(self, pid: str, index: int):
        radio: RadioLibrary = self.server.radio  # type: ignore
        st = radio.get_station(pid, index)
        if not st:
            self._send(404, b"station not found", "text/plain")
            return
        if self.command == "HEAD":
            self._proxy_radio(st)
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            update_active_client(client_ip, "radio", st.name, f"radio:{pid}:{index}",
                                 station_url=st.url)
            with _ACTIVE_LOCK:
                RADIO_PLAYING[client_ip] = (pid, index, time.time())
            if self.command != "HEAD":
                from . import stats as _stats
                rh = _stats.get_radio_history()
                if rh is not None:
                    rh.touch(st.url, st.name)
        except Exception:
            pass
        if self._proxy_radio(st):
            return
        self.send_response(302)
        self.send_header("Location", st.url)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _stream_vtuner(self, sid: str, k: str):
        """Станция из каталога vTuner (папка Radio → vTuner): ссылку на поток берём у vTuner в момент
        нажатия Play и отдаём ресиверу через эмулятор."""
        from urllib.parse import parse_qs
        from . import vtuner_client
        from .radio_m3u import RadioStation, VTUNER_PID
        name = ((parse_qs(urlparse(self.path).query).get("n") or [""])[0]).strip() or f"vTuner {sid}"
        if self.command == "HEAD":
            # ресивер часто шлёт HEAD перед GET — на vTuner из-за него не ходим
            self._proxy_radio(RadioStation(name=name, url="", playlist=VTUNER_PID))
            return
        try:
            stream = vtuner_client.shared().resolve(sid, k)
        except Exception as e:                                      # noqa: BLE001
            log.warning("vtuner %s: не удалось получить ссылку на поток: %s", sid, e)
            self._send(502, b"vtuner: stream not found", "text/plain")
            return
        log.info("vtuner %s «%s» → %s", sid, name, stream.url)
        st = RadioStation(name=name, url=stream.url, playlist=VTUNER_PID, logo=stream.logo or "")
        if self.command == "HEAD":
            self._proxy_radio(st)
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            update_active_client(client_ip, "radio", st.name, "", station_url=st.url)
            from . import stats as _stats
            rh = _stats.get_radio_history()
            if rh is not None:
                rh.touch(st.url, st.name)
        except Exception:                                           # noqa: BLE001
            pass
        if self._proxy_radio(st):
            return
        self.send_response(302)
        self.send_header("Location", st.url)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _proxy_radio(self, st) -> bool:
        """Открыть поток станции самим эмулятором и переслать ресиверу.
        False — не вышло (HLS, ошибка источника): вызывающий делает редирект."""
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Accept-Ranges", "none")
            self.send_header("Connection", "close")
            self.end_headers()
            return True
        client_meta = (self.headers.get("Icy-MetaData") or "").strip() == "1"
        radio_lib = self.server.radio  # type: ignore
        retries = int(getattr(radio_lib, "proxy_retries", 5) or 0)
        res = radio_proxy.open_station(st.url, client_meta=client_meta, key=st.url, retries=retries,
                                       alive=lambda: not radio_proxy.client_gone(self.connection))
        if not res:
            log.info("radio proxy: %s недоступна для проксирования → редирект", st.name)
            return False
        it, ctype, close = res
        popular = radio_lib.popular if getattr(radio_lib, "popular_active", lambda: False)() else None
        session = popular.begin(st.url, st.name) if popular is not None else None
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Accept-Ranges", "none")
            self.send_header("icy-name", st.name.encode("latin-1", "replace").decode("latin-1"))
            metaint = int(getattr(it, "metaint", 0) or 0)
            if metaint:
                self.send_header("icy-metaint", str(metaint))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            for chunk in it:
                try:
                    self._write_audio(chunk)
                    self.wfile.flush()
                except self._CONN_ERRORS:
                    break
                if session is not None:
                    session.tick()      # «слушаете подряд N минут» → станция в популярном
        except self._CONN_ERRORS:
            log.debug("radio proxy: client aborted %s", st.name)
        except Exception as e:   # обрыв источника/таймаут чтения
            log.info("radio proxy %s: %s", st.name, e)
        finally:
            if session is not None:
                session.end()
            try:
                close()
            except Exception:
                pass
        return True

    def _stream_deezer_flow(self, cfg_key: str, index: int):
        """Слот виртуального Flow-плейлиста: догружаем треки по 3, затем стримим."""
        deezer: DeezerClient = self.server.deezer  # type: ignore
        config_id = "" if (not cfg_key or cfg_key == "default") else cfg_key
        # Сброс другого Flow — только когда реально включили этот плейлист
        try:
            deezer.activate_flow_playback(config_id)
        except Exception:
            pass
        try:
            tr = deezer.ensure_flow_index(config_id, index)
        except Exception as e:
            log.warning("deezer_flow %s[%s]: %s", cfg_key, index, e)
            tr = None
        if tr is None:
            self._send(503, b"flow slot unavailable", "text/plain")
            return
        log.info("deezer_flow %s[%d] → %s — %s", cfg_key, index, tr.artist, tr.title)
        # Заранее дотянуть слоты впереди (партиями по 3), пока идёт текущий трек
        try:
            deezer.ensure_flow_index(config_id, index + 3)
        except Exception:
            pass
        try:
            _t = getattr(self.server, "tree", None)
            if _t is not None:
                _t.remember_track_label("deezer", tr.id, tr.artist, tr.title)
        except Exception:
            pass
        # Трек Flow — обычный трек Deezer: если он лежит на накопителе, отдаём файл (как для /stream/deezer/<id>).
        # Сам механизм Flow (слоты, догрузка) не меняется; сбой подмены безопасен — играет поток.
        try:
            if self._try_usb_substitute(f"/stream/deezer/{tr.id}", self.command == "HEAD"):
                return
        except Exception:
            log.debug("flow: подмена файлом с накопителя", exc_info=True)
        self._stream_deezer(tr.id)

    def _resolve_active_title(self, service: str, track_id: str, oid: str, prefix: str) -> str:
        """«Исполнитель — Название» для «Устройств онлайн».

        Сначала подборки/кэш показанных треков, затем разовый запрос метаданных
        к самой площадке (не дольше ~2.5 с, чтобы не задерживать старт воспроизведения).
        Если ничего не нашли — «<площадка> <id>»."""
        tree = getattr(self.server, "tree", None)
        title = ""
        try:
            if tree and hasattr(tree, "resolve_track_title"):
                title = tree.resolve_track_title(service, oid) or ""
        except Exception:
            title = ""
        if title:
            return title

        client = getattr(self.server, service, None)

        def fetch():
            tr = None
            if service == "deezer" and hasattr(client, "get_track_meta"):
                tr = client.get_track_meta(track_id)
            elif service in ("yandex", "kion") and hasattr(client, "_tracks_by_ids"):
                tr = (client._tracks_by_ids([track_id]) or {}).get(str(track_id))
            elif service == "zvuk" and hasattr(client, "get_tracks_by_ids"):
                lst = client.get_tracks_by_ids([track_id]) or []
                tr = next((t for t in lst if str(getattr(t, "id", "")) == str(track_id)), None) or (lst[0] if lst else None)
            if tr is not None and getattr(tr, "title", "") and tree is not None:
                tree.remember_track_label(service, track_id, getattr(tr, "artist", "") or "", tr.title)

        if client is not None and tree is not None:
            th = threading.Thread(target=lambda: _safe(fetch), name="title-fetch", daemon=True)
            th.start()
            th.join(2.5)
            try:
                title = tree.known_track_label(service, track_id)
            except Exception:
                title = ""
        return title or f"{prefix} {track_id}"

    def _stream_deezer(self, track_id: str):
        deezer: DeezerClient = self.server.deezer  # type: ignore
        result = deezer.open_stream(track_id)
        if not result or result[0] is None:
            self._send(503, b"stream unavailable", "text/plain")
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"deezer:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("deezer", track_id, oid, "Deezer")
            update_active_client(client_ip, "deezer", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("deezer", oid, client_ip=client_ip)
        except Exception:
            pass
        if len(result) == 3:
            data, mime, is_resp = result
            content_length = None
        else:
            data, mime, content_length, is_resp = result

        # Deezer отдаётся потоком (Blowfish/CBC). Content-Length известен,
        # но перемотку поддержать нельзя без полной буферизации в RAM.
        # Даём явный Accept-Ranges: none — часть клиентов тогда не пытается.
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if content_length:
                self.send_header("Content-Length", str(content_length))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            if is_resp:
                iterator = data.iter_content(chunk_size=16 * 1024)
            else:
                iterator = data

            if content_length:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("deezer stream: client aborted %s", track_id)
        except Exception as e:
            # CDN оборвался и докачать не удалось — закрываем соединение
            log.warning("deezer stream %s: %s", track_id, e)
        finally:
            if is_resp:
                try:
                    data.close()
                except Exception:
                    pass

    def _stream_drivemusic(self, track_id: str):
        dm: DriveMusicClient = self.server.drivemusic  # type: ignore
        # Страница трека берётся из сохранённого «Текущего плейлиста» (переживает перезапуск);
        # если её нет — клиент найдёт трек поиском по названию.
        page_url, title_hint = "", ""
        try:
            _tree = getattr(self.server, "tree", None)
            _oid = f"drivemusic:tr:{track_id}"
            if _tree and hasattr(_tree, "resolve_track_page_url"):
                page_url = _tree.resolve_track_page_url("drivemusic", _oid) or ""
            if _tree and hasattr(_tree, "resolve_track_title"):
                title_hint = _tree.resolve_track_title("drivemusic", _oid) or ""
        except Exception:
            pass
        result = dm.open_stream(track_id, page_url, title_hint=title_hint)
        if not result or result[0] is None:
            self._send(503, b"stream unavailable", "text/plain")
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"drivemusic:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("drivemusic", track_id, oid, "DriveMusic")
            update_active_client(client_ip, "drivemusic", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("drivemusic", oid, client_ip=client_ip)
        except Exception:
            pass
        data, mime, content_length, is_resp = result

        # Stream immediately, including for Range: bytes=0-. Do not hold an
        # entire album track in the Android process before replying.
        if content_length:
            try:
                bounds = self._parse_range(content_length)
                if bounds is None:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{content_length}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start, end, partial = bounds
                self.send_response(206 if partial else 200)
                self.send_header("Content-Type", mime or "audio/mpeg")
                self.send_header("Content-Length", str(end-start+1))
                self.send_header("Accept-Ranges", "bytes")
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{content_length}")
                self.send_header("Connection", "close")
                self.end_headers()
                offset = 0
                for chunk in data.iter_content(chunk_size=16384):
                    if offset + len(chunk) > start:
                        self._write_audio(chunk[max(0, start-offset):end-offset+1])
                    offset += len(chunk)
                    if offset > end:
                        break
                if offset <= end:
                    log.warning("DriveMusic %s: truncated at %s of %s", track_id, offset, end+1)
            except self._CONN_ERRORS:
                log.debug("drivemusic: client disconnected")
            except Exception as exc:
                log.warning("DriveMusic %s: %s", track_id, exc)
            finally:
                data.close()
            return

        # Стриминг (без Range)
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if content_length:
                self.send_header("Content-Length", str(content_length))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            iterator = data.iter_content(chunk_size=16 * 1024)
            if content_length:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("drivemusic stream: client aborted %s", track_id)
        finally:
            try:
                data.close()
            except Exception:
                pass

    def _akniga_learn(self, bid: str, oid: str) -> None:
        """После перезапуска эмулятора реестр bid→книга пуст: берём страницу книги из «Текущего плейлиста»
        (там сохранён page_url), и ссылка на поток получается заново."""
        try:
            ak = getattr(self.server, "akniga", None)
            tree = getattr(self.server, "tree", None)
            if ak is None or tree is None:
                return
            page = tree.resolve_track_page_url("akniga", oid) or ""
            if not page:
                alt = "all" if not oid.endswith(":all") else "0"
                page = tree.resolve_track_page_url("akniga", oid.rsplit(":", 1)[0] + ":" + alt) or ""
            if page:
                ak.learn(bid, page_url=page)
        except Exception:
            log.debug("akniga learn", exc_info=True)

    def _stream_akniga_full(self, bid: str):
        """Целиком mp3 книги, с пробросом Range (файлы бывают на сотни МБ)."""
        ak = getattr(self.server, "akniga", None)
        rng = self.headers.get("Range") or ""
        client_ip = self.client_address[0] if self.client_address else ""
        t0 = time.time()
        # Страховка: ресивер при повторном запуске открывает новое соединение, а старое
        # может «висеть» (мы блокируемся на записи, upstream держит сокет). Закрываем прежний.
        if self.command != "HEAD":
            with _AK_FULL_LOCK:
                old = _AK_FULL_ACTIVE.pop(client_ip, None)
            if old is not None:
                try:
                    old.close()
                    log.info("akniga full %s: закрыт предыдущий поток для %s", bid, client_ip)
                except Exception:
                    pass
        resp = ak.open_mp3(bid, rng) if ak else None
        if resp is None:
            log.warning("akniga full %s: upstream недоступен (range=%r)", bid, rng)
            self._send(503, b"akniga stream unavailable", "text/plain")
            return
        if self.command != "HEAD":
            with _AK_FULL_LOCK:
                _AK_FULL_ACTIVE[client_ip] = resp
        log.info(
            "akniga full %s: %s %s range=%r → upstream %s type=%s len=%s ranges=%s enc=%s (%.1f c)",
            bid, self.command, client_ip, rng, resp.status_code,
            resp.headers.get("Content-Type"), resp.headers.get("Content-Length"),
            resp.headers.get("Accept-Ranges"), resp.headers.get("Content-Encoding"),
            time.time() - t0,
        )
        sent = 0
        why = "конец данных"
        try:
            _book = None
            try:
                _book, _ = ak.find_chapter(bid, 0)
            except Exception:
                _book = None
            update_active_client(client_ip, "akniga", (getattr(_book, "title", "") or f"book {bid}"), bid)
            tree = getattr(self.server, "tree", None)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("akniga", f"akniga:ch:{bid}:all", client_ip=client_ip)
        except Exception:
            pass
        try:
            self.send_response(resp.status_code)
            ctype = resp.headers.get("Content-Type") or "audio/mpeg"
            self.send_header("Content-Type", ctype.split(";")[0])
            self.send_header("Accept-Ranges", "bytes")
            for h in ("Content-Length", "Content-Range"):
                if resp.headers.get(h):
                    self.send_header(h, resp.headers[h])
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command == "HEAD":
                return
            for chunk in resp.iter_content(64 * 1024):
                if not chunk:
                    continue
                try:
                    self._write_audio(chunk)
                    sent += len(chunk)
                except self._CONN_ERRORS as e:
                    why = f"ресивер закрыл соединение ({type(e).__name__})"
                    break
        except self._CONN_ERRORS as e:
            why = f"ресивер закрыл соединение до отправки данных ({type(e).__name__})"
        except Exception as e:  # обрыв upstream (таймаут/сброс источника)
            why = f"ошибка источника: {type(e).__name__}: {e}"
        finally:
            try:
                resp.close()
            except Exception:
                pass
            with _AK_FULL_LOCK:
                if _AK_FULL_ACTIVE.get(client_ip) is resp:
                    _AK_FULL_ACTIVE.pop(client_ip, None)
            if self.command != "HEAD":
                log.info("akniga full %s: отдано %.1f МБ за %.1f c — %s",
                         bid, sent / 1048576.0, time.time() - t0, why)

    def _stream_akniga(self, bid: str, index: int):
        """Глава книги: ffmpeg → CBR MP3 с точным размером.

        Размер известен заранее (CBR 48 кГц), поэтому отдаём Content-Length
        и Range → плеер видит длину, работает перемотка, а обрыв источника
        не выглядит как «трек закончился» (ffmpeg перезапускается с места
        обрыва; если не вышло — соединение рвём, а не закрываем «чисто»).
        """
        ak = getattr(self.server, "akniga", None)
        if not ak:
            self._send(503, b"akniga stream unavailable", "text/plain")
            return
        book, ch = ak.find_chapter(bid, index)
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            ch_title = (getattr(ch, "title", None) if ch else None) or f"Глава {index + 1}"
            _bt = (getattr(book, "title", "") or "").strip() if book else ""
            if _bt and _bt.lower() not in ch_title.lower():
                ch_title = f"{_bt} — {ch_title}"
            update_active_client(client_ip, "akniga", ch_title, f"{bid}:{index}")
            tree = getattr(self.server, "tree", None)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("akniga", f"akniga:ch:{bid}:{index}", client_ip=client_ip)
        except Exception:
            pass
        total = ak.chapter_total_bytes(ch)
        if total <= 0:
            return self._stream_akniga_unknown_len(bid, index)

        rng = self._parse_range(total)
        if rng is None:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{total}")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        start, end, partial = rng
        length = end - start + 1
        try:
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command == "HEAD":
                return
        except self._CONN_ERRORS:
            return

        fb = ak.chapter_frame_bytes
        sent = 0                     # байт реально отправлено клиенту
        retries = 0
        while sent < length:
            pos = start + sent       # абсолютная позиция в главе
            proc = ak.open_chapter_mp3(bid, index, pos // fb)
            if not proc or not proc.stdout:
                break
            skip = pos % fb          # докрутить до нужного байта внутри кадра
            got = 0
            try:
                while sent < length:
                    chunk = proc.stdout.read(32 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if skip:
                        cut = min(skip, len(chunk))
                        chunk = chunk[cut:]
                        skip -= cut
                        if not chunk:
                            continue
                    chunk = chunk[: length - sent]
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        log.debug("akniga stream: client aborted %s/%s", bid, index)
                        return
                    sent += len(chunk)
            finally:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
            if sent >= length:
                break
            # ffmpeg завершился раньше времени — пробуем продолжить с этого места
            retries = retries + 1 if got < 64 * 1024 else 0
            if retries > 3:
                break
            log.warning("akniga %s/%s: ffmpeg оборвался на %d/%d, перезапуск",
                        bid, index, sent, length)
        if sent < length:
            # не доставили обещанное — рвём соединение, чтобы плеер не принял
            # это за нормальный конец трека
            log.error("akniga %s/%s: недодано %d из %d байт", bid, index, sent, length)
            self.close_connection = True
            try:
                self.connection.shutdown(2)
            except Exception:
                pass

    def _stream_akniga_unknown_len(self, bid: str, index: int):
        """Запасной вариант: длина главы неизвестна → chunked без Range."""
        ak = getattr(self.server, "akniga", None)
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Accept-Ranges", "none")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        proc = ak.open_chapter_mp3(bid, index) if ak else None
        if not proc or not proc.stdout:
            self._send(503, b"akniga stream unavailable (ffmpeg?)", "text/plain")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                chunk = proc.stdout.read(32 * 1024)
                if not chunk:
                    break
                try:
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                    self._write_audio(chunk)
                    self.wfile.write(b"\r\n")
                except self._CONN_ERRORS:
                    break
            try:
                self.wfile.write(b"0\r\n\r\n")
            except self._CONN_ERRORS:
                pass
        except self._CONN_ERRORS:
            log.debug("akniga stream: client aborted %s/%s", bid, index)
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                pass


    def _stream_yandex_wave(self, preset_id: str):
        """Непрерывный поток волны отключён.

        Склейка треков в одном HTTP-ответе (как m3u) ломается при смене
        кодека FLAC↔MP3 mid-stream — Content-Type один, декодер ресивера
        не переключается. Слушайте треки по одному из списка «Моя волна».
        """
        msg = (
            b"yandex-wave continuous stream disabled: "
            b"FLAC/MP3 mix mid-stream breaks receivers. "
            b"Play individual tracks from My Wave list."
        )
        self._send(410, msg, "text/plain")

    def _yandex_started(self, track_id):
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"yandex:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("yandex", track_id, oid, "Яндекс")
            update_active_client(client_ip, "yandex", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("yandex", oid, client_ip=client_ip)
        except Exception:
            tree = getattr(self.server, "tree", None)
        # Если трек из «Моей волны» и близко к концу очереди — догрузить следующие
        try:
            if tree is not None and hasattr(tree, "on_yandex_track_playing"):
                tree.on_yandex_track_playing(track_id)
        except Exception as e:
            log.debug("wave ensure on stream: %s", e)

    def _stream_yandex(self, track_id: str):
        """Стрим Яндекс.Музыки с режимами chunked | buffered | auto.

        auto (по умолчанию): пытаемся скачать трек целиком за buffer_timeout сек
        и отдать с Content-Length + Range — так работают старые ресиверы
        (Yamaha RX-V777 и т.п.). Если не успели — fallback на chunked.
        buffered: всегда буферизуем (с таймаутом).
        chunked: сразу стримим без буфера.
        """
        ya: YandexMusicClient = self.server.yandex  # type: ignore
        requested = (self.headers.get("Range") or "").strip()
        if not re.fullmatch(r"bytes=(?:[0-9]{1,18}-[0-9]{0,18}|-[0-9]{1,18})", requested):
            requested = ""
        result = ya.open_stream(track_id, requested) if requested else ya.open_stream(track_id)
        if not result:
            self._send(503, b"stream unavailable", "text/plain")
            return
        resp, mime, content_length = result
        try:
            clen = int(content_length) if content_length else None
        except (TypeError, ValueError):
            clen = None

        # A renderer can probe the next track without playing it. Do not
        # advance history or the wave for a probe or failed upstream response.
        if resp.status_code == 416:
            resp.close()
            self.send_response(416)
            if resp.headers.get("Content-Range"):
                self.send_header("Content-Range", resp.headers["Content-Range"])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if resp.status_code == 206:
            cr = resp.headers.get("Content-Range", "")
            match = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", cr)
            if (not match or not requested or
                    self._parse_range(int(match[3])) != (int(match[1]), int(match[2]), True)):
                resp.close()
                self._send(502, b"invalid upstream range", "text/plain")
                return
            clen = int(match[2]) - int(match[1]) + 1
        if self.command == "HEAD":
            resp.close()
            self.send_response(resp.status_code)
            self.send_header("Content-Type", mime or "audio/mpeg")
            if clen is not None:
                self.send_header("Content-Length", str(clen))
            if resp.status_code == 206:
                self.send_header("Content-Range", cr)
            if clen:
                self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()
            return

        # Small DLNA format probes must not move the playback queue.
        probe = re.fullmatch(r"bytes=0-([0-9]+)", requested)
        if not (probe and int(probe[1]) <= 1023):
            self._yandex_started(track_id)
        mode = getattr(ya, "stream_mode", "auto") or "auto"
        mode = str(mode).lower().strip()
        timeout = float(getattr(ya, "buffer_timeout", 6.0) or 6.0)
        max_buf = 64 * 1024 * 1024  # 64 MB

        want_buffer = resp.status_code == 200 and mode in ("auto", "buffered")
        if clen and clen > max_buf:
            want_buffer = False

        if want_buffer:
            try:
                body = self._read_with_timeout(resp, timeout=timeout, max_bytes=max_buf)
                if body and (not clen or len(body) == clen):
                    self._serve_bytes_with_range(body, mime or "audio/mpeg")
                    return
                # body is None → timeout/fail, fall through to chunked (if auto)
                if mode == "buffered":
                    self._send(503, b"buffer timeout", "text/plain")
                    return
            except self._CONN_ERRORS:
                log.debug("yandex buffer: client aborted %s", track_id)
                return
            except Exception as e:
                log.warning("yandex buffer %s: %s", track_id, e)
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            # auto fallback: reopen stream for chunked delivery
            result = ya.open_stream(track_id)
            if not result:
                self._send(503, b"stream unavailable", "text/plain")
                return
            resp, mime, content_length = result
            try:
                clen = int(content_length) if content_length else None
            except (TypeError, ValueError):
                clen = None

        try:
            skip = 0
            partial = resp.status_code == 206
            if requested and clen and not partial:
                # The CDN ignored Range. Limit the response locally, even for
                # large FLAC tracks which do not fit in the Android buffer.
                bounds = self._parse_range(clen)
                if bounds is None:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{clen}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                skip, end, partial = bounds
                cr = f"bytes {skip}-{end}/{clen}"
                clen = end - skip + 1
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "bytes" if clen else "none")
            if partial:
                self.send_header("Content-Range", cr)
            if clen:
                self.send_header("Content-Length", str(clen))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            iterator = resp.iter_content(chunk_size=16 * 1024)
            if clen:
                remaining = clen
                for chunk in iterator:
                    if skip:
                        n = min(len(chunk), skip)
                        chunk = chunk[n:]
                        skip -= n
                    if not chunk:
                        continue
                    try:
                        part = chunk[:remaining]
                        self._write_audio(part)
                        remaining -= len(part)
                        if not remaining:
                            break
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("yandex stream: client aborted %s", track_id)
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _stream_kion(self, track_id: str):
        """Стрим КИОН.Музыки с режимами chunked | buffered | auto.

        auto (по умолчанию): пытаемся скачать трек целиком за buffer_timeout сек
        и отдать с Content-Length + Range — так работают старые ресиверы
        (Yamaha RX-V777 и т.п.). Если не успели — fallback на chunked.
        buffered: всегда буферизуем (с таймаутом).
        chunked: сразу стримим без буфера.
        """
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"kion:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("kion", track_id, oid, "КИОН")
            update_active_client(client_ip, "kion", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("kion", oid, client_ip=client_ip)
        except Exception:
            tree = getattr(self.server, "tree", None)
        # Если трек из «Моей волны» и близко к концу очереди — догрузить следующие
        try:
            if tree is not None and hasattr(tree, "on_kion_track_playing"):
                tree.on_kion_track_playing(track_id)
        except Exception as e:
            log.debug("wave ensure on stream: %s", e)

        ki: KionMusicClient = self.server.kion  # type: ignore
        result = ki.open_stream(track_id)
        if not result:
            self._send(503, b"stream unavailable", "text/plain")
            return
        resp, mime, content_length = result
        try:
            clen = int(content_length) if content_length else None
        except (TypeError, ValueError):
            clen = None

        mode = getattr(ki, "stream_mode", "auto") or "auto"
        mode = str(mode).lower().strip()
        timeout = float(getattr(ki, "buffer_timeout", 6.0) or 6.0)
        max_buf = 64 * 1024 * 1024  # 64 MB

        want_buffer = mode in ("auto", "buffered")
        if mode == "auto" and clen and clen > max_buf:
            want_buffer = False

        if want_buffer:
            try:
                body = self._read_with_timeout(resp, timeout=timeout, max_bytes=max_buf)
                if body is not None and len(body) > 0:
                    self._serve_bytes_with_range(body, mime or "audio/mpeg")
                    return
                # body is None → timeout/fail, fall through to chunked (if auto)
                if mode == "buffered":
                    self._send(503, b"buffer timeout", "text/plain")
                    return
            except self._CONN_ERRORS:
                log.debug("kion buffer: client aborted %s", track_id)
                return
            except Exception as e:
                log.warning("kion buffer %s: %s", track_id, e)
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            # auto fallback: reopen stream for chunked delivery
            result = ki.open_stream(track_id)
            if not result:
                self._send(503, b"stream unavailable", "text/plain")
                return
            resp, mime, content_length = result
            try:
                clen = int(content_length) if content_length else None
            except (TypeError, ValueError):
                clen = None

        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if clen:
                self.send_header("Content-Length", str(clen))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            iterator = resp.iter_content(chunk_size=16 * 1024)
            if clen:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("kion stream: client aborted %s", track_id)
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _stream_zvuk(self, track_id: str):
        """Стрим Звук с режимами chunked | buffered | auto (как Яндекс)."""
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"zvuk:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("zvuk", track_id, oid, "Звук")
            update_active_client(client_ip, "zvuk", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("zvuk", oid, client_ip=client_ip)
        except Exception:
            pass

        zv: ZvukClient = getattr(self.server, "zvuk", None)  # type: ignore
        if not zv:
            self._send(503, b"zvuk disabled", "text/plain")
            return
        result = zv.open_stream(track_id)
        if not result:
            self._send(503, b"stream unavailable", "text/plain")
            return
        resp, mime, content_length = result
        try:
            clen = int(content_length) if content_length else None
        except (TypeError, ValueError):
            clen = None

        mode = getattr(zv, "stream_mode", "auto") or "auto"
        mode = str(mode).lower().strip()
        timeout = float(getattr(zv, "buffer_timeout", 6.0) or 6.0)
        max_buf = 64 * 1024 * 1024

        want_buffer = mode in ("auto", "buffered")
        if mode == "auto" and clen and clen > max_buf:
            want_buffer = False

        if want_buffer:
            try:
                body = self._read_with_timeout(resp, timeout=timeout, max_bytes=max_buf)
                if body is not None and len(body) > 0:
                    self._serve_bytes_with_range(body, mime or "audio/mpeg")
                    return
                if mode == "buffered":
                    self._send(503, b"buffer timeout", "text/plain")
                    return
            except self._CONN_ERRORS:
                log.debug("zvuk buffer: client aborted %s", track_id)
                return
            except Exception as e:
                log.warning("zvuk buffer %s: %s", track_id, e)
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            result = zv.open_stream(track_id)
            if not result:
                self._send(503, b"stream unavailable", "text/plain")
                return
            resp, mime, content_length = result
            try:
                clen = int(content_length) if content_length else None
            except (TypeError, ValueError):
                clen = None

        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if clen:
                self.send_header("Content-Length", str(clen))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            iterator = resp.iter_content(chunk_size=16 * 1024)
            if clen:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("zvuk stream: client aborted %s", track_id)
        finally:
            try:
                resp.close()
            except Exception:
                pass


    def _read_with_timeout(self, resp, timeout: float = 6.0, max_bytes: int = 64 * 1024 * 1024):
        """Скачать ответ целиком за timeout секунд. None при таймауте/ошибке."""
        import time as _time
        deadline = _time.monotonic() + max(0.5, timeout)
        chunks: list = []
        total = 0
        try:
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total > max_bytes:
                    log.warning("buffer: exceeded max_bytes (%d)", max_bytes)
                    return None
                if _time.monotonic() > deadline:
                    log.debug("buffer: timeout after %.1fs (%d bytes)", timeout, total)
                    return None
            return b"".join(chunks) if chunks else b""
        except Exception as e:
            log.warning("buffer read: %s", e)
            return None

    def _stream_promodj(self, track_id: str):
        pdj: PromoDjClient = getattr(self.server, "promodj", None)  # type: ignore
        if not pdj or not pdj.enabled:
            self._send(503, b"promodj disabled", "text/plain")
            return
        result = pdj.open_stream(track_id)
        if not result:
            self._send(503, b"stream unavailable", "text/plain")
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"promodj:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("promodj", track_id, oid, "PromoDJ")
            update_active_client(client_ip, "promodj", title, track_id)
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("promodj", oid, client_ip=client_ip)
        except Exception:
            pass
        data, mime, content_length, is_resp = result

        # Буферизация с таймаутом (как Yandex/Zvuk): иначе на медленном CDN
        # ресивер «висит» на старте; длинные миксы > limit уходят в chunked.
        max_buf = int(getattr(pdj, "buffer_limit_bytes", 64 * 1024 * 1024) or (64 * 1024 * 1024))
        timeout = float(getattr(pdj, "buffer_timeout", 6.0) or 6.0)
        mode = (getattr(pdj, "stream_mode", "auto") or "auto").lower()

        do_buffer = (
            is_resp
            and mode != "chunked"
            and content_length
            and content_length <= max_buf
        )
        if do_buffer or (is_resp and mode == "buffered" and content_length and content_length <= max_buf):
            try:
                body = self._read_with_timeout(data, timeout=timeout, max_bytes=max_buf)
                if body:
                    self._serve_bytes_with_range(body, mime or "audio/mpeg")
                    return
                # таймаут / слишком большой — fallback на chunked ниже
                log.debug("promodj buffer miss %s, fallback chunked", track_id)
            except Exception as e:
                log.warning("promodj buffer %s: %s", track_id, e)
            # не return — продолжаем chunked; resp ещё жив если timeout вернул None
            # но после частичного чтения resp может быть в плохом состоянии — переоткроем
            try:
                data.close()
            except Exception:
                pass
            result2 = pdj.open_stream(track_id)
            if not result2:
                self._send(503, b"stream unavailable", "text/plain")
                return
            data, mime, content_length, is_resp = result2

        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if content_length:
                self.send_header("Content-Length", str(content_length))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if is_resp:
                iterator = data.iter_content(chunk_size=16 * 1024)
            else:
                iterator = data
            if content_length:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(b"%x\r\n" % len(chunk))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except (BrokenPipeError, ConnectionResetError):
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except Exception:
                    pass
        except Exception as e:
            log.warning("promodj stream write: %s", e)
        finally:
            try:
                if is_resp:
                    data.close()
            except Exception:
                pass

    def _stream_zaycev(self, track_id: str):
        """Zaycev.net: ссылка на mp3 берётся через track/play/{hash} при каждом play."""
        zy: ZaycevClient = getattr(self.server, "zaycev", None)  # type: ignore
        if not zy or not zy.enabled:
            self._send(503, b"zaycev disabled", "text/plain")
            return
        result = zy.open_stream(track_id)
        if not result:
            self._send(503, b"stream unavailable", "text/plain")
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            oid = f"zaycev:tr:{track_id}"
            tree = getattr(self.server, "tree", None)
            title = self._resolve_active_title("zaycev", track_id, oid, "Zaycev")
            update_active_client(client_ip, "zaycev", title, track_id)
            # возобновляемый «Текущий плейлист»: запоминаем подборку и позицию
            if tree and hasattr(tree, "advance_current"):
                tree.advance_current("zaycev", oid, client_ip=client_ip)
        except Exception:
            pass
        data, mime, content_length, is_resp = result

        # Буфер с таймаутом (как Yandex/Zvuk/PromoDJ): с Content-Length и Range
        # работает перемотка, а медленный CDN не «вешает» ресивер на старте.
        max_buf = int(getattr(zy, "buffer_limit_bytes", 64 * 1024 * 1024) or (64 * 1024 * 1024))
        timeout = float(getattr(zy, "buffer_timeout", 6.0) or 6.0)
        mode = (getattr(zy, "stream_mode", "auto") or "auto").lower()

        do_buffer = (
            is_resp
            and mode != "chunked"
            and content_length
            and content_length <= max_buf
        )
        if do_buffer:
            try:
                body = self._read_with_timeout(data, timeout=timeout, max_bytes=max_buf)
                if body:
                    self._serve_bytes_with_range(body, mime or "audio/mpeg")
                    return
                log.debug("zaycev buffer miss %s, fallback chunked", track_id)
            except self._CONN_ERRORS:
                log.debug("zaycev buffer: client aborted %s", track_id)
                return
            except Exception as e:
                log.warning("zaycev buffer %s: %s", track_id, e)
            # после частичного чтения соединение «грязное» — открываем заново
            try:
                data.close()
            except Exception:
                pass
            result2 = zy.open_stream(track_id)
            if not result2:
                self._send(503, b"stream unavailable", "text/plain")
                return
            data, mime, content_length, is_resp = result2

        try:
            self.send_response(200)
            self.send_header("Content-Type", mime or "audio/mpeg")
            self.send_header("Connection", "close")
            self.send_header("Accept-Ranges", "none")
            if content_length:
                self.send_header("Content-Length", str(content_length))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            iterator = data.iter_content(chunk_size=16 * 1024)
            if content_length:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self._write_audio(chunk)
                    except self._CONN_ERRORS:
                        break
            else:
                for chunk in iterator:
                    if not chunk:
                        continue
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self._write_audio(chunk)
                        self.wfile.write(b"\r\n")
                    except self._CONN_ERRORS:
                        break
                try:
                    self.wfile.write(b"0\r\n\r\n")
                except self._CONN_ERRORS:
                    pass
        except self._CONN_ERRORS:
            log.debug("zaycev stream: client aborted %s", track_id)
        except Exception as e:
            log.warning("zaycev stream write: %s", e)
        finally:
            try:
                data.close()
            except Exception:
                pass

    def _stream_net(self, sid: str, enc_path: str):
        """Стрим аудио с сетевого хранилища (WebDAV/FTP) без буферизации на диск/в RAM.

        Без Range → 200 + Content-Length (как для USB — совместимо со старыми Yamaha),
        с Range → 206 (перемотка), Range пробрасывается в WebDAV / REST в FTP.
        """
        import posixpath
        from .files_lib import AUDIO_EXT, mime_for
        from .netstorage import NetStorageError, norm_rel

        mgr = getattr(self.server, "netstorage", None)
        st = mgr.get(sid) if mgr else None
        if st is None:
            self._send(404, b"storage not found", "text/plain")
            return
        try:
            rel = norm_rel(unquote(enc_path))
        except NetStorageError:
            self._send(400, b"bad path", "text/plain")
            return
        # отдаём только аудио — как и в листинге (наружу не торчит остальное содержимое NAS)
        if not rel or posixpath.splitext(rel)[1].lower() not in AUDIO_EXT:
            self._send(403, b"forbidden", "text/plain")
            return

        mime = mime_for(rel)
        _tc = _transcode.get()
        _ip = self.client_address[0] if self.client_address else ""
        _key = f"{sid}/{rel}"
        _tmp = ""
        if _tc.net_wanted(_ip, rel) and _key not in _tc._net_codec:
            # m4a / mp4 / ogg / wma: что внутри, видно только в самом файле — качаем его во временный
            # (дальше ffmpeg читает его с диска, поэтому работают и файлы с индексом в конце)
            try:
                _sz = st.size_of(rel)
            except Exception:                               # noqa: BLE001
                _sz = None
            _tmp = _tc.net_file(_key, lambda: st.open_read(rel, 0, None), _sz)
        _kind = self._tc_force or _tc.decide_net(_ip, rel, _key)
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            title = rel.rsplit("/", 1)[-1] if rel else "?"
            update_active_client(
                client_ip, "net", f"{st.name}: {title}", track_id=f"{sid}/{rel}",
            )
        except Exception:
            pass
        if _kind and _tc.ffmpeg:
            if _tc.net_needs_file(rel):
                _tmp = _tmp or _tc.net_file(_key, lambda: st.open_read(rel, 0, None))
                _opener = (lambda: _tc.open(_tmp, _kind)) if _tmp else (lambda: None)
            else:
                # без Range и размера: исходник читается подряд и уходит в ffmpeg (stdin)
                def _opener():
                    try:
                        return _tc.open_from_reader(st.open_read(rel, 0, None), _kind)
                    except Exception as e:                  # noqa: BLE001
                        log.warning("net stream %s/%s: %s", st.name, rel, e)
                        return None
            if self._serve_transcoded(_opener, _kind, f"{st.name}/{rel}", client_ip):
                return
        try:
            size = st.size_of(rel)
        except Exception as e:
            log.warning("net stream %s/%s: size: %s", st.name, rel, e)
            size = None

        start, end, partial = 0, None, False
        if size is not None and size > 0:
            rng = self._parse_range(size) if st.honor_range else (0, size - 1, False)
            if rng is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            start, end_i, partial = rng
            end = end_i if partial else None
            length = end_i - start + 1
        else:
            length = size  # 0 или None (длина неизвестна → без Content-Length)

        if self.command == "HEAD":
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mime)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes" if (size and st.honor_range) else "none")
            self.send_header("Connection", "close")
            self.end_headers()
            return

        try:
            reader = st.open_read(rel, start, end)
        except NetStorageError as e:
            log.warning("net stream %s/%s: %s", st.name, rel, e)
            self._send(502, str(e).encode("utf-8", "replace"), "text/plain; charset=utf-8")
            return
        except Exception as e:
            log.warning("net stream %s/%s: %s", st.name, rel, e)
            self._send(502, b"storage error", "text/plain")
            return

        log.info("net stream «%s»: %s%s", st.name, rel, f" (from {start})" if start else "")
        try:
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mime)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes" if (size and st.honor_range) else "none")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                chunk = reader.read(64 * 1024)
                if not chunk:
                    break
                self._write_audio(chunk)
        except self._CONN_ERRORS:
            log.debug("net stream: client aborted")
        except Exception as e:
            log.warning("net stream %s/%s: %s", st.name, rel, e)
        finally:
            reader.close()

    def _resolve_local_file(self, encoded: str):
        """/stream/file/<…> и /stream/local/<…> → Path существующего разрешённого файла (или None)."""
        from urllib.parse import unquote as _uq
        files = getattr(self.server, "files", None)
        raw = _uq(encoded)
        path = None
        if files:
            path = files.resolve_file(encoded) or files.resolve_file(raw)
        if path is None:
            from pathlib import Path
            p = Path(raw)
            if p.is_file() and (str(p).startswith("/tmp/mnt/") or str(p).startswith("/opt/")):
                path = p
        return path

    def _stream_local_path(self, encoded: str):
        from .files_lib import mime_for
        files = getattr(self.server, "files", None)
        path = self._resolve_local_file(encoded)
        if not path or not path.is_file():
            self._send(404, b"file not found", "text/plain")
            return
        try:
            client_ip = self.client_address[0] if self.client_address else ""
            title = path.name
            # USB vs прочий локальный файл
            svc = "usb"
            try:
                if files and files._allowed_path(path):
                    svc = "usb"
                else:
                    svc = "local"
            except Exception:
                svc = "local"
            # обложка через реестр covers (короткий id)
            cover = ""
            try:
                cov_svc = getattr(self.server, "covers", None)
                if cov_svc is not None and hasattr(cov_svc, "register_file_path"):
                    fid = cov_svc.register_file_path(str(path))
                    if fid:
                        cover = f"/cover/file/{fid}"
            except Exception:
                cover = ""
            update_active_client(
                client_ip, svc, title, track_id=str(path.name),
                cover=cover, path=str(path),
            )
            _kind = self._tc_force or _transcode.get().decide(client_ip, path.name, str(path))
            if _kind and self._serve_transcoded(
                    lambda: _transcode.get().open(str(path), _kind), _kind, path.name, client_ip):
                return
            size = path.stat().st_size
            mime = mime_for(str(path))

            # USB/local library: preserve the older Yamaha-compatible streaming
            # behavior (full sequential response; do not honor Range requests).
            # Keep Range support for other local streams such as downloaded/API media.
            is_usb = False
            if files:
                try:
                    is_usb = files._allowed_path(path)
                except Exception:
                    roots = getattr(files, "roots", [])
                    try:
                        resolved = path.resolve()
                        is_usb = any(resolved == root.resolve() or root.resolve() in resolved.parents
                                     for root in roots)
                    except Exception:
                        is_usb = False
            if is_usb and not self.path.startswith("/stream/bridge/"):
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command == "HEAD":
                    return
                sent = 0
                try:
                    with open(path, "rb") as f:
                        while True:
                            chunk = f.read(64 * 1024)
                            if not chunk:
                                break
                            self._write_audio(chunk)
                            sent += len(chunk)
                finally:
                    # сколько реально отдано: по этому видно, докуда дослушал (пауза/стоп не накручивают время)
                    try:
                        from . import stats as _stats
                        _st = _stats.get_stats()
                        if _st is not None and client_ip:
                            _st.progress(client_ip, sent, size)
                    except Exception:
                        pass
                return

            rng = self._parse_range(size)
            if rng is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            start, end, partial = rng
            length = end - start + 1
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self._write_audio(chunk)
                    remaining -= len(chunk)
        except self._CONN_ERRORS:
            log.debug("local stream: client aborted")
        except Exception as e:
            log.warning("local stream: %s", e)

    # ---------- SOAP ---------------------------------------------------

    def _soap_response(self, action: str, body_inner: str, service: str = "ContentDirectory"):
        xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:{action}Response xmlns:u="urn:schemas-upnp-org:service:{service}:1">'
            f"{body_inner}"
            f"</u:{action}Response>"
            "</s:Body></s:Envelope>"
        )
        self._send_soap_result(action, 200, xml.encode("utf-8"), 'text/xml; charset="utf-8"')

    def _send_soap_result(self, action, code, data, content_type):
        # Catch disconnects only at the HTTP write boundary. A failed
        # upstream request in tree.browse must still produce a real error.
        self.close_connection = True
        started = getattr(self, "_soap_started", time.monotonic())
        prepared = time.monotonic()
        result = str(code)
        try:
            self._send(code, data, content_type)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError) as exc:
            result = type(exc).__name__
        except OSError:
            # Headers may already be on the wire. Never send a second response.
            result = "write-error"
            log.exception("DLNA SOAP %s: ошибка записи ответа", action)
        finally:
            trace_log.debug("[%s] SOAP %s result=%s prepare=%.0fms write=%.0fms",
                            self.client_address[0] if self.client_address else "?", action, result,
                            (prepared - started) * 1000, (time.monotonic() - prepared) * 1000)

    def _content_directory(self, soap_action: str, body: str):
        action = soap_action.split("#")[-1] if "#" in soap_action else soap_action
        tree: ContentTree = self.server.tree  # type: ignore

        try:
            if action == "Browse":
                object_id = _xml_arg(body, "ObjectID") or "0"
                object_id = _SHORT_IDS.get(object_id, object_id)
                flag = _xml_arg(body, "BrowseFlag") or "BrowseDirectChildren"
                start = int(_xml_arg(body, "StartingIndex") or "0")
                count = int(_xml_arg(body, "RequestedCount") or "50")
                client_ip = self.client_address[0] if self.client_address else ""
                if hasattr(tree, "set_request_client"):
                    tree.set_request_client(client_ip)
                if client_ip and (object_id == "radio" or object_id.startswith("radio:")):
                    RADIO_LIST_BROWSED[client_ip] = time.time()
                if flag == "BrowseMetadata":
                    # Слот Flow — item с реальным названием (не container «Flow»)
                    if object_id.startswith("file:"):
                        rel = object_id.split(":", 1)[1]
                        f = tree.files.resolve_file(rel) if tree.files else None
                        didl = tree._empty_didl()
                        n = total = 0
                        if f:
                            from .files_lib import mime_for
                            from urllib.parse import quote
                            parent = "files:" + quote(str(f.parent), safe="")
                            if len(tree.files.roots) == 1 and f.parent == tree.files.roots[0]:
                                parent = "files"
                            item = tree._item(object_id, parent, f.name, tree.base_url+"/stream/file/"+rel, mime=mime_for(f.name))
                            didl = self._transcode_didl(didl.replace("</DIDL-Lite>", item+"</DIDL-Lite>"))
                            n = total = 1
                    elif object_id.startswith("deezer:flowslot:"):
                        # deezer:flowslot:<cfg>:<index>
                        parts = object_id.split(":")
                        cfg_key = parts[2] if len(parts) > 2 else "default"
                        try:
                            idx = int(parts[3]) if len(parts) > 3 else 0
                        except ValueError:
                            idx = 0
                        config_id = "" if cfg_key == "default" else cfg_key
                        tr = None
                        try:
                            dz = getattr(tree, "deezer", None)
                            if dz and hasattr(dz, "ensure_flow_index"):
                                tr = dz.ensure_flow_index(config_id, idx)
                        except Exception as e:
                            log.warning("flowslot metadata %s: %s", object_id, e)
                        if tr is not None:
                            artist = (tr.artist or "").strip()
                            name = (tr.title or "").strip()
                            if artist and name:
                                title = f"{artist} — {name}"
                            else:
                                title = name or artist or f"Flow · {idx + 1}"
                            album = (tr.album or "").strip()
                            duration = int(tr.duration or 0)
                        else:
                            title = f"Flow · {idx + 1}"
                            artist, album, duration = "", "", 0
                        host = self.headers.get("Host") or "127.0.0.1"
                        url = f"http://{host}/stream/deezer_flow/{cfg_key}/{idx}"
                        art = ""
                        if tr is not None and getattr(tr, "id", None):
                            art = f"http://{host}/cover/deezer/{tr.id}.jpg"
                        h, rem = divmod(max(duration, 0), 3600)
                        mm, ss = divmod(rem, 60)
                        dur_s = f"{h}:{mm:02d}:{ss:02d}"
                        art_xml = (
                            f"<upnp:albumArtURI>{escape(art)}</upnp:albumArtURI>"
                            if art else ""
                        )
                        didl = (
                            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                            'xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">'
                            f'<item id="{escape(object_id)}" parentID="deezer:flowcfg:{escape(cfg_key)}" restricted="1">'
                            f"<dc:title>{escape(title)}</dc:title>"
                            f"<upnp:artist>{escape(artist)}</upnp:artist>"
                            f"<upnp:album>{escape(album)}</upnp:album>"
                            f"<dc:creator>{escape(artist)}</dc:creator>"
                            f"<upnp:class>object.item.audioItem.musicTrack</upnp:class>"
                            f"{art_xml}"
                            f'<res protocolInfo="http-get:*:audio/flac:*" duration="{dur_s}">'
                            f"{escape(url)}</res>"
                            "</item></DIDL-Lite>"
                        )
                        n, total = 1, 1
                    else:
                        # Нормальный container + childCount (Onkyo/dLeyna смотрят на это)
                        title = object_id
                        child_count = 0
                        try:
                            if object_id.startswith("yandex:wave:"):
                                title = "Моя волна"
                                ya = getattr(tree, "yandex", None)
                                if ya and hasattr(ya, "_wave_cache"):
                                    pid = object_id[len("yandex:wave:"):] or "default"
                                    ch = (ya._wave_cache.get(pid) or {}).get("tracks") or []
                                    child_count = len(ch) or 1
                            elif object_id.startswith("savecur:"):
                                title = getattr(tree, "SAVECUR_TITLE", "Сохранить, чтобы продолжить")
                                child_count = 1
                            elif object_id.startswith("deezer:flowcfg:"):
                                tail = object_id.split(":")[-1] or "Flow"
                                title = "Flow" if tail in ("default", "flowcfg") else tail
                                child_count = 100
                            else:
                                kids = tree._children(object_id) if hasattr(tree, "_children") else []
                                child_count = len(kids)
                                if ":" in object_id:
                                    title = object_id.rsplit(":", 1)[-1][:40]
                        except Exception:
                            child_count = 1
                        didl = (
                            '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                            f'<container id="{escape(object_id)}" parentID="0" restricted="1" '
                            f'childCount="{int(child_count)}">'
                            f"<dc:title>{escape(title)}</dc:title>"
                            "<upnp:class>object.container.album.musicAlbum</upnp:class>"
                            "</container></DIDL-Lite>"
                        )
                        n, total = 1, 1
                else:
                    didl, n, total = tree.browse(object_id, start, count)
                    didl = self._transcode_didl(self._reconcile(tree, didl))
                try:
                    upd = int(getattr(tree, "system_update_id", 1) or 1)
                except Exception:
                    upd = 1
                trace_log.debug(
                    "[%s] <- Browse oid=%s flag=%s n=%d total=%d",
                    self.client_address[0] if self.client_address else "?",
                    _human(object_id), flag, n, total,
                )
                inner = (
                    f"<Result>{escape(_shorten_ids(_bridge_didl(_translit.translit_didl(didl), self.headers.get('User-Agent', ''))))}</Result>"
                    f"<NumberReturned>{n}</NumberReturned>"
                    f"<TotalMatches>{total}</TotalMatches>"
                    f"<UpdateID>{upd}</UpdateID>"
                )
                self._soap_response("Browse", inner)
                return

            if action == "Search":
                container_id = _xml_arg(body, "ContainerID") or "0"
                container_id = _SHORT_IDS.get(container_id, container_id)
                criteria = _xml_arg(body, "SearchCriteria") or ""
                start = int(_xml_arg(body, "StartingIndex") or "0")
                count = int(_xml_arg(body, "RequestedCount") or "50")
                client_ip = self.client_address[0] if self.client_address else ""
                if hasattr(tree, "set_request_client"):
                    tree.set_request_client(client_ip)

                query = _extract_search_query(criteria)
                log.info(
                    "UPnP Search: container=%r criteria=%r query=%r",
                    container_id, criteria[:200], query,
                )

                if not query:
                    empty = (
                        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"/>'
                    )
                    inner = (
                        f"<Result>{escape(empty)}</Result>"
                        "<NumberReturned>0</NumberReturned>"
                        "<TotalMatches>0</TotalMatches>"
                        "<UpdateID>1</UpdateID>"
                    )
                    self._soap_response("Search", inner)
                    return

                didl, n, total = tree.search(container_id, query, start, count)
                didl = self._transcode_didl(self._reconcile(tree, didl))
                trace_log.debug(
                    "[%s] <- Search cid=%s q=%r n=%d total=%d",
                    self.client_address[0] if self.client_address else "?",
                    container_id, query, n, total,
                )
                inner = (
                    f"<Result>{escape(_shorten_ids(_bridge_didl(_translit.translit_didl(didl), self.headers.get('User-Agent', ''))))}</Result>"
                    f"<NumberReturned>{n}</NumberReturned>"
                    f"<TotalMatches>{total}</TotalMatches>"
                    "<UpdateID>1</UpdateID>"
                )
                self._soap_response("Search", inner)
                return

            if action == "GetSearchCapabilities":
                caps = "dc:title,upnp:artist,upnp:album,upnp:class"
                self._soap_response(
                    "GetSearchCapabilities",
                    f"<SearchCaps>{escape(caps)}</SearchCaps>",
                )
                return
            if action == "GetSortCapabilities":
                self._soap_response("GetSortCapabilities", "<SortCaps></SortCaps>")
                return
            if action == "GetSortExtensionCapabilities":
                self._soap_response(
                    "GetSortExtensionCapabilities",
                    "<SortExtensionCaps></SortExtensionCaps>",
                )
                return
            if action == "GetFeatureList":
                self._soap_response("GetFeatureList", "<FeatureList></FeatureList>")
                return
            if action == "GetSystemUpdateID":
                try:
                    upd = int(getattr(tree, "system_update_id", 1) or 1)
                except Exception:
                    upd = 1
                self._soap_response("GetSystemUpdateID", f"<Id>{upd}</Id>")
                return

            log.warning("unsupported CD action: %s", action)
            self._soap_response(action or "Browse", "")
        except Exception:
            log.exception("ContentDirectory error")
            self._send_soap_result(action, 500, b"error", "text/plain")

    def _connection_manager(self, soap_action: str):
        action = soap_action.split("#")[-1] if "#" in soap_action else soap_action
        if action == "GetProtocolInfo":
            inner = (
                "<Source>http-get:*:audio/mpeg:*,http-get:*:audio/flac:*,"
                "http-get:*:audio/x-mpegurl:*</Source>"
                "<Sink></Sink>"
            )
            self._soap_response("GetProtocolInfo", inner, service="ConnectionManager")
            return
        if action == "GetCurrentConnectionIDs":
            self._soap_response(
                "GetCurrentConnectionIDs",
                "<ConnectionIDs>0</ConnectionIDs>",
                service="ConnectionManager",
            )
            return
        if action == "GetCurrentConnectionInfo":
            inner = (
                "<RcsID>-1</RcsID><AVTransportID>-1</AVTransportID>"
                "<ProtocolInfo></ProtocolInfo><PeerConnectionManager></PeerConnectionManager>"
                "<PeerConnectionID>-1</PeerConnectionID><Direction>Output</Direction>"
                "<Status>OK</Status>"
            )
            self._soap_response(
                "GetCurrentConnectionInfo", inner, service="ConnectionManager"
            )
            return
        self._soap_response(action or "GetProtocolInfo", "", service="ConnectionManager")


def build_description_xml(
    friendly_name: str,
    uuid: str,
    base_url: str,
) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"
      xmlns:dlna="urn:schemas-dlna-org:device-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
    <friendlyName>{escape(friendly_name)}</friendlyName>
    <manufacturer>DLNA-emu</manufacturer>
    <manufacturerURL>https://github.com/local/dlna-emu</manufacturerURL>
    <modelDescription>Radio + Deezer virtual media server</modelDescription>
    <modelName>DLNA-emu</modelName>
    <modelNumber>1</modelNumber>
    <serialNumber>1</serialNumber>
    <UDN>uuid:{uuid}</UDN>
    <dlna:X_DLNADOC xmlns:dlna="urn:schemas-dlna-org:device-1-0">DMS-1.50</dlna:X_DLNADOC>
    <serviceList>
      <service>
        <serviceType>urn:schemas-upnp-org:service:ContentDirectory:1</serviceType>
        <serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
        <SCPDURL>/ContentDirectory.xml</SCPDURL>
        <controlURL>/upnp/control/ContentDirectory</controlURL>
        <eventSubURL>/upnp/event/ContentDirectory</eventSubURL>
      </service>
      <service>
        <serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>
        <serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
        <SCPDURL>/ConnectionManager.xml</SCPDURL>
        <controlURL>/upnp/control/ConnectionManager</controlURL>
        <eventSubURL>/upnp/event/ConnectionManager</eventSubURL>
      </service>
    </serviceList>
  </device>
</root>
"""


CONTENT_DIRECTORY_SCPD = """<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <actionList>
    <action><name>Browse</name>
      <argumentList>
        <argument><name>ObjectID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ObjectID</relatedStateVariable></argument>
        <argument><name>BrowseFlag</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_BrowseFlag</relatedStateVariable></argument>
        <argument><name>Filter</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Filter</relatedStateVariable></argument>
        <argument><name>StartingIndex</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Index</relatedStateVariable></argument>
        <argument><name>RequestedCount</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>SortCriteria</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_SortCriteria</relatedStateVariable></argument>
        <argument><name>Result</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Result</relatedStateVariable></argument>
        <argument><name>NumberReturned</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>TotalMatches</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>UpdateID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_UpdateID</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>Search</name>
      <argumentList>
        <argument><name>ContainerID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ObjectID</relatedStateVariable></argument>
        <argument><name>SearchCriteria</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_SearchCriteria</relatedStateVariable></argument>
        <argument><name>Filter</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Filter</relatedStateVariable></argument>
        <argument><name>StartingIndex</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Index</relatedStateVariable></argument>
        <argument><name>RequestedCount</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>SortCriteria</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_SortCriteria</relatedStateVariable></argument>
        <argument><name>Result</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Result</relatedStateVariable></argument>
        <argument><name>NumberReturned</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>TotalMatches</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
        <argument><name>UpdateID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_UpdateID</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>GetSearchCapabilities</name>
      <argumentList>
        <argument><name>SearchCaps</name><direction>out</direction><relatedStateVariable>SearchCapabilities</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>GetSortCapabilities</name>
      <argumentList>
        <argument><name>SortCaps</name><direction>out</direction><relatedStateVariable>SortCapabilities</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>GetSystemUpdateID</name>
      <argumentList>
        <argument><name>Id</name><direction>out</direction><relatedStateVariable>SystemUpdateID</relatedStateVariable></argument>
      </argumentList>
    </action>
  </actionList>
  <serviceStateTable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_ObjectID</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_Result</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_SearchCriteria</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_BrowseFlag</name><dataType>string</dataType><allowedValueList><allowedValue>BrowseMetadata</allowedValue><allowedValue>BrowseDirectChildren</allowedValue></allowedValueList></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_Filter</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_SortCriteria</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_Index</name><dataType>ui4</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_Count</name><dataType>ui4</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_UpdateID</name><dataType>ui4</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>SearchCapabilities</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>SortCapabilities</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="yes"><name>SystemUpdateID</name><dataType>ui4</dataType></stateVariable>
  </serviceStateTable>
</scpd>
"""

CONNECTION_MANAGER_SCPD = """<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <actionList>
    <action><name>GetProtocolInfo</name>
      <argumentList>
        <argument><name>Source</name><direction>out</direction><relatedStateVariable>SourceProtocolInfo</relatedStateVariable></argument>
        <argument><name>Sink</name><direction>out</direction><relatedStateVariable>SinkProtocolInfo</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>GetCurrentConnectionIDs</name>
      <argumentList>
        <argument><name>ConnectionIDs</name><direction>out</direction><relatedStateVariable>CurrentConnectionIDs</relatedStateVariable></argument>
      </argumentList>
    </action>
    <action><name>GetCurrentConnectionInfo</name>
      <argumentList>
        <argument><name>ConnectionID</name><direction>in</direction><relatedStateVariable>A_ARG_TYPE_ConnectionID</relatedStateVariable></argument>
        <argument><name>RcsID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_RcsID</relatedStateVariable></argument>
        <argument><name>AVTransportID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_AVTransportID</relatedStateVariable></argument>
        <argument><name>ProtocolInfo</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ProtocolInfo</relatedStateVariable></argument>
        <argument><name>PeerConnectionManager</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionManager</relatedStateVariable></argument>
        <argument><name>PeerConnectionID</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionID</relatedStateVariable></argument>
        <argument><name>Direction</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_Direction</relatedStateVariable></argument>
        <argument><name>Status</name><direction>out</direction><relatedStateVariable>A_ARG_TYPE_ConnectionStatus</relatedStateVariable></argument>
      </argumentList>
    </action>
  </actionList>
  <serviceStateTable>
    <stateVariable sendEvents="no"><name>SourceProtocolInfo</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>SinkProtocolInfo</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>CurrentConnectionIDs</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionStatus</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionManager</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_Direction</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_ProtocolInfo</name><dataType>string</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_ConnectionID</name><dataType>i4</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_AVTransportID</name><dataType>i4</dataType></stateVariable>
    <stateVariable sendEvents="no"><name>A_ARG_TYPE_RcsID</name><dataType>i4</dataType></stateVariable>
  </serviceStateTable>
</scpd>
"""


def run_server(cfg: dict, config_path: str = "config.yaml") -> None:
    server_cfg = cfg.get("server") or {}
    radio_cfg = cfg.get("radio") or {}
    deezer_cfg = cfg.get("deezer") or {}
    dm_cfg = cfg.get("drivemusic") or {}
    ak_cfg = cfg.get("akniga") or {}
    ya_cfg = cfg.get("yandex") or {}
    pdj_cfg = cfg.get("promodj") or {}
    zy_cfg = cfg.get("zaycev") or {}
    web_cfg = cfg.get("web") or {}
    files_cfg = cfg.get("files") or {}
    trace_cfg = cfg.get("trace") or {}

    # trace-флаги применяем к модульному словарю, чтобы изменения из webui
    # работали на лету.
    _t_on = trace_cfg.get("enabled", True)
    if isinstance(_t_on, str):
        _t_on = _t_on.lower() in ("1", "true", "yes", "on")
    _t_cov = trace_cfg.get("covers", False)
    if isinstance(_t_cov, str):
        _t_cov = _t_cov.lower() in ("1", "true", "yes", "on")
    _TRACE_CFG["enabled"] = bool(_t_on)
    _TRACE_CFG["covers"] = bool(_t_cov)

    name = server_cfg.get("name") or "DLNA-emu"
    host = server_cfg.get("host") or "0.0.0.0"
    port = int(server_cfg.get("port") or 8200)
    web_port = int(web_cfg.get("port") or 8088)
    web_enabled = web_cfg.get("enabled", True)
    if isinstance(web_enabled, str):
        web_enabled = web_enabled.lower() in ("1", "true", "yes", "on")

    announce_ip = detect_lan_ip(server_cfg.get("announce_ip"))
    base_url = f"http://{announce_ip}:{port}"

    device_uuid = str(uuid_lib.uuid5(uuid_lib.NAMESPACE_DNS, f"dlna-emu-{name}-{announce_ip}"))

    radio = RadioLibrary(
        radio_cfg.get("folder") or "",
        reload_on_browse=bool(radio_cfg.get("reload_on_browse", True)),
        proxy_retries=radio_cfg.get("proxy_retries", 5),
    )
    # «Ваше популярное радио»: статистика прослушивания лежит рядом с config.yaml
    try:
        from .radio_popular import RadioPopular
        radio.popular = RadioPopular(
            os.path.join(os.path.dirname(os.path.abspath(config_path)) or ".", "radio_popular.json"),
            min_minutes=radio_cfg.get("popular_min_minutes", 15),
            keep_days=radio_cfg.get("popular_keep_days", 30),
        )
        _pe = radio_cfg.get("popular_enabled")
        if isinstance(_pe, str):
            _pe = _pe.lower() in ("1", "true", "yes", "on")
        # галка из config.yaml; фактически работает только вместе с проксированием радио
        radio.popular_enabled = True if _pe is None else bool(_pe)
    except Exception as e:
        log.warning("radio popular: %s", e)
    # «vTuner (недавние)»: станции, запущенные на ресивере из веб-интерфейса (рядом с config.yaml)
    try:
        radio.load_vtuner_recent(
            os.path.join(os.path.dirname(os.path.abspath(config_path)) or ".", "vtuner_recent.json"))
    except Exception as e:
        log.warning("radio vtuner recent: %s", e)
    from .accounts import AccountPool
    _cfg_dir = os.path.dirname(os.path.abspath(config_path)) or "."
    _dz_unavail = deezer_cfg.get("unavailable_path") or os.path.join(_cfg_dir, "deezer_unavailable.txt")
    _dz_ttl = int(deezer_cfg.get("unavailable_ttl_sec") or 7 * 24 * 3600)
    from .deezer_cdn import get_cdn_health
    get_cdn_health().configure(
        block_days=deezer_cfg.get("cdn_block_days", 3),
        fail_threshold=deezer_cfg.get("cdn_fail_threshold", 3),
        fail_window_min=deezer_cfg.get("cdn_fail_window_min", 10),
        stall_sec=deezer_cfg.get("cdn_stall_sec", 0.5),
        path=deezer_cfg.get("cdn_blocked_path") or os.path.join(_cfg_dir, "deezer_cdn_blocked.json"),
    )
    deezer = AccountPool("deezer", lambda tok: DeezerClient(
        arl=tok,
        quality=deezer_cfg.get("quality") or "auto",
        cache_sec=int(deezer_cfg.get("cache_sec") or 300),
        unavailable_path=_dz_unavail,
        unavailable_ttl_sec=_dz_ttl,
    ), deezer_cfg.get("arl"))
    deezer.login_all()

    dm_enabled = dm_cfg.get("enabled", True)
    if isinstance(dm_enabled, str):
        dm_enabled = dm_enabled.lower() in ("1", "true", "yes", "on")
    drivemusic = DriveMusicClient(
        cache_sec=int(dm_cfg.get("cache_sec") or 300),
        base_url=dm_cfg.get("base_url") or "https://ru.drivemusic.me",
        enabled=bool(dm_enabled),
    )

    _transcode.configure(cfg)       # кодирование на лету (FLAC / MP3) для ресиверов
    ak_enabled = ak_cfg.get("enabled", True)
    if isinstance(ak_enabled, str):
        ak_enabled = ak_enabled.lower() in ("1", "true", "yes", "on")
    akniga = AknigaClient(
        cache_sec=int(ak_cfg.get("cache_sec") or 600),
        enabled=bool(ak_enabled),
        ffmpeg=_transcode.configured_ffmpeg(cfg),   # Настройки → Сервер (старый akniga.ffmpeg — запасной)
        chapter_kbps=int(ak_cfg.get("chapter_kbps") or 128),
        section_books_per_chunk=int(ak_cfg.get("section_books_per_chunk") or 500),
    )

    yandex = AccountPool("yandex", lambda tok: YandexMusicClient(
        token=tok,
        quality=ya_cfg.get("quality") or "mp3_320",
        cache_sec=int(ya_cfg.get("cache_sec") or 300),
        stream_mode=ya_cfg.get("stream_mode") or "auto",
        buffer_timeout=float(ya_cfg.get("buffer_timeout") or 6.0),
    ), ya_cfg.get("token"))
    yandex.login_all()

    zv_cfg = cfg.get("zvuk") or {}
    zvuk = AccountPool("zvuk", lambda tok: ZvukClient(
        token=tok,
        quality=zv_cfg.get("quality") or "high",
        cache_sec=int(zv_cfg.get("cache_sec") or 300),
        stream_mode=zv_cfg.get("stream_mode") or "auto",
        buffer_timeout=float(zv_cfg.get("buffer_timeout") or 6.0),
    ), zv_cfg.get("token"))
    zvuk.login_all()
    zvuk.set_keepalive(str(zv_cfg.get("keepalive", False)).lower() in ("1", "true", "yes", "on"))

    kion_cfg = cfg.get("kion") or {}
    kion = AccountPool("kion", lambda tok: KionMusicClient(
        token=tok,
        quality=kion_cfg.get("quality") or "mp3_320",
        cache_sec=int(kion_cfg.get("cache_sec") or 300),
        stream_mode=kion_cfg.get("stream_mode") or "auto",
        buffer_timeout=float(kion_cfg.get("buffer_timeout") or 6.0),
    ), kion_cfg.get("token"))
    kion.login_all()

    pdj_enabled = pdj_cfg.get("enabled", True)
    if isinstance(pdj_enabled, str):
        pdj_enabled = pdj_enabled.lower() in ("1", "true", "yes", "on")
    try:
        promodj = PromoDjClient(
            enabled=bool(pdj_enabled),
            cache_sec=int(pdj_cfg.get("cache_sec") or 300),
            tracks_per_chunk=int(pdj_cfg.get("tracks_per_chunk") or 500),
            stream_mode=str(pdj_cfg.get("stream_mode") or "auto"),
            buffer_timeout=float(pdj_cfg.get("buffer_timeout") or 6.0),
            buffer_limit_mb=float(pdj_cfg.get("buffer_limit_mb") or 64),
        )
    except TypeError as e:
        # совместимость со старым promodj_client без stream_mode
        log.warning("PromoDJ client init fallback: %s", e)
        promodj = PromoDjClient(
            enabled=bool(pdj_enabled),
            cache_sec=int(pdj_cfg.get("cache_sec") or 300),
            tracks_per_chunk=int(pdj_cfg.get("tracks_per_chunk") or 500),
        )
        promodj.stream_mode = str(pdj_cfg.get("stream_mode") or "auto")
        promodj.buffer_timeout = float(pdj_cfg.get("buffer_timeout") or 6.0)
        promodj.buffer_limit_mb = float(pdj_cfg.get("buffer_limit_mb") or 64)
        promodj.buffer_limit_bytes = int(promodj.buffer_limit_mb * 1024 * 1024)

    zy_enabled = zy_cfg.get("enabled", True)
    if isinstance(zy_enabled, str):
        zy_enabled = zy_enabled.lower() in ("1", "true", "yes", "on")
    zaycev = ZaycevClient(
        enabled=bool(zy_enabled),
        cache_sec=int(zy_cfg.get("cache_sec") or 300),
        tracks_per_chunk=int(zy_cfg.get("tracks_per_chunk") or 100),
        stream_mode=str(zy_cfg.get("stream_mode") or "auto"),
        buffer_timeout=float(zy_cfg.get("buffer_timeout") or 6.0),
        buffer_limit_mb=float(zy_cfg.get("buffer_limit_mb") or 64),
        base_url=str(zy_cfg.get("base_url") or "https://zaycev.net"),
    )

    roots = files_cfg.get("roots") or files_cfg.get("root") or []
    if isinstance(roots, str):
        roots = [roots]
    roots = [r for r in roots if r]
    from .files_lib import FilesLibrary
    pl_folders = files_cfg.get("playlists_folder") or files_cfg.get("playlists_folders") or []
    if isinstance(pl_folders, str):
        pl_folders = [ln.strip() for ln in pl_folders.replace(",", "\n").splitlines()]
    pl_folders = [f for f in pl_folders if f]
    # плейлисты нужны, даже если корни не заданы, а папка с .m3u указана
    files = FilesLibrary(roots, playlist_folders=pl_folders) if (roots or pl_folders) else None
    if files is not None:
        from .files_lib import parse_playlist_cfg
        _pl_en, _pl_store, _pl_dirs = parse_playlist_cfg(files_cfg)
        files.configure_playlists(
            _pl_en, _pl_store,
            os.path.join(os.path.dirname(os.path.abspath(config_path)) or ".", "playlists"), _pl_dirs,
        )

    from .netstorage import NetStorageManager
    netstorage = NetStorageManager(cfg.get("network_storages") or [])

    covers_cfg = cfg.get("covers") or {}
    covers_on = covers_cfg.get("enabled", True)
    if isinstance(covers_on, str):
        covers_on = covers_on.lower() in ("1", "true", "yes", "on")
    covers_profile = covers_cfg.get("dlna_profile", False)
    if isinstance(covers_profile, str):
        covers_profile = covers_profile.lower() in ("1", "true", "yes", "on")

    # Отдельный конфиг для избранного аудиокниг (рядом с основным config.yaml)
    fav_path = os.path.join(os.path.dirname(os.path.abspath(config_path)) or ".", "akniga_favorites.json")

    tree = ContentTree(
        radio=radio,
        deezer=deezer,
        base_url=base_url,
        files=files,
        drivemusic=drivemusic,
        yandex=yandex,
        akniga=akniga,
        promodj=promodj,
        zvuk=zvuk,
        kion=kion,
        zaycev=zaycev,
        netstorage=netstorage,
        covers_enabled=bool(covers_on),
        covers_dlna_profile=bool(covers_profile),
        favorites_path=fav_path,
    )
    # История поиска: настройки живут в cfg["search"] (веб-панель → «Поиск»)
    def _search_cfg() -> dict:
        try:
            from . import webui as _w
            c = _w._cfg() or cfg
        except Exception:  # noqa: BLE001
            c = cfg
        return c.get("search") or {}

    tree.search_cfg_fn = _search_cfg
    tree.load_search_history()
    # Настройки «Текущего плейлиста» (веб-панель → «Текущие плейлисты»)
    try:
        _cp = cfg.get("current_playlists") or {}
        tree.configure_current(max_folders=_cp.get("max_folders", 100))
    except Exception as e:
        log.warning("current_playlists settings: %s", e)
    # «Последние плейлисты» (сколько помнить) и транслит названий для ресиверов
    try:
        _cp = cfg.get("current_playlists") or {}
        tree.configure_recent(max_folders=_cp.get("recent_max", ContentTree.RECENT_DEFAULT))
        _tl_cfg = cfg.get("translit") or {}
        _tl_on = _tl_cfg.get("enabled") if isinstance(_tl_cfg, dict) else _tl_cfg
        if isinstance(_tl_on, str):
            _tl_on = _tl_on.lower() in ("1", "true", "yes", "on")
        _translit.set_enabled(bool(_tl_on))
    except Exception as e:
        log.warning("recent/translit settings: %s", e)
    # Автоочистка «Текущий плейлист» по сроку из config.yaml
    try:
        _cp = cfg.get("current_playlists") or {}
        _days = float(_cp.get("max_idle_days") or 0)
        if _days > 0:
            n = tree.prune_current_playlists(_days)
            if n:
                log.info("startup: pruned %d current playlists (>%s days idle)", n, _days)
    except Exception as e:
        log.debug("startup prune current: %s", e)
    from .covers import CoverService
    from .radio_meta import RadioNowPlaying
    radio_on = lambda v, d=True: (v.lower() in ("1", "true", "yes", "on") if isinstance(v, str) else bool(d if v is None else v))
    tree.radio_covers = radio_on(covers_cfg.get("radio"))
    radio_meta = RadioNowPlaying()
    covers = CoverService(
        radio=radio,
        radio_meta=radio_meta,
        radio_active=radio_is_playing,
        radio_nowplaying=radio_on(covers_cfg.get("radio_nowplaying")),
        yandex=yandex,
        deezer=deezer,
        drivemusic=drivemusic,
        akniga=akniga,
        zvuk=zvuk,
        kion=kion,
        zaycev=zaycev,
        files=files,
        max_bytes=int(covers_cfg.get("max_kb") or 2048) * 1024,
        cache_items=int(covers_cfg.get("cache_items") or 48),
        max_px=int(covers_cfg.get("max_px", 600) or 0),
    )
    description = build_description_xml(name, device_uuid, base_url)

    class _QuietDLNAServer(ThreadingHTTPServer):
        """Ресивер / приложение часто обрывают соединение (смена трека, отмена загрузки обложки) — это не ошибка."""

        def handle_error(self, request, client_address):   # noqa: D401
            import sys
            exc = sys.exc_info()[1]
            if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
                log.debug("dlna: клиент %s оборвал соединение (%s)", client_address[0] if client_address else "?", exc)
                return
            super().handle_error(request, client_address)

    httpd = _QuietDLNAServer((host, port), DLNAHandler)
    try:
        tree.set_format_probe(
            float(4.0 if server_cfg.get("format_probe_timeout") in (None, "") else server_cfg.get("format_probe_timeout")),
            float(server_cfg.get("format_cache_sec") or 1800),
        )
    except (TypeError, ValueError):
        pass
    httpd.tree = tree  # type: ignore
    httpd.radio = radio  # type: ignore
    httpd.deezer = deezer  # type: ignore
    httpd.drivemusic = drivemusic  # type: ignore
    httpd.akniga = akniga  # type: ignore
    httpd.yandex = yandex  # type: ignore
    httpd.zvuk = zvuk  # type: ignore
    httpd.kion = kion  # type: ignore
    httpd.promodj = promodj  # type: ignore
    httpd.zaycev = zaycev  # type: ignore
    httpd.files = files  # type: ignore
    try:
        from .usb_index import UsbIndex

        def _usb_cfg() -> dict:
            try:
                from . import webui as _w
                c = _w._cfg() or cfg
            except Exception:                               # noqa: BLE001
                c = cfg
            return c.get("usb_sync") or {}
        usb = UsbIndex(_usb_cfg, lambda: [str(r) for r in getattr(files, "roots", [])] if files else [],
                       os.path.join(os.path.dirname(os.path.abspath(config_path)) or ".", "usb_index.json"),
                       lambda: tree, lambda site: getattr(httpd, site, None))
        httpd.usb = usb  # type: ignore
        usb.start()
    except Exception as e:                                  # noqa: BLE001
        log.warning("usb index: %s", e)
        httpd.usb = None  # type: ignore
    httpd.netstorage = netstorage  # type: ignore
    httpd.covers = covers  # type: ignore
    covers.netstorage = netstorage
    tree.covers_svc = covers  # type: ignore
    httpd.friendly_name = name  # type: ignore
    httpd.device_uuid = device_uuid  # type: ignore
    httpd.description_xml = description  # type: ignore

    ssdp = SSDPServer(
        uuid=device_uuid,
        location=f"{base_url}/description.xml",
        server_name=name,
        interval=15,
        announce_ip=announce_ip,
    )
    ssdp.start()

    web_httpd = None
    # статистика прослушивания и история эфира радио (файлы лежат рядом с config.yaml)
    try:
        from . import stats as _stats
        _stats.init(os.path.dirname(os.path.abspath(config_path)) or ".")
        radio_proxy.ON_TITLE = lambda url, t: (
            _stats.get_radio_history().title(url, t) if _stats.get_radio_history() else None
        )

        def _stats_settings() -> dict:
            try:
                from . import webui as _w
                c = _w._cfg() or cfg
            except Exception:
                c = cfg
            return c.get("stats") or {}

        _stats.get_stats().settings_fn = _stats_settings
        _stats.get_stats().files_getter = lambda: getattr(tree, "files", None)
        _stats.get_stats().usb_getter = lambda: getattr(httpd, "usb", None)
        _stats.get_stats().start_auto_scheduler(lambda: getattr(tree, "files", None), _stats_settings)
    except Exception as e:  # noqa: BLE001
        log.warning("stats: %s", e)

    if web_enabled and web_port and web_port != port:
        from . import webui
        webui.set_state(
            cfg=cfg,
            config_path=config_path,
            radio=radio,
            deezer=deezer,
            drivemusic=drivemusic,
            akniga=akniga,
            yandex=yandex,
            zvuk=zvuk,
            kion=kion,
            promodj=promodj,
            zaycev=zaycev,
            tree=tree,
            usb=getattr(httpd, "usb", None),
            announce_ip=announce_ip,
            ssdp=ssdp,
        )
        try:                                     # фоновая проверка токенов площадок (протух — видно в панели и приложении)
            from . import auth_watch
            auth_watch.ensure_started()
        except Exception:
            log.exception("auth_watch")
        try:
            web_httpd = webui.start_webui(host, web_port)
            log.info("Web UI: http://%s:%s", announce_ip, web_port)
        except OSError as e:
            log.error("Web UI port %s failed: %s", web_port, e)
    elif web_port == port:
        log.warning("web.port == server.port — веб-панель отключена (нужен отдельный порт)")

    log.info("DLNA MediaServer «%s» at %s", name, base_url)
    log.info("Radio folder: %s (%d playlists)", radio.folder, len(radio.list_playlists()))
    log.info("Files roots: %s", roots or "(none)")
    log.info("Network storages: %d", len(netstorage.storages))
    log.info("Deezer: %s", "enabled" if deezer.enabled else "disabled (no ARL)")
    log.info("DriveMusic: %s", "enabled" if drivemusic.enabled else "disabled")
    log.info("Zaycev.net: %s", "enabled" if zaycev.enabled else "disabled")
    log.info(
        "Akniga: %s%s (книг на страницу раздела: %s)",
        "enabled" if akniga.enabled else "disabled",
        "" if akniga.ffmpeg_ok else " (нет ffmpeg — главы не заиграют)",
        akniga.section_books_per_chunk,
    )
    log.info("Yandex Music: %s", "enabled" if yandex.enabled else "disabled (no token)")
    log.info("Zvuk: %s", "enabled" if zvuk.enabled else "disabled (no token)")
    log.info("Kion Music: %s", "enabled" if kion.enabled else "disabled (no token)")
    log.info("Covers: %s", "enabled" if covers_on else "disabled")
    log.info(
        "Trace: %s%s",
        "enabled" if _TRACE_CFG["enabled"] else "disabled",
        " (+covers)" if _TRACE_CFG["covers"] else "",
    )
    try:
        import signal as _signal

        def _on_term(signum, frame):
            raise KeyboardInterrupt()

        _signal.signal(_signal.SIGTERM, _on_term)   # stop из init-скрипта → корректное завершение
    except Exception:
        pass
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("stopping…")
    finally:
        try:
            from . import stats as _stats
            if _stats.get_stats():
                _stats.get_stats().flush_all()
            if _stats.get_radio_history():
                _stats.get_radio_history().flush()
        except Exception:
            pass
        ssdp.stop()
        if web_httpd:
            try:
                web_httpd.shutdown()
            except Exception:
                pass
        httpd.server_close()