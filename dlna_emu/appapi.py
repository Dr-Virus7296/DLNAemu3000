"""API для мобильного приложения (Android): /app/v1/*  — тот же порт, что и у веб-панели.

Главное отличие от веб-страницы: состояние ресивера не опрашивается приложением, а ПРИХОДИТ само (SSE,
/app/v1/events, ~0,1 с). Как хаб узнаёт об изменениях — по маркам:
  Onkyo (eISCP)   — ресивер сам шлёт NST / NTI / NAT / NAL / NTM / MVL / AMT / PWR …; хук в
                    onkyo.eISCP._update_state ловит каждое сообщение, хаб складывает их в «живой» слой поверх
                    последнего полного снимка (manager.now_playing()). Полный снимок — раз в 30 с и после смены
                    трека, только как страховка, и в фоне, а не в запросе приложения.
  Yamaha (YXC)    — UDP-события ресивера (их уже принимает yamaha._YxcEvents) → хук → быстрое перечитывание.
  Denon / Pioneer — строки, которые ресивер присылает по telnet → хук → быстрое перечитывание.
Нет событий (старая модель, занят UDP-порт) — хаб сам опрашивает manager раз в 2 с; приложению это всё равно
приходит пушем. Какие кнопки есть у ресивера, приложению сообщает поле caps.

Эндпоинты (JSON, UTF-8):
  GET  /app/v1/info                      — версия API, нужен ли токен, что умеет сервер
  GET  /app/v1/events                    — SSE: event: hello, затем event: state (полный снимок при каждом изменении)
  GET  /app/v1/state                     — тот же снимок разово (запасной вариант без SSE)
  POST /app/v1/cmd      {cmd, arg}       — команда ресиверу (белый список ниже)
  GET  /app/v1/library                   — плейлисты радио + доступные источники поиска
  GET  /app/v1/collection?kind=radio&id= — станции плейлиста
  GET  /app/v1/queue                     — «Далее»: что играет с этого сервера
  GET  /app/v1/search?site=&q=&page=     — поиск (site: deezer/yandex/…/files): треки постранично + исполнители и альбомы (стр. 1)
  GET  /app/v1/open?site=&kind=&id=&tab=&page=&alb=   — карточка исполнителя / альбома: Альбомы · Синглы · Треки, пагинация
  GET  /app/v1/cover?p=/cover/…          — обложка с DLNA-порта через порт API (доступна там же, где и сам API)
  GET  /app/v1/downloads                 — загрузки на сервер: включены ли (download.dir) и очередь заданий
  POST /app/v1/download {kind,site,id,…} — поставить трек / альбом в загрузку в хранилище сервера
  GET  /app/v1/dl_file?site=&id=&…       — отдать трек файлом (для сохранения на телефон)
  POST /app/v1/play     {kind, ...}      — запуск: radio | queue | search | file | browse | vtuner
  GET  /app/v1/lyrics?artist=&title=&album=&duration=   — текст песни (с таймкодами, если есть)
  GET  /app/v1/browse?id=&start=         — «Каталоги»: папки и треки дерева сервера (id=0 — корень)
  GET  /app/v1/radio_now                 — ротация радио: что играет и что звучало на текущей станции
  GET  /app/v1/radio_vt?by=&path=        — каталог vTuner (by: Format | Location | Language)
  GET  /app/v1/vt_playlists              — плейлисты «Избранного» радио (для ⭐)
  GET  /app/v1/modes                     — режимы звука ресивера: текущий и список (для быстрого меню)
  GET  /app/v1/where                     — площадка, откуда играет трек (для мини-поиска): site | "" 
  POST /app/v1/files/tags_get  {items:[cid]}              — теги локальных треков (items — id из /browse)
  POST /app/v1/files/tags_set  {items:[cid], changes:{}}  — записать теги в файл(ы)
  POST /app/v1/files/delete    {items:[cid]}              — удалить локальные файлы (папки — нет)
  POST /app/v1/restart                   — перезапустить службу dlna-emu
  POST /app/v1/vt_fav   {id,k,name,pid|new_title} — станция vTuner → в плейлист «Избранного»
  POST /app/v1/queue_save               — «💾 Дослушать»: список играющего трека → «Недослушанное»
  POST /app/v1/local/resolve {kind,…}    — очередь для воспроизведения НА ТЕЛЕФОНЕ (тело как у /play), см. local_play.py
  GET  /app/v1/stream?p=/stream/…        — аудиопоток для телефона (Range, ICY)
  SSE  event: auth {problems:[{site,title,error}]} — токен площадки перестал работать (или снова работает)
  GET  /app/v1/ui/…                      — интерфейс приложения с сервера (скины), см. mobile_ui.py;
                                           SSE шлёт «event: ui» {skin, version}, когда скин на сервере поменялся

Настройки (config.yaml):
  app:
    enabled: true     # выключить — /app/v1/* отвечает 404
    token: ""         # если задан — приложение шлёт «Authorization: Bearer <token>»
    ui_skin: default  # скин мобильного интерфейса для всех телефонов (папки mobile_skins/<id>/)
"""

from __future__ import annotations

import hmac
import itertools
import json
import logging
import queue
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("dlna_emu.appapi")

API_VERSION = 1

# команды, которые приложению можно слать ресиверу (без raw / rawx / sniff и прочей диагностики)
ALLOWED_CMDS = frozenset({
    "play", "pause", "stop", "next", "prev", "seek", "shuffle", "repeat",
    "vol_up", "vol_down", "vol_set", "mute", "unmute", "mute_toggle",
    "power_on", "power_off", "power_toggle", "input", "listen", "lm_group", "sleep",
})
# после этих команд полный снимок могут «перекосить» — просим хаб перечитать его чуть позже
_RESYNC_AFTER = frozenset({"next", "prev", "play", "pause", "stop", "input", "power_on", "power_toggle", "seek"})

_VOL_CMDS = frozenset({"vol_up", "vol_down", "vol_set", "mute", "unmute", "mute_toggle"})

_WATCH = frozenset({"NTI", "NAT", "NAL", "NFI", "NTM", "NJA", "NST", "MVL", "AMT", "PWR", "SLI", "LMD", "NLT"})

_SITE_TITLES = {"deezer": "Deezer", "drivemusic": "DriveMusic", "yandex": "Яндекс Музыка",
                "kion": "KION", "zvuk": "Звук", "zaycev": "Zaycev"}

RESYNC_PERIOD = 30.0       # как часто перечитывать полный снимок у Onkyo (с подписчиками)
POLL_PERIOD = 2.0          # марка без событий: хаб сам опрашивает manager
EVENT_SAFETY = {"yamaha": 15.0, "denon": 4.0, "pioneer": 4.0}   # страховочный опрос, когда события идут
MIN_REFRESH_GAP = 0.4      # не чаще: перечитывание у Yamaha/Denon — это HTTP/UPnP-запросы
DEBOUNCE = 0.08            # NTI+NAT+NAL приходят пачкой — склеиваем в одно событие
TICK = 1.5                 # проверка «не изменилось ли что-то на стороне сервера» (радио ICY, обложка)


def _W():
    from . import webui
    return webui


def _hms(v: str) -> Optional[int]:
    v = (v or "").strip()
    import re
    if not v or not re.fullmatch(r"\d{1,3}(:\d{2}){1,2}", v):
        return None
    sec = 0
    for part in v.split(":"):
        sec = sec * 60 + int(part)
    return sec


