"""Управление ресиверами Denon / Marantz (серии AVR / AVR-X) — аналог pioneer.py / onkyo.py.

Протокол
--------
Текстовый «Denon AVR control protocol» поверх TCP (telnet), порт **23**. Команда — ASCII-строка, оканчивается CR
(``PWON\\r``); ответы и уведомления — тоже строки, оканчивающиеся CR. Ресивер сам присылает изменения (с пульта /
передней панели). Из режима ожидания сеть работает только при включённом «Network Standby»; telnet принимает мало
соединений — приложение Denon/HEOS и другие клиенты могут мешать.

Набор команд — только тот, что используют проекты-референсы AVRControl (SAMDestroy), DenonRemote (Perkka2) и
Denon_AVR-Remote (ReXx09); ничего «от себя» не добавлено:

* питание: ``PWON`` / ``PWSTANDBY`` (запрос ``PW?``); главная зона — ``ZMON`` / ``ZMOFF`` (``ZM?``);
  зоны 2 и 3 — ``Z2ON`` / ``Z2OFF`` (``Z2?``, ``Z3?``);
* громкость: ``MV50`` = 50 (0 дБ = 80), ``MV505`` = 50,5, ``MVUP`` / ``MVDOWN``, предел ``MVMAX 98``; зоны —
  ``Z245``, ``Z2UP`` / ``Z2DOWN``;
* mute: ``MUON`` / ``MUOFF`` (``MU?``), зоны — ``Z2MUON`` / ``Z2MUOFF`` (``Z2MU?``);
* вход: ``SI<код>`` (``SIDVD``, ``SISERVER``; запрос ``SI?``), зоны — ``Z2<код>`` (``Z2SOURCE`` — как главная);
* режим звука: ``MS<имя>`` (``MSSTEREO``; запрос ``MS?``), быстрый выбор ``MSQUICK<n>`` / ``Z2QUICK<n>``;
* имя ресивера в сети: ``NSFRN ?``;
* таймер сна главной зоны: ``SLPOFF`` / ``SLP030`` (минуты 001…120, три цифры; запрос ``SLP?``) — по официальным
  таблицам «DENON AVR control protocol» (AVR-1912/2112, 1713, X-серия).

Громкость ``MV99`` (``Z299``) на многих моделях — это «---» (минимум), а не +19 дБ: так в официальных таблицах
(AVR-1912/2112: «80=0dB, 99=---(MIN), 995=-80.5dB»).

DLNA
----
Трек из каталогов эмулятора запускается через UPnP AVTransport рендерера ресивера (``play_url``: SetAVTransportURI
+ Play — общий UPnP-код из onkyo.py; пауза / стоп / следующий / перемотка — ``renderer_control``). Меню самого
ресивера (NET → Media Server) НЕ используется: такой навигации нет ни в одном из проектов-референсов. HEOS-API
не используется вовсе.

Менеджер ``manager`` повторяет публичный интерфейс pioneer.manager (discover / select / cmd / live_state /
play_url / …), поэтому веб-панель работает с ним так же.

Ограничение: код проверен на симуляторе (test_denon.py) и сверкой с референсами; на реальном ресивере — нет.
"""

from __future__ import annotations

import logging
import re
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple

from .denon_codes import INPUT_NAMES, INPUTS, NET_INPUT_NAMES, SURROUND, SURROUND_NAMES, ZONE_FOLLOW

log = logging.getLogger("dlna_emu.denon")

DENON_PORTS = (23,)
DEFAULT_PORT = 23
CONNECT_TIMEOUT = 3.0
CMD_GAP = 0.06                      # пауза между командами (референсы: 50–55 мс; ресивер теряет команды при «залпе»)
IDLE_PROBE = 30.0                   # столько тишины — спрашиваем PW? (heartbeat референсов)
PROBE_GRACE = 10.0                  # и столько ждём ответ, иначе соединение считаем мёртвым
BOOT_WAIT = 3.0                     # после включения из STANDBY ресиверу нужно время (до UPnP-команд)
ZM_DELAY = 1.2                      # пауза между PWON и ZMON (так делает DenonRemote)

PROTOCOL_TITLE = "Denon AVR control protocol (telnet, текстовый)"
PROTOCOL_NOTE = (
    "Текстовые команды по TCP (порт 23), команда заканчивается CR. Подходит для сетевых ресиверов Denon серий AVR "
    "и AVR-X (в том числе с HEOS) и Marantz. Включите на ресивере «Network Standby», иначе из режима ожидания "
    "его не включить."
)

VOL_RAW_MAX = 196                   # 98 дБ-ступеней по 0,5 → сырое значение в полушагах (0…196)
VOL_RAW_ZERO = 160                  # 80 = 0 дБ
ZONE_INPUTS = [ZONE_FOLLOW]

