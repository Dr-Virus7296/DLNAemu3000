"""eISCP client for Onkyo / Integra / Pioneer AV receivers.

Discovery (UDP 60128) + control (TCP 60128).
Aligned with miracle2k/onkyo-eiscp packet format.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import re
import select
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .onkyo_codes import ZONES as _ZONES
from .onkyo_codes import NET_META_INPUTS, input_name

log = logging.getLogger("dlna_emu.onkyo")

EISCP_PORT = 60128
MAX_ISCP_BODY = 65535            # больше не бывает (NRI/NLAX — единицы КБ); защита от мусора в потоке
# ответ на команду «нажатия» приходит как обновление статуса (NST…), а не с тем же префиксом NTC —
# раньше raw() ждал ответ с префиксом NTC до CMD_TIMEOUT (3,5 с) на каждый play/pause/next
_ACK_ALIASES = {"NTC": ("NST", "NTM", "NTI", "NLT"), "NTS": ("NTM", "NST"), "OSD": (), "CTV": (), "CDV": ()}
_ACK_TIMEOUT = 0.8
# команды, после которых всё накопленное в «хвосте» устарело (меняют список/источник/питание)
_LIST_CHANGING = ("NLSL", "NLAI", "NTC", "NSV", "SLI", "PWR")
DISCOVERY_TIMEOUT = 3.0
CMD_TIMEOUT = 3.5
# хук «пришло сообщение от ресивера» (fn(client, "!1NTI…")) — им пользуется push-API для приложения (appapi.py);
# вызывается из потока чтения, поэтому обязан быть быстрым и не бросать исключений
_MSG_HOOK = None
CONNECT_TIMEOUT = 3.0


@dataclass
class ReceiverInfo:
    host: str
    port: int = EISCP_PORT
    model: str = ""
    identifier: str = ""
    area: str = ""
    category: str = ""
    raw: str = ""

    def key(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass
class OnkyoState:
    power: Optional[bool] = None
    volume: Optional[int] = None
    mute: Optional[bool] = None
    input: Optional[str] = None
    playing: Optional[str] = None
    last_update: float = 0.0
    listening: Optional[str] = None      # LMD: режим прослушивания (код)
    sleep: Optional[int] = None          # SLP: минуты до выключения (0 — выкл.)
    dimmer: Optional[str] = None         # DIM
    # дополнительные зоны: {"2": {"power":bool,"volume":int,"mute":bool,"input":str}, "3": {...}}
    zones: Dict[str, dict] = field(default_factory=dict)
    # звук (сырые значения из ответов ресивера): tone_b, tone_t, center, sub1, sub2, dialog, optimizer, hdmi_out, cec, late_night
    sound: Dict[str, str] = field(default_factory=dict)
    art_type: str = ""                   # NJA: тип обложки ("2" — URL, "n" — у трека нет обложки)
    art_t: float = 0.0                   # когда пришёл последний NJA
    nti_t: float = 0.0                   # когда пришло последнее название трека (NTI)


def _pack_iscp(iscp_message: str) -> bytes:
    """Build eISCP packet. iscp_message e.g. '!xECNQSTN' or '!1PWR01\\r'."""
    data = iscp_message.encode("utf-8")
    header = struct.pack(
        "!4sIIb3s",
        b"ISCP",
        16,
        len(data),
        0x01,
        b"\x00\x00\x00",
    )
    return header + data


def _parse_header(data: bytes):
    if len(data) < 16 or data[:4] != b"ISCP":
        return None
    magic, header_size, data_size, version, reserved = struct.unpack("!4sIIb3s", data[:16])
    # Official Onkyo app accepts headerSize 16-24 (some firmwares vary).
    # Strict ==16 caused occasional parse failures / desync on certain models.
    if header_size < 16 or header_size > 24 or data_size <= 0 or data_size > 65535:
        return None
    return header_size, data_size


def _parse_discovery_body(body: str) -> Optional[dict]:
    """Parse !1ECNmodel/port/area/identifier"""
    body = body.strip("\r\n\x1a")
    m = re.match(
        r"!(?P<cat>.)ECN(?P<model>[^/]*)/(?P<port>\d+)/(?P<area>\w*)/(?P<ident>.*)",
        body,
    )
    if not m:
        if "ECN" in body:
            try:
                idx = body.index("ECN") + 3
                parts = body[idx:].split("/")
                return {
                    "category": body[1:2] if body.startswith("!") else "",
                    "model": parts[0] if parts else "",
                    "port": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else EISCP_PORT,
                    "area": parts[2] if len(parts) > 2 else "",
                    "identifier": parts[3] if len(parts) > 3 else "",
                }
            except Exception:
                return None
        return None
    d = m.groupdict()
    return {
        "category": d["cat"],
        "model": d["model"],
        "port": int(d["port"]),
        "area": d["area"],
        "identifier": d["ident"].strip(),
    }


def _local_ipv4() -> List[str]:
    """All non-loopback IPv4 addresses of this host."""
    ips = []
    try:
        import fcntl, struct as st
        import os
        for iface in os.listdir("/sys/class/net"):
            if iface == "lo":
                continue
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ifreq = st.pack("256s", iface[:15].encode("utf-8"))
                res = fcntl.ioctl(s.fileno(), 0x8915, ifreq)  # SIOCGIFADDR
                ip = socket.inet_ntoa(res[20:24])
                if not ip.startswith("127."):
                    ips.append(ip)
            except Exception:
                pass
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    # UDP trick
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127.") and ip not in ips:
            ips.append(ip)
    except Exception:
        pass
    return ips


def _interfaces() -> List[dict]:
    """IPv4-интерфейсы с НАСТОЯЩИМ broadcast-адресом (по маске, а не «x.x.x.255»): [{ip, bcast}].
    SIOCGIFADDR / SIOCGIFNETMASK через ioctl (Linux); если не вышло — пустой список (дальше работает запасной путь)."""
    out: List[dict] = []
    try:
        import fcntl
        import os
        for iface in os.listdir("/sys/class/net"):
            if iface == "lo":
                continue
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ifreq = struct.pack("256s", iface[:15].encode("utf-8"))
                ip_b = fcntl.ioctl(s.fileno(), 0x8915, ifreq)[20:24]       # SIOCGIFADDR
                mask_b = fcntl.ioctl(s.fileno(), 0x891b, ifreq)[20:24]     # SIOCGIFNETMASK
                ip_i = struct.unpack("!I", ip_b)[0]
                mask_i = struct.unpack("!I", mask_b)[0]
                ip = socket.inet_ntoa(ip_b)
                if ip.startswith("127.") or ip.startswith("169.254."):
                    continue
                bc = socket.inet_ntoa(struct.pack("!I", (ip_i & mask_i) | (~mask_i & 0xFFFFFFFF)))
                out.append({"ip": ip, "bcast": bc, "iface": iface})
            except Exception:
                pass
            finally:
                if s:
                    try:
                        s.close()
                    except Exception:
                        pass
    except Exception:
        pass
    return out


def _broadcast_addrs(extra: Optional[str] = None) -> List[str]:
    """Запасной набор broadcast-адресов (когда _interfaces() недоступен): 255.255.255.255, x.x.x.255, netifaces."""
    addrs = {"255.255.255.255"}
    if extra:
        parts = extra.split(".")
        if len(parts) == 4:
            addrs.add(".".join(parts[:3] + ["255"]))
    for itf in _interfaces():
        addrs.add(itf["bcast"])
    for ip in _local_ipv4():
        parts = ip.split(".")
        if len(parts) == 4:
            addrs.add(".".join(parts[:3] + ["255"]))
    try:
        import netifaces
        for iface in netifaces.interfaces():
            for link in netifaces.ifaddresses(iface).get(netifaces.AF_INET, []):
                b = link.get("broadcast")
                if b:
                    addrs.add(b)
    except Exception:
        pass
    return list(addrs)


def discover(timeout: float = DISCOVERY_TIMEOUT, announce_ip: str = "",
             hosts: Optional[List[str]] = None) -> List[ReceiverInfo]:
    """UDP discovery: !xECNQSTN и !pECNQSTN (без CR в «магии»).
    На каждом интерфейсе — свой сокет, привязанный к его адресу, и рассылка на его настоящий broadcast
    плюс 255.255.255.255 (иначе при нескольких интерфейсах общий broadcast уходит только через маршрут по умолчанию).
    Дополнительно — один непривязанный сокет по запасному списку адресов и юникаст на известные адреса `hosts`
    (ресивер в другой подсети/VLAN: broadcast туда не доходит, а прямой ECNQSTN — доходит)."""
    onkyo_magic = _pack_iscp("!xECNQSTN")
    pioneer_magic = _pack_iscp("!pECNQSTN")

    found: Dict[str, ReceiverInfo] = {}
    socks: List[socket.socket] = []
    plan: List[tuple] = []          # (сокет, [адреса рассылки])

    def mk(bind_ip: str) -> Optional[socket.socket]:
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sk.bind((bind_ip, 0))
            sk.setblocking(False)
            return sk
        except OSError as e:
            log.debug("discovery socket %s: %s", bind_ip or "*", e)
            return None

    itfs = _interfaces()
    for itf in itfs:
        sk = mk(itf["ip"])
        if sk:
            socks.append(sk)
            plan.append((sk, list({itf["bcast"], "255.255.255.255"})))
    fb = mk(announce_ip or "") or mk("")
    if fb:
        socks.append(fb)
        uni = [h for h in dict.fromkeys(hosts or []) if h and h.count(".") == 3]
        plan.append((fb, _broadcast_addrs(extra=announce_ip or None) + uni))
    log.info("eISCP discovery: %s", [(sk.getsockname()[0], b) for sk, b in plan])

    try:
        for _ in range(2):
            for sk, bcs in plan:
                for bcast in bcs:
                    try:
                        sk.sendto(onkyo_magic, (bcast, EISCP_PORT))
                        sk.sendto(pioneer_magic, (bcast, EISCP_PORT))
                    except OSError as e:
                        log.debug("sendto %s: %s", bcast, e)
            time.sleep(0.2)

        deadline = time.time() + timeout
        while time.time() < deadline and socks:
            remaining = max(0.05, deadline - time.time())
            ready, _, _ = select.select(socks, [], [], remaining)
            if not ready:
                continue
            for s in ready:
                try:
                    data, addr = s.recvfrom(2048)
                except OSError:
                    continue
                host = addr[0]
                parsed = _parse_header(data)
                if not parsed:
                    continue
                header_size, data_size = parsed
                if len(data) < header_size + data_size:
                    continue
                body = data[header_size : header_size + data_size].decode("utf-8", errors="replace")
                info = _parse_discovery_body(body)
                if not info:
                    log.debug("unparsed discovery from %s: %r", host, body[:80])
                    continue
                ri = ReceiverInfo(
                    host=host,
                    port=info["port"],
                    model=info["model"],
                    identifier=info["identifier"],
                    area=info["area"],
                    category=info["category"],
                    raw=body.strip(),
                )
                if ri.key() not in found:
                    log.info("discovered: %s %s:%s id=%s", ri.model, ri.host, ri.port, ri.identifier)
                found[ri.key()] = ri
    finally:
        for s in socks:
            try:
                s.close()
            except Exception:
                pass

    return list(found.values())


# команда ресивера → (зона, что это) — для разбора статуса дополнительных зон
_ZONE_CMDS: Dict[str, Dict[str, str]] = {
    zn: {code: kind for kind, code in names.items()} for zn, names in _ZONES.items()
}


class eISCP:
    """TCP eISCP connection to one receiver."""

    def __init__(self, host: str, port: int = EISCP_PORT, timeout: float = CMD_TIMEOUT):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        # RLock: raw()/_raw() под замком вызывают close()/connect() (они берут тот же замок) —
        # с обычным Lock первая же ошибка сокета вешала все команды до перезапуска сервиса.
        self._lock = threading.RLock()
        self.state = OnkyoState()
        self._rxbuf = b""
        self._last_use = 0.0
        self._caps: Dict[str, bool] = {}          # simple capability flags from NRI / observed replies
        self._nri_raw: str = ""
        self._reader_stop = threading.Event()
        self._reader_thread: Optional[threading.Thread] = None
        # «хвост»: сообщения, пришедшие между шагами навигации (их читает фоновый reader / предочистка).
        # Раньше они выбрасывались — теряя NLT/NLS/NST, которые ресивер присылает чуть позже ответа на выбор пункта.
        self._late: collections.deque = collections.deque(maxlen=400)
        self._nri_info: dict = {}                 # разобранный NRI: volmax по зонам, шаг громкости, список входов
        self._nri_mac: str = ""                   # MAC из NRI (стабильный идентификатор ресивера)

    # --- «хвост» сообщений ---------------------------------------------------------------------
    def late_push(self, msgs) -> None:
        now = time.time()
        for m in msgs or ():
            self._late.append((now, m))

    def late_take(self, max_age: float = 20.0) -> List[str]:
        now = time.time()
        out = [m for ts, m in self._late if now - ts <= max_age]
        self._late.clear()
        return out

    def late_clear(self) -> None:
        self._late.clear()

    # --- предел громкости ------------------------------------------------------------------------
    def vol_cap(self, zone: str = "1") -> int:
        """Максимум для MVL/ZVL/VL3. NRI даёт volmax в показаниях дисплея; при шкале 0,5 (volstep=0, как у TX-RZ30)
        значение MVL вдвое крупнее: дисплей 100 = MVL 200. Если ресивер сам сообщил громкость выше — берём её."""
        info = self._nri_info or {}
        vm = (info.get("volmax") or {}).get(zone)
        vm = int(vm) if vm and str(vm).isdigit() and int(vm) > 0 else 0
        if self.vol_unit(zone) == 0.5:
            cap = min(255, 2 * vm) if vm else 200
        else:
            cap = vm or 100
        seen = self.state.volume if zone == "1" else (self.state.zones.get(zone) or {}).get("volume")
        if isinstance(seen, int) and seen > cap:
            cap = seen
        return cap

    def vol_unit(self, zone: str = "1") -> float:
        """Сколько «показаний» ресивера в одной единице MVL: 0,5 у моделей с шагом 0,5 (шкала 0…200), иначе 1."""
        if VOL_UNIT_MODE in ("0.5", "1"):
            return float(VOL_UNIT_MODE)
        info = self._nri_info or {}
        step = (info.get("volstep") or {}).get(zone)
        if step == "0":                                # volstep=0 — шаг 0,5 (TX-RZ30: дисплей 100 = MVL 200)
            return 0.5
        if step not in (None, ""):
            return 1.0
        vm = (info.get("volmax") or {}).get(zone)
        if vm and str(vm).isdigit() and int(vm) > 100:
            return 0.5
        seen = self.state.volume if zone == "1" else (self.state.zones.get(zone) or {}).get("volume")
        return 0.5 if isinstance(seen, int) and seen > 100 else 1.0

    def vol_step_raw(self, zone: str = "1") -> int:
        """Шаг громкости в единицах MVL (минимум 1): настройка VOL_STEP, пересчитанная под шкалу ресивера."""
        return max(1, int(VOL_STEP / self.vol_unit(zone) + 0.5))

    def vol_move_msg(self, sign: int) -> Optional[str]:
        """Пакет «громче/тише» на настроенный шаг (абсолютный MVLxx от известной громкости); None — громкость
        пока неизвестна, тогда остаются штатные MVLUP/MVLDOWN."""
        cur = self.state.volume
        if not isinstance(cur, int):
            return None
        new = max(0, min(self.vol_cap("1"), cur + (1 if sign > 0 else -1) * self.vol_step_raw("1")))
        return "MVL%02X" % new

    def connect(self) -> None:
        with self._lock:
            if self._sock:
                return
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(CONNECT_TIMEOUT)
            s.connect((self.host, self.port))
            s.settimeout(self.timeout)
            try:
                # мелкие пакеты eISCP без задержки Нэйгла; keepalive ядра ловит «полуоткрытые» соединения
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                for opt, val in (("TCP_KEEPIDLE", 20), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
                    if hasattr(socket, opt):
                        s.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), val)
            except OSError:
                pass
            self._sock = s
            # ресивер закрывает простаивающее соединение каждые ~15 с — штатное переподключение не шумит в логе
            (log.debug if getattr(self, "_seen_connect", False) else log.info)(
                "eISCP connected %s:%s", self.host, self.port)
            self._seen_connect = True
            self._rxbuf = b""
            self._start_reader()

    def _start_reader(self) -> None:
        """Background drain of unsolicited packets (PWR/MVL/NST/NLT…).
        Keeps OnkyoState fresh the same way the official app relies on push updates.
        Without this, status drifts until the next explicit query → perceived sync bugs."""
        if self._reader_thread and self._reader_thread.is_alive():
            return
        self._reader_stop.clear()

        def _loop():
            while not self._reader_stop.is_set():
                try:
                    with self._lock:
                        sock = self._sock
                        if not sock:
                            break
                        # short non-blocking drain. _pump is module-level (defined later
                        # in this file); resolve via globals so the nested function is safe.
                        pump = globals().get("_pump")
                        if pump is not None:
                            got = pump(self, sock, 0.12)
                            if got:
                                self.late_push(got)       # не выбрасываем: их заберёт следующий шаг навигации
                except (OSError, ConnectionError):
                    # idle close by receiver is normal; next command will reconnect
                    with self._lock:
                        if self._sock:
                            try:
                                self._sock.close()
                            except Exception:
                                pass
                            self._sock = None
                    break
                except Exception:
                    log.debug("eISCP reader loop", exc_info=True)
                    time.sleep(0.4)
                else:
                    time.sleep(0.02)

        self._reader_thread = threading.Thread(
            target=_loop, name=f"eiscp-reader-{self.host}", daemon=True)
        self._reader_thread.start()

    def close(self) -> None:
        with self._lock:
            self._reader_stop.set()
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None
            self._rxbuf = b""

    def _ensure(self) -> socket.socket:
        if not self._sock:
            self.connect()
        assert self._sock
        return self._sock

    @staticmethod
    def _alive(sock: socket.socket) -> bool:
        """False, если ресивер уже закрыл соединение (на «мёртвый» сокет sendall() первый раз не падает)."""
        try:
            r, _, _ = select.select([sock], [], [], 0)
            if r and sock.recv(1, socket.MSG_PEEK) == b"":
                return False
        except (OSError, ValueError):
            return False
        return True

    def _recv_one(self, sock: socket.socket, raise_eof: bool = False) -> Optional[str]:
        try:
            hdr = b""
            while len(hdr) < 16:
                chunk = sock.recv(16 - len(hdr))
                if not chunk:
                    if raise_eof:
                        raise ConnectionError("ресивер закрыл соединение")
                    return None
                hdr += chunk
            parsed = _parse_header(hdr)
            if not parsed:
                return None
            header_size, data_size = parsed
            extra = header_size - 16          # у некоторых прошивок заголовок длиннее 16 байт
            while extra > 0:
                chunk = sock.recv(extra)
                if not chunk:
                    if raise_eof:
                        raise ConnectionError("ресивер закрыл соединение")
                    return None
                extra -= len(chunk)
            body = b""
            while len(body) < data_size:
                chunk = sock.recv(data_size - len(body))
                if not chunk:
                    if raise_eof:
                        raise ConnectionError("ресивер закрыл соединение")
                    return None
                body += chunk
            return body.decode("utf-8", errors="replace").strip("\r\n\x1a")
        except ConnectionError:
            raise
        except (socket.timeout, OSError, struct.error):
            return None

    def raw(self, iscp: str, wait: bool = True) -> Optional[str]:
        """Send ISCP command. Accepts with or without !1 and \\r.
        Чтение идёт через _pump (общий буфер _rxbuf), а не напрямую из сокета: так фоновый reader и
        запросы не сбивают друг другу границы пакетов. Побочные сообщения не теряются — уходят в «хвост»."""
        msg = iscp
        if not msg.startswith("!"):
            msg = "!1" + msg
        if not msg.endswith(chr(13)):
            msg = msg + chr(13)
        pkt = _pack_iscp(msg)
        cmd_prefix = msg[2:5] if len(msg) >= 5 else ""
        ack = _ACK_ALIASES.get(cmd_prefix)

        for attempt in (1, 2):
            with self._lock:
                try:
                    sock = self._ensure()
                    if not self._alive(sock):
                        raise ConnectionError("ресивер закрыл соединение")
                    sock.sendall(pkt)
                    if not wait:
                        return None
                    tmo = min(self.timeout, _ACK_TIMEOUT) if ack is not None else self.timeout
                    deadline = time.time() + tmo
                    while time.time() < deadline:
                        got = _pump(self, sock, min(0.2, max(0.02, deadline - time.time())), full=True)
                        hit = None
                        for resp in got:
                            if hit is None and (
                                    not cmd_prefix
                                    or (len(resp) >= 5 and (resp[2:5] == cmd_prefix
                                                            or (ack and resp[2:5] in ack)))):
                                hit = resp
                            else:
                                self.late_push([resp[2:] if resp.startswith("!1") else resp])
                        if hit is not None:
                            return hit
                    return None
                except (OSError, socket.timeout) as e:
                    self.close()          # RLock: безопасно под замком
                    if attempt == 1:
                        log.debug("eISCP %s -> %s: %s — переподключаюсь и повторяю", self.host, iscp.strip(), e)
                        continue
                    log.warning("eISCP %s -> %s: %s", self.host, iscp.strip(), e)
                    return None
        return None

    def _update_state(self, resp: str) -> None:
        self._update_state_inner(resp)
        hook = _MSG_HOOK
        if hook is not None:
            try:
                hook(self, resp)
            except Exception:   # noqa: BLE001 — чужой хук не должен ломать чтение ресивера
                pass

    def _update_state_inner(self, resp: str) -> None:
        if not resp or len(resp) < 5 or not resp.startswith("!"):
            return
        cmd = resp[2:5]
        arg = resp[5:]
        st = self.state
        st.last_update = time.time()
        if cmd == "PWR" and arg in ("00", "01"):
            st.power = arg == "01"
        elif cmd == "MVL":
            try:
                st.volume = int(arg, 16)
            except ValueError:
                try:
                    st.volume = int(arg)
                except ValueError:
                    pass
        elif cmd == "AMT" and arg in ("00", "01"):
            st.mute = arg == "01"
        elif cmd == "SLI":
            st.input = arg
        elif cmd == "NJA":
            st.art_type, st.art_t = arg[:1], time.time()
        elif cmd == "NTI":
            st.nti_t = time.time()
        elif cmd == "NST" and arg:
            st.playing = {"P": "play", "p": "pause", "S": "stop", "F": "ff", "R": "rew", "E": "end"}.get(arg[0], arg[0])
        elif cmd == "LMD" and re.fullmatch(r"[0-9A-Fa-f]{2}", arg):
            st.listening = arg.upper()
        elif cmd == "SLP":
            try:
                st.sleep = int(arg, 16)
            except ValueError:
                st.sleep = 0 if arg.upper() in ("OFF", "N/A") else st.sleep
        elif cmd == "DIM" and re.fullmatch(r"[0-9A-Fa-f]{2}", arg):
            st.dimmer = arg.upper()
        elif cmd == "TFR":
            m = re.fullmatch(r"B(.{2})T(.{2})", arg)
            if m:
                st.sound["tone_b"], st.sound["tone_t"] = m.group(1), m.group(2)
        elif cmd in ("CTL", "SWL", "SW2"):
            st.sound[{"CTL": "center", "SWL": "sub1", "SW2": "sub2"}[cmd]] = arg
        elif cmd == "SAM" and re.fullmatch(r"[A-Z0-9]{2}", arg.upper()):
            st.sound["stereo_assign"] = arg.upper()
        elif cmd == "VOC" and re.fullmatch(r"[0-9A-Fa-f]{2}", arg):
            st.sound["vocal"] = arg.upper()
        elif cmd in ("SCD", "MOT", "HDO", "CEC", "LTN") and re.fullmatch(r"[0-9A-Fa-f]{2}", arg):
            st.sound[{"SCD": "dialog", "MOT": "optimizer", "HDO": "hdmi_out", "CEC": "cec",
                      "LTN": "late_night"}[cmd]] = arg.upper()
        else:
            # дополнительные зоны: ZPW/ZVL/ZMT/SLZ (зона 2), PW3/VL3/MT3/SL3 (зона 3)
            for zn, names in _ZONE_CMDS.items():
                kind = names.get(cmd)
                if not kind:
                    continue
                z = st.zones.setdefault(zn, {})
                if kind == "power" and arg in ("00", "01"):
                    z["power"] = arg == "01"
                elif kind == "mute" and arg in ("00", "01"):
                    z["mute"] = arg == "01"
                elif kind == "volume":
                    try:
                        z["volume"] = int(arg, 16)
                    except ValueError:
                        pass
                elif kind == "input" and re.fullmatch(r"[0-9A-Fa-f]{2}", arg):
                    z["input"] = arg.upper()
                break

    def power_on(self) -> Optional[str]:
        return self.raw("!1PWR01")

    def power_off(self) -> Optional[str]:
        return self.raw("!1PWR00")

    def power_query(self) -> Optional[str]:
        return self.raw("!1PWRQSTN")

    def _volume_move(self, sign: int) -> Optional[str]:
        msg = self.vol_move_msg(sign)
        if msg is None:
            self.volume_query()                      # громкость ещё не известна — спросим один раз
            msg = self.vol_move_msg(sign)
        if msg is None:
            return self.raw("!1MVLUP" if sign > 0 else "!1MVLDOWN")
        return self.raw("!1" + msg)

    def volume_up(self) -> Optional[str]:
        return self._volume_move(1)

    def volume_down(self) -> Optional[str]:
        return self._volume_move(-1)

    def volume_set(self, level: int) -> Optional[str]:
        level = max(0, min(self.vol_cap("1"), int(level)))
        return self.raw(f"!1MVL{level:02X}")

    def volume_query(self) -> Optional[str]:
        # Короче обычного CMD_TIMEOUT: MVL отвечает быстро, долго ждать незачем
        old_t = self.timeout
        try:
            self.timeout = min(old_t, 1.2)
            return self.raw("!1MVLQSTN")
        finally:
            self.timeout = old_t

    def mute(self, on: bool = True) -> Optional[str]:
        return self.raw("!1AMT01" if on else "!1AMT00")

    def mute_toggle(self) -> Optional[str]:
        return self.raw("!1AMTTG")

    def play(self) -> Optional[str]:
        return self.raw("!1NTCPLAY")

    def pause(self) -> Optional[str]:
        return self.raw("!1NTCPAUSE")

    def stop(self) -> Optional[str]:
        return self.raw("!1NTCSTOP")

    def next_track(self) -> Optional[str]:
        return self.raw("!1NTCTRUP")

    def prev_track(self) -> Optional[str]:
        return self.raw("!1NTCTRDN")

    def select_net(self) -> Optional[str]:
        return self.raw("!1SLI2B")

    def select_input(self, code: str) -> Optional[str]:
        return self.raw(f"!1SLI{code}")

    def query_status(self) -> OnkyoState:
        """Fast status: power + volume + mute + input + play state.
        Prefer this for UI/keepalive. Full inventory is OnkyoManager._full_status.

        Sends the core QSTN as one short burst and drains replies — much faster than
        five sequential raw() round-trips (each waiting for a matching prefix).
        """
        cmds = ("PWRQSTN", "MVLQSTN", "AMTQSTN", "SLIQSTN", "NSTQSTN")
        try:
            self.connect()
        except Exception:
            return self.state
        with self._lock:
            sock = self._ensure()
            self._rxbuf = getattr(self, "_rxbuf", b"")
            # drop stale noise
            pump = globals().get("_pump")
            if pump:
                for _ in range(8):
                    if not pump(self, sock, 0.0):
                        break
            for i, one in enumerate(cmds):
                msg = "!1" + one + chr(13)
                try:
                    sock.sendall(_pack_iscp(msg))
                except (OSError, ConnectionError):
                    self._sock = None
                    return self.state
                if i < len(cmds) - 1 and pump:
                    pump(self, sock, 0.08)
            # collect replies
            if pump:
                pump(self, sock, 0.25)
                for _ in range(15):
                    if not pump(self, sock, 0.0):
                        break
            else:
                # fallback if _pump not ready yet
                for q in cmds:
                    self.raw(q, wait=True)
        return self.state

    def query_nri(self) -> Optional[str]:
        """NRI — «Network Receiver Information» (XML модели). Разбираем зоны (volmax/volstep) и список входов.
        Best-effort: если ресивер не ответил, всё работает с безопасными значениями по умолчанию."""
        resp = self.raw("NRIQSTN", wait=True)
        if resp and "NRI" in resp[:6]:
            self._nri_raw = resp
            try:
                self._parse_nri(resp)
            except Exception:
                log.debug("NRI parse", exc_info=True)
        return resp

    def _parse_nri(self, xml: str) -> None:
        mm = re.search(r"<macaddress>\s*([0-9A-Fa-f:\-]{12,17})\s*</macaddress>", xml)
        if mm:
            self._nri_mac = re.sub(r"[^0-9A-Fa-f]", "", mm.group(1)).upper()
        attr = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
        volmax: Dict[str, str] = {}
        volstep: Dict[str, str] = {}
        zone_ids: List[str] = []
        for m in re.finditer(r"<zone\b([^>]*)>", xml, re.I):
            at = {k.lower(): v for k, v in attr.findall(m.group(1))}
            zid = at.get("id")
            if not zid:
                continue
            zone_ids.append(zid)
            if at.get("volmax", "").isdigit():
                volmax[zid] = at["volmax"]
            if "volstep" in at:
                volstep[zid] = at["volstep"]
        selectors: Dict[str, str] = {}
        for m in re.finditer(r"<selector\b([^>]*)>", xml, re.I):
            at = {k.lower(): v for k, v in attr.findall(m.group(1))}
            if at.get("id"):
                selectors[at["id"].upper()] = at.get("name", "")
        if zone_ids:
            self._nri_info = {"volmax": volmax, "volstep": volstep, "zones": zone_ids, "selectors": selectors}
            # зоны 2/3 опрашиваем, только если модель их заявила (раньше проверка «ZONE» в тексте была всегда истинна)
            self._caps["zones"] = any(z in ("2", "3") for z in zone_ids)
            log.info("NRI: зоны %s, volmax %s, шаг %s, входов %d", zone_ids, volmax, volstep, len(selectors))
        self._caps["net"] = "2B" in selectors or not selectors


_SEEN_TTL = 180.0


def _mac_from_identifier(ident: str) -> Optional[bytes]:
    """MAC из identifier discovery («0009B04448E0» / «00:09:B0:44:48:E0»). None — не MAC."""
    ident = (ident or "").strip()
    m = re.fullmatch(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", ident)
    if m:
        return bytes.fromhex(re.sub(r"[:-]", "", ident))
    if re.fullmatch(r"[0-9A-Fa-f]{12}", ident):
        return bytes.fromhex(ident)
    return None


def send_wol(mac: bytes) -> int:
    """Magic packet (6×FF + 16×MAC) на UDP 9 и 7: на все настоящие broadcast-адреса интерфейсов. → число отправок."""
    pkt = b"\xff" * 6 + mac * 16
    targets = {"255.255.255.255"}
    for itf in _interfaces():
        targets.add(itf["bcast"])
    sent = 0
    for t in targets:
        for port in (9, 7):
            try:
                sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sk.sendto(pkt, (t, port))
                sk.close()
                sent += 1
            except OSError as e:
                log.debug("WOL %s:%s: %s", t, port, e)
    return sent


# Шаг громкости для кнопок −/+ и крутилки, в «показаниях» ресивера (как на его дисплее). По умолчанию 0,5.
# Задаётся в настройках (remote_control.eiscp_volume_step) через set_vol_step().
VOL_STEP_DEFAULT = 0.5
VOL_STEP = VOL_STEP_DEFAULT


# Шкала громкости: «auto» — по данным ресивера (NRI), «0.5» — одна единица MVL = 0,5 на дисплее (дисплей = MVL ÷ 2),
# «1» — одна единица = 1. Автоопределение по NRI не у всех моделей надёжно, поэтому её можно задать вручную.
VOL_UNIT_MODE = "auto"


def set_vol_unit(value) -> str:
    global VOL_UNIT_MODE
    v = str(value or "auto").strip().replace(",", ".").lower()
    VOL_UNIT_MODE = v if v in ("auto", "0.5", "1") else "auto"
    return VOL_UNIT_MODE


def set_vol_step(value) -> float:
    """Применить шаг громкости (0,5…10). Мусор → значение по умолчанию. Возвращает принятое значение."""
    global VOL_STEP
    try:
        v = float(str(value).replace(",", "."))
        if not (v == v) or v <= 0:                     # NaN / ноль / отрицательное
            raise ValueError(value)
    except (TypeError, ValueError):
        v = VOL_STEP_DEFAULT
    VOL_STEP = max(0.5, min(10.0, round(v * 2) / 2))   # ресивер двигается не мельче 0,5
    return VOL_STEP


class ModeStore:
    """Режимы прослушивания, которые ресивер реально принял: результаты кнопок MOVIE / MUSIC / GAME / THX и выбор из списка.

    Ресивер не сообщает, какие режимы ему доступны, поэтому список «обучается»: режим попадает в него, когда ресивер
    подтвердил его командой LMD после нашей кнопки. Хранится в onkyo_modes.json рядом с config.yaml (переживает
    перезапуск), отдельно для каждого ресивера (по идентификатору из поиска, иначе по модели/адресу)."""

    FILE = "onkyo_modes.json"

    def __init__(self):
        self._lock = threading.Lock()
        self._cache: Dict[str, Dict[str, List[str]]] = {}      # папка → {ресивер: [коды]}
        self._hosts: Dict[str, Dict[str, str]] = {}            # папка → {адрес: MAC} (после перезапуска ключ известен сразу)

    def _path(self, directory: str) -> str:
        return os.path.join(directory or ".", self.FILE)

    def _load(self, directory: str) -> Dict[str, List[str]]:
        if directory in self._cache:
            return self._cache[directory]
        data: Dict[str, List[str]] = {}
        try:
            with open(self._path(directory), "r", encoding="utf-8") as f:
                raw = json.load(f)
            for k, v in (raw.get("receivers") or {}).items():
                codes = [str(x).upper() for x in (v.get("modes") if isinstance(v, dict) else v) or []]
                data[str(k)] = [x for x in codes if re.fullmatch(r"[0-9A-F]{2}", x)]
            self._hosts[directory] = {str(k): str(v) for k, v in (raw.get("hosts") or {}).items()}
        except FileNotFoundError:
            pass
        except Exception as e:                              # noqa: BLE001 — битый файл не должен ломать страницу
            log.warning("onkyo_modes.json не прочитан: %s", e)
        self._cache[directory] = data
        return data

    def _save(self, directory: str) -> None:
        data = self._cache.get(directory) or {}
        payload = {"version": 1, "receivers": {k: {"modes": v, "updated": int(time.time())} for k, v in data.items()},
                   "hosts": self._hosts.get(directory, {})}
        path = self._path(directory)
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except OSError as e:
            log.warning("onkyo_modes.json не записан: %s", e)

    def get(self, directory: str, key: str) -> List[str]:
        with self._lock:
            return list(self._load(directory).get(key, []))

    def add(self, directory: str, key: str, code: str) -> bool:
        code = (code or "").upper()
        if not re.fullmatch(r"[0-9A-F]{2}", code) or not key:
            return False
        with self._lock:
            lst = self._load(directory).setdefault(key, [])
            if code in lst:
                return False
            lst.append(code)
            self._save(directory)
            return True

    def host_alias(self, directory: str, host: str) -> str:
        with self._lock:
            self._load(directory)
            return self._hosts.get(directory, {}).get(host, "")

    def set_host(self, directory: str, host: str, key: str) -> None:
        with self._lock:
            self._load(directory)
            h = self._hosts.setdefault(directory, {})
            if h.get(host) != key:
                h[host] = key
                self._save(directory)

    def merge(self, directory: str, key: str, legacy: List[str]) -> None:
        """Ключ ресивера мог смениться (адрес → MAC из NRI): переносим записи старых ключей в новый."""
        with self._lock:
            data = self._load(directory)
            changed = False
            for k in legacy:
                if k and k != key and k in data:
                    cur = data.setdefault(key, [])
                    for code in data.pop(k):
                        if code not in cur:
                            cur.append(code)
                    changed = True
            if changed:
                self._save(directory)

    def clear(self, directory: str, key: str) -> int:
        with self._lock:
            lst = self._load(directory).pop(key, [])
            self._save(directory)
            return len(lst)


_MODES = ModeStore()
# LMD-кнопки приложения Onkyo Controller (по его описанию устройства: «LMD THX» → code="04", остальные — слова).
# Для THX приложение шлёт код 04 (LMD04), а не слово THX.
_LM_GROUPS = {"movie": "MOVIE", "music": "MUSIC", "game": "GAME", "thx": "04"}


class OnkyoManager:
    def __init__(self):
        self._lock = threading.Lock()
        self.receivers: List[ReceiverInfo] = []
        self.active: Optional[ReceiverInfo] = None
        self._client: Optional[eISCP] = None
        self.last_discover: float = 0.0
        self.last_error: str = ""
        self.announce_ip: str = ""  # LAN IP of this host (from config)
        self._auto_stop = threading.Event()
        self._auto_thread: Optional[threading.Thread] = None
        self._renderer_control: str = ""  # cached AVTransport controlURL
        self._nav_lock = threading.RLock()
        self._sync_cv = threading.Lock()
        self._sync_want = None
        self._sync_abort = False   # устарело: оставлено для совместимости, проверяется _sync_gen
        self._sync_gen = 0         # поколение запросов: любая новая синхронизация или ▶ увеличивает его
        self._sync_run_gen = None  # поколение, под которым идёт текущая синхронизация
        self._sync_thread = None
        self._rx_pos = None
        self._nav_busy = False  # True while play_server_path runs — now_playing must not touch socket
        self._status_generation = 0          # bumped on reconnect → UI can detect fresh state
        self._last_full_status = 0.0
        self._seen: Dict[str, tuple] = {}    # key → (ReceiverInfo, ts): ресивер, пропустивший один скан, не пропадает
        self._known_ids: Dict[str, str] = {}  # host → identifier (MAC) для Wake-on-LAN


    def discover(self, timeout: float = DISCOVERY_TIMEOUT, announce_ip: str = "") -> List[ReceiverInfo]:
        self.last_error = ""
        try:
            known = ([self.active.host] if self.active else []) + list(self._known_ids)
            recs = discover(timeout=timeout, announce_ip=announce_ip or getattr(self, "announce_ip", ""),
                            hosts=known)
        except Exception as e:
            self.last_error = str(e)
            log.exception("discover")
            recs = []
        with self._lock:
            now = time.time()
            for r in recs:
                self._seen[r.key()] = (r, now)
                if r.identifier:
                    self._known_ids[r.host] = r.identifier
            # список для UI: свежие + виденные за последние _SEEN_TTL секунд (ресивер в standby/занятый может промолчать)
            self.receivers = [r for r, ts in self._seen.values() if now - ts <= _SEEN_TTL]
            self.last_discover = now
            if self.active:
                key = self.active.key()
                still = next((r for r in recs if r.key() == key), None)
                if still:
                    self.active = still
            elif recs:
                self.active = recs[0]
                self._reconnect()
        return recs

    def select(self, host: str, port: int = EISCP_PORT) -> bool:
        host = (host or "").strip()
        if not host:
            return False
        with self._lock:
            for r in self.receivers:
                if r.host == host and r.port == port:
                    self.active = r
                    self._reconnect()
                    self._renderer_control = ""
                    return True
            self.active = ReceiverInfo(host=host, port=port, model="manual",
                                       identifier=self._known_ids.get(host, ""))
            self._reconnect()
            self._renderer_control = ""
            return True

    def start_auto(self, interval: float = 45.0) -> None:
        """Background discovery every `interval` seconds; auto-select first receiver."""
        if self._auto_thread and self._auto_thread.is_alive():
            return
        self._auto_stop.clear()

        def loop():
            # first run soon
            first = True
            while not self._auto_stop.is_set():
                try:
                    recs = self.discover(timeout=3.0, announce_ip=self.announce_ip)
                    if recs and not self.active:
                        self.select(recs[0].host, recs[0].port)
                        log.info("auto-selected %s %s", recs[0].model, recs[0].host)
                    elif recs and self.active:
                        # keep active if still present; else switch (по объединённому списку — один пропущенный скан не повод)
                        keys = {r.key() for r in self.receivers}
                        if self.active.key() not in keys:
                            self.select(recs[0].host, recs[0].port)
                            log.info("active lost, switched to %s", recs[0].host)
                except Exception:
                    log.exception("auto-discover")
                # wait
                self._auto_stop.wait(5.0 if first else interval)
                first = False

        self._auto_thread = threading.Thread(target=loop, name="onkyo-auto", daemon=True)
        self._auto_thread.start()
        log.info("Onkyo auto-discovery started (every %ss)", interval)

    def stop_auto(self) -> None:
        self._auto_stop.set()

    def _reconnect(self) -> None:
        """Новый клиент для active. Сеть (connect/NRI/статус) — в фоновом потоке: раньше всё это шло под замком
        менеджера и блокировало client() и веб-страницы на секунды."""
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        if self.active:
            c = self._client = eISCP(self.active.host, self.active.port)

            def warm():
                # После подключения сразу обновляем ключевое состояние (аналог «Basic sync» официального приложения)
                try:
                    c.connect()
                    c.query_nri()                 # зоны, volmax, входы
                    c.query_status()              # core: PWR/MVL/AMT/SLI/NST
                    self._status_generation += 1
                    self._last_full_status = 0.0
                except Exception as e:
                    log.debug("post-reconnect status: %s", e)

            threading.Thread(target=warm, name="onkyo-warm", daemon=True).start()

    def _wake(self, c: "eISCP", wait_s: float = 25.0) -> bool:
        """Wake-on-LAN по MAC ресивера + ожидание, пока откроется порт eISCP. True — ресивер проснулся."""
        ident = (self.active.identifier if self.active else "") or self._known_ids.get(c.host, "")
        mac = _mac_from_identifier(ident)
        if not mac:
            log.info("WOL: у ресивера %s нет MAC в данных discovery (identifier=%r)", c.host, ident)
            return False
        n = send_wol(mac)
        log.info("WOL: magic packet на %s отправлен (%d шт.), жду порт %s", mac.hex(":") if hasattr(mac, "hex") else mac, n, c.port)
        t_end = time.time() + wait_s
        while time.time() < t_end:
            if _tcp_probe(c.host, c.port, timeout=1.0):
                time.sleep(1.5)                       # дать поднять сетевой стек eISCP
                return True
            time.sleep(1.0)
        log.info("WOL: порт %s не открылся за %.0f с", c.port, wait_s)
        return False

    def client(self) -> Optional[eISCP]:
        with self._lock:
            if self._client is None and self.active:
                self._client = eISCP(self.active.host, self.active.port)
            if self._client is not None:
                self._client._last_use = time.time()   # для keepalive
            return self._client

    def _set_power(self, c: "eISCP", want: bool) -> Optional[str]:
        """Включить/выключить без ложных тайм-аутов.

        Если ресивер уже в нужном состоянии, на PWR01/PWR00 он эхо не шлёт, и ждать ответ бессмысленно
        (так же жалуются в Home Assistant). Поэтому сначала спрашиваем PWRQSTN — на него отвечают всегда.

        Включение: PWR01 идемпотентна, поэтому шлём её без ожидания эхо и повторяем каждые ~4 с, пока PWRQSTN
        не покажет PWR01 (из Network Standby ресивер просыпается медленно и первые команды может проглотить).
        """
        q = c.power_query()
        if q is not None and c.state.power == want:
            return q                                   # уже в нужном состоянии
        if not want:
            resp = c.power_off()
            if resp is not None:
                return resp
            q = c.power_query()
            if q is not None and c.state.power is False:
                return q
            return None
        end, last = time.time() + 20.0, 0.0
        while time.time() < end:
            if time.time() - last >= 4.0:
                c.raw("!1PWR01", wait=False)
                last = time.time()
            time.sleep(1.0)
            q = c.power_query()
            if q is not None and c.state.power:
                self._power_on_at = time.time()
                return q
        return None

    # команды, безопасные посреди навигации по меню: только отправляем пакет, НИЧЕГО не читаем из сокета
    # (ответ подхватит навигация и обновит состояние) — иначе raw() проглатывал бы списки станций,
    # и ресивер включал бы не ту станцию.
    _BLIND_CMDS = {"vol_up": "MVLUP", "vol_down": "MVLDOWN", "mute": "AMT01", "unmute": "AMT00",
                   "mute_toggle": "AMTTG"}

    def cmd(self, name: str, arg: str = "") -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        got = self._nav_lock.acquire(blocking=False)
        if not got and not self._nav_busy:
            # замок на долю секунды берёт фоновый keepalive/статус — просто подождём, а не откажем
            got = self._nav_lock.acquire(timeout=3)
        if not got:
            # идёт переход по меню NET (запуск трека): ему нельзя мешать
            msg = self._BLIND_CMDS.get(name)
            if name in ("vol_up", "vol_down"):
                msg = c.vol_move_msg(1 if name == "vol_up" else -1) or msg
            if name == "vol_set":
                try:
                    msg = "MVL%02X" % max(0, min(c.vol_cap("1"), int(arg or 0)))
                except ValueError:
                    msg = None
            else:
                mz = re.fullmatch(r"z([23])_(vol_up|vol_down|vol_set|mute_toggle|mute|unmute)", name)
                if mz:
                    z = _ZONES[mz.group(1)]
                    try:
                        msg = {"vol_up": z["volume"] + "UP", "vol_down": z["volume"] + "DOWN",
                               "vol_set": z["volume"] + "%02X" % max(0, min(c.vol_cap(mz.group(1)), int(arg or 0))),
                               "mute_toggle": z["mute"] + "TG", "mute": z["mute"] + "01",
                               "unmute": z["mute"] + "00"}[mz.group(2)]
                    except ValueError:
                        msg = None
            if not msg:
                return {"ok": False, "error": "ресивер сейчас переходит по меню (запуск трека) — "
                                              "повторите через несколько секунд"}
            c.raw(msg, wait=False)
            return {"ok": True, "response": None, "queued": True,
                    "state": {"power": c.state.power, "volume": c.state.volume, "mute": c.state.mute}}
        try:
            return self._cmd_run(name, arg)
        finally:
            self._nav_lock.release()

    @staticmethod
    def _seek(c, arg: str):
        """Перемотка NET/USB-трека (ISCP «NTS»). Формат времени у моделей разный: сначала hh:mm:ss,
        если по NTM видно, что позиция не сдвинулась, — повтор в формате mm:ss."""
        try:
            sec = max(0, int(float(arg)))
        except (TypeError, ValueError):
            return False
        h, m, s = sec // 3600, sec % 3600 // 60, sec % 60

        def moved() -> Optional[bool]:
            time.sleep(0.9)
            try:
                r = c.raw("!1NTMQSTN") or ""
            except Exception:
                return None
            if not r.startswith("NTM"):
                return None
            p = _hms(r[3:].partition("/")[0])
            return None if p is None else abs(p - sec) <= 6

        c.raw(f"!1NTS{h:02d}:{m:02d}:{s:02d}", wait=False)
        if moved() is False:
            c.raw(f"!1NTS{sec // 60:02d}:{s:02d}", wait=False)
            moved()
        return f"NTS {sec}"

    def _cmd_run(self, name: str, arg: str = "") -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        try:
            if name in ("power_on", "power_toggle") and not _tcp_probe(c.host, c.port, timeout=1.0):
                # порт 60128 закрыт — ресивер в глубоком сне (без Network Standby): будим Wake-on-LAN по MAC из discovery
                self._wake(c)
            try:
                c.connect()
            except Exception as e:
                return {"ok": False, "error": f"не удалось подключиться к {c.host}:{c.port}: {e}"}

            resp = None
            if name in ("power_on", "power_off"):
                resp = self._set_power(c, name == "power_on")
            elif name == "power_toggle":
                q = c.power_query()                    # полный таймаут, а не быстрый опрос ~0.6 с
                cur = bool(c.state.power) if q is not None else False   # молчит -> считаем, что в standby
                if cur and time.time() - getattr(self, "_power_on_at", 0.0) < 10.0:
                    resp = q                           # только что включили — повторное нажатие не выключает
                else:
                    resp = self._set_power(c, not cur)
            elif name == "vol_up":
                resp = c.volume_up()
                # Some models ack with MVL, some only with "OK"/nothing — force refresh
                if c.state.volume is None or (resp and resp[2:5] != "MVL"):
                    c.volume_query()
            elif name == "vol_down":
                resp = c.volume_down()
                if c.state.volume is None or (resp and resp[2:5] != "MVL"):
                    c.volume_query()
            elif name == "vol_set":
                resp = c.volume_set(int(arg or 0))
                if c.state.volume is None or (resp and resp[2:5] != "MVL"):
                    c.volume_query()
            elif name == "mute":
                resp = c.mute(True)
            elif name == "unmute":
                resp = c.mute(False)
            elif name == "mute_toggle":
                resp = c.mute_toggle()
            elif name == "play":
                resp = c.play()
            elif name == "pause":
                resp = c.pause()
            elif name == "stop":
                resp = c.stop()
            elif name == "next":
                resp = c.next_track()
            elif name == "prev":
                resp = c.prev_track()
            elif name == "seek":
                resp = self._seek(c, arg)
                if resp is False:
                    return {"ok": False, "error": "неверная позиция для перемотки"}
            elif name == "net":
                resp = c.select_net()
            elif name == "status":
                self._full_status(c)
                d = self._state_dict(c)
                d.update({"ok": True, "host": c.host, "model": (self.active.model if self.active else "")})
                return d
            elif name == "raw":
                a_ = (arg or "").strip()
                # одна команда за раз: управляющие символы (в т.ч. \r, \n, 0x1A) дали бы «склейку» нескольких сообщений
                if (not a_ or len(a_) > 255 or re.search(r"[\x00-\x1f\x7f]", a_)
                        or (a_.startswith("!") and not a_.startswith("!1"))):
                    return {"ok": False, "error": "raw: одна команда eISCP без управляющих символов, например PWRQSTN или !1MVLUP"}
                resp = c.raw(a_)
            else:
                ext = self._cmd_ext(c, name, arg)
                if ext is None:
                    return {"ok": False, "error": f"unknown command {name}"}
                return ext
            if resp is None and name in ("power_on", "power_off", "power_toggle"):
                return {"ok": False,
                        "error": f"ресивер {c.host} не ответил на команду питания (нет связи или глубокий сон — "
                                 "проверьте, что у ресивера включён Network Standby)"}
            return {
                "ok": True,
                "response": resp,
                "state": {
                    "power": c.state.power,
                    "volume": c.state.volume,
                    "mute": c.state.mute,
                    "input": c.state.input,
                    "playing": c.state.playing,
                },
            }
        except Exception as e:
            log.exception("onkyo cmd %s", name)
            return {"ok": False, "error": str(e)}


def _sound_dict(st) -> dict:
    """Звуковые настройки в человеческом виде (None — ресивер не ответил: функции нет в модели)."""
    from .onkyo_codes import parse_level, parse_tone
    r = st.sound or {}

    def num(key):
        v = r.get(key)
        return int(v, 16) if v and re.fullmatch(r"[0-9A-Fa-f]{2}", v) else None

    return {
        "bass": parse_tone(r.get("tone_b")), "treble": parse_tone(r.get("tone_t")),
        "center": parse_level(r.get("center")), "sub1": parse_level(r.get("sub1")), "sub2": parse_level(r.get("sub2")),
        "dialog": num("dialog"), "vocal": num("vocal"), "stereo_assign": r.get("stereo_assign"), "optimizer": (None if num("optimizer") is None else bool(num("optimizer"))),
        "hdmi_out": r.get("hdmi_out"), "cec": (None if num("cec") is None else bool(num("cec"))),
        "late_night": r.get("late_night"),
    }


def _state_dict(self, c: "eISCP") -> dict:
    """Полное состояние ресивера (из кэша клиента) для веб-панели и API."""
    from .onkyo_codes import DIMMER, input_name, listening_name
    st = c.state
    zones = {}
    for zn, z in (st.zones or {}).items():
        zz = dict(z)
        zz["input_name"] = input_name(z.get("input"))
        zones[zn] = zz
    return {
        "power": st.power, "volume": st.volume, "mute": st.mute,
        "vol_unit": c.vol_unit("1"), "vol_step": c.vol_step_raw("1"), "vol_max": c.vol_cap("1"),
        "input": st.input, "input_name": input_name(st.input),
        "playing": st.playing,
        "listening": st.listening, "listening_name": listening_name(st.listening),
        "lm_learned": [{"id": k, "text": f"{listening_name(k)} [{k}]"} for k in self.lm_learned()],
        "sleep": st.sleep, "dimmer": st.dimmer, "dimmer_name": DIMMER.get(st.dimmer or "", ""),
        "zones": zones,
        "sound": _sound_dict(st),
    }


def _full_status(self, c: "eISCP") -> None:
    """Inventory status in priority tiers.

    Official app separates BasicSync / ZoneSync / AudioAdjustSync.
    Sending 25+ QSTN in one burst causes slow responses and timeouts on many
    firmwares.  We now:
      1) always refresh critical state first (fast path)
      2) then secondary + zones + sound, with shorter overall wait
    Unsupported commands simply stay silent — that is fine.
    """
    # Don't block navigation longer than necessary
    if not self._nav_lock.acquire(timeout=1.5):
        return
    try:
        # Tier 1 — must-have for UI (matches official BasicSync core)
        core = ["PWRQSTN", "MVLQSTN", "AMTQSTN", "SLIQSTN", "NSTQSTN"]
        self._raw_quiet(core, wait=1.0, quiet=0.20)

        # Tier 2 — listening mode, sleep, dimmer
        secondary = ["LMDQSTN", "SLPQSTN", "DIMQSTN"]
        self._raw_quiet(secondary, wait=0.8, quiet=0.18)

        # Tier 3 — zones (only if we ever saw zone replies or NRI hinted)
        caps = getattr(c, "_caps", {}) or {}
        zones = ["ZPWQSTN", "ZVLQSTN", "ZMTQSTN", "SLZQSTN", "PW3QSTN", "VL3QSTN", "MT3QSTN", "SL3QSTN"]
        if caps.get("zones", True):          # default True until NRI says otherwise
            self._raw_quiet(zones, wait=0.9, quiet=0.18)

        # Tier 4 — sound / tone (lowest priority)
        sound = ["TFRQSTN", "CTLQSTN", "SWLQSTN", "SW2QSTN", "SCDQSTN", "VOCQSTN",
                 "SAMQSTN", "MOTQSTN", "HDOQSTN", "CECQSTN", "LTNQSTN"]
        self._raw_quiet(sound, wait=0.9, quiet=0.18)

        self._last_full_status = time.time()
    finally:
        self._nav_lock.release()


def _cmd_ext(self, c: "eISCP", name: str, arg: str) -> Optional[dict]:
    """Расширенные команды: вход, режим прослушивания, сон, дисплей, зоны 2/3. None — команда неизвестна."""
    from .onkyo_codes import INPUTS, LISTENING, resolve_input
    arg = (arg or "").strip()
    send: List[str] = []
    learn: Optional[str] = None            # "group" — запомнить итоговый режим; 2 hex — запомнить этот код, если ресивер подтвердил
    lm_before = ""                         # режим до нажатия кнопки группы (чтобы понять, принял ли ресивер кнопку)
    m = re.fullmatch(r"z([23])_(power_on|power_off|vol_up|vol_down|vol_set|mute_toggle|mute|unmute|input)", name)
    if name == "input":
        code = resolve_input(arg)
        if not code:
            return {"ok": False, "error": f"неизвестный вход «{arg}»"}
        send = [f"SLI{code}"]
    elif name == "listen":
        code = arg.upper()
        if code not in LISTENING and code not in self.lm_learned():
            return {"ok": False, "error": f"неизвестный режим прослушивания «{arg}»"}
        send = [f"LMD{code}", "LMDQSTN"]
        learn = code
    elif name == "lm_group":
        # кнопки MOVIE / MUSIC / GAME / THX из приложения Onkyo: каждое нажатие переключает на следующий режим группы
        tok = _LM_GROUPS.get(arg.lower())
        if not tok:
            return {"ok": False, "error": "группа режимов: movie | music | game | thx"}
        send = [f"LMD{tok}"]               # QSTN отдельно: ресивер отвечает на него всегда и мешал бы понять, принял ли он кнопку
        learn = "group"
        if not c.state.listening and self._nav_lock.acquire(timeout=5):      # текущий режим ещё неизвестен — узнаём
            try:
                self._raw_quiet(["LMDQSTN"], wait=1.5, quiet=0.4)
            finally:
                self._nav_lock.release()
        lm_before = (c.state.listening or "").upper()
    elif name == "lm_forget":
        n = self._lm_clear()
        return {"ok": True, "response": f"список режимов очищен ({n})", "state": self._state_dict(c)}
    elif name == "sleep":
        try:
            mins = int(arg or 0)
        except ValueError:
            return {"ok": False, "error": "минуты сна — число (0 — выключить)"}
        send = ["SLPOFF"] if mins <= 0 else [f"SLP{max(1, min(90, mins)):02X}"]
    elif name == "rawx":
        # произвольная команда eISCP, показываем ВСЕ ответы ресивера (для диагностики)
        cmdline = arg.strip().upper().replace("!1", "", 1)
        if not re.fullmatch(r"[A-Z0-9]{3}[A-Z0-9+\-/ ]{0,40}", cmdline):
            return {"ok": False, "error": "команда eISCP: 3 буквы/цифры + параметр, например NTCUP или SLIQSTN"}
        rs = self._raw_quiet(cmdline, wait=2.5, quiet=0.6)
        return {"ok": True, "response": " | ".join(rs[:12]) if rs else "(ответа нет)", "replies": rs[:40],
                "state": self._state_dict(c)}
    elif name == "sniff":
        return self.sniff_start(arg)
    elif name == "sniff_stop":
        return self.sniff_stop()
    elif name == "dimmer":
        if arg not in ("00", "01", "02", "03"):
            return {"ok": False, "error": "яркость дисплея: 00..03"}
        send = [f"DIM{arg}", "DIMQSTN"]
    elif m:
        pw, vl, mt, sl = (_ZONES[m.group(1)][k] for k in ("power", "volume", "mute", "input"))
        act = m.group(2)
        if act == "power_on":
            send = [f"{pw}01"]
        elif act == "power_off":
            send = [f"{pw}00"]
        elif act == "vol_up":
            send = [f"{vl}UP"]
        elif act == "vol_down":
            send = [f"{vl}DOWN"]
        elif act == "vol_set":
            try:
                send = [f"{vl}{max(0, min(c.vol_cap(m.group(1)), int(arg))):02X}"]
            except ValueError:
                return {"ok": False, "error": "громкость — число"}
        elif act == "mute_toggle":
            send = [f"{mt}TG"]
        elif act == "mute":
            send = [f"{mt}01"]
        elif act == "unmute":
            send = [f"{mt}00"]
        elif act == "input":
            code = resolve_input(arg)
            if not code:
                return {"ok": False, "error": f"неизвестный вход «{arg}»"}
            send = [f"{sl}{code}"]
    elif name in ("key", "osd"):
        # клавиши пульта: только отправка без ожидания ответа — нажатия должны быть мгновенными
        from .onkyo_codes import NTC_KEYS, OSD_KEYS
        k = arg.upper()
        if k not in (NTC_KEYS if name == "key" else OSD_KEYS):
            return {"ok": False, "error": f"неизвестная клавиша «{arg}»"}
        if not self._nav_lock.acquire(timeout=3):
            return {"ok": False, "error": "ресивер занят навигацией по меню — повторите через несколько секунд"}
        try:
            c.raw(("NTC" if name == "key" else "OSD") + k, wait=False)
        finally:
            self._nav_lock.release()
        return {"ok": True, "response": None, "queued": True}
    elif name in ("ctv", "cdv"):
        # пульты TV / BD-DVD через HDMI CEC: отправка без ожидания ответа
        from .onkyo_codes import CTV_KEYS, CDV_KEYS
        k = arg.upper()
        if k not in (CTV_KEYS if name == "ctv" else CDV_KEYS):
            return {"ok": False, "error": f"неизвестная клавиша «{arg}»"}
        if not self._nav_lock.acquire(timeout=3):
            return {"ok": False, "error": "ресивер занят навигацией по меню — повторите через несколько секунд"}
        try:
            c.raw(name.upper() + k, wait=False)
        finally:
            self._nav_lock.release()
        return {"ok": True, "response": None, "queued": True}
    elif name in ("tone_bass", "tone_treble"):
        from .onkyo_codes import fmt_tone
        try:
            v = fmt_tone(int(arg))
        except ValueError:
            return {"ok": False, "error": "тон — число от -10 до +10"}
        send = [("TFRB" if name == "tone_bass" else "TFRT") + v, "TFRQSTN"]
    elif re.fullmatch(r"tone_(bass|treble)_(up|down)", name):
        pre = "TFRB" if "bass" in name else "TFRT"
        send = [pre + ("UP" if name.endswith("up") else "DOWN"), "TFRQSTN"]
    elif re.fullmatch(r"level_(center|sub1|sub2)_(up|down)", name):
        from .onkyo_codes import LEVEL_CMDS
        mc = re.fullmatch(r"level_(center|sub1|sub2)_(up|down)", name)
        cm = LEVEL_CMDS[mc.group(1)]
        send = [cm + mc.group(2).upper(), cm + "QSTN"]
    elif name == "stereo_assign":
        code = arg.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2}", code):
            return {"ok": False, "error": "режим Stereo Assign: двухсимвольный код (FR — Front, SR — Surround)"}
        send = [f"SAM{code}", "SAMQSTN"]
    elif name == "vocal":
        try:
            n = int(arg)
        except ValueError:
            return {"ok": False, "error": "значение — число 0..5"}
        if not 0 <= n <= 5:
            return {"ok": False, "error": "значение 0..5"}
        send = [f"VOC{n:02X}", "VOCQSTN"]
    elif name in ("repeat", "shuffle"):
        # повтор / случайный порядок: переключение кнопкой плеера, без ожидания
        if not self._nav_lock.acquire(timeout=3):
            return {"ok": False, "error": "ресивер занят навигацией по меню — повторите через несколько секунд"}
        try:
            c.raw("NTCREPEAT" if name == "repeat" else "NTCRANDOM", wait=False)
        finally:
            self._nav_lock.release()
        return {"ok": True, "response": None, "queued": True}
    elif name in ("dialog", "optimizer", "cec", "late_night", "hdmi_out"):
        from .onkyo_codes import HDMI_OUT, LATE_NIGHT
        pre = {"dialog": "SCD", "optimizer": "MOT", "cec": "CEC", "late_night": "LTN", "hdmi_out": "HDO"}[name]
        try:
            n = int(arg, 16 if name == "hdmi_out" else 10)
        except ValueError:
            return {"ok": False, "error": "значение — число"}
        lim = {"dialog": 5, "optimizer": 1, "cec": 1, "late_night": 3, "hdmi_out": 5}[name]
        if not 0 <= n <= lim:
            return {"ok": False, "error": f"значение 0..{lim}"}
        send = [f"{pre}{n:02X}", f"{pre}QSTN"]
    else:
        return None
    if not self._nav_lock.acquire(timeout=5):
        return {"ok": False, "error": "ресивер занят навигацией по меню — повторите через несколько секунд"}
    try:
        rs = self._raw_quiet(send, wait=2.0, quiet=0.5)
    finally:
        self._nav_lock.release()
    if learn:
        seen = [x.lstrip("!1") for x in rs if x.lstrip("!1").startswith("LMD")]
        cur = (c.state.listening or "").upper()
        if learn == "group":
            if not seen:
                # на сообщение кнопки ответа нет: возможно, режим просто не сменился — сверяем с тем, что было
                before = lm_before
                if self._nav_lock.acquire(timeout=5):
                    try:
                        self._raw_quiet(["LMDQSTN"], wait=1.5, quiet=0.4)
                    finally:
                        self._nav_lock.release()
                cur = (c.state.listening or "").upper()
                if not cur or cur == before:
                    return {"ok": False, "error": f"ресивер не ответил на {send[0]} и режим не изменился — эта кнопка режимов "
                                                  f"у модели не поддерживается",
                            "state": self._state_dict(c)}
            if self._lm_learn(cur):
                log.info("режим прослушивания %s добавлен в список ресивера", cur)
        elif cur == learn and self._lm_learn(cur):
            log.info("режим прослушивания %s добавлен в список ресивера", cur)
    return {"ok": True, "response": " ".join(rs[:4])[:120], "state": self._state_dict(c)}


_SNIFF_NOISE = ("NTM", "NJA", "NTR", "FLD", "NLS", "NLU", "NLT", "NLA", "NDS", "NST", "NAT", "NAL", "NTI", "NFI",
                "NMS", "NPR", "UPD")


def sniff_start(self, arg: str = "") -> dict:
    """«Слушать ресивер»: собираем всё, что он присылает сам (в фоне, без блокировки остальных команд).
    Меняете настройку в официальном приложении (Dirac, Stereo Assign, CEC…) — здесь видны её eISCP-команды."""
    c = self.client()
    if not c:
        return {"ok": False, "error": "ресивер не выбран"}
    try:
        secs = max(10, min(300, int(arg or 60)))
    except ValueError:
        secs = 60
    sn = self._sniff
    if sn.get("running"):
        sn["until"] = time.time() + secs
        return {"ok": True, "response": f"слушаю ещё {secs} с"}
    c._tap = []
    sn.clear()
    sn.update({"running": True, "started": time.time(), "until": time.time() + secs, "items": []})

    def work():
        idx: Dict[str, list] = {}
        try:
            while time.time() < sn["until"] and sn.get("running"):
                try:
                    self._raw_quiet("", wait=1.0, quiet=1.0)       # прочитать, что пришло
                except Exception:
                    time.sleep(0.5)
                tap = c._tap
                if tap:
                    c._tap = []
                    for m in tap:
                        if m.startswith(_SNIFF_NOISE) or m.endswith("QSTN"):
                            continue
                        if m in idx:
                            idx[m][1] += 1
                        else:
                            idx[m] = [m[:160], 1, round(time.time() - sn["started"], 1)]
                            sn["items"].append(idx[m])
        finally:
            c._tap = None
            sn["running"] = False

    threading.Thread(target=work, name="onkyo-sniff", daemon=True).start()
    return {"ok": True, "response": f"слушаю ресивер {secs} с — меняйте настройки в официальном приложении"}


def sniff_stop(self) -> dict:
    self._sniff["running"] = False
    return {"ok": True, "response": "остановлено"}


def live_state(self) -> dict:
    """Состояние из кэша (без запросов к ресиверу) + журнал «слушать ресивер» — для живого обновления страницы."""
    c = self.client()
    if not c:
        return {"ok": False, "error": "ресивер не выбран"}
    d = self._state_dict(c)
    d["ok"] = True
    d["online"] = c._sock is not None
    sn = self._sniff
    d["sniff"] = {"running": bool(sn.get("running")), "left": max(0, int(sn.get("until", 0) - time.time())),
                  "items": list(sn.get("items", []))}
    return d


OnkyoManager.sniff_start = sniff_start
OnkyoManager.sniff_stop = sniff_stop
OnkyoManager.live_state = live_state
OnkyoManager._sniff = {}
def _lm_key(self) -> str:
    """Ключ ресивера для списка режимов: идентификатор из поиска (MAC), иначе MAC из NRI, иначе модель@адрес."""
    a = self.active
    if not a:
        return ""
    norm = lambda x: re.sub(r"[^0-9A-Za-z]", "", x or "").upper()
    d = getattr(self, "state_dir", "") or "."
    ident = norm(a.identifier)
    mac = norm(getattr(getattr(self, "_client", None), "_nri_mac", ""))
    for cand in (ident, mac):
        if re.fullmatch(r"[0-9A-F]{12}", cand):
            _MODES.set_host(d, a.host, cand)                   # запомнить «адрес → MAC» для следующего запуска
            return cand
    if (a.identifier or "").strip():
        return a.identifier.strip()                            # идентификатор есть, но это не MAC — используем как есть
    alias = _MODES.host_alias(d, a.host)                       # MAC ещё не получен (после перезапуска) — берём запомненный
    return alias or f"{a.model or 'receiver'}@{a.host}"


def _lm_legacy_keys(self) -> List[str]:
    a = self.active
    if not a:
        return []
    return [f"{a.model or 'receiver'}@{a.host}", f"manual@{a.host}", f"receiver@{a.host}", (a.identifier or "").strip()]


def _lm_dir(self) -> str:
    return getattr(self, "state_dir", "") or "."


def lm_learned(self) -> List[str]:
    """Коды режимов, которые ресивер уже принимал (в порядке таблицы LISTENING)."""
    from .onkyo_codes import LISTENING
    _MODES.merge(self._lm_dir(), self._lm_key(), self._lm_legacy_keys())
    got = _MODES.get(self._lm_dir(), self._lm_key())
    order = {k: i for i, k in enumerate(LISTENING)}
    return sorted(got, key=lambda x: (order.get(x, 999), x))


def _lm_learn(self, code: str) -> bool:
    _MODES.merge(self._lm_dir(), self._lm_key(), self._lm_legacy_keys())
    return _MODES.add(self._lm_dir(), self._lm_key(), code)


def _lm_clear(self) -> int:
    return _MODES.clear(self._lm_dir(), self._lm_key())


OnkyoManager._lm_key = _lm_key
OnkyoManager._lm_legacy_keys = _lm_legacy_keys
OnkyoManager._lm_dir = _lm_dir
OnkyoManager.lm_learned = lm_learned
OnkyoManager._lm_learn = _lm_learn
OnkyoManager._lm_clear = _lm_clear
OnkyoManager._state_dict = _state_dict
OnkyoManager._full_status = _full_status
OnkyoManager._cmd_ext = _cmd_ext

manager = OnkyoManager()


# ---------------------------------------------------------------------------
# UPnP MediaRenderer control (real Play of a stream URL on the receiver)
# ---------------------------------------------------------------------------

import urllib.request
import urllib.error
from xml.etree import ElementTree as ET

SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900


def _ssdp_search_renderer(timeout: float = 3.0) -> List[dict]:
    """Find UPnP MediaRenderer devices (Onkyo usually exposes one)."""
    req = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP_ADDR}:{SSDP_PORT}\r\n"
        "MAN: \"ssdp:discover\"\r\n"
        "MX: 2\r\n"
        "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
        "\r\n"
    ).encode("ascii")
    found: Dict[str, dict] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(0.4)
    try:
        sock.bind(("", 0))
        for _ in range(2):
            try:
                sock.sendto(req, (SSDP_ADDR, SSDP_PORT))
            except OSError:
                pass
            time.sleep(0.15)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", errors="replace")
            headers = {}
            for line in text.split("\r\n")[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().upper()] = v.strip()
            loc = headers.get("LOCATION") or headers.get("Location".upper())
            if not loc:
                continue
            usn = headers.get("USN", "")
            found[loc] = {"location": loc, "usn": usn, "host": addr[0]}
    finally:
        sock.close()
    return list(found.values())


def _fetch_xml(url: str, timeout: float = 3.0) -> Optional[ET.Element]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DLNA-emu/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return ET.fromstring(r.read())
    except Exception as e:
        log.debug("fetch %s: %s", url, e)
        return None


def _find_avtransport_control(desc_url: str) -> Optional[str]:
    """Return AVTransport controlURL (absolute) from device description."""
    root = _fetch_xml(desc_url)
    if root is None:
        return None
    # namespace-agnostic search
    def local(tag: str) -> str:
        return tag.split("}")[-1] if "}" in tag else tag

    base = desc_url.rsplit("/", 1)[0] + "/"
    # look for URLBase
    for el in root.iter():
        if local(el.tag) == "URLBase" and el.text:
            base = el.text if el.text.endswith("/") else el.text + "/"
            break

    for svc in root.iter():
        if local(svc.tag) != "service":
            continue
        stype = scp = control = None
        for ch in svc:
            n = local(ch.tag)
            if n == "serviceType":
                stype = (ch.text or "").strip()
            elif n == "SCPDURL":
                scp = (ch.text or "").strip()
            elif n == "controlURL":
                control = (ch.text or "").strip()
        if stype and "AVTransport" in stype and control:
            if control.startswith("http"):
                return control
            if control.startswith("/"):
                # absolute path on host
                from urllib.parse import urlparse
                u = urlparse(desc_url)
                return f"{u.scheme}://{u.netloc}{control}"
            return base + control
    return None


def _soap_play(control_url: str, stream_url: str, title: str = "DLNA-emu") -> dict:
    """SetAVTransportURI + Play on MediaRenderer."""
    try:
        from .translit import translit as _tl
        title = _tl(title)     # транслит названия для ресивера (если включён в настройках)
    except Exception:
        pass
    # detect mime from url
    low = stream_url.lower()
    if ".flac" in low:
        mime, pn = "audio/flac", "FLAC"
    elif ".mp3" in low or ".mpeg" in low:
        mime, pn = "audio/mpeg", "MP3"
    elif ".m4a" in low or ".aac" in low:
        mime, pn = "audio/mp4", "AAC"
    else:
        mime, pn = "audio/mpeg", "MP3"
    protocol = f"http-get:*:{mime}:DLNA.ORG_PN={pn};DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"

    meta = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        f'<item id="0" parentID="-1" restricted="1">'
        f'<dc:title>{_xml_esc(title)}</dc:title>'
        f'<upnp:class>object.item.audioItem.musicTrack</upnp:class>'
        f'<res protocolInfo="{protocol}">{_xml_esc(stream_url)}</res>'
        f'</item></DIDL-Lite>'
    )
    meta_esc = (
        meta.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    uri_esc = (
        stream_url.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )

    def soap(action: str, body_inner: str) -> tuple:
        envelope = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f"<s:Body>{body_inner}</s:Body></s:Envelope>"
        )
        data = envelope.encode("utf-8")
        req = urllib.request.Request(
            control_url,
            data=data,
            method="POST",
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPACTION": f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"',
                "Content-Length": str(len(data)),
                "User-Agent": "DLNA-emu/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            return e.code, body
        except Exception as e:
            return 0, str(e)

    def try_set(meta_payload: str) -> tuple:
        set_body = (
            '<u:SetAVTransportURI xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            f"<CurrentURI>{uri_esc}</CurrentURI>"
            f"<CurrentURIMetaData>{meta_payload}</CurrentURIMetaData>"
            "</u:SetAVTransportURI>"
        )
        return soap("SetAVTransportURI", set_body)

    # 1) with metadata
    code1, resp1 = try_set(meta_esc)
    # 2) empty metadata fallback (some Onkyo)
    if code1 not in (200, 204):
        log.info("SetAVTransportURI with meta failed %s, try empty", code1)
        code1, resp1 = try_set("")
    if code1 not in (200, 204):
        return {"ok": False, "step": "SetAVTransportURI", "code": code1, "resp": resp1[:400]}

    play_body = (
        '<u:Play xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
        "<InstanceID>0</InstanceID>"
        "<Speed>1</Speed>"
        "</u:Play>"
    )
    code2, resp2 = soap("Play", play_body)
    if code2 not in (200, 204):
        return {"ok": False, "step": "Play", "code": code2, "resp": resp2[:400]}
    return {"ok": True, "step": "Play", "code": code2}


def _xml_esc(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _probe_onkyo_description(host: str) -> List[str]:
    """Fast parallel probe of common Onkyo UPnP description URLs."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    ports = (8080, 8008, 60006, 60000, 49152, 39520, 80)
    paths = (
        "/description.xml",
        "/MediaRendererDevDesc.xml",
        "/upnp/desc.xml",
        "/xml/device_description.xml",
        "/DeviceDescription.xml",
        "/dms/device_description.xml",
        "/upnp/desc/aios_device/aios_device.xml",       # Denon / Marantz с HEOS (порт 60006)
    )
    candidates = [f"http://{host}:{port}{path}" for port in ports for path in paths]

    def check(url: str):
        root = _fetch_xml(url, timeout=0.7)
        if root is None:
            return None
        ctrl = _find_avtransport_control(url)
        if ctrl:
            return url, ctrl
        return url, None

    ok = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(check, u): u for u in candidates}
        for fut in as_completed(futs, timeout=6):
            try:
                res = fut.result()
            except Exception:
                continue
            if not res:
                continue
            url, ctrl = res
            if ctrl:
                log.info("found AVTransport via probe %s -> %s", url, ctrl)
                ok.append(url)
            else:
                log.info("UPnP description (no AVT): %s", url)
    return ok