class _Hub:
    """Собирает состояние ресивера из потока сообщений и раздаёт его подписчикам (SSE)."""

    def __init__(self, brand: Optional[str] = None) -> None:
        # brand — какой ресивер обслуживает этот хаб (у каждой включённой марки своя вкладка в приложении);
        # None — «ресивер по умолчанию» (как раньше: та марка, что включена / в сети)
        self.brand = brand
        self._lock = threading.Lock()
        self._subs: List["queue.Queue[Optional[dict]]"] = []
        self._base: dict = {}
        self._base_t = 0.0
        self._live: Dict[str, Tuple[Any, float]] = {}
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._resync_at = 0.0
        self._next_resync = 0.0
        self._last_refresh = 0.0
        self._last_nudge = 0.0
        self._last_sig = ""
        self._last_eff = 0.0         # позиция трека (с учётом возраста) в момент последней отправки
        self._last_eff_t = 0.0
        self._last: Optional[dict] = None
        self._seq = 0
        self._started = False

    # ------------------------------------------------------------------ запуск
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        _install_hooks()
        self._thread = threading.Thread(target=self._loop, name="appapi-hub-" + (self.brand or "default"), daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ подписчики
    def subscribe(self) -> "queue.Queue[Optional[dict]]":
        q: "queue.Queue[Optional[dict]]" = queue.Queue(maxsize=50)
        with self._lock:
            self._subs.append(q)
            last = self._last
            self._resync_at = time.time()          # свежий снимок — сразу, в фоне
        if last is not None:
            q.put_nowait(last)
        else:
            q.put_nowait({"online": False, "connecting": True, "seq": 0})
        self._wake.set()
        return q

    def unsubscribe(self, q) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def has_subs(self) -> bool:
        return bool(self._subs)

    # ------------------------------------------------------------------ входящие сообщения ресивера
    def on_message(self, c, resp: str) -> None:
        """Вызывается из потока чтения eISCP на КАЖДОЕ сообщение ресивера — должно быть быстрым и не падать."""
        try:
            if not self._subs or not resp or len(resp) < 5 or not resp.startswith("!"):
                return
            cmd, arg = resp[2:5], resp[5:]
            if cmd not in _WATCH:
                return
            if self.brand not in (None, "onkyo"):
                return
            from . import onkyo
            if getattr(onkyo.manager, "_client", None) is not c:
                return
            now = time.time()
            with self._lock:
                L = self._live
                if cmd == "NTI":
                    title = arg.strip()
                    known = L["title"][0] if "title" in L else self._base.get("title")
                    L["title"] = (title, now)
                    if title != known:
                        # новый трек: старую обложку не держим, позицию — в ноль; остальное уточнит полный снимок
                        L["cover"] = ("", now)
                        L["pos"] = (0, now)
                        L["pos_t"] = (now, now)
                        self._resync_at = max(self._resync_at, now + 0.6)
                elif cmd == "NAT":
                    L["artist"] = (arg.strip(), now)
                elif cmd == "NAL":
                    L["album"] = (arg.strip(), now)
                elif cmd == "NFI":
                    bits = [b.strip() for b in arg.split("/")]
                    L["quality"] = (" · ".join(b for b in bits if b and set(b) - set("-x")), now)
                elif cmd == "NTM":
                    cur_s, _, tot = arg.strip().partition("/")
                    tot = tot.strip()
                    p, d = _hms(cur_s), _hms(tot)
                    L["stream"] = (tot == "" or set(tot) <= set("-:"), now)
                    if p is not None:
                        L["pos"], L["pos_t"] = (p, now), (now, now)
                    if d:
                        L["dur"] = (d, now)
                elif cmd == "NJA":
                    if "http" in arg:
                        L["cover"] = (arg[arg.find("http"):].split()[0], now)
                    elif arg[:1] == "n":
                        L["cover"] = ("", now)
                elif cmd == "NST" and arg:
                    L["playing"] = (arg[0] == "P", now)
                    if len(arg) >= 3:
                        L["repeat"], L["shuffle"] = (arg[1], now), (arg[2], now)
                # MVL / AMT / PWR / SLI / LMD живут в c.state — их читает _compose
            self._wake.set()
        except Exception:   # noqa: BLE001
            log.debug("appapi.on_message", exc_info=True)

    def nudge(self, _client=None) -> None:
        """«У ресивера что-то изменилось» (Yamaha / Denon / Pioneer): перечитать состояние через ~0,15 с,
        но не чаще MIN_REFRESH_GAP — всплеск событий склеивается в одно перечитывание."""
        if not self._subs:
            return
        now = time.time()
        with self._lock:
            self._last_nudge = now
            at = max(now + 0.15, self._last_refresh + MIN_REFRESH_GAP)
            if not self._resync_at or self._resync_at > at:
                self._resync_at = at
        self._wake.set()

    def after_command(self, cmd: str, arg: str = "", ok: bool = True) -> None:
        now = time.time()
        with self._lock:
            if cmd in _RESYNC_AFTER:
                self._resync_at = max(self._resync_at, now + 1.2)
            if cmd in _VOL_CMDS:
                # Громкость. Раньше после неё снимок не перечитывался: у Yamaha/Denon/Pioneer без событий приложение
                # ещё до 30 с получало СТАРУЮ громкость, ползунок откатывался назад, а следующие «+/−» считались от
                # неправильного значения. Теперь: заданное значение сразу в живой слой, а через 0,8 с после последнего
                # движения (пока тянут ползунок, срок отодвигается) — сверка с ресивером.
                if ok and cmd == "vol_set":
                    try:
                        self._live["volume"] = (int(round(float(arg))), now)
                    except (TypeError, ValueError):
                        pass
                if not self._is_onkyo():          # Onkyo сам присылает MVL — сверять не нужно
                    self._resync_at = max(self._resync_at, now + 0.8)
        self._wake.set()

    # ------------------------------------------------------------------ состав снимка
    def _manager(self):
        W = _W()
        try:
            return (W._rx_module(self.brand) if self.brand else W._rx()).manager
        except Exception:   # noqa: BLE001
            return None

    def _is_onkyo(self) -> bool:
        return self._brand() == "onkyo"

    def _refresh_base(self) -> None:
        mgr = self._manager()
        if mgr is None:
            return
        t0 = time.time()
        try:
            d = mgr.now_playing()
        except Exception:   # noqa: BLE001
            log.debug("appapi: now_playing", exc_info=True)
            return
        if not isinstance(d, dict):
            return
        self._last_refresh = time.time()
        with self._lock:
            if d.get("busy") and self._base.get("online"):
                # ресивер сейчас переходит по меню NET — не затираем нормальный снимок пустым
                for k in ("volume", "mute"):
                    if d.get(k) is not None:
                        self._base[k] = d[k]
                return
            d = dict(d)
            d["pos_t"] = time.time() - float(d.get("pos_age") or 0.0)
            self._base, self._base_t = d, time.time()
            # живые поля старше начала чтения — устарели (полный снимок свежее); новее — остаются
            self._live = {k: v for k, v in self._live.items() if v[1] >= t0}

    def _compose(self) -> dict:
        W = _W()
        with self._lock:
            d = dict(self._base)
            live = dict(self._live)
        if not d:
            return {"online": False, "connecting": True}
        for k, (v, _ts) in live.items():
            d[k] = v
        mgr = self._manager()
        c = None
        try:
            c = mgr.client() if mgr is not None else None
        except Exception:   # noqa: BLE001
            c = None
        onk = self._is_onkyo()
        if onk and c is not None and getattr(c, "state", None) is not None:
            st = c.state
            if st.power is not None:
                d["power"] = st.power
            if st.volume is not None:
                d["volume"] = st.volume
            if st.mute is not None:
                d["mute"] = st.mute
            if st.input:
                code = str(st.input).upper()
                if code != str(d.get("input") or "").upper():
                    from .onkyo_codes import NET_META_INPUTS, input_name
                    d["input"], d["net_input"], d["source"] = code, code in NET_META_INPUTS, input_name(code)
            if st.listening:
                d["listening"] = st.listening
        # возраст позиции: пока трек играет, клиент сам добавляет время со своих часов
        now = time.time()
        pos_t = float(d.get("pos_t") or now)
        d["pos_age"] = max(0.0, now - pos_t) if (d.get("playing") is True and d.get("pos") is not None) else 0.0
        try:
            # русские названия — до сверки обложки/года по названию (иначе «Kino» ≠ «Кино» и обложка сервера терялась)
            d = W._enrich_now_year(W._enrich_now_cover(W._dedupe_title(W._untranslit(W._apply_input_state(d)))))
        except Exception:   # noqa: BLE001
            log.debug("appapi: enrich", exc_info=True)
        vmax = 100
        try:
            if d.get("vol_max"):                       # Yamaha / Denon / Pioneer сообщают максимум сами
                vmax = int(d["vol_max"])
            elif c is not None and hasattr(c, "vol_cap"):
                vmax = int(c.vol_cap("1"))
        except Exception:   # noqa: BLE001
            pass
        out = self._public(d, vmax)
        try:
            out.update(_playing_extra(_host()))
        except Exception:   # noqa: BLE001
            pass
        brand = self._brand()
        out["brand"], out["caps"] = brand, self._caps(brand, c)
        return out

    def _brand(self) -> str:
        if self.brand:
            return self.brand
        try:
            return _W()._rx_brand()
        except Exception:   # noqa: BLE001
            return "onkyo"

    @staticmethod
    def _caps(brand: str, c) -> dict:
        """Что умеет ресивер — приложение прячет кнопки, которых у него нет."""
        proto = str(getattr(c, "proto", "") or "") if c is not None else ""
        return {
            "modes": brand == "onkyo",                                   # MOVIE / MUSIC / GAME / THX
            "seek": brand in ("onkyo", "yamaha"),                        # перемотка по полосе времени
            # у Denon повтора/случайного порядка нет (команда отвечает ошибкой) — кнопки не показываем;
            # старые Pioneer — переключатели 34NW/35NW (07IP/08IP) на входах NET/USB
            "shuffle_repeat": brand in ("onkyo", "pioneer") or (brand == "yamaha" and proto == "yxc"),
            "metadata": brand != "denon",                                # артист / альбом / обложка
            # таймер сна: у всех марок; старый Pioneer — если модель ответила на ?SAB
            "sleep": not (brand == "pioneer" and getattr(getattr(c, "state", None), "sleep_ok", None) is False),
        }

    @staticmethod
    def _public(d: dict, vmax: int) -> dict:
        """Стабильный контракт с приложением: только нужные поля, предсказуемые типы."""
        try:
            from .onkyo_codes import LISTENING
            lname = LISTENING.get(str(d.get("listening") or "").upper(), "")
        except Exception:   # noqa: BLE001
            lname = ""
        pos = d.get("pos")
        return {
            "online": bool(d.get("online")),
            "busy": bool(d.get("busy")),
            "standby": d.get("power") is False,
            "power": d.get("power"),
            "host": d.get("host") or "",
            "model": d.get("model") or "",
            "title": d.get("title") or "",
            "artist": d.get("artist") or "",
            "album": d.get("album") or "",
            "year": str(d.get("year") or ""),
            "cover": d.get("cover") or "",
            "quality": d.get("quality") or "",
            "source": d.get("source") or "",
            "book": _is_book(str(d.get("host") or "")),
            "input": d.get("input") or "",
            "other_input": bool(d.get("other_input")),
            "playing": d.get("playing"),
            "stream": bool(d.get("stream")),
            "pos": int(pos) if isinstance(pos, (int, float)) else None,
            "dur": int(d["dur"]) if isinstance(d.get("dur"), (int, float)) and d.get("dur") else None,
            "pos_age": round(float(d.get("pos_age") or 0.0), 2),
            "volume": d.get("volume"),
            "volume_max": vmax,
            "volume_unit": d.get("vol_unit") or 1,       # показание на дисплее ресивера = volume × volume_unit
            "volume_step": d.get("vol_step") or 1,       # шаг кнопок/крутилки в единицах volume
            "mute": d.get("mute"),
            "repeat": d.get("repeat"),
            "shuffle": d.get("shuffle"),
            "listening": str(d.get("listening") or ""),
            "listening_name": lname,
        }

    # ------------------------------------------------------------------ рассылка
    def snapshot(self) -> dict:
        s = self._last
        if s is None:
            self._refresh_base()
            s = self._compose()
        return _aged(s) if s else {"online": False}

    def _push_if_changed(self) -> None:
        snap = self._compose()
        now = time.time()
        sig = json.dumps({k: v for k, v in snap.items() if k not in ("pos", "pos_age")},
                         sort_keys=True, ensure_ascii=False)
        changed = sig != self._last_sig
        eff = None
        if snap.get("pos") is not None:
            eff = snap["pos"] + (snap.get("pos_age") or 0.0)
        if not changed and snap.get("playing") is True and eff is not None and self._last_eff_t:
            expected = self._last_eff + (now - self._last_eff_t)
            if abs(eff - expected) > 2.5:         # перемотка / рассинхрон
                changed = True
        if not changed:
            return
        self._seq += 1
        snap["seq"] = self._seq
        snap["ts"] = int(now * 1000)
        self._last_sig = sig
        self._last_eff, self._last_eff_t = (eff if eff is not None else 0.0), now
        with self._lock:
            self._last = snap
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(snap)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(snap)
                except Exception:   # noqa: BLE001
                    pass

    def _loop(self) -> None:
        if self.brand:
            # всё, что хаб зовёт из веб-панели (обложка, «Далее», адрес ресивера), должно смотреть на ЕГО ресивер
            try:
                _W()._REQ.brand = self.brand
            except Exception:   # noqa: BLE001
                pass
        while True:
            try:
                wait = TICK if self._subs else 5.0
                if self._resync_at:
                    wait = min(wait, max(0.02, self._resync_at - time.time()))
                self._wake.wait(timeout=wait)
                self._wake.clear()
                if not self._subs:
                    continue
                now = time.time()
                brand = self._brand()
                if (self._resync_at and now >= self._resync_at) or now >= self._next_resync:
                    self._resync_at = 0.0
                    self._refresh_base()
                    if brand == "onkyo":
                        period = RESYNC_PERIOD
                    elif time.time() - self._last_nudge < 60.0:      # события идут — опрос только страховочный
                        period = EVENT_SAFETY.get(brand, POLL_PERIOD)
                    else:
                        period = POLL_PERIOD
                    self._next_resync = time.time() + period
                time.sleep(DEBOUNCE)
                self._push_if_changed()
            except Exception:   # noqa: BLE001
                log.debug("appapi hub loop", exc_info=True)
                time.sleep(1.0)


def _aged(snap: dict) -> dict:
    """Снимок мог долго лежать (hub._last отдаётся новому подписчику как есть, очередь SSE, /state): пока трек играл,
    его pos_age «застыл» на моменте сборки, и приложение показывало позицию минуту-две назад. Перед отправкой
    доводим pos_age до «сейчас»: клиент считает позицию как pos + pos_age + время со своих часов с момента приёма."""
    try:
        ts = snap.get("ts")
        if snap.get("playing") is True and snap.get("pos") is not None and ts:
            now = time.time()
            extra = now - float(ts) / 1000.0
            if extra > 0.05:
                snap = dict(snap)
                snap["pos_age"] = round(float(snap.get("pos_age") or 0.0) + extra, 2)
                snap["ts"] = int(now * 1000)
    except Exception:   # noqa: BLE001
        log.debug("appapi: _aged", exc_info=True)
    return snap


hub = _Hub()
_HUBS: Dict[str, "_Hub"] = {}
_HUBS_LOCK = threading.Lock()
_HOOKS_ON = False


def _players():
    """Only devices discovered by this server, never a user-supplied SOAP URL."""
    from . import renderer_control as rc
    from urllib.parse import urlsplit
    rc.start_background_scan()
    with rc._LOCK:
        devices = list(rc._RENDERERS.values())
    result = {}
    for d in devices:
        ip = d.get("ip", "")
        try:
            if not ip or time.time()-d["last_seen"] > 180:
                continue
            if not d.get("supports") and "wiim" not in " ".join(str(d.get(k,"")) for k in ("name","model","manufacturer")).lower():
                continue
            url = urlsplit(d["avt_url"])
            if url.scheme in ("http", "https") and url.hostname == ip:
                result["dlna-" + ip] = d
        except (KeyError, ValueError):
            continue
    from . import wiim
    return wiim.devices(result, _W()._cfg().get("remote_control") or {})


class _PlayerHub(_Hub):
    def __init__(self, brand):
        super().__init__(brand)
        self.guard = threading.RLock()
        self.items, self.index, self.caption = [], -1, ""
        self.status = {}
        self.auto = False
        self.last_playing = False

    def _refresh_base(self):
        pass

    def _compose(self):
        with self.guard:
            d = _players().get(self.brand) or {}
            item = self.items[self.index] if self.index >= 0 else {}
            if d.get("wiim"):
                from .wiim import metadata
                item = dict(item, **metadata(item,self.status))
            state = self.status.get("state")
            out = self._public(dict(item, online=bool(d) and self.status.get("reachable",True), power=None, host=d.get("ip"),
                model=d.get("name"), source=self.status.get("source") or "DLNA", playing=state=="PLAYING",
                pos=self.status.get("pos"), dur=self.status.get("dur") or item.get("duration"),
                stream=bool(item.get("live")), volume=self.status.get("volume"),
                mute=self.status.get("mute")), 100)
            out.update(brand=self.brand, caps=dict(self._caps("dlna", None),
                       seek=not item.get("live"), sleep=False, modes=False))
            return out

    def _loop(self):
        from . import renderer_control as rc
        while True:
            self._wake.wait(2.5)
            self._wake.clear()
            if not self.has_subs() and not self.auto:
                continue
            try:
                d = _players().get(self.brand)
                with self.guard:
                    old = self.items, self.index, self.status
                from . import wiim
                info = wiim.status(d["ip"]) if d and d.get("wiim") else None
                if not info and d and d.get("avt_url"):
                    info = rc.position_info(d["ip"])
                if d and d.get("manual") and not info:
                    info = {"reachable":False,"state":""}
                elif info:
                    info = dict(info,reachable=True)
                with self.guard:
                    if old[0] is not self.items or old[1] != self.index or old[2] is not self.status:
                        continue
                    if not d or (info and info.get("reachable") is False):
                        self.auto = False
                    if info:
                        if d.get("wiim") and info.get("source") in ("Bluetooth","Line In","AirPlay","Spotify","Optical","HDMI","USB"):
                            self.auto = self.last_playing = False
                            self.items,self.index,self.caption = [],-1,""
                        state = info.get("state")
                        was = self.status
                        self.status = dict(was, **info)
                        if state == "STOPPED" and self.auto and self.last_playing:
                            self.auto = self.last_playing = False
                            if self.index+1 < len(self.items) and (not was.get("dur") or
                                    (was.get("pos") or 0) >= was["dur"]-6):
                                self._start_at(d, self.items, self.index+1, self.caption)
                        elif state:
                            self.last_playing = state == "PLAYING"
                    self._push_if_changed()
            except Exception:
                log.debug("DLNA player poll", exc_info=True)

    def queue_data(self):
        with self.guard:
            from .wiim_queue import locked,LOCKED
            if locked(self):
                return dict(ok=False,error=LOCKED,reason=LOCKED,locked=True,items=[],total=0,index=-1)
            return dict(ok=True, title=self.caption, index=self.index,total=len(self.items),
                items=[dict(it, key=str(i), playable=True, current=i==self.index)
                       for i,it in enumerate(self.items)])

    def _start_at(self, d, items, idx, title):
        from . import renderer_control as rc
        from xml.sax.saxutils import escape
        from urllib.parse import quote
        if not 0 <= idx < len(items):
            return {"ok":False,"error":"Нет трека в очереди"}
        item = items[idx]
        path = item.get("stream","")
        if not path.startswith("/stream/") or any(ch in path for ch in "\r\n"):
            return {"ok":False,"error":"Неверный адрес потока"}
        w = _W()
        cfg = w._cfg().get("server") or {}
        ip = w._STATE.get("announce_ip") or cfg.get("announce_ip")
        if not ip:
            return {"ok":False,"error":"Нет LAN-адреса сервера"}
        url = f"http://{ip}:{int(cfg.get('port') or 8200)}" + quote(path, safe="/%?=&:,+-._~")
        body = ("<InstanceID>0</InstanceID><CurrentURI>" + escape(url) +
                "</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>")
        if d.get("manual"):
            from . import wiim
            ok=wiim.play_url(d["ip"],url)
        else:
            ok, _ = rc._soap(d["avt_url"],"AVTransport","SetAVTransportURI",body)
        if not ok and d.get("wiim") and not d.get("manual"):
            from . import wiim
            ok=wiim.play_url(d["ip"],url)
            d=dict(d,manual=True)
        if not ok:
            return {"ok":False,"error":"Плеер отклонил адрес потока"}
        self.items, self.index, self.caption = items, idx, title
        self.status = dict(self.status,state="STOPPED",pos=0,dur=item.get("duration"))
        if d.get("wiim"):
            for field in ("artist","title","album","art","wave"):
                self.status.pop(field,None)
            from . import wiim
            wiim._cache.pop(d["ip"],None)
        self.auto = self.last_playing = False
        if d.get("manual"):
            self.auto = not item.get("live")
            self.status["state"]="PLAYING"
            self._wake.set()
            return {"ok":True}
        return self._command(d, "play", "")

    def _command(self,d,cmd,arg):
        from . import renderer_control as rc
        if cmd in ("repeat","shuffle","clear_queue","queue","insert_next","remove_queue"):
            from .wiim_queue import locked,LOCKED
            if locked(self):return dict(ok=False,error=LOCKED)
        if cmd in ("prev","next") and self.items:
            return self._start_at(d,self.items,self.index+(1 if cmd=="next" else -1),self.caption)
        if d.get("wiim"):
            from . import wiim
            if wiim.send(d["ip"],cmd,arg):
                if cmd in ("input","preset"):
                    self.items,self.index,self.caption = [],-1,""
                    self.auto = self.last_playing = False
                if cmd in ("play","pause","stop"):
                    self.status["state"]={"play":"PLAYING","pause":"PAUSED_PLAYBACK","stop":"STOPPED"}[cmd]
                    self.auto = bool(self.items and cmd=="play" and not self.items[self.index].get("live"))
                    self.last_playing = False
                self.status=dict(self.status)
                self._wake.set()
                return {"ok":True}
            if not d.get("avt_url"):
                return {"ok":False,"error":"Команда WiiM недоступна"}
        if cmd in ("pause","play","stop","next","prev"):
            ok,_ = rc.control(d["ip"], cmd)
            if ok:
                self.auto = bool(self.items and cmd=="play" and not self.items[self.index].get("live"))
                self.last_playing = False
                self.status = dict(self.status,state={"pause":"PAUSED_PLAYBACK","play":"PLAYING"}.get(cmd,"STOPPED"))
        elif cmd=="seek":
            ok,_=rc.seek(d["ip"],max(0,int(arg)))
            if ok:
                self.status=dict(self.status,pos=int(arg))
        elif cmd in ("vol_up","vol_down","vol_set","mute_toggle") and d.get("rc_url"):
            from urllib.parse import urlsplit
            if urlsplit(d["rc_url"]).hostname != d["ip"]:
                return {"ok":False,"error":"Другой адрес регулятора"}
            mute = cmd=="mute_toggle"
            field = "Mute" if mute else "Volume"
            base = "<InstanceID>0</InstanceID><Channel>Master</Channel>"
            def call(action, extra=""):
                return rc._soap(d["rc_url"],"RenderingControl",action+field,base+extra)
            if cmd=="vol_set":
                value=int(arg)
            else:
                ok,xml=call("Get")
                raw=rc._tag(xml,"Current"+field)
                if not ok or not raw:
                    return {"ok":False,"error":"Плеер не сообщил громкость"}
                value=int(raw.lower() in ("0","false")) if mute else int(raw)+(1 if cmd=="vol_up" else -1)
            value=max(0,min(100,value))
            ok,_=call("Set",f"<Desired{field}>{value}</Desired{field}>")
            if ok:
                self.status=dict(self.status,**{field.lower(): bool(value) if mute else value})
        else:
            return {"ok":False,"error":"Команда недоступна на DLNA-плеере"}
        self._wake.set()
        return {"ok":bool(ok),"error":"" if ok else "Плеер отклонил команду"}

    def action(self,ep,body):
        from . import local_play
        try:
            with self.guard:
                d = _players().get(self.brand)
                if not d:
                    return {"ok":False,"error":"DLNA-плеер недоступен"}
                if ep=="cmd":
                    return self._command(d,body.get("cmd"),body.get("arg"))
                if body.get("kind")=="queue":
                    from .wiim_queue import locked,LOCKED
                    if locked(self):return dict(ok=False,error=LOCKED)
                    return self._start_at(d,self.items,int(body["key"]),self.caption)
                q=local_play.resolve(body)
                if not q.get("ok"):
                    return q
                return self._start_at(d,q["items"],q["index"],q.get("title",""))
        except (KeyError,ValueError,TypeError):
            return {"ok":False,"error":"Неверный параметр DLNA"}


def hub_for(brand: Optional[str]) -> "_Hub":
    """Хаб конкретной марки (вкладка ресивера в приложении); без марки — общий, как раньше."""
    if not brand:
        return hub
    with _HUBS_LOCK:
        hb = _HUBS.get(brand)
        if hb is None:
            hb = _HUBS[brand] = _PlayerHub(brand) if brand.startswith("dlna-") else _Hub(brand)
    hb.start()
    return hb


def _all_hubs() -> List["_Hub"]:
    with _HUBS_LOCK:
        return [hub] + list(_HUBS.values())


def _install_hooks() -> None:
    """Сообщения ресиверов раздаём всем хабам: каждый сам отбросит чужие."""
    global _HOOKS_ON
    with _HUBS_LOCK:
        if _HOOKS_ON:
            return
        _HOOKS_ON = True
    try:
        from . import onkyo
        onkyo._MSG_HOOK = lambda c, resp: [hb.on_message(c, resp) for hb in _all_hubs()]
    except Exception:   # noqa: BLE001
        log.debug("appapi: не удалось повесить хук на onkyo", exc_info=True)
    for name in ("yamaha", "denon", "pioneer"):
        try:
            mod = __import__("dlna_emu." + name, fromlist=["x"])

            def _nudge(_client=None, _b=name):
                for hb in _all_hubs():
                    if hb.brand in (None, _b):
                        hb.nudge(_client)
            mod._CHANGE_HOOK = _nudge
        except Exception:   # noqa: BLE001
            log.debug("appapi: хук %s недоступен", name, exc_info=True)


_BRAND_TITLES = {"onkyo": "Onkyo", "yamaha": "Yamaha", "pioneer": "Pioneer", "denon": "Denon / Marantz"}


def _receivers() -> list:
    """Включённые ресиверы — по вкладке на каждый: [{id, name, model, host, online}]."""
    W = _W()
    out = []
    for b in getattr(W, "_BRANDS", ("onkyo", "yamaha", "pioneer", "denon")):
        try:
            if not W._brand_on(b):
                continue
            mgr = W._rx_module(b).manager
            act = getattr(mgr, "active", None)
            try:
                online = bool(mgr.is_online())
            except Exception:   # noqa: BLE001
                online = False
            out.append({"id": b, "name": _BRAND_TITLES.get(b, b.title()),
                        "model": str(getattr(act, "model", "") or "") if act else "",
                        "host": str(getattr(act, "host", "") or "") if act else "",
                        "online": online, "settings": "/" + b})
        except Exception:   # noqa: BLE001
            log.debug("appapi: receivers %s", b, exc_info=True)
    hosts = {r["host"] for r in out if r["online"]}
    for key, d in sorted(_players().items()):
        if d["ip"] not in hosts:
            out.append(dict(id=key, name="WiiM" if d.get("wiim") else "DLNA", model=d["name"], host=d["ip"], online=True))
    return out


def _req_brand(qs: dict, body: Optional[dict] = None) -> Optional[str]:
    """Марка из запроса приложения (?rx=yamaha или поле rx в JSON); только включённые марки."""
    W = _W()
    rx = str((qs.get("rx") or [""])[0] or (body or {}).get("rx") or "").strip().lower()
    try:
        if rx.startswith("dlna-"):
            return rx
        if rx in W._BRANDS and W._brand_on(rx):
            return rx
    except Exception:   # noqa: BLE001
        pass
    return None


# ======================================================================================
#  HTTP
# ======================================================================================

def _cfg_app() -> dict:
    try:
        return _W()._cfg().get("app") or {}
    except Exception:   # noqa: BLE001
        return {}


def _authorized(h, qs: dict) -> bool:
    token = str(_cfg_app().get("token") or "").strip()
    if not token:
        return True
    got = h.headers.get("Authorization", "") or ""
    if got.lower().startswith("bearer "):
        got = got[7:].strip()
    else:
        got = h.headers.get("X-Token") or (qs.get("token") or [""])[0]
    return hmac.compare_digest(str(got), token)


def _host() -> str:
    try:
        mgr = _W()._rx().manager
        return mgr.active.host if getattr(mgr, "active", None) else ""
    except Exception:   # noqa: BLE001
        return ""


def _sites() -> List[dict]:
    W = _W()
    out = []
    for site in W._SAVED_ROOT:
        cl = W._STATE.get(site)
        if cl is not None and (getattr(cl, "enabled", False) or (getattr(cl, "token", "") or "").strip()):
            out.append({"id": site, "title": _SITE_TITLES.get(site, site)})
    try:
        if W._fe_enabled() and W._fe_lib() is not None:
            out.append({"id": "files", "title": "Файлы (USB / NAS)"})
    except Exception:   # noqa: BLE001
        pass
    return out


def _info() -> dict:
    W = _W()
    srv = (W._cfg().get("server") or {})
    try:
        from . import __version__
    except Exception:   # noqa: BLE001
        __version__ = ""
    mgr = None
    try:
        mgr = W._rx().manager
    except Exception:   # noqa: BLE001
        pass
    online = False
    try:
        online = bool(mgr and mgr.is_online())
    except Exception:   # noqa: BLE001
        pass
    return {
        "ok": True, "app": "dlna-emu", "api": API_VERSION, "version": __version__,
        "name": str(srv.get("name") or "DLNA-emu"),
        "auth": bool(str(_cfg_app().get("token") or "").strip()),
        "remote_control": bool(W._eiscp_enabled()),
        "receiver": {"online": online, "host": _host(), "brand": W._rx_brand(),
                     "caps": _Hub._caps(W._rx_brand(), None),
                     "model": (getattr(getattr(mgr, "active", None), "model", "") or "") if mgr else ""},
        "sites": _sites(),
        "radio": W._STATE.get("radio") is not None,
        "features": ["lyrics", "browse", "radio_now", "radio_vt", "vt_fav", "modes", "restart", "webview", "where", "wave",
                     "search2", "open", "cover_proxy", "download", "local_flag", "save_current", "ui", "local_play", "queue_save", "receivers"],
        "ui": _ui_info(),
        "auth": _auth_problems(),
        "download": {"enabled": _dl_enabled()},
        "receivers": _receivers(),
    }


def _auth_problems() -> list:
    """Площадки, где вход не удался (токен просрочен / отозван): [{site, title, error}]."""
    try:
        from . import auth_watch
        return auth_watch.problems()
    except Exception:   # noqa: BLE001
        return []


def _auth_version() -> int:
    try:
        from . import auth_watch
        return auth_watch.version()
    except Exception:   # noqa: BLE001
        return 0


def _ui_info() -> dict:
    try:
        from . import mobile_ui
        return mobile_ui.ui_info()
    except Exception:   # noqa: BLE001
        log.debug("mobile ui info", exc_info=True)
        return {"skin": "", "version": ""}


def _library() -> dict:
    W = _W()
    out: dict = {"ok": True, "radio": [], "sites": _sites()}
    data = W._radio_stations_data(_host())
    if data.get("ok"):
        for p in data.get("playlists") or []:
            out["radio"].append({"kind": "radio", "id": p["id"], "title": p["title"], "count": len(p["stations"])})
        rec = data.get("vt_recent")
        if rec:
            out["radio"].append({"kind": "radio", "id": rec["id"], "title": rec["title"],
                                 "count": len(rec["stations"]), "recent": True})
        out["cur_pid"], out["cur_idx"] = data.get("cur_pid") or "", data.get("cur_idx", -1)
    return out


def _collection(kind: str, cid: str) -> dict:
    if kind != "radio":
        return {"ok": False, "error": "неизвестный тип подборки"}
    data = _W()._radio_stations_data(_host())
    if not data.get("ok"):
        return {"ok": False, "error": data.get("reason") or "радио не настроено"}
    pls = list(data.get("playlists") or [])
    if data.get("vt_recent"):
        pls.append(data["vt_recent"])
    pl = next((p for p in pls if p["id"] == cid), None)
    if pl is None:
        return {"ok": False, "error": "плейлист не найден"}
    cur_pid, cur_idx = data.get("cur_pid"), data.get("cur_idx", -1)
    items = [{"kind": "station", "pid": cid, "idx": s["i"], "title": s["name"], "artist": "",
              "current": cur_pid == cid and cur_idx == s["i"]} for s in pl["stations"]]
    return {"ok": True, "kind": kind, "id": cid, "title": pl["title"], "count": len(items), "items": items}


def _queue() -> dict:
    W = _W()
    if not W._eiscp_enabled():
        return {"ok": False, "error": "удалённое управление выключено"}
    q = W._queue_for_host(_host())
    if not q.get("ok"):
        return {"ok": False, "error": q.get("reason") or "очередь недоступна"}
    path = {}
    try:
        path = W._queue_path_for_host(_host()) or {}
    except Exception:   # noqa: BLE001
        path = {}
    return {"ok": True, "title": q.get("title") or "", "index": q.get("index", 0), "total": q.get("total", 0),
            "items": q.get("items") or [],
            "folder": (path.get("folder") or "") if path.get("ok") else "",
            "chain": (path.get("chain") or []) if path.get("ok") else []}


def _play(body: dict) -> dict:
    W = _W()
    if not W._eiscp_enabled():
        return {"ok": False, "error": "удалённое управление выключено"}
    kind = str(body.get("kind") or "")
    if kind == "radio":
        return W._radio_play_station(str(body.get("pid") or ""), int(body.get("idx", -1)))
    if kind == "queue":
        return W._play_net_track(str(body.get("key") or ""))
    if kind == "file":
        return W._files_play(str(body.get("id") or body.get("cid") or ""))
    if kind == "browse":
        return _play_browse(body)
    if kind == "vtuner":
        return W._vtuner_play({"id": str(body.get("id") or ""), "k": str(body.get("k") or ""),
                               "name": str(body.get("name") or "")})
    if kind == "search":
        artist, title = str(body.get("artist") or ""), str(body.get("title") or "")
        stype = str(body.get("type") or "track")
        if stype not in ("track", "album", "artist"):
            stype = "track"
        form = {"site": str(body.get("site") or ""), "type": stype, "track_id": str(body.get("id") or ""),
                "title": (artist + " \u2014 " if artist else "") + title, "artist": artist,
                "duration": str(body.get("duration") or 0), "query": str(body.get("query") or ""),
                "page_url": str(body.get("page_url") or ""), "album": str(body.get("album") or ""),
                "name": title, "album_id": str(body.get("album_id") or "")}
        if stype == "album":                       # ▶ на карточке альбома: с первого трека папки
            form["album_id"] = str(body.get("id") or "")
        elif stype == "artist":
            form["artist_id"] = str(body.get("id") or "")
        if body.get("list_artist_id"):             # ▶ на треке со страницы исполнителя — дальше играет его список
            form["list_artist_id"] = str(body.get("list_artist_id"))
            form["list_artist_title"] = str(body.get("list_artist_title") or "")
        if body.get("search_tracks") and stype=="track" and not form.get("list_artist_id"):
            form["search_tracks"]=body["search_tracks"]
        if form["site"] == "files" and not form.get("search_tracks"):
            return W._files_play(form["track_id"])
        return W._search_play(form)
    return {"ok": False, "error": "неизвестный вид запуска"}


# ----------------------------------------------------------------------------------------------- поиск (v2)

SEARCH_PER_PAGE = 30
SEARCH_CAP = 300                      # глубже клиенты площадок не отдают; дальше «Показать ещё» не предлагаем
_COVER_SITES = ("deezer", "yandex", "kion", "zvuk", "drivemusic", "zaycev", "promodj")


def _site_cover(site: str, tid: str) -> str:
    """Относительная обложка трека на DLNA-порту; приложение достаёт её через /app/v1/cover."""
    if site in _COVER_SITES and tid:
        return f"/cover/{site}/{tid}"
    return ""


# ---------- картинки поиска: ссылка площадки, а не открылась — Deezer → Яндекс → Звук ----------

_ART_HOSTS = ("dzcdn.net", "deezer.com", "yandex.net", "zvuk.com", "zaycev.net", "promodj.com", "kion.ru", "mts.ru")


def _art(kind: str, name: str, artist: str = "", own: str = "") -> str:
    """Путь обложки для приложения (его разбирает _cover_proxy)."""
    from urllib.parse import quote

    def enc(v: str) -> str:          # точки тоже кодируем: «..» в пути запрещены
        return quote(v or "", safe="").replace(".", "%2E")
    return f"/cover/art?kind={kind}&name={enc(name[:80])}&artist={enc(artist[:80])}&u={enc(own[:400])}"


def _fetch_image(url: str):
    """(байты, mime) или None."""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = r.read(8 * 1024 * 1024)
            mime = r.headers.get("Content-Type") or "image/jpeg"
    except Exception as e:   # noqa: BLE001
        log.debug("app art %s: %s", url, e)
        return None
    return (data, mime) if data and mime.startswith("image/") else None


def _art_proxy(h, p: str) -> None:
    from urllib.parse import parse_qs, quote, urlsplit
    from . import search_art
    W = _W()
    q = parse_qs(p.partition("?")[2])

    def one(k: str) -> str:
        return (q.get(k) or [""])[0]
    own, got = one("u"), None
    if own.startswith("/cover/") and not own.startswith("/cover/art") and ".." not in own:
        try:
            port = int(W._STATE.get("dlna_port") or (W._cfg().get("server") or {}).get("port") or 8200)
        except (TypeError, ValueError):
            port = 8200
        got = _fetch_image(f"http://{W._STATE.get('dlna_host') or '127.0.0.1'}:{port}{quote(own, safe='/%')}")
    elif own.startswith("https://"):             # только сайты площадок: адрес приходит от клиента
        host = urlsplit(own).hostname or ""
        if any(host == d or host.endswith("." + d) for d in _ART_HOSTS):
            got = _fetch_image(own)
    if got is None:
        url = search_art.resolve(one("kind"), one("name"), one("artist"),
                                 clients=(W._STATE.get("yandex"), W._STATE.get("zvuk")))
        got = _fetch_image(url) if url else None
    if got is None:
        h._send_json({"ok": False, "error": "нет обложки"}, 404)
        return
    data, mime = got
    h.send_response(200)
    h.send_header("Content-Type", mime)
    h.send_header("Content-Length", str(len(data)))
    h.send_header("Cache-Control", "public, max-age=86400")
    h.send_header("Connection", "close")
    h.end_headers()
    try:
        h.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass
    h.close_connection = True


def _is_book(host: str) -> bool:
    """Ресивер сейчас играет аудиокнигу (текст песни ей не нужен)."""
    try:
        from .server import get_active_clients
        return any(c.get("ip") == host and c.get("service") == "akniga" for c in get_active_clients())
    except Exception:   # noqa: BLE001
        return False


def _track_json(site: str, tr) -> dict:
    tid = str(getattr(tr, "id", "") or "")
    return {
        "id": tid,
        "artist": (getattr(tr, "artist", "") or "").strip(),
        "title": (getattr(tr, "title", "") or "").strip() or tid,
        "album": getattr(tr, "album", "") or "",
        "album_id": str(getattr(tr, "release_id", "") or getattr(tr, "album_id", "") or ""),
        "duration": int(getattr(tr, "duration", 0) or 0),
        "page_url": getattr(tr, "page_url", "") or "",
        "cover": _art("track", (getattr(tr, "title", "") or "").strip(), (getattr(tr, "artist", "") or "").strip(),
                      _site_cover(site, tid)),
    }


def _site_tracks(cl, site: str, q: str, page: int) -> Tuple[list, bool]:
    """Одна страница треков поиска и признак «есть ещё». Клиенты площадок умеют только «первые N», поэтому
    запрашиваем page*N и отдаём срез; у Zaycev/PromoDJ — настоящие страницы сайта."""
    per = SEARCH_PER_PAGE
    if site == "zaycev" and hasattr(cl, "search_tracks_page"):
        items, pages = cl.search_tracks_page(q, page=page, limit=per)
        return list(items or []), bool(items) and (pages == 0 or page < pages)
    if site == "promodj" and hasattr(cl, "search"):
        items, pages = cl.search(q, page=page)
        return list(items or []), bool(items) and (pages == 0 or page < pages)
    lim = min(page * per, SEARCH_CAP)
    items = list(cl.search_tracks(q, limit=lim) or [])
    seen: set = set()
    uniq = []
    for t in items:
        k = str(getattr(t, "id", "") or "")
        if k and k not in seen:
            seen.add(k)
            uniq.append(t)
    chunk = uniq[(page - 1) * per: page * per]
    return chunk, len(items) >= lim and lim < SEARCH_CAP


def _site_cards(cl, site: str, q: str) -> Tuple[list, list]:
    """Карточки исполнителей и альбомов (как в веб-поиске) — только для первой страницы."""
    from . import search_art
    artists: list = []
    albums: list = []
    if hasattr(cl, "search_artists") and site in ("deezer", "yandex", "kion", "zvuk", "drivemusic", "zaycev"):
        try:
            for a in (cl.search_artists(q, limit=15) or [])[:15]:
                aid = str(a.get("id") or "")
                if not aid:
                    continue
                nb = a.get("nb_album") or 0
                artists.append({"id": aid, "title": (a.get("name") or "").strip() or aid,
                                "subtitle": f"альбомов: {nb}" if nb else "", "cover": _art("artist", (a.get("name") or "").strip(), "",
                                              search_art.direct_url(a, "artist"))})
        except Exception as e:   # noqa: BLE001
            log.warning("app search artists %s: %s", site, e)
    if hasattr(cl, "search_albums") and site in ("deezer", "yandex", "kion", "zvuk"):
        try:
            for al in (cl.search_albums(q, limit=15) or [])[:15]:
                aid = str(al.get("id") or "")
                if not aid:
                    continue
                sub = " · ".join(x for x in (str(al.get("artist") or ""), str(al.get("year") or "")[:4]) if x)
                albums.append({"id": aid, "title": al.get("title") or "—", "subtitle": sub,
                               "cover": _art("album", al.get("title") or "", str(al.get("artist") or ""),
                                             search_art.direct_url(al, "album"))})
        except Exception as e:   # noqa: BLE001
            log.warning("app search albums %s: %s", site, e)
    return artists, albums


def _search(site: str, q: str, page: int = 1, cards: bool = True) -> dict:
    W = _W()
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1
    q = (q or "").strip()
    per = SEARCH_PER_PAGE
    if site == "files":
        r = W._api_files_search(q, limit=min(page * per, SEARCH_CAP))
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "ошибка поиска"}
        allt = r.get("tracks") or []
        chunk = allt[(page - 1) * per: page * per]
        cov = getattr(W._STATE.get("tree"), "covers_svc", None)
        for t in chunk:
            try:
                fid = cov.register_file_path(W._fe_cid_path(t.get("id") or "")) if cov is not None else ""
                t["cover"] = f"/cover/file/{fid}" if fid else ""
            except Exception:   # noqa: BLE001
                t["cover"] = ""
        more = len(allt) >= min(page * per, SEARCH_CAP) and page * per < SEARCH_CAP and \
            (r.get("total") is None or int(r.get("total") or 0) > page * per)
        return {"ok": True, "site": site, "page": page, "has_more": bool(more), "tracks": chunk,
                "artists": [], "albums": []}
    if site not in W._SAVED_ROOT:
        return {"ok": False, "error": "на этой площадке поиск треков не поддерживается"}
    if len(q) < 2:
        return {"ok": True, "site": site, "page": page, "has_more": False, "tracks": [], "artists": [], "albums": []}
    cl = W._STATE.get(site)
    if cl is None or not (getattr(cl, "enabled", False) or (getattr(cl, "token", "") or "").strip()):
        return {"ok": False, "error": "площадка не подключена"}
    try:
        items, more = _site_tracks(cl, site, q, page)
    except Exception as e:   # noqa: BLE001
        log.warning("app search %s: %s", site, e)
        return {"ok": False, "error": f"ошибка поиска: {e}"}
    if site == "zvuk" and not items:
        pause = getattr(cl, "pause_message", "")
        if pause:
            return {"ok": False, "error": pause}
    artists, albums = _site_cards(cl, site, q) if (page == 1 and cards) else ([], [])
    return {"ok": True, "site": site, "page": page, "has_more": bool(more),
            "tracks": [_track_json(site, t) for t in items if getattr(t, "id", "")],
            "artists": artists, "albums": albums}