ZONES = {
    "main": dict(vup="MVUP", vdn="MVDOWN", vset="MV", mon="MUON", moff="MUOFF", inp="SI",
                 q_vol="MV?", q_mute="MU?", q_in="SI?", pre="MV"),
    "2": dict(pon="Z2ON", poff="Z2OFF", vup="Z2UP", vdn="Z2DOWN", vset="Z2", mon="Z2MUON", moff="Z2MUOFF",
              inp="Z2", q_pw="Z2?", q_vol="Z2?", q_mute="Z2MU?", q_in="Z2?", pre="Z2"),
    "3": dict(pon="Z3ON", poff="Z3OFF", vup="Z3UP", vdn="Z3DOWN", vset="Z3", mon="Z3MUON", moff="Z3MUOFF",
              inp="Z3", q_pw="Z3?", q_vol="Z3?", q_mute="Z3MU?", q_in="Z3?", pre="Z3"),
}

# Допустимый вид кода входа / режима (как COMMAND_PATTERN в Denon_AVR-Remote: заглавные, цифры, пробел, : ? . + / -)
_CODE_RE = re.compile(r"[A-Z0-9 :.+/\-]{1,20}")
_RAW_RE = re.compile(r"[A-Za-z0-9 :?.+/\-]{1,50}")


class DenonError(Exception):
    pass