def play_url_on_renderer(stream_url: str, title: str = "Track", prefer_host: str = "") -> dict:
    """Discover MediaRenderer and play stream_url. prefer_host = Onkyo IP if known."""
    locations: List[str] = []
    controls: Dict[str, str] = {}

    if prefer_host:
        for loc in _probe_onkyo_description(prefer_host):
            if loc not in locations:
                locations.append(loc)

    try:
        renderers = _ssdp_search_renderer(timeout=1.5)
    except Exception as e:
        log.warning("SSDP renderer search: %s", e)
        renderers = []
    ordered = sorted(
        renderers,
        key=lambda r: (0 if prefer_host and r.get("host") == prefer_host else 1),
    )
    for r in ordered:
        loc = r.get("location") or ""
        if loc and loc not in locations:
            locations.append(loc)
            log.info("SSDP MediaRenderer: %s host=%s", loc, r.get("host"))

    if not locations:
        return {
            "ok": False,
            "error": (
                "MediaRenderer не найден на ресивере (UPnP). "
                "TX-RZ30 должен отвечать description.xml — проверьте, что ресивер и эмулятор в одной LAN."
            ),
        }

    last_err = None
    for loc in locations:
        control = _find_avtransport_control(loc)
        if not control:
            last_err = f"нет AVTransport в {loc}"
            continue
        log.info("UPnP Play via %s -> %s", control, stream_url[:100])
        res = _soap_play(control, stream_url, title=title)
        if res.get("ok"):
            res["control"] = control
            res["renderer"] = prefer_host or loc
            return res
        last_err = f"{res.get('step')}: HTTP {res.get('code')} {res.get('resp', '')[:160]}"
        log.warning("UPnP play failed: %s", last_err)
    return {"ok": False, "error": last_err or "не удалось Play"}