def _open(site: str, kind: str, ident: str, tab: str, page: int, alb: str) -> dict:
    """Карточка исполнителя / альбома — как «провалиться» в карточку в веб-поиске."""
    W = _W()
    if not ident:
        return {"ok": False, "error": "не указан исполнитель или альбом"}
    r = W._search_open_data(site, kind, ident, tab=tab, page=page, alb=alb)
    if not r.get("ok"):
        return {"ok": False, "error": r.get("error") or "не удалось загрузить"}
    r["site"], r["id"] = site, ident
    r["tracks"] = [_track_json(site, t) for t in r.get("tracks") or []]
    who = next((t["artist"] for t in r["tracks"] if t.get("artist")), "")
    r["albums"] = [{"id": a.get("id") or "", "title": a.get("title") or "—", "year": a.get("year") or "",
                    "nb": a.get("nb") or 0, "single": bool(a.get("single")), "cover": _art("album", a.get("title") or "", who, a.get("cover") or "")}
                   for a in r.get("albums") or []]
    return r


# ------------------------------------------------------------------------------------------------ обложки

def _cover_proxy(h, qs: dict) -> None:
    """Обложка с DLNA-порта (localhost) через порт API. Приложению не нужно знать адрес, который сервер сам
    определил для DLNA (у роутеров с несколькими интерфейсами он бывает недоступен с телефона)."""
    import urllib.error
    import urllib.request
    from urllib.parse import quote
    W = _W()
    p = (qs.get("p") or [""])[0]
    if not p.startswith("/cover/") or ".." in p or len(p) > 1500:
        h._send_json({"ok": False, "error": "не обложка"}, 404)
        return
    if p.startswith("/cover/art?"):
        _art_proxy(h, p)
        return
    try:
        port = int(((W._cfg().get("server") or {}).get("port")) or 8200)
    except (TypeError, ValueError):
        port = 8200
    try:
        path_, _, query_ = p.partition("?")       # у обложек радио бывает «?v=<версия по ICY-названию>»
        # крупная обложка — только для большой картинки на экране воспроизведения; миниатюрам списков (sm=1) —
        # обычная: она уже в кэше от ресивера и приходит сразу, а не десятками холодных загрузок 1000x1000
        if (qs.get("sm") or [""])[0] != "1":
            query_ = (query_ + "&" if query_ else "") + "hq=1"
        target = f"http://127.0.0.1:{port}{quote(path_, safe='/')}" + (("?" + quote(query_, safe="=&")) if query_ else "")
        with urllib.request.urlopen(target, timeout=15) as r:
            data = r.read(8 * 1024 * 1024)
            mime = r.headers.get("Content-Type") or "image/jpeg"
    except urllib.error.HTTPError as e:
        h._send_json({"ok": False, "error": f"нет обложки ({e.code})"}, 404)
        return
    except Exception as e:   # noqa: BLE001
        log.debug("app cover %s: %s", p, e)
        h._send_json({"ok": False, "error": "обложка недоступна"}, 502)
        return
    dyn = p.startswith("/cover/radio/")
    h.send_response(200)
    h.send_header("Content-Type", mime)
    h.send_header("Content-Length", str(len(data)))
    h.send_header("Cache-Control", "no-store" if dyn else "public, max-age=86400")
    h.send_header("Connection", "close")
    h.end_headers()
    try:
        h.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass
    h.close_connection = True