@dataclass
class ReceiverInfo:
    host: str
    port: int = DEFAULT_PORT
    model: str = ""
    identifier: str = ""
    area: str = ""
    category: str = ""
    raw: str = ""
    proto: str = "denon"

    def key(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass
class DenonState:
    pw: Optional[bool] = None             # PW: ресивер включён (False — STANDBY)
    main: Optional[bool] = None           # ZM: главная зона включена
    volume: Optional[int] = None          # сырое значение в полушагах: 0…196, 160 = 0 дБ
    vol_max: int = VOL_RAW_MAX
    mute: Optional[bool] = None
    input: Optional[str] = None           # имя входа, напр. "DVD"
    surround: Optional[str] = None        # режим звука, напр. "STEREO"
    friendly: str = ""                    # NSFRN — имя ресивера в сети
    sleep: Optional[int] = None           # SLP: минуты до выключения (0 — таймер выключен)
    zones: Dict[str, dict] = field(default_factory=dict)       # "2"/"3" → power/volume/mute/input
    zone_present: Dict[str, Optional[bool]] = field(default_factory=lambda: {"2": None, "3": None})
    zone_miss: Dict[str, int] = field(default_factory=lambda: {"2": 0, "3": 0})
    last_update: float = 0.0

    @property
    def power(self) -> Optional[bool]:
        """Главная зона работает: ресивер не в STANDBY и зона (ZM) не выключена."""
        if self.pw is False or self.main is False:
            return False
        return self.pw if self.pw is not None else self.main


# ---------------------------------------------------------------------------
# Вспомогательное
# ---------------------------------------------------------------------------

def parse_volume(s: str) -> Optional[int]:
    """'50' → 100 (полушагов), '505' → 101, '005' → 1. Не число (MAX …) → None."""
    s = (s or "").strip()
    if not s.isdigit():
        return None
    if s in ("99", "995"):
        return 0                          # «---» (минимум): у ресиверов Denon это 99, а не +19 дБ
    if len(s) <= 2:
        return int(s) * 2
    if len(s) == 3:
        return int(s[:2]) * 2 + (1 if s[2] == "5" else 0)
    return None


def format_volume(raw: int) -> str:
    raw = max(0, min(VOL_RAW_MAX, int(raw)))
    return f"{raw // 2:02d}" + ("5" if raw % 2 else "")


def vol_db(raw: Optional[int]) -> Optional[float]:
    return None if raw is None else (raw - VOL_RAW_ZERO) / 2.0


def db_to_raw(db: float) -> int:
    return max(0, min(VOL_RAW_MAX, int(round(db * 2.0)) + VOL_RAW_ZERO))


def split_frames(buf: bytearray) -> List[bytes]:
    """Разбить поток на строки по CR (допускаем и LF; пустые строки отбрасываем)."""
    out: List[bytes] = []
    start = 0
    for i in range(len(buf)):
        if buf[i] in (10, 13):
            if i > start:
                out.append(bytes(buf[start:i]))
            start = i + 1
    del buf[:start]
    return out


_IAC = re.compile(rb"\xff[\xfb-\xfe][\x00-\xff]|\xff\xfa[\x00-\xff]*?\xff\xf0")


# ---------------------------------------------------------------------------
# Клиент
# ---------------------------------------------------------------------------

# хук «у ресивера что-то изменилось» (fn(client)) — им пользуется push-API для приложения (appapi.py);
# по умолчанию None, поведение прежнее. Вызывается из потока приёма: быстро и без исключений.
_CHANGE_HOOK = None


def _fire_change(c) -> None:
    hook = _CHANGE_HOOK
    if hook is not None:
        try:
            hook(c)
        except Exception:   # noqa: BLE001
            pass



class DenonClient:
    """Постоянное TCP-соединение: поток-читатель разбирает строки и обновляет состояние."""

    proto = "denon"

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = CONNECT_TIMEOUT):
        self.host, self.port, self.timeout = host, int(port), timeout
        self.state = DenonState()
        self._lock = threading.RLock()          # команды (по одной за раз)
        self._cv = threading.Condition()
        self._tx = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._lines: Deque[Tuple[int, str]] = deque(maxlen=400)
        self._seq = 0
        self._last_tx = 0.0
        self.last_rx = 0.0
        self.connected = False
        self._gen = 0
        self._refreshing = False

    # ---- соединение ----
    def connect(self) -> None:
        with self._cv:
            if self.connected and self._sock is not None:
                return
        self.close()
        try:
            s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise DenonError(f"нет связи с {self.host}:{self.port}: {e}") from e
        s.settimeout(1.0)
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        with self._cv:
            self._gen += 1
            gen = self._gen
            self._sock = s
            self.connected = True
            self.last_rx = time.time()
        threading.Thread(target=self._reader, args=(s, gen), name="denon-rx", daemon=True).start()
        self.refresh_async()

    def close(self) -> None:
        with self._cv:
            s, self._sock = self._sock, None
            self.connected = False
            self._gen += 1
            self._cv.notify_all()
        if s is not None:
            try:
                s.close()
            except OSError:
                pass

    def _reader(self, sock: socket.socket, gen: int) -> None:
        buf = bytearray()
        first = True
        probe_at = 0.0
        while True:
            with self._cv:
                if gen != self._gen:
                    return
            try:
                data = sock.recv(2048)
            except socket.timeout:
                now = time.time()
                idle = now - self.last_rx
                if probe_at and now - probe_at > PROBE_GRACE and self.last_rx < probe_at:
                    log.info("denon: нет ответа на PW? — соединение считаем потерянным")
                    break
                if idle > IDLE_PROBE and (not probe_at or self.last_rx >= probe_at):
                    probe_at = now
                    try:
                        self.send("PW?")
                    except DenonError:
                        break
                continue
            except OSError:
                break
            if not data:
                break
            if first:
                first = False
                if data[:1] == b"\xff":
                    data = _IAC.sub(b"", data)      # на порту 23 теоретически возможно telnet-согласование
            buf += data
            for fr in split_frames(buf):
                self._on_frame(fr)
            if len(buf) > 8192:
                buf.clear()
        with self._cv:
            if gen == self._gen:
                self.connected = False
                self._sock = None
                self._cv.notify_all()
        try:
            sock.close()
        except OSError:
            pass

    # ---- разбор ----
    def _on_frame(self, fr: bytes) -> None:
        text = fr.decode("utf-8", errors="replace").strip()
        if not text:
            return
        with self._cv:
            self.last_rx = time.time()
            try:
                self._apply(self.state, text)
            except Exception:                    # noqa: BLE001 — кривая строка не должна ронять поток
                log.debug("denon: не разобрана строка %r", fr, exc_info=True)
            self._seq += 1
            self._lines.append((self._seq, text))
            self._cv.notify_all()
        _fire_change(self)
        log.debug("denon ← %s", text)

    def _zone(self, n: str) -> dict:
        return self.state.zones.setdefault(n, {"power": None, "volume": None, "mute": None, "input": None})

    def _apply(self, st: DenonState, ln: str) -> None:
        st.last_update = time.time()
        if ln.startswith("PW"):
            if ln[2:] in ("ON", "STANDBY"):
                st.pw = ln[2:] == "ON"
        elif ln.startswith("ZM"):
            if ln[2:] in ("ON", "OFF"):
                st.main = ln[2:] == "ON"
        elif ln.startswith("MVMAX"):
            m = re.search(r"\d+", ln[5:])
            if m:
                st.vol_max = parse_volume(m.group(0)) or VOL_RAW_MAX
        elif ln.startswith("MV"):
            v = parse_volume(ln[2:])
            if v is not None:
                st.volume = v
        elif ln.startswith("MU"):
            if ln[2:] in ("ON", "OFF"):
                st.mute = ln[2:] == "ON"
        elif ln.startswith("SI"):
            st.input = ln[2:].strip()
        elif ln.startswith("MSQUICK") or ln.startswith("MSSMART"):
            pass                                              # быстрый выбор — не режим звука
        elif ln.startswith("MS"):
            st.surround = ln[2:].strip()
        elif ln.startswith("SLP"):
            v = ln[3:].strip()
            if v == "OFF":
                st.sleep = 0
            elif v.isdigit():
                st.sleep = int(v)
        elif ln.startswith("NSFRN"):
            name = ln[5:].strip()
            if name and name != "?":
                st.friendly = name
        elif ln[:2] in ("Z2", "Z3"):
            self._apply_zone(st, ln[1], ln[2:])

    def _apply_zone(self, st: DenonState, n: str, rest: str) -> None:
        if not rest or rest.startswith(("QUICK", "SMART", "PS", "CV", "CS", "HP", "SLP")):
            return
        z = self._zone(n)
        if rest in ("ON", "OFF"):
            z["power"] = rest == "ON"
            st.zone_present[n] = True
        elif rest in ("MUON", "MUOFF"):
            z["mute"] = rest == "MUON"
        elif rest.isdigit():
            v = parse_volume(rest)
            if v is not None:
                z["volume"] = v
                st.zone_present[n] = True
        else:
            z["input"] = rest
            st.zone_present[n] = True

    # ---- отправка ----
    def send(self, cmd: str) -> None:
        with self._cv:
            s = self._sock if self.connected else None
        if s is None:
            raise DenonError("нет соединения с ресивером")
        with self._tx:
            wait = CMD_GAP - (time.time() - self._last_tx)
            if wait > 0:
                time.sleep(wait)
            try:
                s.sendall(cmd.encode("utf-8") + b"\r")
            except OSError as e:
                self.close()
                raise DenonError(f"отправка не удалась: {e}") from e
            self._last_tx = time.time()
        log.debug("denon → %s", cmd)

    def request(self, cmd: str, prefixes: Tuple[str, ...], timeout: float = 1.5) -> Optional[str]:
        """Отправить команду и дождаться строки с одним из префиксов."""
        with self._cv:
            start = self._seq
        self.send(cmd)
        deadline = time.time() + timeout
        with self._cv:
            while True:
                for seq, line in self._lines:
                    if seq > start and line.startswith(tuple(prefixes)):
                        return line
                rem = deadline - time.time()
                if rem <= 0 or not self.connected:
                    return None
                self._cv.wait(min(rem, 0.25))

    def raw(self, cmd: str, wait: float = 1.2) -> List[str]:
        """Произвольная команда: вернуть все строки, пришедшие в течение ``wait`` секунд."""
        with self._cv:
            start = self._seq
        self.send(cmd)
        time.sleep(wait)
        with self._cv:
            return [ln for seq, ln in self._lines if seq > start]

    # ---- опрос ----
    def refresh_async(self) -> None:
        if self._refreshing or not self.connected:
            return
        self._refreshing = True

        def work():
            try:
                self.refresh()
            except DenonError as e:
                log.debug("denon refresh: %s", e)
            finally:
                self._refreshing = False

        threading.Thread(target=work, name="denon-refresh", daemon=True).start()

    def refresh(self) -> DenonState:
        with self._lock:
            return self._refresh()

    def _refresh(self) -> DenonState:
        st = self.state
        self.request("PW?", ("PW",))
        self.request("ZM?", ("ZM",), timeout=1.0)
        if st.power is not False:
            self.request("MV?", ("MV",), timeout=1.0)
            self.request("MU?", ("MU",), timeout=1.0)
            self.request("SI?", ("SI",), timeout=1.0)
            self.request("MS?", ("MS",), timeout=1.0)
            self.request("SLP?", ("SLP",), timeout=0.8)
        if not st.friendly:
            self.send("NSFRN ?")
        for n in ("2", "3"):
            if st.zone_present.get(n) is False and st.zone_miss.get(n, 0) >= 2:
                continue
            r = self.request(f"Z{n}?", (f"Z{n}",), timeout=1.0)
            if r is None:
                st.zone_miss[n] = st.zone_miss.get(n, 0) + 1
                if st.zone_miss[n] >= 2 and not st.zone_present.get(n):
                    st.zone_present[n] = False
            else:
                st.zone_miss[n] = 0
                time.sleep(0.3)                  # Z2? отвечает несколькими строками
                self.send(f"Z{n}MU?")
        return st


