"""Управление ресиверами Yamaha — аналог onkyo.py (eISCP), но для Yamaha.

Два протокола (определяются автоматически при подключении):

* **YXC** — Yamaha Extended Control (MusicCast): HTTP/JSON, ``/YamahaExtendedControl/v1/<зона>/<команда>``.
  Поддержка: питание, громкость, вход, звук, зоны, сцены, EQ / Clear Voice / Dialogue / Subwoofer,
  пресеты (NetUSB + Tuner), Play Queue, MusicCast Link (dist), signal info, «Сейчас играет»,
  навигация по Music Server (как NET → Music Server → … у Onkyo) и запуск трека.
* **XML** — старый ``/YamahaRemoteControl/ctrl`` (ресиверы до MusicCast, RX-V***/RX-A*** прежних лет):
  питание, громкость, вход, mute, транспорт, «Сейчас играет», зоны 2–4 (набор берётся из UnitDesc.xml
  ресивера), Straight / Enhancer / Pure Direct / Adaptive DRC / Tone / Dialogue Lift / Sleep / сцены,
  Party Mode, Network Standby и навигация по списку Music Server (List_Info / List_Control — как в
  приложении Yamaha AV Controller). Трек запускается UPnP-push'ем (AVTransport) или через меню.

Менеджер ``manager`` повторяет публичный интерфейс ``onkyo.manager`` (discover/select/cmd/now_playing/
play_url/play_server_path/sync_browse/…), поэтому веб-панель работает с любым из них одинаково.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

log = logging.getLogger("dlna_emu.yamaha")

YXC_PORT = 80
HTTP_TIMEOUT = 3.0
APP_NAME = "MusicCast/1.0(dlna-emu)"
YXC_EVENT_PORT = 41100     # UDP-порт приёма событий YXC (передаётся ресиверу в X-AppPort)
XML_CTRL = "/YamahaRemoteControl/ctrl"
XML_DESC = "/YamahaRemoteControl/UnitDesc.xml"
XML_VOL_MAX = 193          # -80.5 дБ … +16.0 дБ шагом 0.5 дБ  → 0 … 193 (как «шаги» YXC)

# Вход YXC → тип «играет сейчас» (какой раздел API читать)
_NETUSB_INPUTS = {
    "server", "net_radio", "usb", "napster", "netradio", "spotify", "juke", "qobuz", "tidal", "deezer",
    "airplay", "mc_link", "amazon_music", "pandora", "siriusxm", "rhapsody", "radiko", "radio_net",
    "alexa", "bluetooth",
}


class YamahaError(Exception):
    pass


@dataclass
class ReceiverInfo:
    host: str
    port: int = YXC_PORT
    model: str = ""
    identifier: str = ""
    area: str = ""
    category: str = ""
    raw: str = ""
    proto: str = ""            # "yxc" | "xml"

    def key(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass
class YamahaState:
    power: Optional[bool] = None
    volume: Optional[int] = None
    vol_max: Optional[int] = None
    vol_db: Optional[float] = None
    mute: Optional[bool] = None
    input: Optional[str] = None
    playing: Optional[str] = None           # "play" | "pause" | "stop"
    last_update: float = 0.0
    sound_program: Optional[str] = None
    sleep: Optional[int] = None
    direct: Optional[bool] = None
    pure_direct: Optional[bool] = None
    enhancer: Optional[bool] = None
    extra_bass: Optional[bool] = None
    bass: Optional[int] = None
    treble: Optional[int] = None
    # expanded tone / DSP
    clear_voice: Optional[bool] = None
    dialogue_lvl: Optional[int] = None
    subwoofer_volume: Optional[int] = None
    eq_low: Optional[int] = None
    eq_mid: Optional[int] = None
    eq_high: Optional[int] = None
    scene: Optional[int] = None
    surround_decoder: Optional[str] = None
    straight: Optional[bool] = None
    adaptive_drc: Optional[str] = None
    dialogue_lift: Optional[int] = None
    party: Optional[bool] = None
    net_standby: Optional[bool] = None
    caps: Optional[List[str]] = None        # что умеет ресивер (None — неизвестно, показывать всё)
    # signal / quality (from getSignalInfo / play_info)
    signal_format: Optional[str] = None
    signal_bitrate: Optional[int] = None
    signal_channels: Optional[str] = None
    signal_fs: Optional[str] = None
    zones: Dict[str, dict] = field(default_factory=dict)
    inputs: List[dict] = field(default_factory=list)       # [{"id": "hdmi1", "text": "HDMI 1"}]
    programs: List[str] = field(default_factory=list)
    scenes: List[dict] = field(default_factory=list)       # [{"num": 1, "name": "Scene 1"}]
    model: str = ""
    api_version: str = ""
    device_id: str = ""
    proto: str = ""


def _b(v) -> Optional[bool]:
    if v is None:
        return None
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "on", "yes")
    return bool(v)


def _nt(s: str) -> str:
    """Нормализация названий для сравнения (регистр, пробелы, знаки, кавычки)."""
    # убираем типичные «умные» кавычки и лишние пробелы до фильтра alnum
    from .translit import translit as translit_always   # только если транслит включён
    s = translit_always(s or "").casefold()
    for a, b in (("\u201c", ""), ("\u201d", ""), ("\u2018", ""), ("\u2019", ""),
                 ("«", ""), ("»", ""), ("\"", ""), ("'", "")):
        s = s.replace(a, b)
    return "".join(ch for ch in s if ch.isalnum())


def _title_ok(a: str, b: str) -> bool:
    na, nb = _nt(a), _nt(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    # ресивер часто обрезает длинное название / добавляет "..."
    if len(na) >= 10 and len(nb) >= 10:
        if na.startswith(nb[:20]) or nb.startswith(na[:20]):
            return True
        if na in nb or nb in na:
            return True
    # короткие совпадения: одна строка целиком содержится в другой
    if len(na) >= 6 and (na in nb or nb in na):
        return True
    return False


def _http(url: str, data: Optional[bytes] = None, headers: Optional[dict] = None,
          timeout: float = HTTP_TIMEOUT, method: Optional[str] = None, event_port: int = 0) -> bytes:
    h = {"User-Agent": "DLNA-emu/1.0", "X-AppName": APP_NAME}
    if event_port:
        h["X-AppPort"] = str(event_port)           # подписка на UDP-события YXC
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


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


# ---------------------------------------------------------------------------
# YXC (MusicCast, HTTP/JSON)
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



class _YxcEvents(threading.Thread):
    """Приём UDP-событий YXC. Ресивер шлёт JSON на порт из заголовка X-AppPort ~10 минут после
    последнего запроса с этим заголовком (каждый наш запрос продлевает подписку)."""

    def __init__(self, client: "YxcClient", port: int):
        super().__init__(daemon=True, name="yxc-events")
        self.client = client
        self.port = port
        self._sock: Optional[socket.socket] = None
        self._stop_ev = threading.Event()

    def bind(self) -> bool:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", self.port))
            s.settimeout(2.0)
            self._sock = s
            return True
        except OSError as e:
            log.info("YXC события: порт UDP %s недоступен (%s) — работаем опросом", self.port, e)
            return False

    def stop(self) -> None:
        self._stop_ev.set()
        try:
            if self._sock:
                self._sock.close()
        except OSError:
            pass

    def run(self) -> None:
        s = self._sock
        while not self._stop_ev.is_set() and s:
            try:
                data, addr = s.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                return
            if addr[0] != self.client.host:
                continue                       # события только от нашего ресивера
            try:
                d = json.loads(data.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(d, dict):
                try:
                    self.client.on_event(d)
                except Exception:              # noqa: BLE001
                    log.debug("YXC событие: ошибка разбора", exc_info=True)


class YxcClient:
    proto = "yxc"

    def __init__(self, host: str, port: int = YXC_PORT, timeout: float = HTTP_TIMEOUT):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.state = YamahaState(proto="yxc")
        self._lock = threading.RLock()
        self._features: Optional[dict] = None
        self._last_use = 0.0
        self.online = False
        # UDP-события (X-AppPort): ресивер сам сообщает об изменениях, опрос становится редким
        self.event_port = 0                  # >0 — слушатель запущен, порт передаём в заголовке
        self._events: Optional["_YxcEvents"] = None
        self._ev_seen = False                # хоть одно событие уже приходило (UDP до нас доходит)
        self._ev_dirty = True                # что-то изменилось — нужен полный getStatus
        self.play_dirty = True               # изменился «Сейчас играет»
        self._signal_t = 0.0
        self._signal_fail = 0
        self._status_t = 0.0
        self.bass_ext = False                # extra_bass на этом ресивере называется bass_extension
        self._extra_t = 0.0

    # ---- низкий уровень ----
    def call(self, path: str, **params) -> dict:
        q = urllib.parse.urlencode({k: (str(v).lower() if isinstance(v, bool) else v)
                                    for k, v in params.items() if v is not None})
        url = f"http://{self.host}:{self.port}/YamahaExtendedControl/v1/{path}" + (("?" + q) if q else "")
        self._last_use = time.time()
        try:
            raw = _http(url, timeout=self.timeout, event_port=self.event_port)
        except urllib.error.HTTPError as e:
            # ресивер ответил (например 404 на неизвестный метод) — он в сети, просто команды нет
            self.online = True
            raise YamahaError(f"{path}: HTTP {e.code}") from e
        except (urllib.error.URLError, OSError, ConnectionError) as e:
            self.online = False
            raise YamahaError(f"нет связи с {self.host}:{self.port}: {e}") from e
        self.online = True
        try:
            d = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError as e:
            raise YamahaError(f"{path}: ответ не JSON") from e
        rc = d.get("response_code", 0)
        if rc != 0:
            raise YamahaError(f"{path}: response_code={rc}")
        return d

    def connect(self) -> None:
        if not self.online:
            self.call("system/getDeviceInfo")

    def close(self) -> None:
        self.online = False
        self.stop_events()

    # ---- UDP-события ----
    def start_events(self, port: int = 41100) -> bool:
        """Слушать UDP-события ресивера. Вернёт False, если порт занят (тогда работает обычный опрос)."""
        if self._events and self._events.is_alive():
            return True
        ev = _YxcEvents(self, port)
        if not ev.bind():
            return False
        self._events = ev
        ev.start()
        self.event_port = ev.port
        return True

    def stop_events(self) -> None:
        ev, self._events = self._events, None
        self.event_port = 0
        self._ev_seen = False
        if ev:
            ev.stop()

    def on_event(self, d: dict) -> None:
        """Разбор события: быстрые поля применяем сразу, остальное — пометка «нужно перечитать»."""
        self._ev_seen = True
        bodies = [b for b in d.values() if isinstance(b, dict)]
        if not (bodies and all(set(b) <= {"play_time", "total_time"} for b in bodies)):
            _fire_change(self)
        for zone, body in d.items():
            if not isinstance(body, dict):
                continue
            if zone in ("netusb", "cd", "tuner"):
                if (body.get("play_info_updated") or body.get("play_time") is not None
                        or body.get("preset_info_updated") or body.get("play_queue_updated")
                        or body.get("list_info_updated")):
                    self.play_dirty = True
                    self._ev_dirty = True
                continue
            if zone != "main" and not zone.startswith("zone"):
                continue
            if "power" in body:
                self._upd(zone, power=body.get("power") == "on")
            if "volume" in body:
                self._upd(zone, volume=body.get("volume"))
            if "mute" in body:
                self._upd(zone, mute=_b(body.get("mute")))
            if "input" in body:
                self._upd(zone, input=body.get("input"))
                self.play_dirty = True
                self._ev_dirty = True
            if any(k.endswith("_updated") and body.get(k) for k in body):
                self._ev_dirty = True
            if zone == "main" and ("sound_program" in body or "sleep" in body
                                   or "status_updated" in body):
                self._ev_dirty = True

    def _events_ok(self) -> bool:
        """Можно ли не опрашивать getStatus: события идут, ничего не менялось, и состояние не старше 30 с."""
        return bool(self._ev_seen and not self._ev_dirty and self._status_t
                    and time.time() - self._status_t < 30.0)

    # ---- возможности ----
    def features(self) -> dict:
        if self._features is None:
            try:
                self._features = self.call("system/getFeatures")
            except YamahaError as e:
                log.debug("getFeatures: %s", e)
                self._features = {}
        return self._features

    def zone_ids(self) -> List[str]:
        zs = [z.get("id") for z in (self.features().get("zone") or []) if z.get("id")]
        return zs or ["main"]

    def _zone_feat(self, zone: str) -> dict:
        return next((z for z in (self.features().get("zone") or []) if z.get("id") == zone), {})

    def vol_range(self, zone: str = "main") -> Tuple[int, int, int]:
        for r in self._zone_feat(zone).get("range_step") or []:
            if r.get("id") == "volume":
                return int(r.get("min", 0)), int(r.get("max", 100)), int(r.get("step", 1) or 1)
        return 0, 100, 1

    def rng(self, rid: str, default: Tuple[int, int, int], zone: str = "main") -> Tuple[int, int, int]:
        """Диапазон параметра (subwoofer_volume, dialogue_level, equalizer, tone_control…) из getFeatures."""
        for r in self._zone_feat(zone).get("range_step") or []:
            if r.get("id") == rid:
                try:
                    return int(r.get("min")), int(r.get("max")), int(r.get("step", 1) or 1)
                except (TypeError, ValueError):
                    break
        return default

    def caps(self) -> List[str]:
        """Что умеет ресивер (для скрытия лишних кнопок): ключи вида 'scene', 'clear_voice', 'presets'…"""
        zf = self._zone_feat("main")
        fl = set(zf.get("func_list") or [])
        out = set()
        for k in ("direct", "pure_direct", "enhancer", "extra_bass", "clear_voice", "dialogue_level",
                  "dialogue_lift", "equalizer", "tone_control", "subwoofer_volume", "sleep", "surround_ai",
                  "adaptive_drc", "bass_extension", "balance", "link_control", "link_audio_delay"):
            if k in fl or any(r.get("id") == k for r in zf.get("range_step") or []):
                out.add(k)
        if int(zf.get("scene_num") or 0) > 0:
            out.add("scene")
        sysf = self.features().get("system") or {}
        if sysf.get("func_list") is not None or zf:
            out.update(("presets", "queue", "signal"))
        if any((i.get("id") or "").lower() == "tuner" for i in sysf.get("input_list") or []) or self.features().get("tuner"):
            out.add("tuner")
        if (sysf.get("func_list") and "distribution" in " ".join(sysf.get("func_list") or [])) or self.features().get("distribution"):
            out.add("dist")
        return sorted(out)

    def input_kind(self, input_id: Optional[str]) -> str:
        """netusb | cd | tuner | none — какой раздел API отдаёт «Сейчас играет»."""
        iid = (input_id or "").lower()
        for i in self.features().get("system", {}).get("input_list") or []:
            if (i.get("id") or "").lower() == iid and i.get("play_info_type"):
                return str(i["play_info_type"])
        if iid in _NETUSB_INPUTS:
            return "netusb"
        if iid == "cd":
            return "cd"
        if iid in ("tuner", "fm", "am", "dab"):
            return "tuner"
        return "none"

    # ---- состояние ----
    def status(self) -> YamahaState:
        st = self.state
        if self._events_ok():
            return st                          # события работают и ничего не менялось — сеть не трогаем
        try:
            self._ev_dirty = False             # сбрасываем до запроса: событие во время запроса не потеряется
            if not st.model:
                di = self.call("system/getDeviceInfo")
                st.model = di.get("model_name", "") or st.model
                st.device_id = di.get("device_id", "") or st.device_id
                st.api_version = str(di.get("api_version", "") or "")
            feats = self.features()
            if not st.inputs:
                names = {}
                try:
                    for i in self.call("system/getNameText", id="main").get("input_list") or []:
                        names[i.get("id")] = i.get("text")
                except YamahaError:
                    pass
                zin = self._zone_feat("main").get("input_list") or [
                    i.get("id") for i in (feats.get("system", {}).get("input_list") or [])]
                st.inputs = [{"id": i, "text": names.get(i) or i} for i in zin if i]
            if not st.programs:
                st.programs = list(self._zone_feat("main").get("sound_program_list") or [])
            # сцены: число берём из getFeatures (zone.scene_num); если ресивер не сообщил — сцен нет
            if not st.scenes:
                try:
                    n = int(self._zone_feat("main").get("scene_num") or 0)
                except (TypeError, ValueError):
                    n = 0
                st.scenes = [{"num": i, "name": f"Scene {i}"} for i in range(1, n + 1)]
            if st.caps is None:
                st.caps = self.caps()
            for zone in self.zone_ids():
                d = self.call(f"{zone}/getStatus")
                if zone == "main":
                    st.power = d.get("power") == "on"
                    st.volume = d.get("volume")
                    st.vol_max = d.get("max_volume") or self.vol_range()[1]
                    st.vol_db = self._db(d.get("actual_volume"))
                    st.mute = _b(d.get("mute"))
                    st.input = d.get("input")
                    st.sound_program = d.get("sound_program")
                    st.sleep = d.get("sleep")
                    st.direct = _b(d.get("direct"))
                    st.pure_direct = _b(d.get("pure_direct"))
                    st.enhancer = _b(d.get("enhancer"))
                    if "extra_bass" in d:
                        st.extra_bass = _b(d.get("extra_bass"))
                        self.bass_ext = False
                    elif "bass_extension" in d:                       # у части моделей функция называется так
                        st.extra_bass = _b(d.get("bass_extension"))
                        self.bass_ext = True
                    st.clear_voice = _b(d.get("clear_voice"))
                    st.dialogue_lvl = d.get("dialogue_lvl")
                    st.subwoofer_volume = d.get("subwoofer_volume")
                    st.surround_decoder = d.get("surround_decoder_type") or d.get("decoder_mode")
                    tc = d.get("tone_control") or {}
                    st.bass, st.treble = tc.get("bass"), tc.get("treble")
                    eq = d.get("equalizer") or {}
                    st.eq_low = eq.get("low")
                    st.eq_mid = eq.get("mid")
                    st.eq_high = eq.get("high")
                else:
                    zn = re.sub(r"\D", "", zone) or zone
                    st.zones[zn] = {
                        "id": zone, "power": d.get("power") == "on", "volume": d.get("volume"),
                        "vol_max": d.get("max_volume"), "mute": _b(d.get("mute")), "input": d.get("input"),
                    }
            self._read_signal()
            self._read_network_standby()
            st.last_update = self._status_t = time.time()
        except YamahaError:
            raise
        return st

    def set_network_standby(self, on: bool) -> None:
        """Network Standby (ресивер в ожидании остаётся доступен по сети — иначе его не включить удалённо)."""
        try:
            self.call("system/setNetworkStandby", standby="on" if on else "off")
        except YamahaError as e:
            if "HTTP" not in str(e) and "response_code=4" not in str(e):
                raise
            self.call("system/setNetworkStandby", standby=on)
        self.state.net_standby = on

    def _read_network_standby(self) -> None:
        if time.time() - self._extra_t < 60.0:
            return
        self._extra_t = time.time()
        try:
            v = self.call("system/getNetworkStandby").get("network_standby")
        except YamahaError:
            return
        if v is not None:
            self.state.net_standby = str(v).lower() in ("on", "true", "1", "auto")

    def _read_signal(self) -> None:
        """getSignalInfo — не чаще раза в 15 с; два подряд отказа → метод считаем неподдерживаемым."""
        st = self.state
        if self._signal_fail >= 2 or st.power is False or time.time() - self._signal_t < 15.0:
            return
        self._signal_t = time.time()
        try:
            si = self.call("main/getSignalInfo")
        except YamahaError:
            self._signal_fail += 1
            return
        self._signal_fail = 0
        audio = si.get("audio") or {}
        st.signal_format = audio.get("format") or si.get("format")
        st.signal_bitrate = audio.get("bit_rate") or audio.get("bitrate") or si.get("bit_rate")
        fs = audio.get("fs")
        st.signal_fs = str(fs) if fs not in (None, "", 0) else None
        ch = audio.get("channels") or audio.get("channel")
        st.signal_channels = str(ch) if ch is not None else None

    @staticmethod
    def _db(actual) -> Optional[float]:
        try:
            return float(actual["value"])
        except (TypeError, KeyError, ValueError):
            return None

    # ---- команды ----
    def set_power(self, on: bool, zone: str = "main") -> None:
        self.call(f"{zone}/setPower", power="on" if on else "standby")
        self._upd(zone, power=on)

    def set_volume(self, level: int, zone: str = "main") -> None:
        lo, hi, _ = self.vol_range(zone)
        level = max(lo, min(hi, int(level)))
        self.call(f"{zone}/setVolume", volume=level)
        self._upd(zone, volume=level)

    def vol_step(self, up: bool, zone: str = "main", step: int = 1) -> None:
        self.call(f"{zone}/setVolume", volume="up" if up else "down", step=step)
        cur = self._cur(zone, "volume")
        if cur is not None:
            lo, hi, _ = self.vol_range(zone)
            self._upd(zone, volume=max(lo, min(hi, cur + (step if up else -step))))

    def set_mute(self, on: bool, zone: str = "main") -> None:
        self.call(f"{zone}/setMute", enable=on)
        self._upd(zone, mute=on)

    def set_input(self, input_id: str, zone: str = "main") -> None:
        self.call(f"{zone}/setInput", input=input_id)
        self._upd(zone, input=input_id)

    def playback(self, action: str) -> None:
        """play | pause | stop | next | prev | toggle — по текущему входу."""
        kind = self.input_kind(self.state.input)
        m = {"play": "play", "pause": "pause", "stop": "stop", "next": "next", "prev": "previous",
             "toggle": "play_pause"}[action]
        if kind == "cd":
            self.call("cd/setPlayback", playback=m if m != "previous" else "previous")
        else:
            self.call("netusb/setPlayback", playback=m)

    def set_scene(self, num: int, zone: str = "main") -> None:
        # по спецификации YXC метод называется recallScene; setScene оставлен запасным вариантом
        n = int(num)
        mx = len(self.state.scenes or [])
        if mx and not 1 <= n <= mx:
            raise YamahaError(f"сцена {n}: у ресивера сцен {mx}")
        try:
            self.call(f"{zone}/recallScene", num=n)
        except YamahaError as e:
            if "response_code" in str(e):
                raise                      # метод есть, но ресивер отказал — запасной не нужен
            self.call(f"{zone}/setScene", num=n)
        self._ev_dirty = True
        if zone == "main":
            self.state.scene = n

    def set_clear_voice(self, on: bool, zone: str = "main") -> None:
        self.call(f"{zone}/setClearVoice", enable=on)
        if zone == "main":
            self.state.clear_voice = on

    def set_dialogue_level(self, level: int, zone: str = "main") -> None:
        self.call(f"{zone}/setDialogueLevel", value=int(level))
        if zone == "main":
            self.state.dialogue_lvl = int(level)

    def set_equalizer(self, low: Optional[int] = None, mid: Optional[int] = None,
                      high: Optional[int] = None, zone: str = "main") -> None:
        params = {"mode": "manual"}
        if low is not None:
            params["low"] = int(low)
        if mid is not None:
            params["mid"] = int(mid)
        if high is not None:
            params["high"] = int(high)
        self.call(f"{zone}/setEqualizer", **params)
        if zone == "main":
            if low is not None:
                self.state.eq_low = int(low)
            if mid is not None:
                self.state.eq_mid = int(mid)
            if high is not None:
                self.state.eq_high = int(high)

    def set_subwoofer_volume(self, level: int, zone: str = "main") -> None:
        self.call(f"{zone}/setSubwooferVolume", volume=int(level))
        if zone == "main":
            self.state.subwoofer_volume = int(level)

    def recall_preset(self, num: int, kind: str = "netusb", band: str = "common") -> None:
        """kind: netusb | tuner (у тюнера band: common | fm | am | dab)"""
        if kind == "tuner":
            self.call("tuner/recallPreset", zone="main", band=band, num=int(num))
        else:
            self.call("netusb/recallPreset", zone="main", num=int(num))
        self.play_dirty = True

    def store_preset(self, num: int, kind: str = "netusb", band: str = "common") -> None:
        if kind == "tuner":
            self.call("tuner/storePreset", band=band, num=int(num))
        else:
            self.call("netusb/storePreset", num=int(num))

    def get_presets(self, kind: str = "netusb", band: str = "common") -> dict:
        if kind == "tuner":
            return self.call("tuner/getPresetInfo", band=band)
        return self.call("netusb/getPresetInfo")

    def get_play_queue(self) -> dict:
        return self.call("netusb/getPlayQueue")

    def manage_play_queue(self, action: str, index: int = 0) -> dict:
        """action: play | remove | clear  (и др. поддерживаемые устройством)."""
        return self.call("netusb/managePlayQueue", type=action, index=int(index))

    def clear_play_queue(self) -> dict:
        return self.call("netusb/clearPlayQueue")

    def get_distribution_info(self) -> dict:
        return self.call("dist/getDistributionInfo")

    def start_distribution(self, num: int = 0) -> dict:
        """Работает только после настройки группы (setServerInfo / setClientInfo) — отдельно ничего не делает."""
        return self.call("dist/startDistribution", num=int(num))

    def stop_distribution(self) -> dict:
        return self.call("dist/stopDistribution")

    def set_tuner_freq(self, band: str, freq: int) -> None:
        """band: fm | am | dab; freq in kHz (FM) or Hz (AM) as device expects."""
        self.call("tuner/setFreq", band=band, numbering="direct", frequency=int(freq))

    def set_tuner_band(self, band: str) -> None:
        self.call("tuner/setBand", band=band)

    def zone_set(self, zone: str, what: str, value) -> None:
        self.call(f"{zone}/{what}", **value)

    def play_info(self) -> dict:
        kind = self.input_kind(self.state.input)
        if kind == "cd":
            return self.call("cd/getPlayInfo")
        if kind == "tuner":
            return self.call("tuner/getPlayInfo")
        return self.call("netusb/getPlayInfo")

    def _cur(self, zone: str, key: str):
        if zone == "main":
            return getattr(self.state, key, None)
        zn = re.sub(r"\D", "", zone) or zone
        return (self.state.zones.get(zn) or {}).get(key)

    def _upd(self, zone: str, **kv) -> None:
        if zone == "main":
            for k, v in kv.items():
                setattr(self.state, k, v)
        else:
            zn = re.sub(r"\D", "", zone) or zone
            self.state.zones.setdefault(zn, {"id": zone}).update(kv)


# ---------------------------------------------------------------------------
# Старый XML-протокол (YamahaRemoteControl)
# ---------------------------------------------------------------------------

_XML_ZONE = {"main": "Main_Zone", "zone2": "Zone_2", "zone3": "Zone_3", "zone4": "Zone_4"}
_XML_ZONE_REV = {v: k for k, v in _XML_ZONE.items()}

# функции из UnitDesc.xml (Func / Func_Ex) → ключи возможностей для страницы
_XML_CAP_MAP = {
    "Straight": "straight", "Enhancer": "enhancer", "Pure_Direct": "pure_direct", "Adaptive_DRC": "adaptive_drc",
    "Dialogue_Lift": "dialogue_lift", "Sleep": "sleep", "Program": "sound_program", "Tone": "tone",
    "Scene": "scene", "Party_Mode": "party", "Net_Standby": "net_standby",
}


def _sleep_snap(minutes) -> int:
    """Yamaha принимает только 0 / 30 / 60 / 90 / 120 минут (YXC setSleep и XML Sleep: Off / 30 min …); прочее
    ресивер отвергает (YXC response_code 3). Округляем вверх до ближайшего допустимого: 15 → 30, 100 → 120."""
    try:
        m = int(float(minutes or 0))
    except (TypeError, ValueError):
        m = 0
    if m <= 0:
        return 0
    return min(120, -(-m // 30) * 30)


def _onoff(t: Optional[str]) -> Optional[bool]:
    return None if t is None else t.strip().lower() in ("on", "1", "true")


class XmlClient:
    proto = "xml"

    _INPUT_FALLBACK = ["TUNER", "SERVER", "NET RADIO", "USB", "HDMI1", "HDMI2", "HDMI3", "HDMI4", "HDMI5",
                       "HDMI6", "AV1", "AV2", "AV3", "AV4", "AUDIO1", "AUDIO2", "PHONO", "Spotify", "AirPlay"]

    def __init__(self, host: str, port: int = YXC_PORT, timeout: float = HTTP_TIMEOUT):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.state = YamahaState(proto="xml", vol_max=XML_VOL_MAX)
        self._lock = threading.RLock()
        self._last_use = 0.0
        self.online = False
        # описание ресивера (UnitDesc.xml) — читаем один раз
        self._desc_done = False
        self.zone_keys: List[str] = ["main"]
        self.caps: Optional[set] = None                  # None — описание не прочитано, показываем всё
        self.src_browse: set = set()                     # источники со списком (SERVER, USB, NET_RADIO…)
        self.vol_lo, self.vol_hi, self.vol_res = -805, 160, 5      # дБ×10 (Exp=1)
        self._extra_t = 0.0
        self._zone_t = 0.0

    # ---- низкий уровень ----
    def xml(self, cmd: str, inner: str) -> ET.Element:
        body = f'<?xml version="1.0" encoding="utf-8"?><YAMAHA_AV cmd="{cmd}">{inner}</YAMAHA_AV>'
        url = f"http://{self.host}:{self.port}{XML_CTRL}"
        self._last_use = time.time()
        try:
            raw = _http(url, data=body.encode("utf-8"), headers={"Content-Type": "text/xml"}, timeout=self.timeout)
        except (urllib.error.URLError, OSError, ConnectionError) as e:
            self.online = False
            raise YamahaError(f"нет связи с {self.host}:{self.port}: {e}") from e
        self.online = True
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as e:
            raise YamahaError("ответ не XML") from e
        rc = root.get("RC")
        if rc not in (None, "0"):
            raise YamahaError(f"XML RC={rc}")
        return root

    @staticmethod
    def _txt(root: ET.Element, path: str) -> Optional[str]:
        e = root.find(".//" + path)
        return (e.text or "").strip() if e is not None and e.text is not None else None

    @staticmethod
    def _zt(zone: str) -> str:
        return _XML_ZONE.get(zone, "Main_Zone")

    def connect(self) -> None:
        if not self.online:
            self.xml("GET", "<Main_Zone><Basic_Status>GetParam</Basic_Status></Main_Zone>")

    def close(self) -> None:
        self.online = False

    # ---- описание ресивера (UnitDesc.xml) ----
    @property
    def vol_max(self) -> int:
        return max(1, (self.vol_hi - self.vol_lo) // self.vol_res)

    def _load_desc(self) -> None:
        """Зоны, функции и диапазон громкости из /YamahaRemoteControl/UnitDesc.xml (как делает приложение Yamaha).
        Не получилось — зоны определяем пробой, функции считаем неизвестными."""
        if self._desc_done:
            return
        self._desc_done = True
        zones: Dict[str, set] = {}
        sysf: set = set()
        try:
            root = ET.fromstring(_http(f"http://{self.host}:{self.port}{XML_DESC}", timeout=self.timeout))
        except Exception as e:                           # noqa: BLE001
            log.debug("UnitDesc.xml %s: %s", self.host, e)
            root = None
        if root is not None:
            def funcs(m: ET.Element) -> set:
                out = set()
                for e in m.iter("Menu"):
                    for a in ("Func", "Func_Ex"):
                        if e.get(a):
                            out.add(e.get(a))
                return out
            for m in root.iter("Menu"):
                tag = m.get("YNC_Tag") or ""
                fn = m.get("Func")
                if fn == "Subunit" and tag in _XML_ZONE_REV:
                    z = _XML_ZONE_REV[tag]
                    zones[z] = funcs(m)
                    if z == "main":
                        lv = next((e for e in m.iter("Menu") if e.get("Func") == "Vol_Lvl"), None)
                        rg = lv.find(".//Range") if lv is not None else None
                        if rg is not None and rg.text:
                            try:
                                lo, hi, st = (int(x) for x in rg.text.split(",")[:3])
                                if hi > lo and st > 0:
                                    self.vol_lo, self.vol_hi, self.vol_res = lo, hi, st
                            except ValueError:
                                pass
                        prog = next((e for e in m.iter("Menu") if e.get("Func_Ex") == "Program"), None)
                        if prog is not None:
                            names = [d.text.strip() for d in prog.iter("Direct") if d.text and d.text.strip()]
                            seen: List[str] = []
                            for n in names:
                                if n not in seen:
                                    seen.append(n)
                            self.state.programs = seen
                elif fn == "Unit" and tag == "System":
                    sysf = funcs(m)
                elif fn == "Source_Device" and any(e.get("Func") == "List_Browse" for e in m.iter("Menu")):
                    self.src_browse.add(re.sub(r"[^A-Za-z0-9_]", "_", tag))
        if "main" in zones:
            self.zone_keys = [z for z in ("main", "zone2", "zone3", "zone4") if z in zones]
            allf = zones["main"] | sysf
            self.caps = {_XML_CAP_MAP[f] for f in allf if f in _XML_CAP_MAP}
            self.state.vol_max = self.vol_max
        else:
            ks = ["main"]
            for z in ("zone2", "zone3", "zone4"):
                try:
                    self.xml("GET", f"<{_XML_ZONE[z]}><Basic_Status>GetParam</Basic_Status></{_XML_ZONE[z]}>")
                    ks.append(z)
                except YamahaError:
                    pass
            self.zone_keys = ks
        self.state.caps = None if self.caps is None else sorted(self.caps | ({"browse"} if self.src_browse else set()))
        log.info("Yamaha XML %s: зоны %s, громкость %s…%s шаг %s, функции: %s", self.host, self.zone_keys,
                 self.vol_lo / 10, self.vol_hi / 10, self.vol_res / 10, self.state.caps)

    # ---- громкость: «шаги» 0…vol_max, как у YXC ----
    def _vol_from(self, r: ET.Element) -> Tuple[Optional[float], Optional[int]]:
        val = self._txt(r, "Volume/Lvl/Val")
        exp = self._txt(r, "Volume/Lvl/Exp") or "1"
        if val is None:
            return None, None
        try:
            db = int(val) / (10 ** int(exp))
            return db, max(0, int(round((db * 10 - self.vol_lo) / self.vol_res)))
        except ValueError:
            return None, None

    def _basic(self, zone: str) -> ET.Element:
        t = self._zt(zone)
        return self.xml("GET", f"<{t}><Basic_Status>GetParam</Basic_Status></{t}>")

    # ---- состояние ----
    def status(self) -> YamahaState:
        st = self.state
        self._load_desc()
        r = self._basic("main")
        st.power = _onoff(self._txt(r, "Power_Control/Power"))
        st.vol_db, st.volume = self._vol_from(r)
        st.vol_max = self.vol_max
        st.mute = _onoff(self._txt(r, "Volume/Mute"))
        st.input = self._txt(r, "Input/Input_Sel")
        st.sound_program = self._txt(r, "Surround/Program_Sel/Current/Sound_Program")
        st.straight = _onoff(self._txt(r, "Surround/Program_Sel/Current/Straight"))
        st.enhancer = _onoff(self._txt(r, "Surround/Program_Sel/Current/Enhancer"))
        st.pure_direct = _onoff(self._txt(r, "Sound_Video/Pure_Direct/Mode"))
        st.adaptive_drc = self._txt(r, "Sound_Video/Adaptive_DRC")
        for key, tag in (("bass", "Bass"), ("treble", "Treble")):
            v = self._txt(r, f"Sound_Video/Tone/{tag}/Val")
            e = self._txt(r, f"Sound_Video/Tone/{tag}/Exp") or "1"
            try:
                setattr(st, key, None if v is None else round(int(v) / (10 ** int(e)), 1))
            except ValueError:
                pass
        dl = self._txt(r, "Sound_Video/Dialogue_Adjust/Dialogue_Lift")
        try:
            st.dialogue_lift = None if dl is None else int(dl)
        except ValueError:
            st.dialogue_lift = None
        sl = self._txt(r, "Power_Control/Sleep")
        st.sleep = None if sl is None else (0 if sl.lower() == "off" else int(re.sub(r"\D", "", sl) or 0))
        if not st.model:
            try:
                c = self.xml("GET", "<System><Config>GetParam</Config></System>")
                st.model = self._txt(c, "Model_Name") or ""
                st.device_id = self._txt(c, "System_ID") or ""
            except YamahaError:
                pass
        if not st.inputs:
            names = self._input_names() or self._INPUT_FALLBACK
            st.inputs = [{"id": n, "text": n} for n in names]
        if not st.scenes and (self.caps is None or "scene" in self.caps):
            st.scenes = self._scene_list()
        for z in self.zone_keys:
            if z == "main" or (st.zones.get(re.sub(r"\D", "", z)) and time.time() - self._zone_t < 8.0):
                continue
            try:
                rz = self._basic(z)
            except YamahaError:
                continue
            zdb, zv = self._vol_from(rz)
            zn = re.sub(r"\D", "", z) or z
            st.zones[zn] = {"id": z, "power": _onoff(self._txt(rz, "Power_Control/Power")), "volume": zv,
                            "vol_max": self.vol_max, "mute": _onoff(self._txt(rz, "Volume/Mute")),
                            "input": self._txt(rz, "Input/Input_Sel")}
        if len(self.zone_keys) > 1 and time.time() - self._zone_t >= 8.0:
            self._zone_t = time.time()
        self._read_extra()
        st.last_update = time.time()
        return st

    def _read_extra(self) -> None:
        """Party Mode и Network Standby — системные, меняются редко: читаем не чаще раза в 30 с."""
        st = self.state
        if time.time() - self._extra_t < 30.0:
            return
        self._extra_t = time.time()
        if self.caps is None or "party" in self.caps:
            try:
                st.party = _onoff(self._txt(self.xml("GET", "<System><Party_Mode><Mode>GetParam</Mode></Party_Mode></System>"),
                                            "Party_Mode/Mode"))
            except YamahaError:
                pass
        if self.caps is None or "net_standby" in self.caps:
            try:
                st.net_standby = _onoff(self._txt(self.xml(
                    "GET", "<System><Misc><Network><Network_Standby>GetParam</Network_Standby></Network></Misc></System>"),
                    "Network_Standby"))
            except YamahaError:
                pass

    def _scene_list(self) -> List[dict]:
        """Сцены из <Scene><Scene_Sel_Item> (как список входов); не отвечает — пусто (страница покажет 1–4)."""
        try:
            r = self.xml("GET", "<Main_Zone><Scene><Scene_Sel_Item>GetParam</Scene_Sel_Item></Scene></Main_Zone>")
        except YamahaError:
            return []
        out: List[dict] = []
        for e in r.iter():
            if e.tag == "Param" and e.text and e.text.strip():
                m = re.search(r"(\d+)\s*$", e.text.strip())
                if m and not any(x["num"] == int(m.group(1)) for x in out):
                    out.append({"num": int(m.group(1)), "name": e.text.strip()})
        return out

    def _input_names(self) -> List[str]:
        try:
            r = self.xml("GET", "<Main_Zone><Input><Input_Sel_Item>GetParam</Input_Sel_Item></Input></Main_Zone>")
        except YamahaError:
            return []
        out = []
        for e in r.iter():
            if e.tag == "Param" and e.text and e.text.strip() and e.text.strip() not in out:
                out.append(e.text.strip())
        return out

    # ---- команды ----
    def _put(self, inner: str, zone: str = "main") -> None:
        t = self._zt(zone)
        self.xml("PUT", f"<{t}>{inner}</{t}>")

    def _sys_put(self, inner: str) -> None:
        self.xml("PUT", f"<System>{inner}</System>")

    def _cur(self, zone: str, key: str):
        if zone == "main":
            return getattr(self.state, key, None)
        return (self.state.zones.get(re.sub(r"\D", "", zone) or zone) or {}).get(key)

    def _upd(self, zone: str, **kv) -> None:
        if zone == "main":
            for k, v in kv.items():
                setattr(self.state, k, v)
        else:
            self.state.zones.setdefault(re.sub(r"\D", "", zone) or zone, {"id": zone}).update(kv)

    def set_power(self, on: bool, zone: str = "main") -> None:
        self._put(f"<Power_Control><Power>{'On' if on else 'Standby'}</Power></Power_Control>", zone)
        self._upd(zone, power=on)

    def set_volume(self, level: int, zone: str = "main") -> None:
        level = max(0, min(self.vol_max, int(level)))
        val = self.vol_lo + level * self.vol_res           # дБ×10
        self._put(f"<Volume><Lvl><Val>{val}</Val><Exp>1</Exp><Unit>dB</Unit></Lvl></Volume>", zone)
        self._upd(zone, volume=level)

    def vol_step(self, up: bool, zone: str = "main", step: int = 1) -> None:
        cur = self._cur(zone, "volume")
        if cur is None:
            self.status()
            cur = self._cur(zone, "volume") or 0
        self.set_volume(cur + (step if up else -step), zone)

    def set_mute(self, on: bool, zone: str = "main") -> None:
        self._put(f"<Volume><Mute>{'On' if on else 'Off'}</Mute></Volume>", zone)
        self._upd(zone, mute=on)

    def set_input(self, input_id: str, zone: str = "main") -> None:
        self._put(f"<Input><Input_Sel>{input_id}</Input_Sel></Input>", zone)
        self._upd(zone, input=input_id)

    # звук (главная зона)
    def set_sound_program(self, prog: str) -> None:
        self._put(f"<Surround><Program_Sel><Current><Sound_Program>{prog}</Sound_Program></Current></Program_Sel></Surround>")
        self.state.sound_program = prog

    def set_surround_flag(self, tag: str, on: bool) -> None:
        """tag: Straight | Enhancer"""
        self._put(f"<Surround><Program_Sel><Current><{tag}>{'On' if on else 'Off'}</{tag}></Current></Program_Sel></Surround>")
        setattr(self.state, tag.lower(), on)

    def set_pure_direct(self, on: bool) -> None:
        self._put(f"<Sound_Video><Pure_Direct><Mode>{'On' if on else 'Off'}</Mode></Pure_Direct></Sound_Video>")
        self.state.pure_direct = on

    def set_adaptive_drc(self, mode: str) -> None:
        mode = "Auto" if mode.strip().lower() in ("auto", "on", "1") else "Off"
        self._put(f"<Sound_Video><Adaptive_DRC>{mode}</Adaptive_DRC></Sound_Video>")
        self.state.adaptive_drc = mode

    def set_tone(self, tag: str, level: int, zone: str = "main") -> None:
        """tag: Bass | Treble; level — дБ (шаг 0.5 дБ внутри ресивера: Val = дБ×10)."""
        val = int(round(float(level) * 10 / 5) * 5)         # шаг 0.5 дБ
        self._put(f"<Sound_Video><Tone><{tag}><Val>{val}</Val><Exp>1</Exp><Unit>dB</Unit></{tag}></Tone></Sound_Video>", zone)
        self._upd(zone, **{tag.lower(): val / 10})

    def set_dialogue_lift(self, n: int) -> None:
        self._put(f"<Sound_Video><Dialogue_Adjust><Dialogue_Lift>{int(n)}</Dialogue_Lift></Dialogue_Adjust></Sound_Video>")
        self.state.dialogue_lift = int(n)

    def set_sleep(self, minutes: int, zone: str = "main") -> None:
        m = _sleep_snap(minutes)
        v = "Off" if m <= 0 else f"{m} min"
        self._put(f"<Power_Control><Sleep>{v}</Sleep></Power_Control>", zone)
        self.state.sleep = m

    def set_scene(self, num: int, zone: str = "main") -> None:
        self._put(f"<Scene><Scene_Sel>Scene {int(num)}</Scene_Sel></Scene>", zone)
        self.state.scene = int(num)

    def set_party(self, on: bool) -> None:
        self._sys_put(f"<Party_Mode><Mode>{'On' if on else 'Off'}</Mode></Party_Mode>")
        self.state.party = on

    def set_net_standby(self, on: bool) -> None:
        self._sys_put(f"<Misc><Network><Network_Standby>{'On' if on else 'Off'}</Network_Standby></Network></Misc>")
        self.state.net_standby = on

    # транспорт
    def _src_tag(self) -> str:
        return re.sub(r"[^A-Za-z0-9_]", "_", (self.state.input or "SERVER").strip()) or "SERVER"

    def playback(self, action: str) -> None:
        if action == "toggle":
            action = "pause" if self.state.playing == "play" else "play"
        word = {"play": "Play", "pause": "Pause", "stop": "Stop", "next": "Skip Fwd", "prev": "Skip Rev"}[action]
        tag = self._src_tag()
        self.xml("PUT", f"<{tag}><Play_Control><Playback>{word}</Playback></Play_Control></{tag}>")

    def play_info(self) -> dict:
        tag = self._src_tag()
        r = self.xml("GET", f"<{tag}><Play_Info>GetParam</Play_Info></{tag}>")
        pb = (self._txt(r, "Playback_Info") or "").lower()
        return {
            "playback": {"play": "play", "pause": "pause", "stop": "stop"}.get(pb, ""),
            "track": self._txt(r, "Meta_Info/Song") or self._txt(r, "Meta_Info/Track") or "",
            "artist": self._txt(r, "Meta_Info/Artist") or "",
            "album": self._txt(r, "Meta_Info/Album") or "",
            "input": self.state.input,
        }

    # ---- список источника (List_Info / List_Control) ----
    def list_info(self, tag: Optional[str] = None) -> dict:
        """{'status','layer','name','lines':[{'text','attr'}],'cur','max'} — 8 строк текущей страницы."""
        tag = tag or self._src_tag()
        r = self.xml("GET", f"<{tag}><List_Info>GetParam</List_Info></{tag}>")
        lines: List[dict] = []
        cl = r.find(".//Current_List")
        if cl is not None:
            for e in sorted((x for x in cl if x.tag.startswith("Line_")),
                            key=lambda x: int(re.sub(r"\D", "", x.tag) or 0)):
                t = e.find("Txt")
                a = e.find("Attribute")
                lines.append({"text": ((t.text if t is not None else e.text) or "").strip(),
                              "attr": ((a.text if a is not None else "") or "").strip()})

        def num(path: str) -> int:
            try:
                return int(self._txt(r, path) or 0)
            except ValueError:
                return 0
        return {"status": self._txt(r, "Menu_Status") or "", "layer": num("Menu_Layer"),
                "name": self._txt(r, "Menu_Name") or "", "lines": lines,
                "cur": num("Current_Line"), "max": num("Max_Line")}

    def list_ctl(self, inner: str, tag: Optional[str] = None) -> None:
        tag = tag or self._src_tag()
        self.xml("PUT", f"<{tag}><List_Control>{inner}</List_Control></{tag}>")

    def list_wait(self, tag: Optional[str] = None, wait: float = 9.0) -> dict:
        """List_Info, пока Menu_Status не станет Ready (ресивер подгружает список с сервера).

        На части XML-ресиверов список приходит «кусками»: сначала Busy, потом пустой Ready,
        потом уже с строками. Поэтому после первого Ready без строк ждём ещё немного.
        """
        end = time.time() + wait
        last: Optional[Exception] = None
        empty_ready = 0
        while True:
            try:
                d = self.list_info(tag)
                st = (d.get("status") or "").lower()
                if st != "busy":
                    if d.get("lines") or int(d.get("max") or 0) == 0:
                        return d
                    # Ready, но строк ещё нет — даём ресиверу догрузить
                    empty_ready += 1
                    if empty_ready >= 4 or time.time() > end - 1.0:
                        return d
            except YamahaError as e:
                last = e
            if time.time() >= end:
                if last:
                    raise YamahaError(f"список ресивера не загрузился: {last}")
                return {"status": "busy", "layer": 0, "name": "", "lines": [], "cur": 0, "max": 0}
            time.sleep(0.40)


# ---------------------------------------------------------------------------
# Обнаружение
# ---------------------------------------------------------------------------

def detect(host: str, port: int = YXC_PORT, timeout: float = 2.5) -> Optional[ReceiverInfo]:
    """Определить протокол ресивера по адресу: YXC → иначе старый XML → иначе None."""
    try:
        raw = _http(f"http://{host}:{port}/YamahaExtendedControl/v1/system/getDeviceInfo", timeout=timeout)
        d = json.loads(raw.decode("utf-8", errors="replace"))
        if d.get("response_code", 0) == 0 and (d.get("model_name") or d.get("device_id")):
            return ReceiverInfo(host=host, port=port, model=d.get("model_name", ""),
                                identifier=d.get("device_id", ""), proto="yxc", raw=str(d.get("api_version", "")))
    except Exception as e:                          # noqa: BLE001
        log.debug("detect YXC %s: %s", host, e)
    try:
        body = ('<?xml version="1.0" encoding="utf-8"?><YAMAHA_AV cmd="GET"><System><Config>GetParam</Config>'
                "</System></YAMAHA_AV>").encode()
        raw = _http(f"http://{host}:{port}{XML_CTRL}", data=body, headers={"Content-Type": "text/xml"},
                    timeout=timeout)
        root = ET.fromstring(raw)
        if root.get("RC") in (None, "0"):
            m = root.find(".//Model_Name")
            i = root.find(".//System_ID")
            return ReceiverInfo(host=host, port=port, model=(m.text if m is not None and m.text else "") or "Yamaha",
                                identifier=(i.text if i is not None and i.text else "") or "", proto="xml")
    except Exception as e:                          # noqa: BLE001
        log.debug("detect XML %s: %s", host, e)
    return None


def discover(timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
    """SSDP (MediaRenderer) → оставляем устройства производителя Yamaha → уточняем протокол."""
    from .onkyo import _ssdp_search_renderer, _fetch_xml     # общий SSDP/UPnP-код
    found: Dict[str, ReceiverInfo] = {}
    try:
        devs = _ssdp_search_renderer(timeout=timeout)
    except Exception as e:                           # noqa: BLE001
        log.warning("SSDP: %s", e)
        devs = []
    seen_hosts = set()
    for d in devs:
        host = d.get("host") or ""
        if not host or host in seen_hosts:
            continue
        root = _fetch_xml(d.get("location") or "", timeout=2.0)
        if root is None:
            continue
        man = ""
        model = ""
        udn = ""
        for el in root.iter():
            n = el.tag.split("}")[-1]
            if n == "manufacturer" and not man:
                man = (el.text or "").strip()
            elif n == "modelName" and not model:
                model = (el.text or "").strip()
            elif n == "UDN" and not udn:
                udn = (el.text or "").strip()
        if "yamaha" not in man.lower():
            continue
        seen_hosts.add(host)
        info = detect(host, YXC_PORT) or ReceiverInfo(host=host, port=YXC_PORT, proto="")
        info.model = info.model or model
        info.identifier = info.identifier or udn
        info.raw = info.raw or d.get("location", "")
        if info.proto:
            found[info.key()] = info
        else:
            log.info("Yamaha %s найден по SSDP, но ни YXC, ни XML не отвечают", host)
    return list(found.values())


# ---------------------------------------------------------------------------
# Менеджер (тот же интерфейс, что у OnkyoManager)
# ---------------------------------------------------------------------------

class _Abort(Exception):
    pass


class YamahaManager:
    UPNP_PUSH = False        # True — сначала пробовать UPnP-push (AVTransport) вместо меню Music Server
    def __init__(self):
        self._lock = threading.Lock()
        self.receivers: List[ReceiverInfo] = []
        self.active: Optional[ReceiverInfo] = None
        self._client = None
        self.last_discover: float = 0.0
        self.last_error: str = ""
        self.announce_ip: str = ""
        self.state_dir: str = ""
        self._auto_stop = threading.Event()
        self._auto_thread: Optional[threading.Thread] = None
        self._renderer_control: str = ""
        self._upnp_skip_until: float = 0.0
        self._nav_lock = threading.RLock()
        self._nav_busy = False
        self._sync_cv = threading.Lock()
        self._sync_want = None
        self._sync_abort = False
        self._sync_thread: Optional[threading.Thread] = None
        self._online_cache: Optional[tuple] = None
        self._online_probing = False
        self.event_port: int = YXC_EVENT_PORT

    # ---- поиск / выбор ----
    def discover(self, timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
        self.last_error = ""
        try:
            recs = discover(timeout=timeout, announce_ip=announce_ip or self.announce_ip)
        except Exception as e:                      # noqa: BLE001
            self.last_error = str(e)
            log.exception("yamaha discover")
            recs = []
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

    def select(self, host: str, port: int = YXC_PORT) -> bool:
        host = (host or "").strip()
        if not host:
            return False
        with self._lock:
            info = next((r for r in self.receivers if r.host == host and r.port == port), None)
        if info is None:
            info = detect(host, port) or ReceiverInfo(host=host, port=port, model="manual", proto="yxc")
        with self._lock:
            self.active = info
            self._reconnect()
            self._renderer_control = ""
        return True

    def start_auto(self, interval: float = 45.0) -> None:
        if self._auto_thread and self._auto_thread.is_alive():
            return
        self._auto_stop.clear()

        def loop():
            first = True
            while not self._auto_stop.is_set():
                try:
                    recs = self.discover(timeout=3.0, announce_ip=self.announce_ip)
                    if recs and not self.active:
                        self.select(recs[0].host, recs[0].port)
                        log.info("auto-selected Yamaha %s %s", recs[0].model, recs[0].host)
                    elif recs and self.active:
                        keys = {r.key() for r in recs}
                        if self.active.key() not in keys and self.active.model != "manual":
                            self.select(recs[0].host, recs[0].port)
                            log.info("active lost, switched to %s", recs[0].host)
                        elif self.active.key() in keys and not self.is_online(max_age=8.0):
                            # устройство в списке, но TCP/API молчит — force reconnect
                            log.info("Yamaha %s offline → reconnect", self.active.host)
                            self.force_reconnect()
                except Exception:                    # noqa: BLE001
                    log.exception("yamaha auto-discover")
                self._auto_stop.wait(5.0 if first else interval)
                first = False

        self._auto_thread = threading.Thread(target=loop, name="yamaha-auto", daemon=True)
        self._auto_thread.start()
        log.info("Yamaha auto-discovery started (every %ss)", interval)

    def stop_auto(self) -> None:
        self._auto_stop.set()

    def _reconnect(self) -> None:
        if self._client:
            try:
                self._client.close()
            except Exception:                        # noqa: BLE001
                pass
            self._client = None
        self._renderer_control = ""                  # controlURL после reconnect обычно другой
        if self.active:
            # если proto ещё не определён или устарел — переопределяем
            if not self.active.proto or self.active.proto not in ("yxc", "xml"):
                info = detect(self.active.host, self.active.port) or self.active
                self.active = info
            self._client = self._make_client(self.active)
            if self._client.proto == "yxc":
                self._client.start_events(self.event_port)      # молча: нет порта — работаем опросом

    @staticmethod
    def _make_client(info: ReceiverInfo):
        return XmlClient(info.host, info.port) if info.proto == "xml" else YxcClient(info.host, info.port)

    def client(self):
        with self._lock:
            if self._client is None and self.active:
                self._client = self._make_client(self.active)
                if self._client.proto == "yxc":
                    self._client.start_events(self.event_port)
            return self._client

    def force_reconnect(self) -> bool:
        """Принудительный reconnect (после сетевого сбоя / смены IP / прошивки)."""
        if not self.active:
            return False
        with self._lock:
            host, port = self.active.host, self.active.port
        info = detect(host, port)
        if info is None:
            return False
        with self._lock:
            self.active = info
            self._reconnect()
        return True

    def is_online(self, max_age: float = 15.0) -> bool:
        act = self.active
        if not act:
            return False
        key, now = act.key(), time.time()
        cache = self._online_cache
        if cache is None or cache[0] != key:
            ok = _tcp_probe(act.host, act.port)
            if ok:
                self._online_last_ok = now
            self._online_cache = (key, now, ok)
            return ok
        if now - cache[1] > max_age and not self._online_probing:
            self._online_probing = True

            def work():
                try:
                    self._online_cache = (key, time.time(), _probe_sticky(self, act, key))
                finally:
                    self._online_probing = False

            threading.Thread(target=work, name="yamaha-online", daemon=True).start()
        return cache[2]

    # ---- состояние ----
    def _state_dict(self, c) -> dict:
        st = c.state
        names = {i["id"]: i["text"] for i in st.inputs}
        zones = {}
        for zn, z in (st.zones or {}).items():
            zz = dict(z)
            zz["input_name"] = names.get(z.get("input"), z.get("input") or "")
            zones[zn] = zz
        return {
            "power": st.power, "volume": st.volume, "vol_max": st.vol_max, "vol_db": st.vol_db, "mute": st.mute,
            "input": st.input, "input_name": names.get(st.input, st.input or ""),
            "playing": st.playing, "sound_program": st.sound_program, "listening": st.sound_program,
            "listening_name": st.sound_program or "", "sleep": st.sleep, "direct": st.direct,
            "pure_direct": st.pure_direct, "enhancer": st.enhancer, "extra_bass": st.extra_bass,
            "bass": st.bass, "treble": st.treble,
            "clear_voice": st.clear_voice, "dialogue_lvl": st.dialogue_lvl,
            "subwoofer_volume": st.subwoofer_volume,
            "eq_low": st.eq_low, "eq_mid": st.eq_mid, "eq_high": st.eq_high,
            "scene": st.scene, "surround_decoder": st.surround_decoder,
            "straight": st.straight, "adaptive_drc": st.adaptive_drc, "dialogue_lift": st.dialogue_lift,
            "party": st.party, "net_standby": st.net_standby, "caps": st.caps, "signal_fs": st.signal_fs,
            "signal_format": st.signal_format, "signal_bitrate": st.signal_bitrate,
            "signal_channels": st.signal_channels,
            "zones": zones,
            "inputs": st.inputs, "programs": st.programs, "scenes": st.scenes,
            "proto": c.proto, "model": st.model or (self.active.model if self.active else ""),
            "api_version": st.api_version, "device_id": st.device_id,
        }

    def live_state(self) -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        d = self._state_dict(c)
        d["ok"] = True
        d["online"] = bool(c.online)
        return d

    # ---- команды ----
    def cmd(self, name: str, arg: str = "") -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        arg = (arg or "").strip()
        try:
            with c._lock:
                return self._cmd_run(c, name, arg)
        except YamahaError as e:
            # типичные сетевые/протокольные сбои — один раз reconnect и повтор
            msg = str(e).lower()
            if any(x in msg for x in ("timed out", "connection", "reset", "refused", "http 5", "urlopen")):
                log.info("yamaha cmd %s: %s — reconnect", name, e)
                if self.force_reconnect():
                    c2 = self.client()
                    if c2:
                        try:
                            with c2._lock:
                                return self._cmd_run(c2, name, arg)
                        except YamahaError as e2:
                            return {"ok": False, "error": str(e2)}
            return {"ok": False, "error": str(e)}
        except Exception as e:                       # noqa: BLE001
            log.exception("yamaha cmd %s", name)
            return {"ok": False, "error": str(e)}

    def _ok(self, c, **extra) -> dict:
        s = c.state
        d = {"ok": True, "response": extra.pop("response", None),
             "state": {"power": s.power, "volume": s.volume, "mute": s.mute, "input": s.input,
                       "playing": s.playing}, "sleep": s.sleep}
        d.update(extra)
        return d

    def _cmd_run(self, c, name: str, arg: str) -> dict:
        try:
            c.connect()
        except YamahaError as e:
            return {"ok": False, "error": str(e)}
        zone = "main"
        mz = re.fullmatch(r"z([234])_(.+)", name)
        if mz:
            zone, name = ("zone" + mz.group(1)), mz.group(2)
        if name == "status":
            c.status()
            d = self._state_dict(c)
            d.update({"ok": True, "host": c.host, "model": d.get("model") or ""})
            return d
        if name in ("power_on", "power_off", "power_toggle"):
            if name == "power_toggle":
                c.status()
                cur = c.state.power if zone == "main" else (c.state.zones.get(zone[-1]) or {}).get("power")
                want = not cur
            else:
                want = name == "power_on"
            c.set_power(want, zone)
            return self._ok(c)
        if name in ("vol_up", "vol_down"):
            try:
                step = max(1, int(arg or 1))
            except ValueError:
                step = 1
            c.vol_step(name == "vol_up", zone, step)
            return self._ok(c)
        if name == "vol_set":
            c.set_volume(int(arg or 0), zone)
            return self._ok(c)
        if name in ("mute", "unmute", "mute_toggle"):
            if name == "mute_toggle":
                if c.state.mute is None:
                    c.status()
                cur = c.state.mute if zone == "main" else (c.state.zones.get(zone[-1]) or {}).get("mute")
                c.set_mute(not cur, zone)
            else:
                c.set_mute(name == "mute", zone)
            return self._ok(c)
        if name in ("input", "select_input"):
            c.set_input(arg, zone)
            return self._ok(c)
        if name == "net":
            c.set_input("server" if c.proto == "yxc" else "SERVER")
            return self._ok(c)
        if name in ("play", "stop", "next", "prev"):
            c.playback(name)
            if name in ("play", "stop"):
                c.state.playing = "play" if name == "play" else "stop"
            return self._ok(c)
        if name == "pause":
            c.playback("toggle")
            return self._ok(c)
        if name == "seek":
            if c.proto != "yxc":
                return {"ok": False, "error": "перемотка поддерживается только в Yamaha Extended Control"}
            try:
                sec = max(0, int(float(arg)))
            except ValueError:
                return {"ok": False, "error": "неверная позиция для перемотки"}
            c.call("netusb/setPlayPosition", position=sec)
            return self._ok(c)
        if name in ("repeat", "shuffle") and c.proto == "yxc":
            c.call("netusb/toggleRepeat" if name == "repeat" else "netusb/toggleShuffle")
            return self._ok(c)
        if c.proto == "yxc":
            ext = self._cmd_yxc_ext(c, name, arg)
            if ext is not None:
                return ext
        else:
            ext = self._cmd_xml_ext(c, name, arg, zone)
            if ext is not None:
                return ext
        return {"ok": False, "error": f"unknown command {name}"}

    def _cmd_xml_ext(self, c: "XmlClient", name: str, arg: str, zone: str = "main") -> Optional[dict]:
        """Команды старого XML-протокола (Yamaha AV Controller): звук, сцены, Party Mode, Network Standby."""
        def onoff() -> bool:
            return arg.strip().lower() in ("1", "true", "on", "yes")

        if name in ("raw", "rawx"):
            r = c.xml("GET" if not arg.lstrip().startswith("<") else "PUT", arg)
            txt = ET.tostring(r, encoding="unicode")
            return {"ok": True, "response": txt, "replies": [txt]}
        if name == "sound_program":
            c.set_sound_program(arg)
        elif name == "sleep":
            c.set_sleep(int(arg or 0), zone)
        elif name in ("direct", "straight"):
            c.set_surround_flag("Straight", onoff())
        elif name == "enhancer":
            c.set_surround_flag("Enhancer", onoff())
        elif name == "pure_direct":
            c.set_pure_direct(onoff())
        elif name == "adaptive_drc":
            c.set_adaptive_drc(arg)
        elif name in ("bass", "treble"):
            c.set_tone(name.capitalize(), float(arg or 0), zone)
        elif name in ("dialogue", "dialogue_lvl", "dialogue_level", "dialogue_lift"):
            c.set_dialogue_lift(self._rel(arg, c.state.dialogue_lift, 0, 5))
        elif name in ("scene", "set_scene"):
            c.set_scene(int(arg or 1), zone)
        elif name == "party":
            c.set_party(onoff())
        elif name == "net_standby":
            c.set_net_standby(onoff())
        elif name == "list_info":
            d = c.list_info()
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "list": d}
        else:
            return None
        return self._ok(c)

    @staticmethod
    def _rel(arg: str, cur, lo: int, hi: int) -> int:
        """«+1» / «-1» — шаг от текущего значения, иначе абсолютное число; всё в границах lo…hi."""
        a = (arg or "0").strip()
        if a in ("+1", "+", "-1", "-") and cur is not None:
            v = int(cur) + (1 if a.startswith("+") else -1)
        else:
            try:
                v = int(a)
            except ValueError:
                v = lo
        return max(lo, min(hi, v))

    @staticmethod
    def _preset_arg(arg: str) -> Tuple[str, str, int]:
        parts = [x.strip().lower() for x in (arg or "1").split(":") if x.strip()]
        kind, band, num = "netusb", "common", 1
        if parts and parts[0] in ("netusb", "tuner"):
            kind = parts.pop(0)
        if kind == "tuner" and len(parts) > 1:
            band = parts.pop(0)
        try:
            num = int(parts[0]) if parts else 1
        except ValueError:
            num = 1
        return kind, band, max(1, num)

    def _cmd_yxc_ext(self, c: YxcClient, name: str, arg: str) -> Optional[dict]:
        def onoff():
            return arg.strip().lower() in ("1", "true", "on", "yes")

        if name == "sound_program":
            c.call("main/setSoundProgram", program=arg)
            c.state.sound_program = arg
        elif name == "sleep":
            m = _sleep_snap(arg)
            c.call("main/setSleep", sleep=m)
            c.state.sleep = m
        elif name == "extra_bass":
            first, second = ("setBassExtension", "setExtraBass") if c.bass_ext else ("setExtraBass", "setBassExtension")
            try:
                c.call(f"main/{first}", enable=onoff())
            except YamahaError as e:
                if not ("HTTP" in str(e) or str(e).endswith("response_code=3")):
                    raise                  # метод есть, но ресивер отказал — запасное имя не нужно
                c.call(f"main/{second}", enable=onoff())
                c.bass_ext = second == "setBassExtension"
            c.state.extra_bass = onoff()
        elif name in ("direct", "pure_direct", "enhancer"):
            call = {"direct": "setDirect", "pure_direct": "setPureDirect", "enhancer": "setEnhancer"}[name]
            c.call(f"main/{call}", enable=onoff())
            setattr(c.state, name, onoff())
        elif name == "net_standby":
            c.set_network_standby(onoff())
        elif name in ("bass", "treble"):
            c.call("main/setToneControl", mode="manual", **{name: int(arg or 0)})
            setattr(c.state, name, int(arg or 0))
        # ---- scenes ----
        elif name in ("scene", "set_scene"):
            c.set_scene(int(arg or 1))
        # ---- clear voice / dialogue / subwoofer / EQ ----
        elif name == "clear_voice":
            c.set_clear_voice(onoff())
        elif name in ("dialogue", "dialogue_lvl", "dialogue_level"):
            lo, hi, _ = c.rng("dialogue_level", (0, 3, 1))
            val = self._rel(arg, c.state.dialogue_lvl, lo, hi)
            c.set_dialogue_level(val)
        elif name in ("subwoofer", "subwoofer_volume", "sw"):
            lo, hi, _ = c.rng("subwoofer_volume", (-12, 12, 1))
            val = self._rel(arg, c.state.subwoofer_volume, lo, hi)
            c.set_subwoofer_volume(val)
        elif name in ("eq", "equalizer"):
            # arg: "low,mid,high" or single band via eq_low / eq_mid / eq_high
            parts = [p.strip() for p in (arg or "").split(",")]
            lo, hi, _ = c.rng("equalizer", (-12, 12, 1))
            cl = lambda v: max(lo, min(hi, int(v)))                    # noqa: E731
            low = cl(parts[0]) if len(parts) > 0 and parts[0] else None
            mid = cl(parts[1]) if len(parts) > 1 and parts[1] else None
            high = cl(parts[2]) if len(parts) > 2 and parts[2] else None
            c.set_equalizer(low=low, mid=mid, high=high)
        elif name in ("eq_low", "eq_mid", "eq_high"):
            lo, hi, _ = c.rng("equalizer", (-12, 12, 1))
            c.set_equalizer(**{name[3:]: max(lo, min(hi, int(arg or 0)))})
        # ---- presets ----
        elif name in ("preset", "recall_preset"):
            # arg: "3" | "netusb:3" | "tuner:2" | "tuner:fm:2"
            kind, band, num = self._preset_arg(arg)
            c.recall_preset(num, kind=kind, band=band)
        elif name == "store_preset":
            kind, band, num = self._preset_arg(arg)
            c.store_preset(num, kind=kind, band=band)
        elif name == "presets":
            kind, band, _n = self._preset_arg(arg or "netusb:1")
            d = c.get_presets(kind=kind, band=band)
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "presets": d}
        # ---- play queue ----
        elif name in ("play_queue", "queue"):
            d = c.get_play_queue()
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "queue": d}
        elif name == "queue_clear":
            c.clear_play_queue()
        elif name == "queue_play":
            c.manage_play_queue("play", int(arg or 0))
        elif name == "queue_remove":
            c.manage_play_queue("remove", int(arg or 0))
        # ---- MusicCast Link / distribution ----
        elif name in ("dist_info", "distribution"):
            d = c.get_distribution_info()
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "distribution": d}
        elif name == "dist_start":
            c.start_distribution(int(arg or 0))
        elif name == "dist_stop":
            c.stop_distribution()
        # ---- tuner ----
        elif name == "tuner_band":
            c.set_tuner_band((arg or "fm").lower())
        elif name == "tuner_freq":
            # arg: "fm:101700" or just frequency (assumes current band)
            band, _, freq = (arg or "").partition(":")
            if freq:
                c.set_tuner_freq(band or "fm", int(freq))
            else:
                c.set_tuner_freq("fm", int(band or 0))
        # ---- signal info ----
        elif name in ("signal", "signal_info"):
            d = c.call("main/getSignalInfo")
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "signal": d}
        # ---- features dump ----
        elif name == "features":
            d = c.features()
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt], "features": d}
        elif name in ("raw", "rawx"):
            path, _, qs = arg.lstrip("/").partition("?")
            path = re.sub(r"^YamahaExtendedControl/v\d+/", "", path)
            params = dict(urllib.parse.parse_qsl(qs))
            d = c.call(path, **params)
            txt = json.dumps(d, ensure_ascii=False)
            return {"ok": True, "response": txt, "replies": [txt]}
        else:
            return None
        return self._ok(c)

    # ---- «Сейчас играет» ----
    def now_playing(self) -> dict:
        if not self.active:
            return {"ok": False, "online": False}
        if not self.is_online():
            return {"ok": False, "online": False, "host": self.active.host}
        c = self.client()
        out = {
            "ok": True, "online": True, "host": self.active.host, "model": self.active.model or "",
            "title": "", "artist": "", "album": "", "playing": None, "volume": None, "mute": None,
            "cover": "", "quality": "", "source": "", "repeat": None, "shuffle": None, "stream": False,
            "pos": None, "dur": None, "pos_age": 0.0, "vol_max": None, "power": None,
        }
        if self._nav_busy:
            out["busy"] = True
        try:
            st = c.status()
            out.update({"volume": st.volume, "mute": st.mute, "vol_max": st.vol_max, "power": st.power,
                        "source": st.input or ""})
            out["input"] = st.input or ""
            if st.input:
                out["net_input"] = str(st.input).lower() in _NETUSB_INPUTS
                nm = next((i.get("text") for i in (st.inputs or []) if i.get("id") == st.input), "")
                if nm:
                    out["source"] = nm
            if st.power is False:
                out["playing"] = False
                return out
            tp0 = time.time()
            pi = c.play_info()
            out["pos_age"] = round(max(0.0, (time.time() - tp0) / 2), 2)   # позиция снята примерно посередине запроса
            pb = (pi.get("playback") or "").lower()
            out["playing"] = (pb == "play") if pb else None
            st.playing = pb or st.playing
            out["title"] = pi.get("track") or ""
            out["artist"] = pi.get("artist") or ""
            out["album"] = pi.get("album") or ""
            rep, shu = pi.get("repeat"), pi.get("shuffle")
            if rep is not None:
                out["repeat"] = {"off": "-", "one": "1", "all": "R"}.get(str(rep), "-")
            if shu is not None:
                out["shuffle"] = "-" if str(shu) == "off" else "S"
            if "total_time" in pi or "play_time" in pi:
                tot = int(pi.get("total_time") or 0)
                out["stream"] = tot <= 0
                out["pos"] = int(pi.get("play_time") or 0)
                out["dur"] = tot or None
            art = pi.get("albumart_url") or ""
            if art:
                out["cover"] = art if art.startswith("http") else f"http://{c.host}:{c.port}{art if art.startswith('/') else '/' + art}"
            if c.proto == "yxc" and not out["title"] and out["source"] and st.power:
                out["title"] = next((i["text"] for i in st.inputs if i["id"] == st.input), "") or ""
            # quality / signal
            bits = []
            fmt = st.signal_format or pi.get("format") or ""
            br = st.signal_bitrate or pi.get("bit_rate") or pi.get("bitrate")
            ch = st.signal_channels
            if fmt:
                bits.append(str(fmt))
            if st.signal_fs:
                bits.append(str(st.signal_fs))
            if br:
                try:
                    bits.append(f"{int(br)} kbps" if int(br) < 10000 else f"{int(br)} bps")
                except (TypeError, ValueError):
                    bits.append(str(br))
            if ch:
                bits.append(f"{ch} ch")
            if bits:
                out["quality"] = " · ".join(bits)
            out["signal_format"] = st.signal_format
            out["signal_bitrate"] = st.signal_bitrate
            out["signal_channels"] = st.signal_channels
        except YamahaError as e:
            out["ok"] = False
            out["error"] = str(e)
        except Exception as e:                       # noqa: BLE001
            log.debug("yamaha now_playing: %s", e)
            out["ok"] = False
            out["error"] = str(e)
        return out

    # ---- UPnP push (MediaRenderer на самом ресивере) ----
    def _keep_playing(self, wait: float = 12.0) -> None:
        """После UPnP-push Yamaha часто принимает трек, но оставляет его на паузе (особенно при смене входа).
        Следим за состоянием и, если ресивер на паузе, шлём Play (до 3 раз)."""
        try:
            c = self.client()
            if c is None:
                return
            end = time.time() + wait
            nudged = 0
            t_play = 0.0
            time.sleep(0.8)
            try:
                c.status()                           # вход мог смениться — обновляем, чтобы читать нужный раздел
            except Exception:                        # noqa: BLE001
                pass
            while time.time() < end:
                try:
                    pb = c.play_info().get("playback") or ""
                except Exception:                    # noqa: BLE001
                    pb = ""
                if pb == "play":
                    t_play = t_play or time.time()
                    if time.time() - t_play >= 2.5:
                        return
                elif pb == "pause":
                    t_play = 0.0
                    if nudged < 3:
                        log.info("yamaha: после запуска ресивер на паузе — шлю Play (%d)", nudged + 1)
                        try:
                            c.playback("play")
                        except Exception:            # noqa: BLE001
                            pass
                        nudged += 1
                time.sleep(0.7)
        except Exception:                            # noqa: BLE001
            log.debug("yamaha keep_playing", exc_info=True)

    def play_url(self, stream_url: str, title: str = "Track") -> dict:
        """Запуск URL через AVTransport на самом ресивере.

        Улучшения под Yamaha:
        * power_on + попытка переключить вход на server/net (некоторые модели
          принимают push только с сетевого входа);
        * больше кандидатов description URL;
        * при ошибке сбрасываем кэш controlURL и пробуем следующий;
        * повторный Play через 0.6 с (часть прошивок «теряет» первый Play).
        """
        if not self.UPNP_PUSH:
            # не все ресиверы принимают команды по UPnP — запуск идёт через меню Music Server (как у Onkyo)
            return {"ok": False, "error": "UPnP-запуск у Yamaha отключён — используется меню ресивера"}
        from .onkyo import _ssdp_search_renderer, _find_avtransport_control, _soap_play
        host = self.active.host if self.active else ""
        if not host:
            return {"ok": False, "error": "ресивер не выбран — подождите auto-discovery или укажите IP"}

        # 1) разбудить и по возможности выбрать сетевой вход
        try:
            self.cmd("power_on")
        except Exception:                            # noqa: BLE001
            pass
        try:
            c = self.client()
            if c and getattr(c, "state", None):
                cur = (c.state.input or "").lower()
                if cur not in _NETUSB_INPUTS and cur not in ("server", "net", "usb", "net_radio"):
                    # не ломаем уже выбранный AirPlay/Bluetooth/Spotify и т.п.
                    for cand in ("server", "net_radio", "usb"):
                        try:
                            self.cmd("input", cand)
                            time.sleep(0.4)
                            break
                        except Exception:            # noqa: BLE001
                            continue
        except Exception:                            # noqa: BLE001
            pass

        def _try(control: str) -> dict:
            res = _soap_play(control, stream_url, title=title)
            if res.get("ok"):
                return res
            # Yamaha иногда принимает SetAVTransportURI, но игнорирует первый Play
            if res.get("step") == "Play" or res.get("code") in (0, 500, 501, 718):
                time.sleep(0.6)
                res2 = _soap_play(control, stream_url, title=title)
                if res2.get("ok"):
                    return res2
            return res

        # 2) кэшированный controlURL
        if self._renderer_control:
            res = _try(self._renderer_control)
            if res.get("ok"):
                res.update(control=self._renderer_control, renderer=host)
                self._keep_playing()
                return res
            log.info("yamaha play_url: кэш controlURL устарел (%s)", res.get("step"))
            self._renderer_control = ""

        # 3) кандидаты description
        locs: List[str] = []
        for p, path in (
            (49154, "/MediaRenderer/desc.xml"),
            (80, "/MediaRenderer/desc.xml"),
            (8080, "/MediaRenderer/desc.xml"),
            (80, "/YamahaRemoteControl/dmr.xml"),
            (50100, "/YamahaRemoteControl/dmr.xml"),
            (80, "/MediaRendererDevDesc.xml"),
            (8080, "/description.xml"),
            (49152, "/description.xml"),
        ):
            locs.append(f"http://{host}:{p}{path}")
        try:
            for r in _ssdp_search_renderer(timeout=1.8):
                if r.get("host") == host and r.get("location") and r["location"] not in locs:
                    locs.insert(0, r["location"])
        except Exception as e:                       # noqa: BLE001
            log.debug("SSDP renderer: %s", e)

        last = None
        for loc in locs:
            control = _find_avtransport_control(loc)
            if not control:
                continue
            res = _try(control)
            if res.get("ok"):
                self._renderer_control = control
                res.update(control=control, renderer=host)
                self._keep_playing()
                return res
            last = f"{res.get('step')}: HTTP {res.get('code')} {str(res.get('resp', ''))[:160]}"
            # controlURL найден, но SOAP не прошёл — не кэшируем
        return {"ok": False, "error": last or f"у {host} не найден UPnP MediaRenderer (AVTransport)"}

    # ---- навигация по Music Server ресивера (YXC и XML) ----
    def _list(self, c: YxcClient, index: int = 0, wait: float = 9.0,
              input_id: str = "server", size: int = 8, lang: str = "en") -> dict:
        """getListInfo с ожиданием, пока ресивер загрузит список (response_code≠0 / пусто — повторяем).

        На части MusicCast после select папка «Busy» несколько секунд, потом появляется max_line.
        """
        end = time.time() + wait
        last: Optional[Exception] = None
        empty_ok = 0
        while True:
            try:
                d = c.call("netusb/getListInfo", input=input_id, index=index, size=size, lang=lang)
                lines = d.get("list_info") or []
                max_line = int(d.get("max_line", 0) or 0)
                if lines or max_line == 0:
                    return d
                # есть max_line, но текущая страница ещё пустая — ждём
                empty_ok += 1
                if empty_ok >= 5 or time.time() > end - 1.0:
                    return d
            except YamahaError as e:
                last = e
                # response_code=100 / 2xx иногда = «ещё грузится»
                if "response_code" not in str(e):
                    raise
            if time.time() >= end:
                if last:
                    raise YamahaError(f"список ресивера не загрузился: {last}")
                return {"list_info": [], "max_line": 0, "menu_layer": 0, "index": index}
            time.sleep(0.40)

    def _find(self, c: YxcClient, title: str, hint: Optional[int], total_hint: int = 0) -> Tuple[Optional[int], str, int]:
        """Найти строку в текущем списке: (абс. индекс, текст, всего строк). Сначала страница по подсказке."""
        first = self._list(c, 0)
        total = int(first.get("max_line", 0) or 0)
        pages = list(range(0, max(total, 1), 8))
        if hint is not None and 0 <= hint < total:
            hp = (hint // 8) * 8
            pages.remove(hp)
            pages.insert(0, hp)
        seen: List[str] = []
        for st in pages:
            if self._sync_abort_check():
                raise _Abort()
            d = first if st == 0 else self._list(c, st)
            for off, row in enumerate(d.get("list_info") or []):
                txt = row.get("text") or ""
                seen.append(txt)
                if _title_ok(txt, title):
                    return st + off, txt, total
        if hint is not None and 0 <= hint < total:
            log.info("yamaha nav: «%s» не найдено по названию — беру индекс %s", title, hint)
            return hint, "", total
        return None, ", ".join(seen[:12]), total

    def _sync_abort_check(self) -> bool:
        return bool(self._sync_abort) and getattr(self, "_nav_sync_only", False)

    def _select(self, c: YxcClient, index: int, expect_layer: Optional[int] = None) -> dict:
        c.call("netusb/setListControl", list_id="main", type="select", index=index)
        if expect_layer is None:
            return {}
        end = time.time() + 8.0
        d: dict = {}
        while time.time() < end:
            time.sleep(0.4)
            try:
                d = self._list(c, 0, wait=2.0)
            except YamahaError:
                continue
            if int(d.get("menu_layer", -1)) == expect_layer and d.get("list_info"):
                return d
        raise YamahaError("ресивер не открыл папку (список не обновился)")

    def _to_root(self, c: YxcClient) -> dict:
        d = self._list(c, 0)
        for _ in range(16):
            if int(d.get("menu_layer", 0) or 0) <= 0:
                return d
            c.call("netusb/setListControl", list_id="main", type="return")
            time.sleep(0.3)
            d = self._list(c, 0)
        raise YamahaError("не удалось вернуться в корень списка ресивера")

    # ---- «короткий путь»: помним, в какой папке стоит ресивер, и идём от неё ----
    def _y_set_pos(self, trail: List[dict]) -> None:
        self._ypos = {"ts": time.time(), "host": self.active.host if self.active else "",
                      "trail": [{"title": n.get("title"), "index": n.get("index")} for n in trail]}

    def _y_resume(self, get, ret, l0: int, trail: List[dict]) -> Optional[int]:
        """Ресивер уже в папке нашего сервера? → сколько папок пути уже открыто (поднялись «Назад» на лишние уровни).
        get() → (слой, название списка); ret() — «Назад»; l0 — слой корня сервера. None — идти с корня."""
        pos = getattr(self, "_ypos", None)
        host = self.active.host if self.active else ""
        if not pos or pos.get("host") != host or time.time() - pos.get("ts", 0) > 900:
            return None
        cur = pos.get("trail") or []
        try:
            layer, name = get()
        except YamahaError:
            return None
        depth = layer - l0
        if depth < 0 or depth > len(cur):
            return None
        if depth > 0 and name and not _title_ok(cur[depth - 1].get("title") or "", name):
            return None
        k = 0
        while k < min(depth, len(trail)) and _title_ok(cur[k].get("title") or "", trail[k].get("title") or "") \
                and (cur[k].get("index") in (None, trail[k].get("index")) or trail[k].get("index") is None):
            k += 1
        if depth > k:
            for _ in range(depth - k):
                ret()
                time.sleep(0.3)
            layer, name = get()
            if layer != l0 + k:
                return None
            if k > 0 and name and not _title_ok(cur[k - 1].get("title") or "", name):
                return None
        self._y_set_pos(cur[:k])
        log.info("yamaha: ресивер уже в «%s» — общий путь %d из %d папок", name, k, len(trail))
        return k

    def pause_before_switch(self) -> bool:
        """Перед переключением трека — пауза, если играет (чтобы музыка не тянулась, пока ресивер ходит по меню)."""
        try:
            c = self.client()
            if not c or c.proto not in ("yxc", "xml"):
                return False
            if c.proto == "xml":
                pb = (c.play_info().get("playback") or "")
            else:
                pb = c.call("netusb/getPlayInfo").get("playback") or ""
            if pb != "play":
                return False
            c.playback("pause")
            c.state.playing = "pause"
            log.info("yamaha: перед переключением трека — пауза")
            return True
        except Exception:                      # noqa: BLE001 — пауза необязательна
            log.debug("yamaha: пауза перед переключением не удалась", exc_info=True)
            return False

    def _yxc_walk(self, c: YxcClient, trail: List[dict], track: Optional[dict], server_hint: str,
                  sync_only: bool, use_resume: bool) -> dict:
        self._y_resumed = False
        k = None
        if use_resume:
            def get():
                d = self._list(c, 0, wait=3.0)
                return int(d.get("menu_layer", 0) or 0), (d.get("menu_name") or "")
            k = self._y_resume(get, lambda: c.call("netusb/setListControl", list_id="main", type="return"), 1, trail)
        if k is None:
            self._ypos = None
            self._to_root(c)
            idx, txt, total = self._find(c, server_hint, None)
            if idx is None:
                return {"ok": False, "error": f"сервер «{server_hint}» не найден на ресивере (видны: {txt or 'пусто'})"}
            self._select(c, idx, 1)
            self._y_set_pos([])
            k = 0
        else:
            self._y_resumed = True
        layer = 1 + k
        for i in range(k, len(trail)):
            node = trail[i]
            if self._sync_abort_check():
                return {"ok": False, "aborted": True, "error": "прервано"}
            idx, txt, total = self._find(c, node.get("title") or "", node.get("index"))
            if idx is None:
                return {"ok": False, "error": f"папка «{node.get('title')}» не найдена на ресивере (видны: {txt})"}
            layer += 1
            self._select(c, idx, layer)
            self._y_set_pos(trail[:i + 1])
        if sync_only or track is None:
            return {"ok": True, "synced": True}
        ttl = track.get("title") or ""
        idx, txt, total = self._find(c, ttl, track.get("index"))
        if idx is None:
            return {"ok": False, "error": f"трек «{ttl}» не найден в папке (видны: {txt})"}
        self._select(c, idx)
        return self._confirm(c, ttl)

    def _xml_walk(self, c: "XmlClient", trail: List[dict], track: Optional[dict], server_hint: str,
                  sync_only: bool, use_resume: bool) -> dict:
        tag = "SERVER"
        self._y_resumed = False
        k = None
        if use_resume:
            def get():
                d = c.list_wait(tag, wait=4.0)
                return int(d.get("layer") or 0), (d.get("name") or "")
            k = self._y_resume(get, lambda: c.list_ctl("<Cursor>Return</Cursor>", tag), 2, trail)
        if k is None:
            self._ypos = None
            self._x_root(c, tag)
            pos, txt, total = self._x_find(c, tag, server_hint, None)
            if pos is None:
                return {"ok": False, "error": f"сервер «{server_hint}» не найден на ресивере (видны: {txt or 'пусто'})"}
            self._x_select(c, tag, pos, 2)
            self._y_set_pos([])
            k = 0
        else:
            self._y_resumed = True
        layer = 2 + k
        for i in range(k, len(trail)):
            node = trail[i]
            if self._sync_abort_check():
                return {"ok": False, "aborted": True, "error": "прервано"}
            pos, txt, total = self._x_find(c, tag, node.get("title") or "", node.get("index"))
            if pos is None:
                return {"ok": False, "error": f"папка «{node.get('title')}» не найдена на ресивере (видны: {txt})"}
            layer += 1
            self._x_select(c, tag, pos, layer)
            self._y_set_pos(trail[:i + 1])
        if sync_only or track is None:
            return {"ok": True, "synced": True}
        ttl = track.get("title") or ""
        pos, txt, total = self._x_find(c, tag, ttl, track.get("index"))
        if pos is None:
            return {"ok": False, "error": f"трек «{ttl}» не найден в папке (видны: {txt})"}
        self._x_select(c, tag, pos)
        return self._x_confirm(c, ttl)

    def _nav(self, trail: List[dict], track: Optional[dict], server_hint: str, sync_only: bool) -> dict:
        c = self.client()
        if not c or c.proto not in ("yxc", "xml"):
            return {"ok": False, "error": "ресивер не выбран"}
        if c.proto == "xml":
            self._nav_sync_only = sync_only
            try:
                return self._nav_xml(c, trail, track, server_hint, sync_only)
            finally:
                self._nav_sync_only = False
        self._nav_sync_only = sync_only
        try:
            c.connect()
            st = c.status()
            if sync_only and (st.power is False or (st.input or "") != "server"):
                return {"ok": False, "error": "ресивер выключен или не на входе server (синхронизация пропущена)"}
            if st.power is False:
                c.set_power(True)
                time.sleep(1.5)
            if st.input != "server":
                c.set_input("server")
                time.sleep(1.0)
            res = self._yxc_walk(c, trail, track, server_hint, sync_only, True)
            if not res.get("ok") and getattr(self, "_y_resumed", False) and not res.get("aborted"):
                log.warning("yamaha: путь от текущего места не удался (%s) — повторяю с корня", res.get("error"))
                self._ypos = None
                res = self._yxc_walk(c, trail, track, server_hint, sync_only, False)
            if not res.get("ok"):
                self._ypos = None
            return res
        except _Abort:
            return {"ok": False, "aborted": True, "error": "прервано"}
        except YamahaError as e:
            return {"ok": False, "error": str(e)}
        finally:
            self._nav_sync_only = False

    # ---- навигация по списку для XML-ресиверов (List_Info / List_Control) ----
    def _x_page(self, c: "XmlClient", tag: str, start: int) -> dict:
        """Страница списка, начиная со строки start (1-based, шаг 8)."""
        c.list_ctl(f"<Jump_Line>{int(start)}</Jump_Line>", tag)
        return c.list_wait(tag)

    def _x_find(self, c: "XmlClient", tag: str, title: str, hint: Optional[int]) -> Tuple[Optional[Tuple[int, int]], str, int]:
        """Найти строку по названию: ((начало страницы, номер строки 1…8), видимые названия, всего строк)."""
        first = c.list_wait(tag)
        total = int(first.get("max") or 0)
        starts = list(range(1, max(total, 1) + 1, 8))
        if hint is not None and 0 <= hint < total:
            hs = (hint // 8) * 8 + 1
            if hs in starts:
                starts.remove(hs)
                starts.insert(0, hs)
        seen: List[str] = []
        for st in starts:
            if self._sync_abort_check():
                raise _Abort()
            d = self._x_page(c, tag, st)
            for i, row in enumerate(d["lines"]):
                txt = row.get("text") or ""
                if not txt:
                    continue
                seen.append(txt)
                if _title_ok(txt, title):
                    return (st, i + 1), txt, total
        if hint is not None and 0 <= hint < total:
            log.info("yamaha xml nav: «%s» не найдено по названию — беру индекс %s", title, hint)
            return ((hint // 8) * 8 + 1, hint % 8 + 1), "", total
        return None, ", ".join(seen[:12]), total

    def _x_select(self, c: "XmlClient", tag: str, pos: Tuple[int, int], expect_layer: Optional[int] = None) -> dict:
        start, line = pos
        self._x_page(c, tag, start)                      # страница могла смениться между поиском и выбором
        c.list_ctl(f"<Direct_Sel>Line_{int(line)}</Direct_Sel>", tag)
        if expect_layer is None:
            return {}
        end = time.time() + 8.0
        while time.time() < end:
            time.sleep(0.4)
            try:
                d = c.list_wait(tag, wait=2.0)
            except YamahaError:
                continue
            if d["layer"] == expect_layer and d["lines"]:
                return d
        raise YamahaError("ресивер не открыл папку (список не обновился)")

    def _x_root(self, c: "XmlClient", tag: str) -> dict:
        d = c.list_wait(tag)
        stuck = 0
        for _ in range(16):
            if d["layer"] <= 1:
                return d
            c.list_ctl("<Cursor>Return</Cursor>", tag)
            time.sleep(0.3)
            nd = c.list_wait(tag)
            stuck = stuck + 1 if nd["layer"] >= d["layer"] else 0
            d = nd
            if stuck >= 3:
                break
        if d["layer"] > 1:
            raise YamahaError("не удалось вернуться в корень списка ресивера")
        return d

    def _nav_xml(self, c: "XmlClient", trail: List[dict], track: Optional[dict], server_hint: str,
                 sync_only: bool) -> dict:
        try:
            c.connect()
            st = c.status()
            if sync_only and (st.power is False or (st.input or "").lower() != "server"):
                return {"ok": False, "error": "ресивер выключен или не на входе SERVER (синхронизация пропущена)"}
            if st.power is False:
                c.set_power(True)
                time.sleep(2.5)
            if (st.input or "").lower() != "server":
                c.set_input("SERVER")
                time.sleep(1.5)
            res = self._xml_walk(c, trail, track, server_hint, sync_only, True)
            if not res.get("ok") and getattr(self, "_y_resumed", False) and not res.get("aborted"):
                log.warning("yamaha xml: путь от текущего места не удался (%s) — повторяю с корня", res.get("error"))
                self._ypos = None
                res = self._xml_walk(c, trail, track, server_hint, sync_only, False)
            if not res.get("ok"):
                self._ypos = None
            return res
        except _Abort:
            return {"ok": False, "aborted": True, "error": "прервано"}
        except YamahaError as e:
            return {"ok": False, "error": str(e)}

    def _x_confirm(self, c: "XmlClient", title: str) -> dict:
        end = time.time() + 15.0
        seen = False
        t_play = 0.0
        nudged = 0
        pb = ""
        while time.time() < end:
            time.sleep(0.7)
            try:
                pb = c.play_info().get("playback") or ""
            except YamahaError:
                continue
            if pb == "play":
                seen = True
                t_play = t_play or time.time()
                if time.time() - t_play >= 2.5:
                    break
            elif pb == "pause" and nudged < 3:
                c.playback("play")
                nudged += 1
            elif pb == "stop" and seen:
                return {"ok": False, "started_then_stopped": True,
                        "error": "ресивер начал воспроизведение, но остановил его — поток не принят"}
            elif pb in ("", "stop") and not seen and nudged < 2 and time.time() > end - 10:
                # иногда select «завис» в stop — мягкий nudge
                try:
                    c.playback("play")
                except YamahaError:
                    pass
                nudged += 1
        if pb == "play":
            c.state.playing = "play"
            return {"ok": True, "via": "XML List_Control", "item": title, "playing": True}
        return {"ok": False, "error": f"ресивер не начал воспроизведение (состояние: {pb or 'нет данных'})"}

    def _confirm(self, c: YxcClient, title: str) -> dict:
        end = time.time() + 15.0
        seen = False
        t_play = 0.0
        nudged = 0
        pb = ""
        while time.time() < end:
            time.sleep(0.7)
            try:
                pi = c.call("netusb/getPlayInfo")
            except YamahaError:
                continue
            pb = pi.get("playback") or ""
            if pb == "play":
                seen = True
                t_play = t_play or time.time()
                if time.time() - t_play >= 2.5:
                    break
            elif pb == "pause" and nudged < 3:
                c.call("netusb/setPlayback", playback="play")
                nudged += 1
            elif pb == "stop" and seen:
                return {"ok": False, "started_then_stopped": True,
                        "error": "ресивер начал воспроизведение, но остановил его — поток не принят" + self._play_error(c)}
            elif pb in ("", "stop") and not seen and nudged < 2 and time.time() > end - 10:
                try:
                    c.call("netusb/setPlayback", playback="play")
                except YamahaError:
                    pass
                nudged += 1
        if pb == "play":
            return {"ok": True, "via": "YXC netusb", "item": title, "playing": True}
        return {"ok": False, "error": f"ресивер не начал воспроизведение (состояние: {pb or 'нет данных'})"
                                      + self._play_error(c)}

    @staticmethod
    def _play_error(c: YxcClient) -> str:
        """Причина, которую сообщает сам ресивер (netusb/getPlayErrorInfo) — для понятной ошибки запуска."""
        try:
            d = c.call("netusb/getPlayErrorInfo")
        except YamahaError:
            return ""
        d.pop("response_code", None)
        d = {k: v for k, v in d.items() if v not in (None, "", 0, [], {})}
        return f"; ресивер сообщает: {json.dumps(d, ensure_ascii=False)[:200]}" if d else ""

    def play_server_path(self, trail: List[dict], track: dict, server_hint: str = "DLNA") -> dict:
        if not self.active:
            return {"ok": False, "error": "ресивер не выбран"}
        self._sync_abort = True
        if not self._nav_lock.acquire(timeout=45):
            return {"ok": False, "error": "ресивер занят другой командой"}
        self._nav_busy = True
        try:
            self.pause_before_switch()
            return self._nav(trail, track, server_hint, sync_only=False)
        finally:
            self._nav_busy = False
            self._nav_lock.release()

    def sync_browse(self, trail: List[dict], server_hint: str = "DLNA") -> bool:
        if not self.active:
            return False
        with self._sync_cv:
            self._sync_want = ([dict(n) for n in trail], server_hint)
            self._sync_abort = True
            if self._sync_thread is None or not self._sync_thread.is_alive():
                self._sync_thread = threading.Thread(target=self._sync_worker, name="yamaha-sync", daemon=True)
                self._sync_thread.start()
        return True

    def sync_browse_wait(self, trail: List[dict], server_hint: str = "DLNA", timeout: float = 60.0) -> bool:
        if not self.active:
            return False
        with self._sync_cv:
            self._sync_want = None
            self._sync_abort = True
        if not self._nav_lock.acquire(timeout=timeout):
            return False
        ok = False
        try:
            self._sync_abort = False
            self._nav_busy = True
            res = self._nav(trail, None, server_hint, sync_only=True)
            ok = bool(res.get("ok"))
            if not ok:
                log.info("синхронизация каталога (Yamaha) не удалась: %s", res.get("error"))
        except Exception:                            # noqa: BLE001
            log.exception("yamaha sync_wait")
        finally:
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
            trail, hint = want
            if not self._nav_lock.acquire(timeout=8):
                with self._sync_cv:
                    if self._sync_want is None:
                        self._sync_want = want
                continue
            try:
                self._sync_abort = False
                self._nav_busy = True
                res = self._nav(trail, None, hint, sync_only=True)
                if not res.get("ok") and not res.get("aborted"):
                    log.info("синхронизация каталога (Yamaha) не удалась: %s", res.get("error"))
            except Exception:                        # noqa: BLE001
                log.exception("yamaha sync")
            finally:
                self._nav_busy = False
                self._nav_lock.release()


manager = YamahaManager()