# ----------------------------------------------------------------------------------------------- загрузки

def _dl_enabled() -> bool:
    try:
        return bool(_W()._dl_enabled())
    except Exception:   # noqa: BLE001
        return False


def _downloads() -> dict:
    W = _W()
    from .downloader import FORMATS, formats_for
    sites = {s: formats_for(s, W._STATE.get(s)) for s in FORMATS
             if s != "akniga" and W._STATE.get(s) is not None}
    return {"ok": True, "enabled": _dl_enabled(), "dir": str(((W._cfg().get("download") or {}).get("dir")) or ""),
            "sites": sites, "jobs": W._dl_mgr().snapshot()[:12]}


def _download(body: dict) -> dict:
    """Скачать трек / альбом в хранилище сервера (Настройки → Загрузки). Формат пустой — лучший из доступных."""
    W = _W()
    from .downloader import resolve_format
    site = str(body.get("site") or "").lower()
    kind = str(body.get("kind") or "track")
    if kind not in ("track", "album", "album_of_track"):
        return {"ok": False, "error": "неизвестный вид загрузки"}
    fmt = str(body.get("fmt") or "") or resolve_format(site, "flac")
    return W._dl_mgr().enqueue(kind, site, str(body.get("id") or ""), fmt, str(body.get("artist") or ""),
                               str(body.get("title") or ""), str(body.get("album") or ""),
                               str(body.get("page_url") or ""))