def _mgr_play_url(self, stream_url: str, title: str = "Track") -> dict:
    prefer = self.active.host if self.active else ""
    if not prefer:
        return {"ok": False, "error": "ресивер не выбран — подождите auto-discovery или укажите IP"}
    try:
        self.cmd("power_on")
        time.sleep(0.25)
    except Exception:
        pass
    # try cached control URL first
    if self._renderer_control:
        log.info("UPnP Play (cached) %s -> %s", self._renderer_control, stream_url[:100])
        res = _soap_play(self._renderer_control, stream_url, title=title)
        if res.get("ok"):
            res["control"] = self._renderer_control
            res["renderer"] = prefer
            return res
        log.warning("cached control failed, re-probe: %s", res)
        self._renderer_control = ""
    res = play_url_on_renderer(stream_url, title=title, prefer_host=prefer)
    if res.get("ok") and res.get("control"):
        self._renderer_control = res["control"]
    return res


OnkyoManager.play_url = _mgr_play_url


def _raw(self, cmd: str, wait: float = 0.8) -> List[str]:
    """Send raw ISCP command and collect ALL responses (NLS, NTM, …)."""
    c = self.client()
    if not c:
        return []
    try:
        c.connect()
    except Exception as e:
        log.warning("raw connect: %s", e)
        return []
    out: List[str] = []
    try:
        msg = cmd
        if not msg.startswith("!"):
            msg = "!1" + msg
        if not msg.endswith(chr(13)):
            msg = msg + chr(13)
        for attempt in (1, 2):
            try:
                with c._lock:
                    sock = c._ensure()
                    if not c._alive(sock):
                        raise ConnectionError("ресивер закрыл соединение")
                    if cmd:  # empty cmd = drain only
                        pkt = _pack_iscp(msg)
                        sock.sendall(pkt)
                    deadline = time.time() + max(0.5, wait)
                    while time.time() < deadline:
                        remaining = max(0.05, deadline - time.time())
                        sock.settimeout(remaining)
                        resp = c._recv_one(sock, raise_eof=True)
                        if resp is None:
                            continue
                        c._update_state(resp)
                        s = resp[2:] if resp.startswith("!1") else resp
                        out.append(s)
                break
            except OSError as e:
                c.close()
                if attempt == 1:
                    log.debug("raw %s: %s — переподключаюсь", cmd, e)
                    out = []
                    continue
                log.warning("raw %s: %s", cmd, e)
    except Exception as e:
        log.warning("raw %s: %s", cmd, e)
    return out