# ---------------------------------------------------------------------------
# Определение протокола и поиск
# ---------------------------------------------------------------------------

LAST_DETECT_HINT = ""


def _probe_port(host: str, port: int, timeout: float = 2.5) -> bool:
    """Подключиться, спросить ``PW?`` и убедиться, что отвечает именно Denon-протокол."""
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    try:
        s.settimeout(0.5)
        s.sendall(b"PW?\r")
        buf, end = b"", time.time() + timeout
        while time.time() < end:
            try:
                d = s.recv(256)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            buf += d
            if re.search(rb"PW(ON|STANDBY)", buf):
                return True
        return False
    finally:
        try:
            s.close()
        except OSError:
            pass


def detect(host: str, port: Optional[int] = None, timeout: float = 2.5) -> Optional[ReceiverInfo]:
    """Проверить порт протокола (23). Нет ответа — вернуть None и подсказку в LAST_DETECT_HINT."""
    global LAST_DETECT_HINT
    LAST_DETECT_HINT = ""
    for p in ([int(port)] if port else list(DENON_PORTS)):
        if _probe_port(host, p, timeout):
            return ReceiverInfo(host=host, port=p, model="Denon")
    LAST_DETECT_HINT = (f"порт {'/'.join(str(x) for x in DENON_PORTS)} не отвечает — проверьте «Network Standby», IP "
                        "и что приложение Denon/HEOS или другой telnet-клиент не держит соединение")
    return None