def _dl_file(h, qs: dict) -> None:
    """Трек файлом — приложение сохраняет его на телефон. Без временных файлов на сервере (на роутере /tmp — это ОЗУ):
    поток площадки идёт напрямую в ответ. Для локальных файлов (site=files) — сам файл."""
    import os
    from urllib.parse import quote
    from . import downloader as D
    W = _W()
    q1 = lambda k: (qs.get(k) or [""])[0]   # noqa: E731
    site, tid = q1("site").lower(), q1("id")
    artist, title = q1("artist"), q1("title")
    name_base = D.sanitize(f"{artist} - {title}" if artist and title else (title or artist or tid or "track"))

    def _begin(ext: str, mime: str, length: int = 0) -> None:
        h.send_response(200)
        h.send_header("Content-Type", mime or "application/octet-stream")
        if length:
            h.send_header("Content-Length", str(length))
        fn = f"{name_base}.{ext}"
        h.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(fn, safe=""))
        h.send_header("X-File-Name", quote(fn, safe=""))
        h.send_header("Connection", "close")
        h.end_headers()
        h.close_connection = True

    if site == "files":
        real = W._fe_resolve(tid, W._fe_roots()) if W._fe_lib() is not None else None
        if not real or not os.path.isfile(real):
            h._send_json({"ok": False, "error": "файл не найден"}, 404)
            return
        from .files_lib import mime_for
        ext = os.path.splitext(real)[1].lstrip(".") or "mp3"
        name_base = D.sanitize(os.path.splitext(os.path.basename(real))[0])
        _begin(ext, mime_for(real), os.path.getsize(real))
        try:
            with open(real, "rb") as f:
                while True:
                    ch = f.read(64 * 1024)
                    if not ch:
                        break
                    h.wfile.write(ch)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        return

    cl = W._STATE.get(site)
    if site not in D.FORMATS or site == "akniga" or cl is None or not tid:
        h._send_json({"ok": False, "error": "этот трек нельзя скачать"}, 404)
        return
    fmt = q1("fmt") or D.resolve_format(site, "flac")
    want = next((qv for f, _l, qv in D.FORMATS.get(site, []) if f == fmt), None)
    mgr = W._dl_mgr()
    with mgr._mlock:                              # та же блокировка подмены quality, что у менеджера загрузок
        lock = mgr._qlocks.setdefault(site, threading.Lock())
    with lock:                                    # quality подменяется только на время открытия потока
        old = getattr(cl, "quality", None)
        try:
            if want and hasattr(cl, "quality"):
                cl.quality = want
            if site == "drivemusic" and q1("page_url") and hasattr(cl, "register_track"):
                cl.register_track(tid, q1("page_url"))
            result = cl.open_stream(tid)
        except Exception as e:   # noqa: BLE001
            log.warning("app dl_file %s/%s: %s", site, tid, e)
            result = None
        finally:
            if want and hasattr(cl, "quality"):
                cl.quality = old
    norm = D._chunks(result)
    if norm is None:
        h._send_json({"ok": False, "error": "сервис не отдал поток (нет доступа или трек недоступен)"}, 502)
        return
    it, mime, close, expected = norm
    try:
        first = b""
        for ch in it:
            if ch:
                first = ch
                break
        if not first:
            h._send_json({"ok": False, "error": "получен пустой файл"}, 502)
            return
        ext = D._sniff_ext(first[:12]) or D._MIME_EXT.get((mime or "").split(";")[0].strip().lower(), "") or "mp3"
        body = itertools.chain([first], it)
        length = expected
        if ext in ("mp3", "flac"):
            # теги и обложка — как при загрузке в хранилище сервера (+ SOURCE), вставляются прямо в поток
            try:
                from . import tagger
                hints = {k: q1(k) for k in ("artist", "title", "album", "page_url") if q1(k)}
                meta, cover = tagger.collect(site, tid, cl, hints)
                if meta.get("title") or meta.get("artist"):
                    body = tagger.tag_stream(body, meta, cover)
                    length = 0                               # размер меняется — без Content-Length
            except Exception as e:   # noqa: BLE001
                log.warning("теги для dl_file %s/%s: %s", site, tid, e)
        _begin(ext, {"flac": "audio/flac", "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg",
                     "wav": "audio/wav"}.get(ext, "application/octet-stream"), length)
        for ch in body:
            if ch:
                h.wfile.write(ch)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass
    finally:
        try:
            close()
        except Exception:   # noqa: BLE001
            pass