def _nls_lines(responses: List[str]) -> List[tuple]:
    """Parse NLSU / NLSA lines -> [(index, title, prop)]."""
    items = []
    for r in responses:
        if not r.startswith("NLS"):
            continue
        # NLSU0-Title  or NLSA0-Title
        body = r[3:]  # after NLS
        if len(body) < 3:
            continue
        t = body[0]  # U/A/C
        if t in ("U", "A"):
            # l-prop title
            rest = body[1:]
            if len(rest) < 2:
                continue
            line = rest[0]
            prop = rest[1] if len(rest) > 1 else "-"
            title = rest[2:] if len(rest) > 2 else ""
            if title.startswith("-"):
                title = title[1:]
            try:
                idx = int(line, 16) if line.isdigit() or line in "abcdefABCDEF" else int(line)
            except Exception:
                idx = len(items)
            items.append((idx, title.strip(), prop))
    return items


def play_music_server_track(
    self,
    title: str,
    server_hint: str = "DLNA",
    root_folder: str = "",
    path_parts: Optional[List[str]] = None,
) -> dict:
    """Navigate NET → Music Server → DLNA-emu → folder → track via eISCP."""
    if not self.active:
        return {"ok": False, "error": "ресивер не выбран"}

    import html as _html
    title = _html.unescape(title or "")
    title_l = title.lower().strip()
    for ext in (".flac", ".mp3", ".m4a", ".wav", ".aac", ".ogg"):
        if title_l.endswith(ext):
            title_l = title_l[: -len(ext)].strip()
            break
    path_parts = list(path_parts or [])

    log.info(
        "MusicServer play title=%r hint=%r root=%r path=%s",
        title, server_hint, root_folder, path_parts[:6],
    )

    def step(cmd, wait=1.2):
        rs = self._raw(cmd, wait=wait)
        log.info("eISCP %s -> %s", cmd, rs[:12])
        return rs

    def lines_of(rs):
        return _nls_lines(rs)

    def find_line(lines, *needles):
        needles_l = [n.lower() for n in needles if n]
        for idx, t, prop in lines:
            tl = t.lower()
            for n in needles_l:
                if n in tl:
                    return idx, t, prop
        return None

    def match_track(lines, title_l):
        """Prefer exact / longer matches; ignore short folder-name false positives."""
        if not title_l:
            return None
        # also try last segment after dash (artist — title)
        alts = [title_l]
        for sep in (" — ", " - ", " – "):
            if sep in title_l:
                alts.append(title_l.split(sep)[-1].strip())
        best = None
        for idx, t, prop in lines:
            tl = t.lower()
            for ext in (".flac", ".mp3", ".m4a", ".wav", ".aac"):
                if tl.endswith(ext):
                    tl = tl[: -len(ext)].strip()
            for cand in alts:
                if not cand:
                    continue
                if tl == cand:
                    return idx, t, prop
                if len(tl) >= 4 and (cand in tl or tl in cand):
                    if len(tl) < 6 and len(cand) > len(tl) + 5:
                        continue
                    if best is None or len(tl) > len(best[1]):
                        best = (idx, t, prop)
        return best

    step("PWR01", 0.4)
    rs = step("SLI2B", 1.2)
    lines = lines_of(rs)
    log.info("NET menu: %s", lines[:12])

    hit = find_line(lines, "Music Server")
    if hit:
        rs = step(f"NLSL{hit[0]}", 2.0)
        lines = lines_of(rs)
    else:
        rs = step("NSV000", 2.5)
        lines = lines_of(rs)
    log.info("Music Server list: %s", lines[:12])

    hit = find_line(lines, server_hint, "DLNA", "emu")
    if not hit and lines:
        hit = (lines[0][0], lines[0][1], lines[0][2])
    if not hit:
        return {"ok": False, "error": "сервер DLNA не найден", "lines": lines}
    rs = step(f"NLSL{hit[0]}", 2.2)
    lines = lines_of(rs)
    log.info("DLNA-emu root: %s", lines[:12])

    # Enter root section (Файлы / Radio / …)
    if root_folder:
        hit = find_line(lines, root_folder)
        if hit:
            rs = step(f"NLSL{hit[0]}", 1.8)
            lines = lines_of(rs)
            log.info("root folder %r: %s", root_folder, lines[:15])

    # Walk path parts (folder names) — skip unknown parts without aborting
    for part in path_parts:
        if not part:
            continue
        hit = find_line(lines, part)
        if not hit:
            hit = find_line(lines, part[:40])
        if hit:
            rs = step(f"NLSL{hit[0]}", 1.6)
            lines = lines_of(rs)
            log.info("path %r: %s", part, lines[:15])
        else:
            log.info("path part skip (not in list): %r", part)

    # Find track in current list (page through list)
    for page in range(10):
        m = match_track(lines, title_l)
        if m:
            idx, t, prop = m
            rs = step(f"NLSL{idx}", 2.0)
            # folders: enter
            if prop in ("F", "f") or (lines_of(rs) and not any(
                x.startswith("NTI") or x.startswith("NST") for x in rs
            ) and any(x.startswith("NLSU") for x in rs)):
                maybe = lines_of(rs)
                if maybe and not match_track(maybe, title_l):
                    # entered a folder named like the track — continue search inside
                    if any(x[2] in ("F", "f") or True for x in maybe):
                        lines = maybe
                        # if track now visible, loop continues
                        m2 = match_track(lines, title_l)
                        if m2:
                            idx, t, prop = m2
                            step(f"NLSL{idx}", 2.0)
                        else:
                            continue
            # force start playback
            time.sleep(1.2)
            for _ in range(3):
                step("NTCPLAY", 0.7)
                time.sleep(0.4)
            rs = step("NSTQSTN", 0.5)
            joined = " ".join(rs)
            log.info("play status after NTCPLAY: %s", joined[:120])
            return {"ok": True, "via": "MusicServer", "item": t}
        # next page — NTCDOWN moves cursor; after line 9 need page jump
        rs = step("NTCDOWN", 0.6)
        more = lines_of(rs)
        if not more:
            # try right/down page
            rs = step("NTCRIGHT", 0.6)
            more = lines_of(rs)
        if more:
            lines = more
            log.info("page %s: %s", page + 1, [(i, t) for i, t, _ in lines[:10]])
        else:
            break

    return {
        "ok": False,
        "error": "трек не найден в текущей папке Music Server",
        "lines": lines[:12] if lines else [],
    }