def discover(timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
    """SSDP (MediaRenderer) → устройства Denon/Marantz → проверка порта протокола."""
    from .onkyo import _ssdp_search_renderer, _fetch_xml      # общий SSDP/UPnP-код
    found: Dict[str, ReceiverInfo] = {}
    try:
        devs = _ssdp_search_renderer(timeout=timeout)
    except Exception as e:                                   # noqa: BLE001
        log.warning("SSDP: %s", e)
        devs = []
    seen = set()
    for d in devs:
        host = d.get("host") or ""
        if not host or host in seen:
            continue
        root = _fetch_xml(d.get("location") or "", timeout=2.0)
        if root is None:
            continue
        man = model = udn = ""
        for el in root.iter():
            n = el.tag.split("}")[-1]
            if n == "manufacturer" and not man:
                man = (el.text or "").strip()
            elif n == "modelName" and not model:
                model = (el.text or "").strip()
            elif n == "UDN" and not udn:
                udn = (el.text or "").strip()
        # как DenonRemote: производитель Denon / Marantz либо модель AVR… / AVC…
        if not (any(x in man.lower() for x in ("denon", "marantz")) or model.upper().startswith(("AVR", "AVC"))):
            continue
        seen.add(host)
        info = detect(host)
        if info is None:
            log.info("Denon %s найден по SSDP, но протокол не отвечает: %s", host, LAST_DETECT_HINT)
            continue
        info.model = model or info.model
        info.identifier = udn
        info.raw = d.get("location", "")
        found[info.key()] = info
    return list(found.values())


# ---------------------------------------------------------------------------
# Менеджер
# ---------------------------------------------------------------------------

class DenonManager:
    def __init__(self):
        self._lock = threading.Lock()
        self.receivers: List[ReceiverInfo] = []
        self.active: Optional[ReceiverInfo] = None
        self._client: Optional[DenonClient] = None
        self.last_discover = 0.0
        self.last_error = ""
        self.announce_ip = ""
        self.state_dir = ""
        self.max_db = 0.0                      # мягкий предел громкости главной зоны, дБ (защита слуха)
        self._auto_stop = threading.Event()
        self._auto_thread: Optional[threading.Thread] = None
        self._reconnect_at = 0.0
        self._renderer_control = ""
        self._pp_cmd: Optional[Tuple[bool, float]] = None   # только что сами поставили на паузу / запустили

    # веб-слой ставит _upnp_skip_until после неудачи UPnP, чтобы уйти в меню ресивера. Меню у Denon нет —
    # UPnP остаётся единственным путём, поэтому «пропуск» всегда нулевой.
    @property
    def _upnp_skip_until(self) -> float:
        return 0.0

    @_upnp_skip_until.setter
    def _upnp_skip_until(self, _v: float) -> None:
        pass

    # ---- поиск / выбор ----
    def discover(self, timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
        self.last_error = ""
        try:
            recs = discover(timeout=timeout, announce_ip=announce_ip or self.announce_ip)
        except Exception as e:                  # noqa: BLE001
            self.last_error = str(e)
            log.exception("denon discover")
            recs = []
        if not recs and LAST_DETECT_HINT:
            self.last_error = LAST_DETECT_HINT
        with self._lock:
            self.receivers = recs
            self.last_discover = time.time()
            if self.active:
                still = next((r for r in recs if r.key() == self.active.key()), None)
                if still:
                    self.active = still
            elif recs:
                self.active = recs[0]
                self._reconnect()
        return recs

    def select(self, host: str, port: int = 0) -> bool:
        host = (host or "").strip()
        if not host:
            return False
        info = next((r for r in self.receivers if r.host == host and (not port or r.port == port)), None)
        if info is None:
            info = detect(host, port or None)
            self.last_error = "" if info else LAST_DETECT_HINT
            if info is None:
                info = ReceiverInfo(host=host, port=port or DEFAULT_PORT, model="manual")
        with self._lock:
            self.active = info
            self._renderer_control = ""
            self._reconnect()
        return True

    def start_auto(self, interval: float = 45.0) -> None:
        if self._auto_thread and self._auto_thread.is_alive():
            return
        self._auto_stop.clear()

        def loop():
            first = True
            while not self._auto_stop.is_set():
                try:
                    if not self.active:
                        recs = self.discover(timeout=3.0, announce_ip=self.announce_ip)
                        if recs:
                            log.info("auto-selected Denon %s %s", recs[0].model, recs[0].host)
                    else:
                        c = self.client()
                        if c is not None and not c.connected:
                            log.info("Denon %s offline → reconnect", self.active.host)
                            self.force_reconnect()
                except Exception:               # noqa: BLE001
                    log.exception("denon auto-discover")
                self._auto_stop.wait(5.0 if first else interval)
                first = False

        self._auto_thread = threading.Thread(target=loop, name="denon-auto", daemon=True)
        self._auto_thread.start()
        log.info("Denon auto-discovery started (every %ss)", interval)

    def stop_auto(self) -> None:
        self._auto_stop.set()

    def _reconnect(self) -> None:
        if self._client:
            try:
                self._client.close()
            except Exception:                   # noqa: BLE001
                pass
            self._client = None
        if self.active:
            self._client = DenonClient(self.active.host, self.active.port)
            try:
                self._client.connect()
            except DenonError as e:
                self.last_error = str(e)

    def client(self) -> Optional[DenonClient]:
        with self._lock:
            if self._client is None and self.active:
                self._client = DenonClient(self.active.host, self.active.port)
            return self._client

    def force_reconnect(self) -> bool:
        if not self.active:
            return False
        with self._lock:
            host, port = self.active.host, self.active.port
            if self._client is not None:
                self._client.close()          # освобождаем своё соединение — ресивер принимает мало подключений
        info = detect(host, port)
        if info is None:
            return False
        with self._lock:
            info.model = self.active.model or info.model
            self.active = info
            self._reconnect()
        return bool(self._client and self._client.connected)

    def is_online(self, max_age: float = 15.0) -> bool:
        """Не открывает лишних соединений: смотрим на живость нашего сокета (watchdog клиента шлёт PW? в тишине)."""
        c = self._client
        if not self.active or c is None:
            return False
        if c.connected and (time.time() - c.last_rx) < IDLE_PROBE + PROBE_GRACE + 30.0:
            return True
        if time.time() >= self._reconnect_at:         # не чаще, чем раз в 20 с
            self._reconnect_at = time.time() + 20.0
            threading.Thread(target=self.force_reconnect, name="denon-online", daemon=True).start()
        return bool(c.connected)

    # ---- состояние ----
    def _state_dict(self, c: DenonClient) -> dict:
        st = c.state
        names = dict(INPUT_NAMES)
        inputs = [{"id": k, "text": f"{v} ({k})" if v.upper() != k.upper() else v} for k, v in INPUTS]
        modes = [{"id": k, "text": v} for k, v in SURROUND]
        zones = {}
        for n in ("2", "3"):
            if st.zone_present.get(n):
                z = dict(st.zones.get(n) or {})
                z["input_name"] = names.get(z.get("input") or "", z.get("input") or "")
                z["vol_db"] = vol_db(z.get("volume"))
                zones["zone" + n] = z
        sur = st.surround or ""
        return {
            "power": st.power, "standby": st.pw is False, "volume": st.volume, "vol_max": VOL_RAW_MAX,
            "vol_db": vol_db(st.volume), "mute": st.mute, "input": st.input,
            "input_name": names.get(st.input or "", st.input or ""),
            "listening": sur, "listening_name": SURROUND_NAMES.get(sur, sur),
            "display": "", "zones": zones, "inputs": inputs, "programs": modes,
            "zone_inputs": [{"id": k, "text": v} for k, v in INPUTS + ZONE_INPUTS],
            "proto": "denon", "model": (self.active.model if self.active else "") or st.friendly or "Denon",
            "port": c.port, "max_db": self.max_db, "protocol": PROTOCOL_TITLE,
            "sleep": st.sleep,
        }

    def live_state(self) -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        if c.connected and not c.state.last_update:
            c.refresh_async()
        d = self._state_dict(c)
        d["ok"] = True
        d["online"] = bool(c.connected)
        return d

    # ---- что играет (UPnP AVTransport рендерера ресивера) ----
    def _play_info(self) -> dict:
        """{pos, dur, playing, state}: GetTransportInfo / GetPositionInfo рендерера. Нет рендерера — всё None."""
        pos = dur = None
        playing: Optional[bool] = None
        stt = ""
        if self.active:
            try:
                from . import renderer_control as rc
                u = rc.position_info(self.active.host)
            except Exception:                   # noqa: BLE001
                u = None
            if u:
                pos, dur = u.get("pos"), u.get("dur")
                stt = (u.get("state") or "").upper()
                if stt:
                    playing = stt == "PLAYING"
        if self._pp_cmd and time.time() < self._pp_cmd[1]:
            playing = self._pp_cmd[0]
        return {"pos": pos, "dur": dur, "playing": playing, "state": stt}

    def now_playing(self) -> dict:
        if not self.active:
            return {"ok": False, "online": False}
        if not self.is_online():
            return {"ok": False, "online": False, "host": self.active.host}
        c = self.client()
        d = self._state_dict(c)
        info = self._play_info()
        has_t = info["pos"] is not None and (info["dur"] or 0) > 0
        return {
            "ok": True, "online": True, "host": self.active.host, "model": self.active.model or "",
            "title": d.get("input_name") or "", "artist": "", "album": "",
            "playing": info["playing"],
            "volume": c.state.volume, "mute": c.state.mute, "cover": "", "quality": "",
            "source": d.get("input_name") or "", "repeat": None, "shuffle": None, "stream": False,
            "pos": info["pos"] if has_t else None, "dur": info["dur"] if has_t else None,
            "pos_age": 0.0, "vol_max": VOL_RAW_MAX, "power": c.state.power, "control_only": True,
            "vol_db_zero": VOL_RAW_ZERO, "vol_db_step": 0.5,   # плеер показывает громкость в дБ
            "input": d.get("input") or "",
            "net_input": ((d.get("input") or "").upper() in NET_INPUT_NAMES) if d.get("input") else None,
        }

    # ---- команды ----
    def cmd(self, name: str, arg: str = "") -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        arg = (arg or "").strip()
        try:
            with c._lock:
                try:
                    c.connect()
                except DenonError:
                    if not self.force_reconnect():
                        raise
                    c = self.client()
                return self._cmd_run(c, name, arg)
        except DenonError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:                  # noqa: BLE001
            log.exception("denon cmd %s", name)
            return {"ok": False, "error": str(e)}

    def _ok(self, c: DenonClient, **extra) -> dict:
        s = c.state
        d = {"ok": True, "response": extra.pop("response", None),
             "state": {"power": s.power, "volume": s.volume, "mute": s.mute, "input": s.input}}
        d.update(extra)
        return d

    @staticmethod
    def _steps(arg: str) -> int:
        try:
            return max(1, min(20, int(float(arg or 1))))
        except ValueError:
            return 1

    def _cap_raw(self) -> int:
        return db_to_raw(self.max_db) if self.max_db is not None else VOL_RAW_MAX

    def _power_on_main(self, c: DenonClient) -> bool:
        """PWON, затем ZMON (главная зона) — как DenonRemote. Возвращает True, если ресивер просыпался из STANDBY."""
        st = c.state
        if st.pw is None:
            c.request("PW?", ("PW",))
            c.request("ZM?", ("ZM",), timeout=1.0)
        woke = st.pw is not True
        if woke:
            c.request("PWON", ("PW",), timeout=2.5)
            time.sleep(ZM_DELAY)
        if woke or st.main is False:
            c.request("ZMON", ("ZM",), timeout=2.5)
        return woke

    def _cmd_run(self, c: DenonClient, name: str, arg: str) -> dict:
        st = c.state
        zone = "main"
        mz = re.fullmatch(r"z([23])_(.+)", name)
        if mz:
            zone, name = mz.group(1), mz.group(2)
        z = ZONES[zone]
        zd = (lambda k: st.power if k == "power" else getattr(st, k)) if zone == "main" \
            else (lambda k: (st.zones.get(zone) or {}).get(k))

        if name == "status":
            c.refresh()
            return self._ok(c)
        if name == "power_on":
            if zone == "main":
                self._power_on_main(c)
            else:
                c.request(z["pon"], (f"Z{zone}",), timeout=2.5)
        elif name == "power_off":
            if zone == "main":
                c.request("PWSTANDBY", ("PW",), timeout=2.5)
            else:
                c.request(z["poff"], (f"Z{zone}",), timeout=2.5)
        elif name == "power_toggle":
            if zone == "main":
                c.request("PW?", ("PW",))
                c.request("ZM?", ("ZM",), timeout=1.0)
                if st.power:
                    c.request("PWSTANDBY", ("PW",), timeout=2.5)
                else:
                    self._power_on_main(c)
            else:
                c.request(z["q_pw"], (f"Z{zone}",))
                c.request(z["poff"] if zd("power") else z["pon"], (f"Z{zone}",), timeout=2.5)
        elif name in ("vol_up", "vol_down"):
            n = self._steps(arg)
            if zone == "main" and name == "vol_up":
                if st.volume is None:
                    c.request("MV?", ("MV",))
                room = self._cap_raw() - (st.volume if st.volume is not None else 0)
                if st.volume is not None and room <= 0:
                    return {"ok": False, "error": f"достигнут предел громкости {self.max_db:+.1f} дБ"}
                n = min(n, room) if st.volume is not None else min(n, 4)
            for _ in range(n):
                c.send(z["vup"] if name == "vol_up" else z["vdn"])
            time.sleep(0.2)
        elif name in ("vol_set", "vol_set_db"):
            try:
                val = float(arg.replace(",", "."))
            except ValueError:
                return {"ok": False, "error": "громкость — число"}
            raw = db_to_raw(val) if name == "vol_set_db" else int(val)
            raw = max(0, min(raw, self._cap_raw() if zone == "main" else VOL_RAW_MAX))
            c.send(z["vset"] + format_volume(raw))
            time.sleep(0.2)
        elif name in ("mute", "unmute", "mute_toggle"):
            want = (not zd("mute")) if name == "mute_toggle" else (name == "mute")
            c.send(z["mon"] if want else z["moff"])
            time.sleep(0.25)
        elif name in ("input", "select_input"):
            code = arg.strip().upper()
            known = [k for k, _ in INPUTS]
            if code in ("NEXT", "+", "PREV", "-"):
                cur = zd("input")
                i = known.index(cur) if cur in known else -1
                code = known[(i + (1 if code in ("NEXT", "+") else -1)) % len(known)]
            if not _CODE_RE.fullmatch(code):
                return {"ok": False, "error": "вход — имя вроде DVD, BD, SAT/CBL, NET, SERVER"}
            c.send(z["inp"] + code)
            time.sleep(0.4)
            c.request(z["q_in"], ("SI",) if zone == "main" else (f"Z{zone}",), timeout=1.2)
        elif name in ("listening", "listening_mode", "sound_program") and zone == "main":
            code = arg.strip().upper()
            if not _CODE_RE.fullmatch(code):
                return {"ok": False, "error": "режим — имя вроде STEREO, DIRECT, DOLBY DIGITAL"}
            c.send("MS" + code)
            time.sleep(0.4)
            c.request("MS?", ("MS",), timeout=1.2)
        elif name == "sleep" and zone == "main":
            try:
                mins = int(float(arg or 0))
            except ValueError:
                return {"ok": False, "error": "минуты сна — число (0 — выключить)"}
            mins = 0 if mins <= 0 else max(1, min(120, mins))      # протокол: 001…120 минут
            r = c.request("SLPOFF" if mins == 0 else f"SLP{mins:03d}", ("SLP",), timeout=1.5)
            if r is None:
                c.request("SLP?", ("SLP",), timeout=1.0)
            st.sleep = mins if st.sleep is None else st.sleep
            return self._ok(c, sleep=mins)
        elif name == "quick":
            if not re.fullmatch(r"[1-4]", arg):
                return {"ok": False, "error": "Quick Select — номер 1…4"}
            c.send(("MSQUICK" if zone == "main" else f"Z{zone}QUICK") + arg)
            time.sleep(0.4)
        elif name in ("play", "pause", "stop", "next", "prev") and zone == "main":
            return self._transport(c, name)
        elif name in ("repeat", "shuffle", "rev", "fwd"):
            return {"ok": False, "error": "повтор / случайный порядок / перемотка кнопками — не поддерживаются"}
        elif name == "seek" and zone == "main":
            return self._seek(c, arg)
        elif name == "raw":
            if not arg or not _RAW_RE.fullmatch(arg):
                return {"ok": False, "error": "пустая или недопустимая команда"}
            lines = c.raw(arg.upper() if re.fullmatch(r"[?\w]+", arg) else arg)
            txt = "\n".join(lines) if lines else "(ответа нет — неизвестная команда молчит)"
            return {"ok": True, "response": txt, "replies": lines}
        else:
            return {"ok": False, "error": f"неизвестная команда: {name}"}
        return self._ok(c)

    # ---- транспорт (UPnP AVTransport) ----
    _UPNP = {"play": "play", "pause": "pause", "stop": "stop", "next": "next", "prev": "previous"}

    def _transport(self, c: DenonClient, name: str) -> dict:
        """play / pause / stop / next / prev через UPnP AVTransport рендерера. «pause» — переключатель:
        пауза, если играет, и play, если на паузе."""
        if c.state.power is False:
            return {"ok": False, "error": "ресивер выключен"}
        if not self.active:
            return {"ok": False, "error": "ресивер не выбран"}
        act = name
        if name == "pause":
            act = "play" if self._play_info()["playing"] is False else "pause"
        try:
            from . import renderer_control as rc
            ok, msg = rc.control(self.active.host, self._UPNP[act])
        except Exception as e:                  # noqa: BLE001
            ok, msg = False, str(e)
        if not ok:
            return {"ok": False, "error": msg}
        if act in ("play", "pause"):
            self._pp_cmd = (act == "play", time.time() + 3.5)
        return self._ok(c)

    def _seek(self, c: DenonClient, arg: str) -> dict:
        """Перемотка на позицию (сек) — UPnP AVTransport Seek."""
        try:
            sec = max(0, int(float(arg)))
        except (TypeError, ValueError):
            return {"ok": False, "error": "неверная позиция для перемотки"}
        if not self.active:
            return {"ok": False, "error": "ресивер не выбран"}
        try:
            from . import renderer_control as rc
            ok, msg = rc.seek(self.active.host, sec)
        except Exception as e:                  # noqa: BLE001
            ok, msg = False, str(e)
        if not ok:
            return {"ok": False, "error": "перемотка недоступна (UPnP: " + str(msg)[:120] + ")"}
        return self._ok(c)

    # ---- DLNA: запуск трека ----
    def pause_before_switch(self) -> bool:
        """Не нужно: SetAVTransportURI сам заменяет играющий трек."""
        return False

    def play_url(self, stream_url: str, title: str = "Track") -> dict:
        """DLNA push: UPnP AVTransport рендерера ресивера (SetAVTransportURI + Play). Общий UPnP-код — из onkyo.py.
        Перед запуском включает ресивер (PWON + ZMON), если он был выключен."""
        host = self.active.host if self.active else ""
        if not host:
            return {"ok": False, "error": "ресивер не выбран — подождите auto-discovery или укажите IP"}
        from .onkyo import _soap_play, play_url_on_renderer
        try:
            c = self.client()
            if c is not None:
                with c._lock:
                    c.connect()
                    if self._power_on_main(c):
                        time.sleep(BOOT_WAIT)           # после STANDBY рендерер ресивера просыпается не сразу
        except DenonError as e:
            log.info("denon: не удалось включить ресивер перед воспроизведением: %s", e)
        except Exception:                       # noqa: BLE001
            log.debug("denon: power_on перед play_url", exc_info=True)
        if self._renderer_control:
            res = _soap_play(self._renderer_control, stream_url, title=title)
            if res.get("ok"):
                res["control"], res["renderer"] = self._renderer_control, host
                return res
            log.warning("denon: кэшированный UPnP control не сработал, ищу заново: %s", res)
            self._renderer_control = ""
        res = play_url_on_renderer(stream_url, title=title, prefer_host=host)
        if res.get("ok") and res.get("control"):
            self._renderer_control = res["control"]
        return res

    # Меню ресивера (NET → Media Server) не используется: навигации по нему нет ни в одном референсе.
    def play_server_path(self, trail, track, server_hint: str = "DLNA") -> dict:
        return {"ok": False, "error": "у Denon запуск идёт только по DLNA (UPnP AVTransport): рендерер ресивера "
                                      "не принял ссылку — проверьте, что ресивер включён и в одной сети с эмулятором"}

    def sync_browse(self, trail, server_hint: str = "DLNA") -> bool:
        return False

    def sync_browse_wait(self, trail, server_hint: str = "DLNA", timeout: float = 60.0) -> bool:
        return False


manager = DenonManager()