# --------------------------------------------------------------------- что играет: площадка, id, подмена файлом

_STREAM_SITES = ("deezer", "yandex", "kion", "zvuk", "drivemusic", "zaycev")


def _playing_extra(host: str) -> dict:
    """Дополнительные поля состояния: площадка и id трека (для «Скачать») и признак «играет с локальных файлов»:
    local='match' — трек площадки подменён найденным файлом на накопителе, local='file' — это и есть локальный файл."""
    out = {"site": "", "tid": "", "local": "", "local_name": ""}
    try:
        from .server import get_active_clients
        cl = next((c for c in get_active_clients() if c.get("ip") == host), None) or {}
    except Exception:   # noqa: BLE001
        return out
    service = str(cl.get("service") or "")
    if service in _STREAM_SITES:
        out["site"], out["tid"] = service, str(cl.get("track_id") or "")
    if str(cl.get("source") or "") == "usb":
        import os
        out["local"] = "match"
        out["local_name"] = os.path.basename(str(cl.get("usb_path") or ""))
    elif service in ("usb", "local", "file", "files"):
        import os
        out["local"] = "file"
        out["local_name"] = os.path.basename(str(cl.get("path") or ""))
    return out



def _lyrics(qs: dict) -> dict:
    q = lambda k: (qs.get(k) or [""])[0]   # noqa: E731
    try:
        dur = float(q("duration") or 0)
    except ValueError:
        dur = 0.0
    from . import lyrics as _lyr
    return _lyr.get_lyrics(q("artist"), q("title"), q("album"), dur, refresh=q("refresh") == "1")