OnkyoManager._raw = _raw
OnkyoManager.play_music_server_track = play_music_server_track



# ---------------------------------------------------------------------------
# Онлайн-статус ресивера (для веб-панели: вкладка «Каталоги» только когда он в сети)
# ---------------------------------------------------------------------------

def _tcp_probe(host: str, port: int, timeout: float = 2.5, tries: int = 1) -> bool:
    """TCP-проверка с щадящим таймаутом: занятый ресивер (одно соединение eISCP / сон Wi-Fi) отвечает не сразу."""
    for i in range(max(1, tries)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            if i + 1 < tries:
                time.sleep(0.4)
    return False


_OFFLINE_GRACE = 90.0     # не считать ресивер «не в сети», пока он отвечал менее чем _OFFLINE_GRACE секунд назад


def _probe_sticky(self, act, key) -> bool:
    ok = _tcp_probe(act.host, act.port, tries=3)
    now = time.time()
    if ok:
        self._online_last_ok = now
        return True
    return (now - getattr(self, "_online_last_ok", 0.0)) < _OFFLINE_GRACE


def _is_online(self, max_age: float = 15.0) -> bool:
    """Ресивер доступен по eISCP (TCP 60128)? Результат кэшируется; устаревший —
    обновляется в фоне, поэтому отрисовка страниц не тормозит."""
    act = self.active
    if not act:
        return False
    key = act.key()
    now = time.time()
    # Соединение eISCP уже открыто и недавно что-то приходило (keepalive шлёт PWRQSTN каждые несколько секунд) —
    # ресивер в сети. Новое TCP-подключение не нужно, а многие модели держат лишь одну eISCP-сессию.
    cl = self._client
    if cl is not None and cl._sock is not None and now - (cl.state.last_update or 0.0) < 20.0:
        self._online_last_ok = now
        self._online_cache = (key, now, True)
        return True
    cache = getattr(self, "_online_cache", None)
    if cache is None or cache[0] != key:
        ok = _tcp_probe(act.host, act.port)        # первый раз — синхронно (≤2.5 c)
        if ok:
            self._online_last_ok = now
        self._online_cache = (key, now, ok)
        return ok
    if now - cache[1] > max_age and not getattr(self, "_online_probing", False):
        self._online_probing = True

        def work():
            try:
                self._online_cache = (key, time.time(), _probe_sticky(self, act, key))
            finally:
                self._online_probing = False

        threading.Thread(target=work, name="onkyo-online", daemon=True).start()
    return cache[2]


OnkyoManager.is_online = _is_online


# ---------------------------------------------------------------------------
# Навигация по Music Server ресивера по РЕАЛЬНОМУ пути каталога DLNA-emu
# ---------------------------------------------------------------------------

def _nt(s: str) -> str:
    """Нормализация для сравнения названий: без регистра, эмодзи, знаков и пробелов."""
    # кириллица → латиница: при включённом транслите ресивер показывает названия латиницей,
    # а путь по каталогу ведётся по оригинальным названиям — сравниваем обе стороны в транслите
    from .translit import translit as translit_always   # только если транслит включён
    return "".join(ch for ch in translit_always(s or "").casefold() if ch.isalnum())


def _best_line(lines: List[tuple], want: str, index: Optional[int] = None) -> Optional[tuple]:
    """Строка списка ресивера, соответствующая названию want (точно → по вхождению).
    Ресивер может обрезать длинные названия и не показывать эмодзи. Если подходит несколько строк
    (например «❤ Любимые треки» и «Любимые треки»), выбираем ту, чей номер совпал с index."""
    w = _nt(want)
    if not w:
        return None
    exact = [ln for ln in lines if _nt(ln[1]) == w]
    if exact:
        if index is not None and len(exact) > 1:
            for ln in exact:
                if ln[0] == index:
                    return ln
            if index > max(ln[0] for ln in lines):
                return None      # нужный пункт ниже видимого окна — идём по номеру
            # номер мог сдвинуться (отсчёт с 1) — берём ближайший к ожидаемому
            return min(exact, key=lambda ln: abs(ln[0] - index))
        if index is not None and index > max(ln[0] for ln in lines) and index - exact[0][0] > 1:
            return None          # нужный пункт ниже видимого окна, а на экране — тёзка: идём по номеру
        return exact[0]
    best, best_len = None, 0
    for ln in lines:
        t = _nt(ln[1])
        if len(t) < 3:
            continue
        if t in w or w in t:
            common = min(len(t), len(w))
            if common > best_len:
                best, best_len = ln, common
    return best


def _pump(c, sock, timeout: float, full: bool = False) -> List[str]:
    """Прочитать из сокета всё, что пришло за timeout, и вернуть полные сообщения ISCP.
    Недочитанный хвост хранится в c._rxbuf (иначе таймаут посреди пакета сломал бы разбор потока).
    EOF (ресивер закрыл соединение — он делает это по простою) → ConnectionError.
    Размер заголовка берётся из самого пакета (16–24), мусор в потоке отбрасывается с ресинхронизацией по «ISCP».
    full=True — вернуть сообщения как есть («!1PWR01»), иначе без «!1»."""
    sock.settimeout(max(0.01, timeout))
    try:
        chunk = sock.recv(65536)
    except socket.timeout:
        chunk = None
    if chunk == b"":
        raise ConnectionError("ресивер закрыл соединение")
    buf = getattr(c, "_rxbuf", b"") + (chunk or b"")
    out: List[str] = []
    while len(buf) >= 16:
        if buf[:4] != b"ISCP":
            i = buf.find(b"ISCP", 1)
            buf = buf[i:] if i > 0 else b""
            continue
        hs, size = struct.unpack("!II", buf[4:12])
        if hs < 16 or hs > 24 or size > MAX_ISCP_BODY:
            buf = buf[4:]                      # заголовок не похож на настоящий — ищем следующий «ISCP»
            continue
        if len(buf) < hs + size:
            break
        body = buf[hs:hs + size].decode("utf-8", errors="replace").strip("\r\n\x1a")
        buf = buf[hs + size:]
        if body:
            c._update_state(body)
            short = body[2:] if body.startswith("!1") else body
            tap = getattr(c, "_tap", None)
            if tap is not None:                       # режим «слушать ресивер»
                tap.append(short)
            out.append(body if full else short)
    if len(buf) > 4 * MAX_ISCP_BODY:                  # страховка от разросшегося мусора
        buf = b""
    c._rxbuf = buf
    return out


def _raw_quiet(self, cmd: str, wait: float = 2.0, quiet: float = 0.35, until=None) -> List[str]:
    """Отправить ISCP-команду и собрать ВСЕ ответы: ждём, пока ресивер «затихнет»
    (quiet секунд без новых сообщений), но не дольше wait. Если соединение оказалось
    мёртвым (ресивер закрывает простаивающие) — переподключаемся и повторяем один раз.
    until(out) → True: вернуть ответы сразу, не дожидаясь «тишины» (нужный ответ уже пришёл)."""
    c = self.client()
    if not c:
        return []
    cmds = [x for x in (cmd if isinstance(cmd, (list, tuple)) else [cmd]) if x] or [""]
    for attempt in (1, 2):
        try:
            c.connect()
            out: List[str] = []
            with c._lock:
                sock = c._ensure()
                c._rxbuf = getattr(c, "_rxbuf", b"")
                # накопившееся «фоновое» (NTM/NST…) читаем, чтобы не путать с ответом. Не выбрасываем:
                # для безобидных запросов (…QSTN) складываем в «хвост», а перед командой, меняющей список/источник,
                # всё накопленное устарело — очищаем.
                late_out: List[str] = []
                if any(cmds):
                    for _ in range(20):
                        got0 = _pump(c, sock, 0.0)
                        if not got0:
                            break
                        c.late_push(got0)
                    if any(x.lstrip("!1").startswith(_LIST_CHANGING) for x in cmds if x):
                        c.late_clear()
                else:
                    late_out = c.late_take()          # «только послушать»: отдаём то, что пришло между шагами
                out.extend(late_out)
                for k, one in enumerate(cmds):
                    if not one:
                        continue
                    msg = one if one.startswith("!") else "!1" + one
                    if not msg.endswith(chr(13)):
                        # NLAL/NLAI — байт в байт как штатное приложение Onkyo (в перехвате команды кончаются на «\n»)
                        msg += "\n" if msg[2:5] == "NLA" else chr(13)
                    sock.sendall(_pack_iscp(msg))
                    if len(cmds) > 1 and k < len(cmds) - 1:
                        # Small batches can go faster; large inventories keep a safer gap.
                        # Background reader absorbs unsolicited traffic.
                        gap = 0.06 if len(cmds) <= 4 else (0.08 if len(cmds) <= 8 else 0.12)
                        out.extend(_pump(c, sock, gap))
                t0 = last = time.time()
                while True:
                    now = time.time()
                    if now - t0 >= wait or (out and now - last >= quiet):
                        break
                    if until is not None and out and until(out):
                        break
                    got = _pump(c, sock, min(0.15, max(0.03, wait - (now - t0))))
                    if got:
                        out.extend(got)
                        last = time.time()
                        if until is not None and until(out):
                            break
                if c._rxbuf:          # хвост неполного пакета — безопаснее переоткрыть соединение
                    c._rxbuf = b""
                    try:
                        sock.close()
                    except Exception:
                        pass
                    c._sock = None
            return out
        except (OSError, ConnectionError) as e:
            if attempt == 1:
                # ресивер закрыл простаивающее соединение — штатно, тихо переподключаемся
                log.debug("raw %s: %s — переподключаюсь", cmd, e)
            else:
                log.warning("raw %s: %s", cmd, e)
            c._rxbuf = b""
            c.close()
    return []


OnkyoManager._raw_quiet = _raw_quiet


_NLT_RE = re.compile(r"^NLT(..)(.)(.)([0-9A-Fa-f]{4})([0-9A-Fa-f]{4})([0-9A-Fa-f]{2})(.{8})(.*)$", re.S)


def _fld_pos(responses: List[str]) -> Optional[tuple]:
    """FLD (дисплей ресивера) заканчивается на «n/всего» — абсолютный номер пункта под курсором (с 1)."""
    pos = None
    for r in responses:
        if not r.startswith("FLD"):
            continue
        try:
            raw = bytes.fromhex(r[3:])
        except ValueError:
            continue
        m = re.search(rb"(\d+)/(\d+)\s*$", raw)
        if m:
            pos = (int(m.group(1)), int(m.group(2)))
    return pos


def _goto_abs(step, target: int, cur: int, total: int) -> int:
    """Поставить курсор на пункт target (с 0) пачками NTCDOWN/NTCUP, сверяясь с номером на дисплее.
    Число раундов растёт с расстоянием (раньше было жёсткие 12×6=72 шага — длинные плейлисты не доходили);
    выходим, если курсор не двигается несколько раундов подряд."""
    stalled = 0
    # Запасной путь, когда NLA недоступна (прыжок по номеру), поэтому к пункту №43 из 60 остаётся 43 раза нажать ВНИЗ (~7 с,
    # это и есть «перебор» на экране; TX-RZ30 NLA умеет — см. onkyo_nla). Если список зацикленный (ВВЕРХ на первом пункте → последний), к пунктам из второй половины
    # быстрее идти от конца. Проверяем одним нажатием ВВЕРХ; нет зацикливания — ничего не потеряно, идём вниз как раньше.
    if cur == 0 and total >= 20 and target > total // 2 and target > (total - target) + 3:
        rs_w = step(["NTCUP"], wait=1.0, quiet=0.3)
        pos_w = _fld_pos(rs_w)
        if pos_w and pos_w[1] == total:
            cur = pos_w[0] - 1
            log.info("список зацикливается (ВВЕРХ с начала → пункт %d из %d): к пункту %d иду от конца, а не сверху",
                     pos_w[0], total, target)
        else:
            log.info("список не зацикливается (ответ на ВВЕРХ: %s) — иду вниз", pos_w)
            if pos_w:
                cur = pos_w[0] - 1
    max_rounds = min(80, abs(target - cur) // 4 + 10)
    for _round in range(max_rounds):
        delta = target - cur
        if delta == 0:
            break
        key = "NTCDOWN" if delta > 0 else "NTCUP"
        k = min(abs(delta), 8)
        rs = step([key] * k, wait=0.6 + 0.12 * k, quiet=0.3)
        pos = _fld_pos(rs)
        new = (pos[0] - 1) if pos else cur + (k if delta > 0 else -k)
        stalled = stalled + 1 if new == cur else 0
        cur = new
        if stalled >= 4:
            break
    return cur


def _nlt_info(responses: List[str]) -> Optional[dict]:
    """NLT — «информация о списке»: курсор, число элементов, глубина, название списка."""
    info = None
    for r in responses:
        m = _NLT_RE.match(r)
        if m:
            info = {"cursor": int(m.group(4), 16), "total": int(m.group(5), 16),
                    "layer": int(m.group(6), 16), "title": m.group(8).strip(),
                    "ui": m.group(2)}          # тип экрана: 0 список, 1 меню, 2 плеер, 3 всплывающее…
    return info


def _playing(responses: List[str]) -> Optional[bool]:
    """NSTprs: p = 'P' играет, 'p' пауза, 'S' стоп. None — статуса в ответе нет."""
    st = None
    for r in responses:
        if r.startswith("NST") and len(r) > 3:
            st = r[3] == "P"
    return st


def _nst_char(responses: List[str]) -> Optional[str]:
    """Последний NST в ответах → символ состояния: 'P' играет, 'p' пауза, 'S' стоп; None — нет NST."""
    ch = None
    for r in responses:
        if r.startswith("NST") and len(r) > 3:
            ch = r[3]
    return ch


def _caps_nla(self, set_to: Optional[bool] = None) -> Optional[bool]:
    """Поддерживает ли модель NLAL/NLAI. Хранится в onkyo_caps.json рядом с config.yaml (по модели, 30 суток).
    Без аргумента — прочитать (None — неизвестно); с аргументом — записать."""
    import json
    import os
    model = (self.active.model if self.active else "") or "?"
    d = getattr(self, "state_dir", "") or ""
    path = os.path.join(d, "onkyo_caps.json") if d else ""
    data: dict = {}
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
    if set_to is None:
        rec = data.get(model) or {}
        # «да» живёт 30 суток; «нет» — только час: перехват штатного приложения показал, что TX-RZ30 NLAL/NLAI умеет,
        # а ложный отказ раньше запоминался надолго и навсегда отправлял навигацию в перебор курсором (NTCDOWN)
        age = time.time() - float(rec.get("ts") or 0)
        if "nla" in rec and age < (30 * 86400 if rec["nla"] else 3600):
            return bool(rec["nla"])
        return None
    if path and (data.get(model) or {}).get("nla") != set_to:
        data[model] = {"nla": set_to, "ts": time.time()}
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError as e:
            log.debug("onkyo_caps: %s", e)
    return set_to


def _ntm_secs(responses: List[str]) -> Optional[int]:
    """Последний NTM в ответах → текущая позиция трека, с (None — нет данных, «--:--» у радио)."""
    pos = None
    for r in responses:
        if r.startswith("NTM"):
            pos = _hms(r[3:].strip().partition("/")[0])
    return pos


def _confirm_playback(step, info: List[str], track_title: str, via: str = "MusicServer") -> dict:
    """После выбора трека: убедиться, что ресивер заиграл (и не остановился).

    Ресивер сам начинает играть выбранный трек. Лишних команд ему не шлём: NTCPLAY, отправленный в момент,
    когда ресивер ещё буферизует поток (медленный первый байт) или уже заиграл, сбивает старт — трек уходит
    в паузу или теряет первые секунды. Поэтому смотрим не только на статус NST, но и на движение позиции (NTM)
    и «подталкиваем» только настоящее зависание: пауза без движения позиции в нескольких опросах подряд
    (не раньше 3,5 с после выбора) либо «стоп» дольше 10 с. Не чаще раза в 3 с и не более двух раз.
    """
    time.sleep(1.0)
    # Смотрим ТОЛЬКО на свежий статус (раньше «играет» из ответа на выбор трека маскировало
    # то, что ресивер через пару секунд останавливался).
    seen_play = _playing(info) is True
    first_play = time.time() if seen_play else None
    cur = None
    playing_now = False
    st: List[str] = []
    nudged, last_nudge, idle = 0, 0.0, 0
    prev_pos: Optional[int] = None
    t0 = time.time()
    t_end = t0 + 16.0
    while time.time() < t_end:
        st = step(["NSTQSTN", "NTMQSTN"], 0.9, 0.3)
        ch = _nst_char(st)
        pos = _ntm_secs(st)
        now = time.time()
        moving = pos is not None and prev_pos is not None and pos > prev_pos
        if pos is not None:
            prev_pos = pos
        if ch is None:
            time.sleep(0.5)
            continue
        cur = ch
        playing_now = (ch == "P") or moving
        log.info("play confirm +%.1f с: NST=%s позиция=%s%s, подталкиваний: %d",
                 now - t0, ch, pos, " (идёт)" if moving else "", nudged)
        if playing_now:
            seen_play = True
            first_play = first_play or now
            idle = 0
            if now - first_play >= 5.0:              # продержался 5 с — считаем, что поток принят
                break
        elif ch == "S" and seen_play:                # начал играть и остановился
            break
        else:
            idle += 1
            since = now - t0
            stuck = (ch == "p" and idle >= 2 and since >= 3.5) or (ch == "S" and since >= 10.0)
            if stuck and nudged < 2 and now - last_nudge >= 3.0:
                log.info("play confirm: ресивер завис в «%s» без движения позиции — NTCPLAY", ch)
                step("NTCPLAY", 0.8, 0.3)
                nudged += 1
                last_nudge, idle = time.time(), 0
        time.sleep(0.8)
    if seen_play and cur == "S":
        secs = int(time.time() - first_play) if first_play else 0
        msg = (f"ресивер начал воспроизведение, но остановил его (≈{secs} с) — поток не принят; "
               "подробности — в строках dlna_emu.server в логе")
        log.warning("play_server_path: %s (track=%r)", msg, track_title)
        return {"ok": False, "error": msg, "started_then_stopped": True,
                "status": " ".join(st)[:80]}
    return {"ok": True, "via": via, "item": track_title,
            "playing": bool(playing_now), "status": " ".join(st)[:80]}



_PLACEHOLDER_TITLES = ("no items found", "no item", "connecting", "loading", "please wait", "searching")


def _is_placeholder(lines) -> bool:
    """Единственная строка-заглушка вместо содержимого папки («No items found», «Connecting…»)."""
    if not lines or len(lines) > 2:
        return False
    return all(any((t or "").strip().lower().startswith(p) for p in _PLACEHOLDER_TITLES) for _i, t, _p in lines)


def _wait_real_lines(step, lines, rs, total_wait: float = 8.0):
    """Ждём, пока вместо заглушки появятся настоящие строки папки: сначала слушаем, потом переспрашиваем NLTQSTN."""
    deadline = time.time() + total_wait
    n = 0
    while time.time() < deadline:
        n += 1
        got = step("" if n % 2 else "NLTQSTN", wait=2.0, quiet=0.5)
        l2 = _nls_lines(got)
        if got:
            rs = rs + got
        if l2 and not _is_placeholder(l2):
            log.info("папка прогрузилась с %d-й попытки ожидания", n)
            return l2, rs
        time.sleep(0.5)
    log.warning("папка осталась пустой после ожидания %.0f с (сервер не успел отдать список?)", total_wait)
    return lines, rs

def _pause_before_switch(self) -> bool:
    """Перед переключением трека ставим играющий на паузу — чтобы музыка не тянулась, пока ресивер ходит по меню.
    Пауза только если ресивер реально играет (NSTQSTN): NTCPAUSE у части моделей — переключатель."""
    try:
        c = self.client()
        if not c or c.state.power is False:
            return False
        rs = self._raw_quiet("NSTQSTN", wait=1.0, quiet=0.2)
        if _nst_char(rs) != "P":
            return False
        self._raw_quiet("NTCPAUSE", wait=0.8, quiet=0.2)
        log.info("перед переключением трека: пауза")
        return True
    except Exception:                      # noqa: BLE001 — пауза необязательна
        log.debug("пауза перед переключением не удалась", exc_info=True)
        return False


def _sync_cancel(self) -> int:
    """Прервать идущую фоновую синхронизацию каталога (новое поколение). → номер нового поколения."""
    with self._sync_cv:
        self._sync_gen = getattr(self, "_sync_gen", 0) + 1
        self._sync_abort = True
        return self._sync_gen


def _sync_check(self) -> None:
    """Внутри синхронизации: если после её запуска пришёл новый запрос (▶ или другая папка) — бросить _SyncAbort.
    Раньше флаг _sync_abort сбрасывался в False уже ПОСЛЕ захвата блокировки и опроса PWR/SLI (~1,5 с): нажатый
    за это время ▶ «терялся», и воспроизведение ждало окончания всей синхронизации (а то и «ресивер занят»)."""
    if getattr(self, "_sync_run_gen", None) is not None and getattr(self, "_sync_gen", 0) != self._sync_run_gen:
        raise _SyncAbort()


def _net_input_cmd(self) -> str:
    """Команда выбора сетевого входа: если ресивер уже на 27 (старые модели: «Music Server»/NET), не дёргаем его
    на 2B — синхронизация считает 27 рабочим входом, и переключение рвало бы воспроизведение/меню."""
    c = getattr(self, "_client", None)
    inp = ((c.state.input if c else "") or "").upper()
    return "SLI27" if inp == "27" else "SLI2B"


def play_server_path(
    self,
    trail: List[dict],
    track: dict,
    server_hint: str = "DLNA",
) -> dict:
    """NET → Music Server → DLNA-emu → <trail…> → трек, по тем же папкам, что видны в веб-каталоге.

    trail  — [{"title": название папки, "index": её номер среди соседей (с 0)}, …] от корня сервера;
    track  — {"title": …, "index": номер трека в папке}.
    В каждой папке сначала ищем строку по названию среди видимых на экране ресивера;
    если её нет (длинный список, 10 строк на странице) — двигаем курсор вниз и жмём SELECT.
    """
    if not self.active:
        return {"ok": False, "error": "ресивер не выбран"}
    # эксклюзивный доступ: now_playing / status не должны рвать TCP во время навигации
    _sync_cancel(self)                      # фоновая «синхронизация каталогов» уступает дорогу воспроизведению
    if not self._nav_lock.acquire(timeout=45):
        return {"ok": False, "error": "ресивер занят другой командой"}
    self._nav_busy = True
    self._sync_run_gen = None               # это не синхронизация — прерывать нечего
    paused = False
    res: dict = {"ok": False, "error": "навигация не выполнена"}
    try:
        paused = _pause_before_switch(self)
        res = self._play_server_path_locked(trail, track, server_hint)
        return res
    finally:
        if paused and not res.get("ok") and not res.get("started_then_stopped"):
            _resume_after_failed_switch(self)
        self._nav_busy = False
        self._nav_lock.release()


def _resume_after_failed_switch(self) -> None:
    """Перед переключением трек поставили на паузу, а новый не запустился — вернуть прежнюю музыку,
    а не оставлять ресивер молчать на паузе."""
    try:
        rs = self._raw_quiet("NSTQSTN", wait=1.0, quiet=0.2)
        if _nst_char(rs) == "p":
            self._raw_quiet("NTCPLAY", wait=0.8, quiet=0.2)
            log.info("новый трек не запустился — снимаю прежний с паузы")
    except Exception:                      # noqa: BLE001
        log.debug("не удалось снять с паузы", exc_info=True)


class _SyncAbort(Exception):
    """Фоновая синхронизация прервана (пользователь пошёл дальше по каталогу или нажал ▶)."""


def _title_ok(a: str, b: str) -> bool:
    x, y = _nt(a), _nt(b)
    return bool(x and y and (x == y or (len(x) > 3 and (x in y or y in x))))


def _rx_resume(self, step, trail: List[dict], state: dict):
    """Ресивер уже стоит в какой-то папке нашего сервера? Тогда не идём с корня, а поднимаемся/спускаемся
    от текущего места. Положение сверяем с самим ресивером (NLTQSTN: слой и название) — на память не надеемся.
    → (строки, nlt, сколько_папок_пути_уже_открыто, слой_корня_сервера) либо None."""
    pos = getattr(self, "_rx_pos", None)
    host = self.active.host if self.active else ""
    if not pos or pos.get("host") != host or time.time() - pos.get("ts", 0) > 900:
        return None
    cur, lroot = pos.get("trail") or [], pos.get("layer_root")
    if lroot is None:
        return None
    nlt, lines = None, []
    for _ in range(3):
        rs = step("NLTQSTN", 1.5, 0.3)
        nlt, lines = _nlt_info(rs), _nls_lines(rs)
        if not nlt:
            return None
        if nlt.get("ui") == "2":                       # на экране плеера — вернуться к списку
            step("NTCRETURN", 1.5, 0.4)
            nlt = None
            continue
        break
    if not nlt:
        return None
    depth = nlt["layer"] - lroot                       # 0 — корень сервера
    if depth < 0 or depth > len(cur):
        return None
    if depth > 0 and not _title_ok(cur[depth - 1].get("title") or "", nlt.get("title") or ""):
        return None                                    # стоим не там, где помним
    k = 0
    while k < min(depth, len(trail)) and _title_ok(cur[k].get("title") or "", trail[k].get("title") or "") \
            and (cur[k].get("index") in (None, trail[k].get("index")) or trail[k].get("index") is None):
        k += 1
    if depth > k:
        ret_lines: List[tuple] = []
        for _ in range(depth - k):
            ret_lines = _nls_lines(step("NTCRETURN", 1.5, 0.4)) or []
        rs = step("NLTQSTN", 1.5, 0.3)
        # NLTQSTN отвечает одним NLT без строк — строки списка берём из ответа на последний «Назад»
        nlt, lines = _nlt_info(rs), (_nls_lines(rs) or ret_lines)
        if not nlt or nlt["layer"] != lroot + k:
            return None
        if k > 0 and not _title_ok(cur[k - 1].get("title") or "", nlt.get("title") or ""):
            return None
    # Без строк на экране всё равно можно идти по номеру — курсор берём из NLT (раньше без строк продолжение
    # не срабатывало никогда: на NLTQSTN ресивер строк не присылает, и каждый раз шли с корня меню).
    if not lines and (pos.get("base") is None or not nlt.get("total")):
        return None
    state["base"] = pos.get("base")
    self._rx_pos = {"ts": time.time(), "host": host, "trail": [dict(n) for n in cur[:k]],
                    "layer_root": lroot, "base": pos.get("base")}
    log.info("ресивер уже в «%s» (глубина %d) — общий путь %d из %d папок", nlt.get("title"), depth, k, len(trail))
    return lines, nlt, k, lroot


def _play_server_path_locked(self, trail: List[dict], track: Optional[dict], server_hint: str = "DLNA",
                             sync_only: bool = False) -> dict:
    """NET → Music Server → … → трек (track=None и sync_only=True: только дойти до папки — «синхронизация»).
    Сначала пробуем продолжить от текущего положения ресивера; при любой неудаче — один повтор с корня."""
    self._last_resumed = False
    try:
        res = _nav_impl(self, trail, track, server_hint, sync_only, True)
        if not res.get("ok") and self._last_resumed and not res.get("aborted"):
            log.warning("навигация от текущего места не удалась (%s) — повторяю с корня меню", res.get("error"))
            self._rx_pos = None
            res = _nav_impl(self, trail, track, server_hint, sync_only, False)
    except _SyncAbort:
        return {"ok": False, "aborted": True, "error": "синхронизация прервана"}
    if not res.get("ok"):
        self._rx_pos = None
    return res


def _nav_impl(self, trail: List[dict], track: Optional[dict], server_hint: str, sync_only: bool,
              use_resume: bool) -> dict:
    if not self.active:
        return {"ok": False, "error": "ресивер не выбран"}

    def step(cmd: str, wait: float = 2.5, quiet: float = 0.4) -> List[str]:
        if sync_only:
            _sync_check(self)
        rs = self._raw_quiet(cmd, wait=wait, quiet=quiet)
        log.info("eISCP %s -> %s", cmd, rs[:14])
        return rs

    # 0) основной способ — NLAL/NLAI (весь список XML-ом, выбор по номеру); NLSL-навигация ниже — запасной
    nla_err = ""
    # NLA пробуем и для синхронизации каталога, пока она не признана неработающей (раньше при «неизвестно» синхронизация
    # сразу шла перебором курсором, а проверка выпадала только на воспроизведение — и ложный отказ закреплялся)
    if time.time() >= getattr(self, "_nla_bad_until", 0.0) and _caps_nla(self) is not False:
        from . import onkyo_nla
        for _attempt in ((True, False) if use_resume else (False,)):
            try:
                self._nav_abort_check = (lambda: _sync_check(self)) if sync_only else None
                try:
                    r = onkyo_nla.navigate(self, trail, track if not sync_only else None, server_hint, _nlt_info,
                                           use_resume=_attempt)
                finally:
                    self._nav_abort_check = None
                if sync_only or not track:
                    self._nla_ok = True
                    return {"ok": True, "synced": True}
                res = _confirm_playback(step, r["info"], track.get("title"), via="MusicServer/NLA")
                if res.get("ok") or res.get("started_then_stopped"):
                    self._nla_ok = True
                    _caps_nla(self, True)
                    return res
                nla_err = res.get("error") or ""
                if not (_attempt and r.get("resumed")):
                    break
                log.warning("NLA от текущего места не запустил трек (%s) — повторяю с корня", nla_err)
                self._rx_pos = None
            except _SyncAbort:
                raise                        # синхронизацию прервали — не «чинить» её запасным путём
            except onkyo_nla.NlaUnsupported as e:
                self._nla_bad_until = time.time() + 1800.0
                _caps_nla(self, False)       # запомнить на диске: в следующий раз не тратим секунды на проверку
                nla_err = str(e)
                self._rx_pos = None
                log.warning("NLA не поддерживается этим ресивером (%s) — дальше навигация NLSL/курсором", e)
                break
            except onkyo_nla.NlaError as e:
                nla_err = str(e)
                if _attempt and getattr(self, "_last_resumed", False):
                    log.warning("NLA от текущего места: %s — повторяю с корня", e)
                    self._rx_pos = None
                    continue
                log.warning("NLA-навигация: %s — пробую NLSL/курсор", e)
                self._rx_pos = None
                break
            except Exception as e:           # noqa: BLE001 — любой сбой NLA не должен ломать запасной путь
                nla_err = str(e)
                self._rx_pos = None
                log.exception("NLA-навигация")
                break

    self._last_resumed = False   # дальше — NLSL-навигация со своим «продолжением»
    state = {"base": None}      # с какого числа считает курсор ресивер (0 или 1) — выясняем по входу в папку

    def enter(lines: List[tuple], title: str, index: Optional[int], what: str, nlt: Optional[dict]):
        """Выбрать строку; вернуть (новые_строки, ответы) либо (None, причина)."""
        hit = _best_line(lines, title, index)
        if hit is not None:
            rs = step(f"NLSL{hit[0]}", wait=3.0, quiet=0.5)
            lines2 = _nls_lines(rs)
            # Connecting… / пустой ответ — ждать дольше и перечитать
            for _try in range(3):
                if lines2:
                    break
                time.sleep(0.7)
                rs2 = step("", wait=2.5, quiet=0.5)
                lines2 = _nls_lines(rs2)
                if lines2:
                    rs = rs + rs2
            # Ресивер показывает «No items found»/«Connecting…», пока медиасервер ещё формирует папку (первый
            # вход в большой плейлист стримингового каталога может занять несколько секунд) — ждём настоящие строки.
            if _is_placeholder(lines2):
                lines2, rs = _wait_real_lines(step, lines2, rs)
            # если всё ещё пусто — один раз RETURN и SELECT заново не делаем (верхний уровень)
            return lines2, rs
        total = (nlt or {}).get("total") or 0
        known: dict = {}                    # абсолютный номер → название (то, что успели увидеть на экране)
        for _i, _t, _p in lines:
            known.setdefault(_i, _t)
        # Где стоит курсор: в свежеоткрытом списке — на первой строке, но после «Назад» (продолжение от текущего
        # места) — на папке, из которой вышли. Раньше всегда считали 0 → без FLD курсор уезжал на чужой пункт.
        cur_abs = 0
        if nlt and state.get("base") is not None and nlt.get("cursor") not in (None, 0xFFFF):
            c0 = nlt["cursor"] - state["base"]
            if 0 <= c0 and (not total or c0 < total):
                cur_abs = c0
        if index is None or index < 0 or (total and index >= total):
            # Номера нет: листаем курсором по одной строке и читаем появляющиеся снизу названия
            # (ресивер показывает окно в 10 строк и при прокрутке присылает только новую нижнюю строку).
            if cur_abs > 0:
                # курсор посреди списка (после «Назад») — сперва наверх, иначе начало списка не просмотрим
                cur_abs = _goto_abs(step, 0, cur_abs, total)
                if cur_abs != 0:
                    return None, f"{what} «{title}»: не удалось вернуть курсор в начало списка (стоит на {cur_abs})"
            found = None
            for _n in range(total or 200):
                rs_p = step("NTCDOWN", wait=0.6, quiet=0.12)
                pos = _fld_pos(rs_p)
                cur_abs = (pos[0] - 1) if pos else cur_abs + 1
                for li, lt, _lp in _nls_lines(rs_p):
                    if li == 9 or (pos and li >= 9):
                        known[cur_abs] = lt
                hit2 = _best_line([(k, v, "-") for k, v in sorted(known.items())], title)
                if hit2 is not None and hit2[0] == cur_abs:
                    found = hit2
                    break
                if total and cur_abs >= total - 1:
                    break
            if found is None:
                return None, (f"{what} «{title}» не найден в списке ресивера "
                              f"({len(known)} из {total or '?'} пунктов просмотрено)")
            log.info("%s «%s» найден прокруткой: пункт %d", what, title, found[0])
        else:
            cur_abs = _goto_abs(step, index, cur_abs, total)
            if cur_abs != index:
                return None, f"{what} «{title}»: не удалось поставить курсор на пункт {index} (стоит на {cur_abs})"
        rs = step("NTCSELECT")
        lines2 = _nls_lines(rs)
        if lines2 and _is_placeholder(lines2):
            lines2, rs = _wait_real_lines(step, lines2, rs)
        if not lines2:
            # ресивер ещё "Connecting..." — подождать и дочитать
            time.sleep(0.8)
            rs2 = step("", wait=2.0, quiet=0.4)  # drain
            lines2 = _nls_lines(rs2) or lines2
            if lines2:
                rs = rs + rs2
        return lines2, rs

    host = self.active.host
    resumed = _rx_resume(self, step, trail, state) if use_resume else None
    if resumed:
        lines, nlt, start_i, layer_root = resumed
        self._last_resumed = True
    else:
        start_i = 0
        self._rx_pos = None
        step("PWR01", 1.5, 0.4)
        rs_in = step(_net_input_cmd(self), 2.5)
        rs_top = step("NTCTOP", 1.5, 0.3)
        nlt = _nlt_info(rs_top) or _nlt_info(rs_in)
        top = _nls_lines(rs_top) or _nls_lines(rs_in)
        # если ресивер сидит глубоко в каком-то списке/плеере — поднимаемся «Назад» (по числу уровней)
        for _ in range(6):
            if top and _best_line(top, "Music Server"):
                break
            if nlt and nlt["layer"] == 0 and top:
                break
            rs = step("NTCRETURN", 1.5, 0.3)
            top = _nls_lines(rs) or top
            nlt = _nlt_info(rs) or nlt
            if not _nls_lines(rs) and not _nlt_info(rs):
                break

        # 1) Music Server
        hit = _best_line(top, "Music Server")
        rs = step(f"NLSL{hit[0]}") if hit else step("NSV000", 2.5)
        lines, nlt = _nls_lines(rs), _nlt_info(rs)
        log.info("Music Server list: %s", lines[:12])

        # 2) сам сервер DLNA-emu
        hit = _best_line(lines, server_hint) or _best_line(lines, "DLNA") or (lines[0] if lines else None)
        if not hit:
            return {"ok": False, "error": "сервер DLNA-emu не найден в Music Server (меню ресивера не ответило: "
                                          "возможно, соединение eISCP занято другим приложением)", "lines": lines}
        rs = step(f"NLSL{hit[0]}")
        lines, nlt = _nls_lines(rs), _nlt_info(rs)
        if nlt and state["base"] is None and nlt["cursor"] in (0, 1):
            state["base"] = nlt["cursor"]
        log.info("server root: %s", lines[:12])
        layer_root = nlt["layer"] if nlt else None
        self._rx_pos = {"ts": time.time(), "host": host, "trail": [], "layer_root": layer_root,
                        "base": state["base"]}

    # 3) папки пути (при продолжении от текущего места — только недостающие)
    for i in range(start_i, len(trail)):
        node = trail[i]
        nl, info = enter(lines, node.get("title") or "", node.get("index"), "папка", nlt)
        if nl is None:
            return {"ok": False, "error": info, "lines": lines[:12]}
        nlt = _nlt_info(info)
        if nlt and state["base"] is None and nlt["cursor"] in (0, 1):
            state["base"] = nlt["cursor"]
        if not nl:
            return {"ok": False, "error": f"папка «{node.get('title')}» открылась пустой", "lines": []}
        lines = nl
        log.info("trail %d %r: %s (NLT %s)", i + 1, node.get("title"), lines[:12], nlt)
        # запоминаем, где ресивер стоит на самом деле (дальше его положение сверяется через NLTQSTN)
        self._rx_pos = {"ts": time.time(), "host": host, "layer_root": layer_root, "base": state["base"],
                        "trail": [{"title": n.get("title"), "index": n.get("index")} for n in trail[:i + 1]]}
        # защита от рассинхрона: если NLT.title совсем другой — мы не в той папке
        if nlt and nlt.get("title") and node.get("title"):
            want = _nt(node.get("title") or "")
            got = _nt(nlt.get("title") or "")
            if want and got and want not in got and got not in want and len(want) > 3:
                # один повтор: RETURN и снова enter
                log.warning("trail mismatch want=%r got=%r — retry", node.get("title"), nlt.get("title"))
                step("NTCRETURN", 1.5, 0.3)
                # re-fetch current list
                rs_retry = step("NTCTOP", 1.2, 0.3) if i == 0 else step("", 1.0, 0.3)
                # can't easily restore parent list — fail clearly
                return {
                    "ok": False,
                    "error": f"рассинхрон меню: ждали «{node.get('title')}», ресивер в «{nlt.get('title')}». Повторите play.",
                    "lines": lines[:12],
                }

    if sync_only or not track:
        return {"ok": True, "synced": True, "lines": lines[:12]}

    # 4) трек: выбор запускает воспроизведение; ресивер часто оставляет паузу — подталкиваем NTCPLAY
    nl, info = enter(lines, track.get("title") or "", track.get("index"), "трек", nlt)
    if nl is None:
        return {"ok": False, "error": info, "lines": lines[:12]}
    return _confirm_playback(step, info, track.get("title"))


OnkyoManager.play_server_path = play_server_path
OnkyoManager.pause_before_switch = _pause_before_switch
OnkyoManager._play_server_path_locked = _play_server_path_locked


def sync_browse(self, trail: List[dict], server_hint: str = "DLNA") -> bool:
    """Веб-каталог открыл папку trail → пусть ресивер тоже её откроет (фоном, с задержкой-«дебаунсом»,
    чтобы быстрое листание не засыпало ресивер командами). Не включает ресивер и не переключает вход:
    работает, только если он уже включён и стоит на NET."""
    if not self.active:
        return False
    with self._sync_cv:
        self._sync_gen = getattr(self, "_sync_gen", 0) + 1   # идущая прежняя синхронизация остановится
        self._sync_want = ([dict(n) for n in trail], server_hint, self._sync_gen)
        if self._sync_thread is None or not self._sync_thread.is_alive():
            self._sync_thread = threading.Thread(target=self._sync_worker, name="onkyo-sync", daemon=True)
            self._sync_thread.start()
    return True


def sync_browse_wait(self, trail: List[dict], server_hint: str = "DLNA", timeout: float = 60.0) -> bool:
    """То же, что sync_browse, но синхронно: возвращается, когда ресивер открыл папку trail
    (или не смог / истёк timeout). Веб-страница каталога ждёт этого вызова — клики дальше невозможны."""
    if not self.active:
        return False
    with self._sync_cv:
        self._sync_want = None                # фоновая отложенная синхронизация больше не нужна
        self._sync_gen = getattr(self, "_sync_gen", 0) + 1   # прерываем уже идущую фоновую
        my_gen = self._sync_gen
    if not self._nav_lock.acquire(timeout=timeout):
        log.info("синхронизация каталога: ресивер занят")
        return False
    ok = False
    try:
        c = self.client()
        if not c:
            return False
        self._raw_quiet(["PWRQSTN", "SLIQSTN"], wait=1.5, quiet=0.3)
        if c.state.power is False or (c.state.input or "").upper() not in ("2B", "27"):
            log.debug("синхронизация каталога пропущена: питание=%s вход=%s", c.state.power, c.state.input)
            return False
        self._sync_run_gen = my_gen           # нажали ▶ / открыли другую папку, пока ждали, — сразу прервёмся
        self._nav_busy = True
        res = self._play_server_path_locked(trail, None, server_hint, sync_only=True)
        ok = bool(res.get("ok"))
        if ok:
            log.info("каталог синхронизирован с ресивером: %s", " / ".join(n.get("title") or "" for n in trail) or "корень")
        else:
            log.info("синхронизация каталога не удалась: %s", res.get("error"))
    except Exception:                          # noqa: BLE001
        log.exception("синхронизация каталога (ожидание)")
    finally:
        self._sync_run_gen = None
        self._nav_busy = False
        self._nav_lock.release()
    return ok


def _sync_worker(self) -> None:
    while True:
        time.sleep(0.9)
        with self._sync_cv:
            want, self._sync_want = self._sync_want, None
        if not want:
            return
        trail, hint, gen = want
        if gen != self._sync_gen:
            continue                           # уже есть более новый запрос (▶ или другая папка)
        if not self._nav_lock.acquire(timeout=8):
            with self._sync_cv:
                if self._sync_want is None:
                    self._sync_want = want
            continue
        try:
            c = self.client()
            if not c:
                continue
            self._raw_quiet(["PWRQSTN", "SLIQSTN"], wait=1.5, quiet=0.3)
            if c.state.power is False or (c.state.input or "").upper() not in ("2B", "27"):
                log.debug("синхронизация каталога пропущена: питание=%s вход=%s", c.state.power, c.state.input)
                continue
            self._sync_run_gen = gen
            self._nav_busy = True
            res = self._play_server_path_locked(trail, None, hint, sync_only=True)
            if res.get("ok"):
                log.info("каталог синхронизирован с ресивером: %s", " / ".join(n.get("title") or "" for n in trail) or "корень")
            elif not res.get("aborted"):
                log.info("синхронизация каталога не удалась: %s", res.get("error"))
        except Exception:                      # noqa: BLE001 — фоновая задача не должна падать молча и громко
            log.exception("синхронизация каталога")
        finally:
            self._sync_run_gen = None
            self._nav_busy = False
            self._nav_lock.release()


OnkyoManager.sync_browse = sync_browse
OnkyoManager.sync_browse_wait = sync_browse_wait
OnkyoManager._sync_worker = _sync_worker


def now_playing(self) -> dict:
    """Снимок того, что играет на ресивере (eISCP). Не блокирует дольше ~1.5 с."""
    if not self.active:
        return {"ok": False, "online": False}
    if getattr(self, "_nav_busy", False):
        # не трогаем сокет, пока идёт play_server_path — но громкость из кэша отдаём
        c = self._client
        vol = c.state.volume if c else None
        mute = c.state.mute if c else None
        return {
            "ok": True, "online": True, "busy": True,
            "host": self.active.host, "model": self.active.model or "",
            "title": "", "artist": "", "playing": None,
            "volume": vol, "mute": mute,
        }
    online = False
    try:
        online = bool(self.is_online())
    except Exception:
        online = False
    if not online:
        return {"ok": False, "online": False, "host": self.active.host}
    # короткий try_lock: если play держит — не мешаем
    if not self._nav_lock.acquire(blocking=False):
        c = self._client
        vol = c.state.volume if c else None
        mute = c.state.mute if c else None
        return {
            "ok": True, "online": True, "busy": True,
            "host": self.active.host, "model": self.active.model or "",
            "title": "", "artist": "", "playing": None,
            "volume": vol, "mute": mute,
        }
    try:
        return self._now_playing_locked()
    finally:
        self._nav_lock.release()


def _hms(v: str) -> Optional[int]:
    """«00:03:07» / «03:07» → секунды; «--:--:--» и пустое → None."""
    v = (v or "").strip()
    if not v or not re.fullmatch(r"\d{1,3}(:\d{2}){1,2}", v):
        return None
    sec = 0
    for part in v.split(":"):
        sec = sec * 60 + int(part)
    return sec


def _now_playing_locked(self) -> dict:
    if not self.active:
        return {"ok": False, "online": False}
    out = {
        "ok": True,
        "online": True,
        "host": self.active.host,
        "model": self.active.model or "",
        "title": "",
        "artist": "",
        "album": "",
        "playing": None,  # True/False/None
        "volume": None,
        "mute": None,
        "cover": "",
        "quality": "",
        "source": "NET",
        "repeat": None,     # "-" выкл., "R" все, "F" папка, "1" трек
        "shuffle": None,    # "-" выкл., "S" все, "A" альбом, "F" папка
        "stream": False,    # радио/поток: длительности нет
        "pos": None,        # прошло секунд (по NTM)
        "dur": None,        # длительность трека, с
        "pos_age": 0.0,     # сколько секунд назад ресивер сообщил pos (для точной синхронизации караоке)
        "power": None,      # ресивер включён (False — в режиме ожидания)
        "input": "",        # код выбранного входа (SLI), напр. «2B» — NET, «12» — TV
        "net_input": None,  # True — сетевой вход (есть метаданные NTI/NAT), False — другой (TV, CD, …)
    }
    no_art = False
    try:
        rs = []
        t_ntm = 0.0
        # один заход: все QSTN пачкой и одно чтение (раньше 8 последовательных ожиданий — до ~4,4 с под замком).
        # NTM — последним: ответ приходит почти сразу после отправки, а до возврата ждём ещё «тишину» quiet.
        try:
            rs = list(self._raw_quiet(["PWRQSTN", "SLIQSTN", "NSTQSTN", "NTIQSTN", "NATQSTN", "NALQSTN",
                                       "NFIQSTN", "MVLQSTN", "AMTQSTN", "NTMQSTN"], wait=1.3, quiet=0.2) or [])
        except Exception:
            rs = []
        t_ntm = time.time() - 0.2
        for r in rs:
            if r.startswith("NST") and len(r) > 3:
                out["playing"] = r[3] == "P"
                if len(r) >= 6:
                    out["repeat"], out["shuffle"] = r[4], r[5]
            elif r.startswith("NTM"):
                cur_s, _, tot = r[3:].strip().partition("/")
                tot = tot.strip()
                out["stream"] = (tot == "" or set(tot) <= set("-:"))
                p_s, d_s = _hms(cur_s), _hms(tot)
                if p_s is not None:
                    out["pos"] = p_s
                if d_s:
                    out["dur"] = d_s
            elif r.startswith("NTI"):
                out["title"] = r[3:].strip()
            elif r.startswith("NAT"):
                out["artist"] = r[3:].strip()
            elif r.startswith("NAL"):
                out["album"] = r[3:].strip()
            elif r.startswith("NFI"):
                # NFI: «AAC/94kbps/», «FLAC/1411kbps/44.1kHz» … — пустые/«---» части выкидываем
                bits = [b.strip() for b in r[3:].split("/")]
                bits = [b for b in bits if b and set(b) - set("-x")]
                out["quality"] = " · ".join(bits)
            elif r.startswith("MVL"):
                try:
                    out["volume"] = int(r[3:], 16)
                except ValueError:
                    try:
                        out["volume"] = int(r[3:])
                    except ValueError:
                        pass
            elif r.startswith("AMT"):
                out["mute"] = r[3:5] == "01"
            elif r.startswith("NJA"):
                art_type = r[3:4]
                if "http" in r:
                    # NJA2-http://...
                    i = r.find("http")
                    if i >= 0:
                        out["cover"] = r[i:].split()[0]
                elif art_type == "n":
                    no_art = True            # у текущего трека обложки нет
            elif r.startswith("PWR") and r[3:5] in ("00", "01"):
                out["power"] = r[3:5] == "01"
            elif r.startswith("SLI") and len(r) > 3:
                out["input"] = r[3:].strip().upper()
        c = self.client()
        if c and c.state:
            out["vol_unit"], out["vol_step"], out["vol_max"] = c.vol_unit("1"), c.vol_step_raw("1"), c.vol_cap("1")
            if out["volume"] is None and c.state.volume is not None:
                out["volume"] = c.state.volume
            if out["mute"] is None and c.state.mute is not None:
                out["mute"] = c.state.mute
            if out["playing"] is None and c.state.playing:
                out["playing"] = c.state.playing == "play"
            if not out["input"] and c.state.input:
                out["input"] = str(c.state.input).upper()
            if out["power"] is None:
                out["power"] = c.state.power
            # ресивер уже сообщил, что у этого трека обложки нет (NJAn), и сделал это не раньше смены названия
            if (not no_art and not out["cover"] and c.state.art_type == "n"
                    and c.state.art_t and c.state.art_t >= c.state.nti_t - 3.0):
                no_art = True
        if t_ntm:
            out["pos_age"] = round(max(0.0, time.time() - t_ntm), 2)
        if out["input"]:
            out["net_input"] = out["input"] in NET_META_INPUTS
            out["source"] = input_name(out["input"]) or out["source"]
        # fallback cover from album art cgi on receiver (только если у трека обложка есть:
        # иначе album_art.cgi продолжает отдавать картинку предыдущего трека)
        if not out["cover"] and self.active and not no_art:
            out["cover"] = f"http://{self.active.host}/album_art.cgi"
    except Exception as e:
        log.debug("now_playing: %s", e)
        out["ok"] = False
        out["error"] = str(e)
    return out


OnkyoManager.now_playing = now_playing
OnkyoManager._now_playing_locked = _now_playing_locked


# ---------------------------------------------------------------------------
# Keepalive / persistent session
#
# Эмулятор крутится на сервере (не Android) — батарею не бережём.
# Пока выбран ресивер и он в сети (в т.ч. Network Standby), соединение eISCP
# поддерживается постоянно:
#   • периодические QSTN держат TCP живым (ресивер иначе закрывает idle ~15 с)
#   • MVLQSTN синхронизирует громкость с крутилкой/пультом
#   • при обрыве — автоматический reconnect + быстрый status
#
# Нужен включённый Network Standby на ресивере, иначе в глубоком сне порт 60128
# недоступен и reconnect будет только после пробуждения.
# ---------------------------------------------------------------------------

# 2 с — баланс: быстрее UI-синк громкости, но без флуда ресивера.
# Громкость в каждом тике: MVL всегда, остальное по кругу.
KEEPALIVE_SEC = 4.0
_keepalive_i = 0
_keepalive_fail = 0          # подряд неудачных попыток reconnect


def _keepalive_reconnect(mgr: "OnkyoManager", c: "eISCP") -> bool:
    """Поднять TCP заново и быстро синхронизировать состояние. True если ок."""
    global _keepalive_fail
    try:
        c.close()
    except Exception:
        pass
    try:
        c.connect()
        # быстрый Basic-sync после reconnect (batch)
        try:
            c.query_status()
        except Exception:
            pass
        _keepalive_fail = 0
        mgr._status_generation = getattr(mgr, "_status_generation", 0) + 1
        log.debug("eISCP keepalive: reconnect ok %s", c.host)
        return True
    except Exception as e:
        _keepalive_fail += 1
        # не спамим: первая ошибка info, дальше debug пока не восстановится
        if _keepalive_fail <= 2 or _keepalive_fail % 15 == 0:
            log.info("eISCP keepalive: reconnect failed (%s) — попытка %d", e, _keepalive_fail)
        else:
            log.debug("eISCP keepalive: reconnect failed: %s", e)
        return False


def _keepalive_once(mgr: "OnkyoManager") -> None:
    global _keepalive_i, _keepalive_fail
    if not mgr.active:
        return
    c = mgr.client()
    if c is None:
        return

    if not mgr._nav_lock.acquire(blocking=False):
        return
    try:
        # Нет сокета — поддерживаем сессию (Network Standby / idle close)
        if c._sock is None:
            if _keepalive_fail > 5 and _keepalive_fail % 3 != 0:
                return
            _keepalive_reconnect(mgr, c)
            return

        with c._lock:
            sock = c._sock
            if sock is None:
                return
            try:
                c._rxbuf = getattr(c, "_rxbuf", b"")
                # Каждый тик — ядро статуса одним коротким пакетом (как BasicSync).
                # Раз в 3 тика (~6 с) добавляем LMD/DIM и т.п. для более полного кэша.
                _keepalive_i += 1
                # Ресивер сам шлёт PWR/MVL/AMT/SLI/NST при изменениях (push) — частый опрос лишь грузит слабый TCP-стек и
                # занимает единственный слот eISCP. Каждый тик — один PWRQSTN (держит соединение), раз в 5 тиков —
                # ядро статуса, раз в 15 — по одной дополнительной команде.
                if _keepalive_i % 5 == 0:
                    batch = ["PWRQSTN", "MVLQSTN", "AMTQSTN", "SLIQSTN", "NSTQSTN"]
                else:
                    batch = ["PWRQSTN"]
                extra_rotate = ("LMDQSTN", "DIMQSTN", "SLPQSTN", "ZPWQSTN")
                if _keepalive_i % 15 == 0:
                    batch.append(extra_rotate[(_keepalive_i // 15) % len(extra_rotate)])
                for i, cmd in enumerate(batch):
                    sock.sendall(_pack_iscp("!1" + cmd + chr(13)))
                    if i < len(batch) - 1:
                        _pump(c, sock, 0.07)
                _pump(c, sock, 0.22)
                for _ in range(16):
                    if not _pump(c, sock, 0.0):
                        break
                _keepalive_fail = 0
                c._last_use = time.time()
            except (OSError, ConnectionError) as e:
                log.debug("eISCP keepalive: socket dead (%s) — reconnect", e)
                try:
                    sock.close()
                except Exception:
                    pass
                c._sock = None
                c._rxbuf = b""
        # reconnect outside client lock (connect() takes the same RLock)
        if c._sock is None:
            _keepalive_reconnect(mgr, c)
    finally:
        mgr._nav_lock.release()


def _keepalive_loop() -> None:
    while True:
        time.sleep(KEEPALIVE_SEC)
        try:
            _keepalive_once(manager)
        except Exception:
            log.debug("keepalive", exc_info=True)


threading.Thread(target=_keepalive_loop, name="onkyo-keepalive", daemon=True).start()
