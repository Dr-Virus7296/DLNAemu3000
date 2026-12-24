"""Управление DLNA MediaRenderer (Play/Pause/Next/Previous) с веб-панели."""
from __future__ import annotations

import logging
import re
import socket
import threading
import time
import urllib.request
import urllib.error
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

log = logging.getLogger("dlna_emu.renderer")

_SSDP_ADDR = ("239.255.255.250", 1900)
_MSEARCH = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: 239.255.255.250:1900\r\n"
    "MAN: \"ssdp:discover\"\r\n"
    "MX: 2\r\n"
    "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
    "\r\n"
).encode("utf-8")

# ip -> {name, avt_url, rc_url, last_seen, supports}
_RENDERERS: Dict[str, dict] = {}
_LOCK = threading.Lock()
_SCAN_STARTED = False


def _local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "0.0.0.0"


def _fetch(url: str, timeout: float = 4.0) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DLNA-emu/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        log.debug("fetch %s: %s", url, e)
        return None


def _soap(control_url: str, service: str, action: str, body_inner: str = "") -> Tuple[bool, str]:
    """SOAP action. service: AVTransport / RenderingControl"""
    ns = service if service.startswith("urn:") else f"urn:schemas-upnp-org:service:{service}:1"
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{ns}">{body_inner}</u:{action}></s:Body>'
        "</s:Envelope>"
    ).encode("utf-8")
    headers = {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{ns}#{action}"',
        "Content-Length": str(len(envelope)),
        "User-Agent": "DLNA-emu/1.0",
    }
    try:
        req = urllib.request.Request(control_url, data=envelope, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            data = r.read().decode("utf-8", errors="replace")
            return True, data
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        return False, f"HTTP {e.code}: {err[:200]}"
    except Exception as e:
        return False, str(e)


def _parse_device_desc(xml: bytes, base: str) -> Optional[dict]:
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None
    # strip namespaces
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    name = ""
    for el in root.iter("friendlyName"):
        name = (el.text or "").strip()
        break
    avt_url = ""
    queue_url = queue_ns = ""
    rc_url = ""
    for svc in root.iter("service"):
        st = (svc.findtext("serviceType") or "")
        ctrl = (svc.findtext("controlURL") or "").strip()
        if not ctrl:
            continue
        if ctrl.startswith("http"):
            full = ctrl
        else:
            if not ctrl.startswith("/"):
                ctrl = "/" + ctrl
            # base is like http://ip:port/path/
            if base.endswith("/"):
                full = base.rstrip("/") + ctrl if not ctrl.startswith("http") else ctrl
            else:
                # origin only
                from urllib.parse import urljoin
                full = urljoin(base if base.endswith("/") else base + "/", ctrl.lstrip("/"))
            from urllib.parse import urljoin
            full = urljoin(base if base.endswith("/") else base + "/", ctrl.lstrip("/"))
        if re.fullmatch(r"urn:[a-zA-Z0-9._-]+:service:PlayQueue:[0-9]+",st):
            queue_url, queue_ns=full,st
        if "AVTransport" in st:
            avt_url = full
        elif "RenderingControl" in st:
            rc_url = full
    if not avt_url:
        return None
    return {"queue_url":queue_url,"queue_ns":queue_ns,"model": root.findtext(".//modelName") or "", "manufacturer": root.findtext(".//manufacturer") or "",
            "name": name or "MediaRenderer", "avt_url": avt_url, "rc_url": rc_url}


def _discover_once(timeout: float = 3.0) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    except Exception:
        pass
    sock.settimeout(timeout)
    try:
        sock.sendto(_MSEARCH, _SSDP_ADDR)
    except Exception as e:
        log.debug("m-search send: %s", e)
        sock.close()
        return
    deadline = time.time() + timeout
    locations = set()
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(65535)
        except socket.timeout:
            break
        except Exception:
            break
        text = data.decode("utf-8", errors="replace")
        loc = ""
        for line in text.split("\r\n"):
            if line.lower().startswith("location:"):
                loc = line.split(":", 1)[1].strip()
                break
        if loc:
            locations.add((addr[0], loc))
    sock.close()
    for ip, loc in locations:
        raw = _fetch(loc)
        if not raw:
            continue
        # base URL for relative controlURL
        from urllib.parse import urlparse, urlunparse
        u = urlparse(loc)
        base = urlunparse((u.scheme, u.netloc, "/", "", "", ""))
        info = _parse_device_desc(raw, base)
        if not info:
            continue
        # Probe Next action support
        ok, msg = _soap(
            info["avt_url"], "AVTransport", "GetTransportInfo",
            "<InstanceID>0</InstanceID>",
        )
        with _LOCK:
            _RENDERERS[ip] = {
                **info,
                "ip": ip,
                "location": loc,
                "last_seen": time.time(),
                "supports": bool(ok),
                "probe_error": "" if ok else msg,
            }
        log.info("renderer %s (%s) supports=%s", info.get("name"), ip, ok)


def scan_renderers(force: bool = False) -> List[dict]:
    global _SCAN_STARTED
    _discover_once(3.0)
    with _LOCK:
        return list(_RENDERERS.values())


def get_renderer(ip: str) -> Optional[dict]:
    with _LOCK:
        return dict(_RENDERERS[ip]) if ip in _RENDERERS else None


def ensure_renderer(ip: str) -> Optional[dict]:
    """Найти рендерер по IP (из устройств онлайн), при необходимости — скан."""
    with _LOCK:
        r = _RENDERERS.get(ip)
        if r and time.time() - r.get("last_seen", 0) < 120:
            return dict(r)
    scan_renderers()
    with _LOCK:
        r = _RENDERERS.get(ip)
        return dict(r) if r else None


def control(ip: str, action: str) -> Tuple[bool, str]:
    """
    action: play | pause | stop | next | previous
    """
    action = (action or "").lower().strip()
    mapping = {
        "play": ("Play", "<InstanceID>0</InstanceID><Speed>1</Speed>"),
        "pause": ("Pause", "<InstanceID>0</InstanceID>"),
        "stop": ("Stop", "<InstanceID>0</InstanceID>"),
        "next": ("Next", "<InstanceID>0</InstanceID>"),
        "previous": ("Previous", "<InstanceID>0</InstanceID>"),
        "prev": ("Previous", "<InstanceID>0</InstanceID>"),
    }
    if action not in mapping:
        return False, f"Неизвестная команда: {action}"
    r = ensure_renderer(ip)
    if not r:
        return False, "Ваш ресивер не поддерживает эту функцию (MediaRenderer не найден в сети)"
    if not r.get("supports") and action in ("next", "previous", "prev"):
        # всё равно пробуем
        pass
    soap_action, body = mapping[action]
    ok, msg = _soap(r["avt_url"], "AVTransport", soap_action, body)
    if not ok:
        if "501" in msg or "not implemented" in msg.lower() or "Invalid Action" in msg:
            return False, "Ваш ресивер не поддерживает эту функцию"
        return False, f"Ресивер отклонил команду: {msg[:180]}"
    with _LOCK:
        if ip in _RENDERERS:
            _RENDERERS[ip]["last_seen"] = time.time()
            _RENDERERS[ip]["supports"] = True
    return True, "OK"


def _hms_str(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def _hms_sec(t: str) -> Optional[int]:
    m = re.match(r"^\s*(?:(\d+):)?(\d+):(\d+)(?:\.\d+)?\s*$", t or "")
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def _tag(xml: str, name: str) -> str:
    m = re.search(rf"<{name}>(.*?)</{name}>", xml or "", re.S)
    return (m.group(1) if m else "").strip()


def seek(ip: str, sec: int) -> Tuple[bool, str]:
    """Перемотка на sec секунд от начала трека (AVTransport Seek REL_TIME)."""
    r = ensure_renderer(ip)
    if not r:
        return False, "MediaRenderer ресивера не найден в сети"
    body = f"<InstanceID>0</InstanceID><Unit>REL_TIME</Unit><Target>{_hms_str(sec)}</Target>"
    ok, msg = _soap(r["avt_url"], "AVTransport", "Seek", body)
    if not ok:
        return False, msg
    return True, "OK"


def position_info(ip: str) -> Optional[dict]:
    """{state, pos, dur} по UPnP (None — рендерер недоступен или ничего не играет)."""
    r = ensure_renderer(ip)
    if not r:
        return None
    ok, xml = _soap(r["avt_url"], "AVTransport", "GetTransportInfo", "<InstanceID>0</InstanceID>")
    state = _tag(xml, "CurrentTransportState") if ok else ""
    ok2, xml2 = _soap(r["avt_url"], "AVTransport", "GetPositionInfo", "<InstanceID>0</InstanceID>")
    if not ok and not ok2:
        return None
    return {"state": state, "pos": _hms_sec(_tag(xml2, "RelTime")) if ok2 else None,
            "dur": _hms_sec(_tag(xml2, "TrackDuration")) if ok2 else None}


def start_background_scan() -> None:
    global _SCAN_STARTED
    if _SCAN_STARTED:
        return
    _SCAN_STARTED = True

    def loop():
        while True:
            try:
                _discover_once(2.5)
            except Exception as e:
                log.debug("renderer scan: %s", e)
            time.sleep(60)

    threading.Thread(target=loop, name="renderer-scan", daemon=True).start()