def _browse(oid: str, start: int, local: bool = False) -> dict:
    """«Каталоги»: одна папка дерева сервера в JSON — те же данные, что рисует веб-вкладка «Каталоги»."""
    import os
    W = _W()
    tree = W._STATE.get("tree")
    if tree is None:
        return {"ok": False, "error": "каталог недоступен"}
    remote = bool(W._eiscp_enabled())
    # Ресивер без удалённого управления: каталог всё равно листается (только чтение) —
    # им можно пользоваться, чтобы сохранить список в «Недослушанное»; играть отсюда нельзя.
    if remote and not local and not W._receiver_online():      # local — слушают на телефоне, ресивер не нужен
        return {"ok": False, "error": "ресивер не в сети — каталоги доступны, только когда он отвечает"}
    oid = W._flow_wave_parent(oid or "0")
    if oid != "0":
        chain = W._trail_by_descent(tree, oid)
        if chain:
            W._learn_trail(chain)
            oid = chain[-1]["id"]
    start = max(0, int(start or 0))
    if hasattr(tree, "set_request_client"):
        tree.set_request_client(W._current_save_ip(), readonly=True)
    try:
        items_xml, count, total = tree.browse(oid, start, W._BROWSE_PAGE)
        rows = W._parse_didl(items_xml or "")
        arts = W._didl_arts(items_xml or "")
    except Exception as e:   # noqa: BLE001
        return {"ok": False, "error": str(e)}
    finally:
        if hasattr(tree, "set_request_client"):
            tree.set_request_client("")
    base = ""
    try:
        base = (getattr(tree, "base_url", None) or "").rstrip("/")
    except Exception:   # noqa: BLE001
        pass
    if not base:
        srv = (W._cfg().get("server") or {})
        announce = W._STATE.get("announce_ip") or srv.get("announce_ip") or ""
        if announce:
            base = f"http://{announce}:{srv.get('port') or 8200}"
    with W._BROWSE_LOCK:
        for i, (_k, cid, _pid, title, _res) in enumerate(rows):
            if cid:
                W._BROWSE_TREE[cid] = (oid, title, start + i)
    if oid.startswith("zvuk:") and not rows:
        msg = getattr(W._STATE.get("zvuk"), "pause_message", "")
        if msg:
            return {"ok": False, "error": msg}
    if oid.startswith("akniga:book:") and not start and not any(
            row[0] != "container" and not row[1].startswith("savecur:") for row in rows):
        return {"ok": False, "error": W._AK_UNAVAILABLE}
    trail, known = W._browse_trail(oid)
    folders, tracks = [], []
    for i, (kind, cid, _pid, title, res) in enumerate(rows):
        if cid.startswith("savecur:"):
            continue          # пункт для ресивера; индекс i сохраняем (нумерация как у ресивера)
        if kind == "container":
            fd = {"id": cid, "title": title, "local": cid == "files" or cid.startswith("files:")}
            if cid.startswith("deezer:flowcfg:"):
                # волну Flow включают сразу, не открывая список слотов
                wf = W._flow_wave_play_fields(oid, cid, title, start + i, base, trail, known)
                fd.update({"wave": True, "wave_id": wf["id"], "wave_url": wf["url"], "wave_trail": wf["trail"]})
            folders.append(fd)
            continue
        if not res and base:
            res = f"{base}/stream/{cid.replace(':', '/', 1)}"
        art = arts.get(cid, "")
        m_ = W._STREAM_ID_RE.search(res or "")
        if not art and m_ and m_.group(1) in W._COVER_SITES:
            art = f"/cover/{m_.group(1)}/{m_.group(2)}"
        art = W._dlna_cover_url(art) if art else ""
        artist, sep, name = title.partition(" \u2014 ")
        if not sep:
            artist, name = "", title
        tracks.append({"id": cid, "title": name.strip(), "artist": artist.strip(), "full": title,
                       "cover": art, "url": res, "idx": start + i})
    parent = {"id": "0", "title": "Корень"}
    if oid not in ("", "0"):
        if len(trail) >= 2:
            parent = {"id": trail[-2]["id"], "title": trail[-2]["title"]}
        else:
            hist = W._BROWSE_TREE.get(oid)
            if hist and hist[0] not in ("", "0"):
                parent = {"id": hist[0], "title": (W._BROWSE_TREE.get(hist[0]) or ("", "выше"))[1]}
    local_dir = bool((oid == "files" or oid.startswith("files:")) and W._fe_lib() is not None)
    # «💾 Сохранить, чтобы продолжить»: показывать в любом списке стриминга с треками (не в волнах/Flow,
    # не в локальных файлах, не в самом «Недослушанном»). Кнопка только сохраняет — по каталогу не ходит.
    can_save = bool(tracks) and not local_dir and bool(tree.current_save_allowed(oid))
    return {"ok": True, "id": oid, "root": oid in ("", "0"), "remote": remote, "can_save_current": can_save,
            "title": (trail[-1]["title"] if trail else "Каталоги"),
            "parent": None if oid in ("", "0") else parent,
            "chain": [{"id": n["id"], "title": n["title"]} for n in trail],
            "trail": json.dumps([{"title": n["title"], "index": n["index"]} for n in trail], ensure_ascii=False)
            if (known or oid in ("", "0")) else "",
            "start": start, "total": total, "count": count,
            "editable": bool((oid == "files" or oid.startswith("files:")) and W._fe_enabled() and W._fe_lib() is not None),
            "local_dir": bool((oid == "files" or oid.startswith("files:")) and W._fe_lib() is not None),
            "folders": folders, "tracks": tracks}


def _radio_now() -> dict:
    W = _W()
    if not W._eiscp_enabled():
        return {"ok": False, "reason": "удалённое управление выключено"}
    return W._radio_now_data(_host())


def _radio_vt(by: str, path: str) -> dict:
    return _W()._radio_vt_data(by or "Format", path or "")


def _vt_playlists() -> dict:
    return _W()._vt_playlists_data()


def _play_browse(body: dict) -> dict:
    W = _W()
    mgr = W._rx().manager
    if not mgr.is_online():
        return {"ok": False, "error": "ресивер не в сети"}
    tid = str(body.get("id") or "")
    title = str(body.get("title") or tid)
    url = str(body.get("url") or "").strip()
    parent = str(body.get("parent") or "0")
    try:
        idx = int(body.get("idx"))
    except (TypeError, ValueError):
        idx = None
    if not W._PLAY_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "ресивер ещё выполняет предыдущую команду — подождите пару секунд"}
    try:
        res = W._play_on_receiver(mgr, parent, title, url, idx, str(body.get("trail") or ""))
    finally:
        W._PLAY_LOCK.release()
    return {"ok": bool(res.get("ok")), "error": str(res.get("error") or "")}


def _where() -> dict:
    """Откуда играет текущий трек — как это определяет мини-поиск веб-страницы «Воспроизведение»:
    площадка (deezer, yandex…) или «files» для локальных файлов; для радио и прочего — пусто."""
    try:
        from .server import get_active_clients
        clients = get_active_clients()
    except Exception:   # noqa: BLE001
        clients = []
    host = _host()
    cl = next((c for c in clients if c.get("ip") == host), None) or {}
    service = str(cl.get("service") or "")
    source = str(cl.get("source") or "")
    if source != "usb" and service in ("usb", "local", "file", "files"):
        site = "files"
    elif service in ("deezer", "drivemusic", "yandex", "kion", "zvuk", "zaycev"):
        site = service
    else:
        site = ""
    return {"ok": True, "site": site, "service": service}


def _modes() -> dict:
    """Режимы звука для быстрого меню: {current, name, modes:[{id,text}], brand}. Список зависит от марки."""
    W = _W()
    if not W._eiscp_enabled():
        return {"ok": False, "error": "удалённое управление выключено"}
    mgr = W._rx().manager
    d = mgr.live_state() or {}
    brand = W._rx_brand()
    raw = d.get("lm_learned") or d.get("programs") or d.get("modes") or []
    modes = []
    for it in raw:
        if isinstance(it, dict):
            mid = str(it.get("id") if it.get("id") is not None else it.get("text") or "")
            modes.append({"id": mid, "text": str(it.get("text") or mid)})
        else:
            modes.append({"id": str(it), "text": str(it)})
    cur = str(d.get("listening") or d.get("sound_program") or "")
    return {"ok": True, "brand": brand, "current": cur, "name": str(d.get("listening_name") or cur),
            "modes": modes}


def _cmd(body: dict, hb: Optional["_Hub"] = None) -> dict:
    cmd = str(body.get("cmd") or "").strip()
    arg = str(body.get("arg") if body.get("arg") is not None else "").strip()
    if cmd not in ALLOWED_CMDS:
        return {"ok": False, "error": f"команда «{cmd}» не поддерживается приложением"}
    W = _W()
    if not W._eiscp_enabled():
        return {"ok": False, "error": "удалённое управление выключено"}
    if cmd == "listen" and W._rx_brand() != "onkyo":
        cmd = "sound_program"            # Yamaha / Denon / Pioneer называют это иначе
    res = W._receiver_command(W._rx().manager, cmd, arg)
    if not isinstance(res, dict):
        res = {"ok": bool(res)}
    (hb or hub).after_command(cmd, arg, bool(res.get("ok")))
    out = {"ok": bool(res.get("ok")), "error": res.get("error") or ""}
    if cmd == "sleep" and isinstance(res.get("sleep"), int):
        out["sleep"] = res["sleep"]      # сколько минут ресивер реально поставил (Yamaha/Pioneer округляют)
    return out


_FILE_OPS = {"stat": "stat", "delete": "delete", "tags_get": "tags/get", "tags_set": "tags/set"}
_FILES_MAX_ITEMS = 50       # за один запрос из приложения


def _files(op: str, body: dict) -> dict:
    """Удаление файлов и правка тегов треков из папок эмулятора — тот же код, что у веб-панели (/api/files/*),
    но с авторизацией по токену приложения. Из приложения удаляются только файлы, не папки."""
    import os
    W = _W()
    if op not in _FILE_OPS:
        return {"ok": False, "error": "неизвестный метод"}
    items = body.get("items")
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except ValueError:
            items = []
    if not isinstance(items, list) or not items:
        return {"ok": False, "error": "ничего не выбрано"}
    items = [str(x) for x in items[:_FILES_MAX_ITEMS]]
    form: Dict[str, str] = {"items": json.dumps(items, ensure_ascii=False)}
    if op == "delete":
        if not W._fe_enabled() or W._fe_lib() is None:
            return {"ok": False, "error": "редактирование файлов выключено (config.yaml → files.edit)"}
        roots = W._fe_roots()
        for cid in items:
            p = W._fe_resolve(cid, roots)
            if p is not None and os.path.isdir(p) and not os.path.islink(p):
                return {"ok": False, "error": "папки из приложения не удаляются — только файлы"}
    if op == "tags_set":
        ch = body.get("changes")
        if isinstance(ch, str):
            try:
                ch = json.loads(ch)
            except ValueError:
                ch = {}
        if not isinstance(ch, dict) or not ch:
            return {"ok": False, "error": "нет изменений"}
        form["changes"] = json.dumps({str(k): str(v) for k, v in ch.items()}, ensure_ascii=False)
    return W._fe_handle("/api/files/" + _FILE_OPS[op], form)


def _serve_events(h, hb: Optional["_Hub"] = None) -> None:
    hb = hb or hub
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Connection", "close")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()
    h.close_connection = True
    sub = hb.subscribe()
    try:
        ui = _ui_info()
        hello = json.dumps({"api": API_VERSION, "name": str((_W()._cfg().get("server") or {}).get("name") or "DLNA-emu"),
                            "ui": ui, "auth": _auth_problems(), "receivers": _receivers(),
                            "rx": hb.brand or ""}, ensure_ascii=False)
        h.wfile.write(("retry: 2000\nevent: hello\ndata: " + hello + "\n\n").encode("utf-8"))
        h.wfile.flush()
        ui_checked = time.monotonic()
        auth_ver = _auth_version()
        rxs = json.dumps(_receivers(), ensure_ascii=False, sort_keys=True)
        while True:
            try:
                item = sub.get(timeout=12.0)
            except queue.Empty:
                item = None
            chunk = b""
            if time.monotonic() - ui_checked >= 10.0:
                # скин мобильного интерфейса поменяли на сервере — телефоны обновляются сами, без перезапуска
                ui_checked = time.monotonic()
                cur = _ui_info()
                if cur != ui:
                    ui = cur
                    chunk = b"event: ui\ndata: " + json.dumps(ui, ensure_ascii=False).encode("utf-8") + b"\n\n"
                av = _auth_version()
                if av != auth_ver:                          # токен площадки перестал (или снова начал) работать
                    auth_ver = av
                    chunk += (b"event: auth\ndata: " + json.dumps({"problems": _auth_problems()}, ensure_ascii=False)
                              .encode("utf-8") + b"\n\n")
                cur_rx = json.dumps(_receivers(), ensure_ascii=False, sort_keys=True)
                if cur_rx != rxs:                           # включили / выключили марку, ресивер вышел в сеть
                    rxs = cur_rx
                    chunk += b"event: receivers\ndata: " + ('{"receivers":' + cur_rx + "}").encode("utf-8") + b"\n\n"
            if item is None:
                chunk += b": ping\n\n"                      # держит соединение живым; клиент по тишине понимает обрыв
            else:
                chunk += b"event: state\ndata: " + json.dumps(_aged(item), ensure_ascii=False).encode("utf-8") + b"\n\n"
            h.wfile.write(chunk)
            h.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        hb.unsubscribe(sub)


def _body_dict(raw: str) -> dict:
    raw = (raw or "").strip()
    if not raw:
        return {}
    if raw[:1] == "{":
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}
    from urllib.parse import parse_qs
    return {k: (v[0] if v else "") for k, v in parse_qs(raw, keep_blank_values=True).items()}


def handle(h, method: str, path: str, qs: dict, raw: str = "") -> bool:
    """Вызывается из WebUIHandler.do_GET / do_POST. True — запрос обработан здесь."""
    if not path.startswith("/app/v1/"):
        return False
    if _cfg_app().get("enabled") is False:
        h._send_json({"ok": False, "error": "API для приложения выключено (app.enabled)"}, 404)
        return True
    ep = path[len("/app/v1/"):].strip("/")
    q1 = lambda k: (qs.get(k) or [""])[0]   # noqa: E731
    try:
        hub.start()
        # вкладка ресивера в приложении: ?rx=<марка> (или поле rx в JSON) — команды, «Далее», запуск музыки,
        # состояние — только этого ресивера
        brand = _req_brand(qs, _body_dict(raw) if method == "POST" else None)
        try:
            _W()._REQ.brand = brand
        except Exception:   # noqa: BLE001
            pass
        if brand and brand.startswith("dlna-") and (
                not _authorized(h, qs) or brand not in _players()):
            if ep not in ("info","events","receivers"):
                h._send_json({"ok": False, "error":"DLNA-плеер недоступен"}, 403)
                return True
            brand = None
        hb = hub_for(brand)
        if ep == "info":
            if _authorized(h, qs):
                h._send_json(_info())
            else:
                h._send_json({"ok": True, "app": "dlna-emu", "api": API_VERSION, "auth": True})
            return True
        if not _authorized(h, qs):
            h._send_json({"ok": False, "error": "нужен токен (app.token)"}, 401)
            return True
        if ep.startswith("ui/"):
            from . import mobile_ui
            mobile_ui.handle(h, method, ep[3:], qs, _body_dict(raw) if method == "POST" else {})
            return True
        if method == "GET":
            if ep == "events":
                _serve_events(h, hb)
            elif ep == "state":
                h._send_json(hb.snapshot())
            elif ep == "receivers":
                h._send_json({"ok": True, "receivers": _receivers()})
            elif ep == "library":
                h._send_json(_library())
            elif ep == "collection":
                h._send_json(_collection(q1("kind"), q1("id")))
            elif ep == "queue":
                h._send_json(hb.queue_data() if isinstance(hb, _PlayerHub) else _queue())
            elif ep == "search":
                h._send_json(_search(q1("site"), q1("q"), q1("page") or 1, q1("cards") != "0"))
            elif ep == "track_album":
                site, tid = q1("site").lower(), q1("id")
                meta = _W()._dl_mgr()._meta_track(site, tid) if tid and site in ("deezer", "kion", "yandex", "zvuk") else {}
                h._send_json({"ok": bool(meta.get("album_id")), "album_id": meta.get("album_id") or ""})
            elif ep == "open":
                h._send_json(_open(q1("site"), q1("kind"), q1("id"), q1("tab"), q1("page") or 1, q1("alb")))
            elif ep == "cover":
                _cover_proxy(h, qs)
            elif ep == "stream":
                from . import local_play
                local_play.stream_proxy(h, q1("p"))
            elif ep == "downloads":
                h._send_json(_downloads())
            elif ep == "dl_file":
                _dl_file(h, qs)
            elif ep == "lyrics":
                h._send_json(_lyrics(qs))
            elif ep == "browse":
                try:
                    st = int(q1("start") or 0)
                except ValueError:
                    st = 0
                h._send_json(_browse(q1("id"), st, isinstance(hb, _PlayerHub) or q1("local") == "1"))
            elif ep == "radio_now":
                h._send_json(_radio_now())
            elif ep == "radio_vt":
                h._send_json(_radio_vt(q1("by"), q1("path")))
            elif ep == "vt_playlists":
                h._send_json(_vt_playlists())
            elif ep == "modes":
                h._send_json(_modes())
            elif ep == "where":
                h._send_json(_where())
            else:
                h._send_json({"ok": False, "error": "неизвестный метод"}, 404)
            return True
        if method == "POST":
            body = _body_dict(raw)
            if isinstance(hb, _PlayerHub) and ep in ("cmd","play","queue_save"):
                if ep == "queue_save":
                    h._send_json({"ok":False,"error":"Сохранение очереди DLNA не поддерживается"})
                else:
                    h._send_json(hb.action(ep,body))
            elif ep == "cmd":
                h._send_json(_cmd(body, hb))
            elif ep == "play":
                h._send_json(_play(body))
            elif ep == "queue_save":          # «💾 Дослушать» на экране «Сейчас играет»
                h._send_json(_W()._queue_save_for_host(_host()) if _W()._eiscp_enabled()
                             else {"ok": False, "error": "удалённое управление выключено"})
            elif ep == "save_current":
                h._send_json(_W()._save_current_for_oid(str(body.get("id") or "")))
            elif ep == "download":
                h._send_json(_download(body))
            elif ep == "local/resolve":
                from . import local_play
                h._send_json(local_play.resolve(body))
            elif ep == "restart":
                h._send_json({"ok": True})
                try:
                    h.wfile.flush()
                except Exception:   # noqa: BLE001
                    pass
                _W().restart_service()
            elif ep == "vt_fav":
                h._send_json(_W()._vtuner_fav({k: str(v) for k, v in body.items()}))
            elif ep.startswith("files/"):
                h._send_json(_files(ep[len("files/"):], body))
            else:
                h._send_json({"ok": False, "error": "неизвестный метод"}, 404)
            return True
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return True
    except Exception as e:   # noqa: BLE001
        log.exception("app api %s %s", method, path)
        try:
            h._send_json({"ok": False, "error": str(e)}, 500)
        except Exception:   # noqa: BLE001
            pass
        return True
    h._send_json({"ok": False, "error": "метод не поддерживается"}, 405)
    return True
