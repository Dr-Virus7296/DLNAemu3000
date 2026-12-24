"""Управление старыми ресиверами Pioneer — аналог yamaha.py / onkyo.py.

Протокол
--------
«Pioneer AVR IP & RS-232» (в приложениях iControlAV2/iControlAV5): простой **текстовый** протокол поверх TCP,
тот же набор команд, что и по RS-232. Команда — ASCII-строка, заканчивается CR (``PO\\r``); ответы и
сообщения-уведомления приходят строками (CRLF): ``PWR0``, ``VOL101``, ``FN04``, ``MUT1``, …
Порт — **8102** (на части моделей **23**). Ресивер сам присылает изменения (с пульта / передней панели) и
примерно раз в 30 с шлёт ``R`` («ready»). Сетевое управление в режиме ожидания работает только при включённом
«Network Standby»; одновременно принимается одно соединение (приложение iControlAV и эмулятор не уживаются).

Годы
----
Протокол актуален для сетевых ресиверов Pioneer примерно **2010–2015** годов. По таблицам приложения Pioneer
iControlAV5 это поколения FY11…FY16 (команды ``FN``/``SR``/``LM``); поколение FY17 (модели 2016 года: VSX-831,
SC-LX501/901…) в том же приложении уже работает по ISCP, как Onkyo (порт 60128) — для них нужен раздел Onkyo.
Более ранние модели (2009–2010) по сторонним описаниям тоже говорят на этом протоколе, но в iControlAV5 их нет.
Соответствие «FY → годы» приблизительное. Таблицы входов и режимов — pioneer_codes.py (из справочников iControlAV5).

Коды команд — из официальных таблиц Pioneer «AVR IP & RS-232», сверены с привязкой openHAB pioneeravr
и описанием на arnowelzel.de. Набор входов и режимов зависит от модели: лишнее ресивер отклоняет ошибкой E0x.

Менеджер ``manager`` повторяет публичный интерфейс yamaha.manager (discover/select/cmd/live_state/play_server_path/…),
поэтому веб-панель работает с ним так же. Реализовано управление (питание, громкость, mute, вход, режим
прослушивания, зоны 2/3), просмотр каталогов NET / USB, запуск треков на самом ресивере и запуск треков из каталогов
эмулятора (play_server_path: вход Media Server → сервер по имени → папки по пути каталога → трек).

Каталоги NET/USB
----------------
Протокол списков описан по открытой программе AVRPioRemote (GPL-3.0, Андреас Мюллер и Ульрих Менсфельд) и по
таблицам приложения iControlAV5; код оттуда не копировался, реализация своя. Ресивер показывает «экран» (как на
дисплее телевизора): страница из ``visible`` строк (обычно 8). Семейство H — NET (Internet Radio, Media Server,
Favorites, Spotify…), семейство I — USB/iPod.

* запрос экрана: ``?GAH`` (NET) / ``?GAI`` (USB); ответ — строки ``GBx`` (сколько строк на странице),
  ``GCx`` (тип экрана, ключи, название), ``GDx`` (первая/последняя строка страницы и всего пунктов, по 5 цифр),
  ``GEx`` (строка: номер 2 цифры, фокус 1 цифра, тип 2 цифры, текст в кавычках, UTF-8);
* тип экрана 1 — список; 2…6 — «играет»: строки типов 20 трек, 21 исполнитель, 22 альбом, 23 время, 24 жанр,
  26 формат, 27/29 битрейт, 32 канал, 33 станция, 34 длительность; типы строк списка: 1 папка, 2 аудио, 3 фото,
  4 видео, 5 «сейчас играет»;
* открыть/запустить строку ``nn`` страницы: ``nnGFH`` / ``nnGFI``; листать: ``nnnnnGGH`` / ``nnnnnGGI`` (номер
  первой строки нужной страницы, 5 цифр);
* курсор и транспорт: NET — ``nnNW`` (26 вверх, 27 вниз, 28 вправо, 29 влево, 30 ввод, 31 назад; 10 play,
  11 pause, 20 stop, 12/13 пред./след., 14/15 назад/вперёд, 34 повтор, 35 случайно, 32/33 в избранное/удалить);
  USB — ``nnIP`` (13 вверх, 14 вниз, 15 вправо, 16 влево, 17 ввод, 19 назад; 00 play, 01 pause, 02 stop,
  03/04 пред./след., 05/06 назад/вперёд, 07 повтор, 08 случайно).

Особенности, известные по чужим проектам (FHEM 70_PIONEERAVR, aiopioneer / pioneer_async, Home Assistant):

* процессор ресивера в режиме ожидания «спит»: по таблицам Pioneer FY13/FY14 перед первой командой нужно послать
  CR и подождать ~100 мс, иначе первая команда теряется (на новом соединении она возвращала ошибку). Поэтому при
  подключении и перед PO шлём пустую строку, а PO без ответа повторяем;
* часть моделей (например VSX-S510) не умеет ставить громкость числом (``nnnVL`` → E04) — тогда громкость
  выставляется шагами VU/VD (как ``volume_step_only`` в aiopioneer);
* таймер сна: ``?SAB`` / ``nnnSAB`` (000 — выкл., 030 / 060 / 090 минут; у пульта тоже только 30/60/90). Команду
  сначала проверяем запросом ``?SAB``: если ресивер отвечает ошибкой, кнопка сна сообщает, что модель не умеет.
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

log = logging.getLogger("dlna_emu.pioneer")

PIONEER_PORTS = (8102, 23)          # порядок проверки: сначала 8102
DEFAULT_PORT = 8102
EISCP_PORT = 60128                  # новые Pioneer (2016+) — протокол Onkyo
CONNECT_TIMEOUT = 3.0
CMD_GAP = 0.12                      # пауза между командами (ресивер не любит «залпы»)

PROTOCOL_TITLE = "Pioneer AVR IP & RS-232 (старый, текстовый)"
PROTOCOL_YEARS = "примерно 2010–2015"
PROTOCOL_NOTE = (
    "Текстовые команды по TCP (порт 8102, на части моделей 23), команда заканчивается CR. "
    f"Актуален для сетевых ресиверов Pioneer {PROTOCOL_YEARS} годов (в приложении iControlAV5 это поколения "
    "FY11–FY16: VSX-xx20…VSX-xx30, SC-LX, Elite). Модели 2016 года (поколение FY17: VSX-831, SC-LX501/901…) "
    "и новее используют протокол Onkyo eISCP — для них включайте раздел Onkyo."
)

VOL_RAW_MAX = 185                   # 000 … 185 шагом 0,5 дБ; 161 = 0 дБ
VOL_RAW_ZERO = 161
ZVOL_RAW_MAX = 81                   # зоны 2/3: 00 … 81 шагом 1 дБ; 81 = 0 дБ

# ---- входы (nnFN / nnZS / nnZT) и режимы (nnnnSR): таблицы по поколениям FY11…FY16 — см. pioneer_codes.py ----
from .pioneer_codes import GENERATIONS, INPUTS_ALL, LM_NAMES, MODES_ALL, NET_INPUT_CODES

INPUTS: Dict[str, str] = dict(INPUTS_ALL)


def _fy_span(fys: List[str]) -> str:
    n = sorted(int(x[2:]) for x in fys)
    return f"FY{n[0]}" if len(n) == 1 else f"FY{n[0]}–FY{n[-1]}"


# все режимы: если код есть не у всех поколений — подписываем, где он действует (0112 ↔ 0041 у разных FY)
LISTENING: Dict[str, str] = {
    code: (name if len(fys) == len(GENERATIONS) else f"{name} ({_fy_span(fys)})")
    for code, (name, fys) in MODES_ALL.items()
}


def tables(generation: str = "all") -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """(входы, режимы) для поколения FYnn или объединение для 'all'."""
    g = GENERATIONS.get((generation or "").upper())
    if g:
        return [tuple(x) for x in g["inputs"]], [tuple(x) for x in g["modes"]]
    return list(INPUTS.items()), list(LISTENING.items())


# ---- команды зон: (питание вкл, выкл, громкость +, −, set-суффикс, mute вкл, выкл, вход-суффикс, опросы) ----
ZONES = {
    "main": dict(pon="PO", poff="PF", vup="VU", vdn="VD", vset="VL", mon="MO", moff="MF", fn="FN",
                 q_pw="?P", q_vol="?V", q_mute="?M", q_in="?F"),
    "2": dict(pon="APO", poff="APF", vup="ZU", vdn="ZD", vset="ZV", mon="Z2MO", moff="Z2MF", fn="ZS",
              q_pw="?AP", q_vol="?ZV", q_mute="?Z2M", q_in="?ZS"),
    "3": dict(pon="BPO", poff="BPF", vup="YU", vdn="YD", vset="YV", mon="Z3MO", moff="Z3MF", fn="ZT",
              q_pw="?BP", q_vol="?YV", q_mute="?Z3M", q_in="?ZT"),
}


class PioneerError(Exception):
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
    proto: str = "pioneer"

    def key(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass
class NetScreen:
    """Текущий «экран» NET или USB: список (тип 1) или «играет» (тип 2…6)."""
    screen_type: int = 0
    name: str = ""
    keys: Tuple[int, int, int] = (0, 0, 0)      # доступны ли TOP MENU / TOOLS / RETURN
    visible: int = 0                            # строк на странице
    first: int = 0                              # номер первой строки страницы (с 1)
    last: int = 0
    total: int = 0
    lines: Dict[int, dict] = field(default_factory=dict)    # номер строки на странице → {focus, type, text}
    play: Dict[int, str] = field(default_factory=dict)      # тип строки «играет» → текст
    play_ts: float = 0.0                        # когда пришло время трека
    hdr_seq: int = 0                            # номер сообщения, на котором начался экран
    ts: float = 0.0                             # когда пришла последняя строка экрана


@dataclass
class PioneerState:
    power: Optional[bool] = None
    volume: Optional[int] = None          # сырое значение 0…185
    mute: Optional[bool] = None
    input: Optional[str] = None           # код входа, напр. "04"
    listening: Optional[str] = None       # SR: режим, выбранный пользователем
    playing_mode: Optional[str] = None    # LM: режим, который реально играет
    display: str = ""                     # текст передней панели
    input_names: Dict[str, str] = field(default_factory=dict)
    zones: Dict[str, dict] = field(default_factory=dict)      # "2"/"3" → power/volume/mute/input
    zone_present: Dict[str, Optional[bool]] = field(default_factory=lambda: {"2": None, "3": None})
    last_update: float = 0.0
    hdmi_out: Optional[int] = None        # HDO: 0 = ALL, 1 = HDMI 1, 2 = HDMI 2
    hdmi_audio: Optional[int] = None      # HO: 0 = AMP, 1 = THROUGH
    pqls: Optional[int] = None            # PQ: 0 = OFF, 1 = AUTO
    extras_present: Optional[bool] = None  # ресивер ответил на ?HDO/?HO/?PQ (иначе не опрашиваем)
    net: Dict[str, NetScreen] = field(default_factory=lambda: {"H": NetScreen(), "I": NetScreen()})
    errors: str = ""                      # последняя ошибка ресивера (E02/E03/E04/E06/B00)
    sleep: Optional[int] = None           # SAB: минуты до выключения (0 — таймер выключен)
    sleep_ok: Optional[bool] = None       # ресивер понимает ?SAB (None — ещё не спрашивали)


_ERRORS = {
    "E02": "команда сейчас недоступна (E02)", "E03": "параметр не поддерживается (E03)",
    "E04": "команда не поддерживается этой моделью (E04)", "E06": "неверный параметр (E06)",
    "B00": "ресивер занят (B00)",
}

# Ответы-уведомления: длинные префиксы раньше коротких
_NET_RE = re.compile(r"^G([BCDEH])([HIP])(.*)$", re.S)
_NET_KIND = {1: "dir", 2: "audio", 3: "photo", 4: "video", 5: "now"}
NET_INPUTS = {"26", "38", "40", "41", "44", "45", "46", "47", "53", "57"}     # входы семейства H (NET)
USB_INPUTS = {"17"}                                                            # семейство I (USB / iPod)


def _unquote(t: str) -> str:
    t = (t or "").strip()
    if t.startswith('"'):
        t = t[1:]
    if t.endswith('"'):
        t = t[:-1]
    return t.strip()


def _clock_seconds(t: str) -> Optional[int]:
    """'1:02:03' / '3:41' → секунды."""
    parts = [x for x in (t or "").strip().split(":") if x != ""]
    try:
        n = [int(x) for x in parts]
    except ValueError:
        return None
    if len(n) == 3:
        return n[0] * 3600 + n[1] * 60 + n[2]
    if len(n) == 2:
        return n[0] * 60 + n[1]
    return None


def _pos_dur(pl: Dict[int, str]) -> Tuple[Optional[int], Optional[int]]:
    """Позиция и длительность из строк «играет»: тип 23 («1:23» или «1:23/3:45») и тип 34."""
    t23 = (pl.get(23) or "").strip()
    pos = dur = None
    if "/" in t23:
        a, _, b = t23.partition("/")
        pos, dur = _clock_seconds(a), _clock_seconds(b)
    else:
        pos = _clock_seconds(t23)
    d34 = _clock_seconds(pl.get(34) or "")
    if d34:
        dur = d34
    return pos, dur


_IAC = re.compile(rb"\xff[\xfb-\xfe][\x00-\xff]|\xff\xfa[\x00-\xff]*?\xff\xf0")


def _nt(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").casefold().replace("ё", "е"))


def _menu_names(title, file_track=False):
    from .translit import translit_always
    text = (title or "").strip()
    values = [text]
    if file_track:
        from .files_lib import AUDIO_EXT
        import os
        stem, ext = os.path.splitext(text)
        if ext.lower() in AUDIO_EXT:
            stem = re.sub(r"^\s*\d{1,3}[.)_-]?\s+", "", stem)
            values.append(stem)
            values.append(re.split(r"\s+[-–—]\s+", stem, maxsplit=1)[-1])
    return {_nt(v) for t in values for v in (t, translit_always(t)) if _nt(v)}


def _title_ok(a: str, b: str) -> bool:
    """Название на экране ресивера совпадает с названием в каталоге (ресивер режет длинные строки и добавляет «…»)."""
    na, nb = _nt(a), _nt(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) >= 10 and len(nb) >= 10 and (na.startswith(nb[:20]) or nb.startswith(na[:20]) or na in nb or nb in na):
        return True
    return len(na) >= 6 and (na in nb or nb in na)


def _server_ok(a: str, hint: str) -> bool:
    """Имя сервера в списке ресивера: допускаем, что имя начинается с подсказки («DLNA» → «DLNA-emu 3000»)."""
    na, nb = _nt(a), _nt(hint)
    return _title_ok(a, hint) or (len(nb) >= 3 and len(na) >= 3 and (na.startswith(nb) or nb.startswith(na)))


def vol_db(raw: Optional[int], zone: str = "main") -> Optional[float]:
    if raw is None:
        return None
    return (raw - VOL_RAW_ZERO) / 2.0 if zone == "main" else float(raw - ZVOL_RAW_MAX)


def db_to_raw(db: float, zone: str = "main") -> int:
    if zone == "main":
        return max(0, min(VOL_RAW_MAX, int(round(db * 2.0)) + VOL_RAW_ZERO))
    return max(0, min(ZVOL_RAW_MAX, int(round(db)) + ZVOL_RAW_MAX))


def _tcp_probe(host: str, port: int, timeout: float = 2.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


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



class PioneerClient:
    """Постоянное TCP-соединение: поток-читатель разбирает строки и обновляет состояние."""

    proto = "pioneer"

    def __init__(self, host: str, port: int = DEFAULT_PORT, timeout: float = CONNECT_TIMEOUT):
        self.host, self.port, self.timeout = host, int(port), timeout
        self.state = PioneerState()
        self._lock = threading.RLock()          # команды (по одной за раз)
        self._cv = threading.Condition()
        self._sock: Optional[socket.socket] = None
        self._lines: Deque[Tuple[int, str]] = deque(maxlen=300)
        self._seq = 0
        self._last_tx = 0.0
        self.last_rx = 0.0
        self.connected = False
        self._gen = 0                           # поколение сокета: старый читатель не трогает новое соединение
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
            raise PioneerError(f"нет связи с {self.host}:{self.port}: {e}") from e
        s.settimeout(1.0)
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        try:
            s.sendall(b"\r")                 # разбудить процессор ресивера (таблицы Pioneer: CR и 100 мс)
            time.sleep(0.1)
        except OSError:
            pass
        with self._cv:
            self._gen += 1
            gen = self._gen
            self._sock = s
            self.connected = True
            self.last_rx = time.time()
        threading.Thread(target=self._reader, args=(s, gen), name="pioneer-rx", daemon=True).start()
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
        buf = b""
        while True:
            with self._cv:
                if gen != self._gen:
                    return
            try:
                data = sock.recv(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            buf += _IAC.sub(b"", data)           # порт 23 может начать telnet-согласование
            parts = re.split(rb"[\r\n]+", buf)
            buf = parts.pop()
            for p in parts:
                line = p.decode("utf-8", errors="replace").strip()      # названия в списках — UTF-8 (кириллица)
                if line:
                    self._on_line(line)
            if len(buf) > 4096:
                buf = b""
        with self._cv:
            if gen == self._gen:
                self.connected = False
                self._sock = None
                self._cv.notify_all()
        try:
            sock.close()
        except OSError:
            pass

    # ---- разбор строк ----
    def _on_line(self, line: str) -> None:
        st = self.state
        with self._cv:
            self.last_rx = time.time()
            self._seq += 1
            self._lines.append((self._seq, line))
            try:
                self._apply(st, line)
            except Exception:                    # noqa: BLE001 — кривая строка не должна ронять поток
                log.debug("pioneer: не разобрана строка %r", line, exc_info=True)
            # будим ждущих ответа ВНУТРИ блокировки: notify_all() без неё бросал RuntimeError, и поток приёма
            # умирал на первой же строке ресивера — дальше ответы не разбирались, команды ждали до тайм-аута
            self._cv.notify_all()
        if not line.startswith("FL"):
            _fire_change(self)
        log.debug("pioneer ← %s", line)

    @staticmethod
    def _flag0(c: str) -> Optional[bool]:
        return True if c == "0" else (False if c in ("1", "2") else None)

    def _zone(self, n: str) -> dict:
        return self.state.zones.setdefault(n, {"power": None, "volume": None, "mute": None, "input": None})

    def _apply(self, st: PioneerState, ln: str) -> None:
        if ln == "R":
            return
        if ln[:3] in _ERRORS:
            st.errors = _ERRORS[ln[:3]]
            return
        st.last_update = time.time()
        mn = _NET_RE.match(ln)
        if mn:
            self._apply_net(st, mn.group(1), "I" if mn.group(2) == "I" else "H", mn.group(3))
            return
        if ln.startswith("PWR"):
            st.power = self._flag0(ln[3:4])
        elif ln.startswith("VOL"):
            st.volume = int(ln[3:6])
        elif ln.startswith("MUT"):
            st.mute = (ln[3:4] == "0")            # MUT0 = звук выключен
        elif ln.startswith("FN"):
            st.input = ln[2:4]
        elif ln.startswith("SR"):
            st.listening = ln[2:6]
        elif ln.startswith("LM"):
            st.playing_mode = ln[2:6]
        elif ln.startswith("FL"):
            h = ln[4:]
            raw = bytes.fromhex(h[: len(h) // 2 * 2])
            st.display = "".join(chr(b) if 32 <= b < 127 else " " for b in raw).strip()
        elif re.fullmatch(r"SAB\d{3}", ln):
            st.sleep = int(ln[3:6]); st.sleep_ok = True
        elif ln.startswith("RGB") and len(ln) > 6:
            st.input_names[ln[3:5]] = ln[6:].strip()
        elif re.fullmatch(r"HDO\d", ln):
            st.hdmi_out = int(ln[3]); st.extras_present = True
        elif re.fullmatch(r"HO\d", ln):
            st.hdmi_audio = int(ln[2]); st.extras_present = True
        elif re.fullmatch(r"PQ\d", ln):
            st.pqls = int(ln[2]); st.extras_present = True
        elif ln.startswith("APR"):
            self._zone("2")["power"] = self._flag0(ln[3:4])
            st.zone_present["2"] = True
        elif ln.startswith("ZV"):
            self._zone("2")["volume"] = int(ln[2:4])
        elif ln.startswith("Z2MUT"):
            self._zone("2")["mute"] = (ln[5:6] == "0")
        elif ln.startswith("Z2F"):
            self._zone("2")["input"] = ln[3:5]
        elif ln.startswith("BPR"):
            self._zone("3")["power"] = self._flag0(ln[3:4])
            st.zone_present["3"] = True
        elif ln.startswith("YV"):
            self._zone("3")["volume"] = int(ln[2:4])
        elif ln.startswith("Z3MUT"):
            self._zone("3")["mute"] = (ln[5:6] == "0")
        elif ln.startswith("Z3F"):
            self._zone("3")["input"] = ln[3:5]

    def _apply_net(self, st: PioneerState, kind: str, fam: str, rest: str) -> None:
        """GB* — строк на странице, GC* — новый экран, GD* — позиция в списке, GE* — строка экрана."""
        ns = st.net[fam]
        now = time.time()
        if kind == "B":
            ns.visible = int(rest[:2] or 0)
        elif kind == "C":
            ns.screen_type = int(rest[:2] or 0)
            k = rest[3:6].ljust(3, "0")
            ns.keys = (int(k[0]) if k[0].isdigit() else 0, int(k[1]) if k[1].isdigit() else 0,
                       int(k[2]) if k[2].isdigit() else 0)
            ns.name = _unquote(rest[7:])
            ns.lines, ns.play = {}, {}
            ns.hdr_seq = self._seq
        elif kind == "D":
            ns.first, ns.last, ns.total = int(rest[0:5] or 0), int(rest[5:10] or 0), int(rest[10:15] or 0)
        elif kind == "E":
            line, focus, typ = int(rest[0:2]), int(rest[2:3] or 0), int(rest[3:5])
            text = _unquote(rest[5:])
            if ns.screen_type == 1:
                ns.lines[line] = {"focus": focus, "type": typ, "text": text}
            else:
                ns.play[typ] = text
                if typ == 23:
                    ns.play_ts = now
        ns.ts = now

    # ---- отправка ----
    def send(self, cmd: str) -> None:
        with self._cv:
            s = self._sock if self.connected else None
        if s is None:
            raise PioneerError("нет соединения с ресивером")
        wait = CMD_GAP - (time.time() - self._last_tx)
        if wait > 0:
            time.sleep(wait)
        try:
            s.sendall(cmd.encode("ascii") + b"\r")
        except OSError as e:
            self.close()
            raise PioneerError(f"отправка не удалась: {e}") from e
        self._last_tx = time.time()
        log.debug("pioneer → %s", cmd)

    def request(self, cmd: str, prefixes: Tuple[str, ...], timeout: float = 1.5) -> Optional[str]:
        """Отправить команду и дождаться строки с одним из префиксов (ошибки E0x/B00 тоже возвращаются)."""
        with self._cv:
            start = self._seq
        self.send(cmd)
        want = tuple(prefixes) + ("E0", "B0")
        deadline = time.time() + timeout
        with self._cv:
            while True:
                for seq, line in self._lines:
                    if seq > start and line.startswith(want):
                        return line
                rem = deadline - time.time()
                if rem <= 0 or not self.connected:
                    return None
                self._cv.wait(min(rem, 0.25))

    def net_settle(self, fam: str, since_seq: int, timeout: float = 2.5, quiet: float = 0.35) -> bool:
        """Ждать, пока после команды придёт новый экран (GC…) и поток строк затихнет на ``quiet`` секунд."""
        deadline = time.time() + timeout
        with self._cv:
            while True:
                ns = self.state.net[fam]
                if ns.hdr_seq > since_seq and time.time() - ns.ts >= quiet:
                    if time.time() < deadline and ns.screen_type == 1 and time.time() - ns.ts < 1.3 and (
                            not ns.lines or not any(x["text"].strip() for x in ns.lines.values())):
                        self._cv.wait(0.08)
                        continue
                    return True
                if time.time() >= deadline or not self.connected:
                    return ns.hdr_seq > since_seq
                self._cv.wait(0.08)

    def raw(self, cmd: str, wait: float = 1.2) -> List[str]:
        """Произвольная команда: вернуть все строки, пришедшие в течение ``wait`` секунд."""
        with self._cv:
            start = self._seq
        self.send(cmd)
        time.sleep(wait)
        with self._cv:
            return [ln for seq, ln in self._lines if seq > start and ln != "R"]

    # ---- опрос ----
    def refresh_async(self) -> None:
        """Опрос состояния в фоне (после подключения): не блокирует страницу."""
        if self._refreshing or not self.connected:
            return
        self._refreshing = True

        def work():
            try:
                self.refresh()
            except PioneerError as e:
                log.debug("pioneer refresh: %s", e)
            finally:
                self._refreshing = False

        threading.Thread(target=work, name="pioneer-refresh", daemon=True).start()

    def refresh(self) -> PioneerState:
        """Прочитать всё состояние (каждый запрос — отдельная команда с паузой)."""
        with self._lock:
            return self._refresh()

    def _refresh(self) -> PioneerState:
        st = self.state
        self.request("?P", ("PWR",))
        if st.power is not False:
            for q, pre in (("?V", ("VOL",)), ("?M", ("MUT",)), ("?F", ("FN",)), ("?S", ("SR",)),
                           ("?L", ("LM",)), ("?FL", ("FL",))):
                self.request(q, pre, timeout=1.0)
            if st.sleep_ok is not False:
                r = self.request("?SAB", ("SAB", "E0", "B0"), timeout=0.8)
                if r is not None and r.startswith("E0"):
                    st.sleep_ok = False          # модель не знает команды — больше не спрашиваем
                st.errors = ""
        if st.power is not False and st.extras_present is not False:
            got = [self.request(q, (pre,), timeout=1.0) for q, pre in (("?HDO", "HDO"), ("?HO", "HO"), ("?PQ", "PQ"))]
            if all(r is None or r.startswith(("E0", "B0")) for r in got):
                st.extras_present = False if any(r is not None for r in got) else st.extras_present
        for n in ("2", "3"):
            if st.zone_present.get(n) is False:
                continue
            z = ZONES[n]
            r = self.request(z["q_pw"], ("APR", "BPR"), timeout=1.0)
            if r is None or not r.startswith(("APR", "BPR")):
                st.zone_present[n] = False if r is not None else st.zone_present.get(n)
                continue
            if self._zone(n)["power"]:
                for q, pre in ((z["q_vol"], ("ZV", "YV")), (z["q_mute"], ("Z2MUT", "Z3MUT")),
                               (z["q_in"], ("Z2F", "Z3F"))):
                    self.request(q, pre, timeout=1.0)
        return st


# ---------------------------------------------------------------------------
# Определение протокола и поиск
# ---------------------------------------------------------------------------

LAST_DETECT_HINT = ""


def _probe_port(host: str, port: int, timeout: float = 2.5) -> bool:
    """Подключиться, спросить ``?P`` и убедиться, что отвечает именно Pioneer-протокол."""
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    try:
        s.settimeout(0.5)
        s.sendall(b"?P\r")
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
            buf += _IAC.sub(b"", d)
            if re.search(rb"PWR[0-2]|E0\d|B00", buf):
                return True
        return False
    finally:
        try:
            s.close()
        except OSError:
            pass


def detect(host: str, port: Optional[int] = None, timeout: float = 2.5) -> Optional[ReceiverInfo]:
    """Найти рабочий порт протокола (8102, затем 23). Для новых Pioneer (eISCP) вернёт None и подсказку."""
    global LAST_DETECT_HINT
    LAST_DETECT_HINT = ""
    for p in ([int(port)] if port else list(PIONEER_PORTS)):
        if _probe_port(host, p, timeout):
            return ReceiverInfo(host=host, port=p, model="Pioneer")
    if _tcp_probe(host, EISCP_PORT, 1.5):
        LAST_DETECT_HINT = ("это Pioneer нового поколения (2016+, протокол Onkyo eISCP, порт 60128) — "
                            "используйте раздел Onkyo")
    else:
        LAST_DETECT_HINT = (f"порты {'/'.join(str(x) for x in PIONEER_PORTS)} не отвечают — проверьте "
                            "«Network Standby», IP и что приложение Pioneer не держит соединение")
    return None


def discover(timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
    """SSDP (MediaRenderer) → устройства Pioneer → проверка порта протокола."""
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
        if "pioneer" not in man.lower():
            continue
        seen.add(host)
        info = detect(host)
        if info is None:
            log.info("Pioneer %s найден по SSDP, но протокол не отвечает: %s", host, LAST_DETECT_HINT)
            continue
        info.model = model or info.model
        info.identifier = udn
        info.raw = d.get("location", "")
        found[info.key()] = info
    return list(found.values())


# ---------------------------------------------------------------------------
# Менеджер (тот же интерфейс, что у YamahaManager, без воспроизведения с сервера)
# ---------------------------------------------------------------------------

class PioneerManager:
    def __init__(self):
        self._lock = threading.Lock()
        self.receivers: List[ReceiverInfo] = []
        self.active: Optional[ReceiverInfo] = None
        self._client: Optional[PioneerClient] = None
        self.last_discover = 0.0
        self.last_error = ""
        self.announce_ip = ""
        self.state_dir = ""
        self.max_db = 0.0                      # мягкий предел громкости главной зоны, дБ (защита слуха)
        self.generation = "all"                # таблицы входов/режимов: all | FY11 … FY16
        self._auto_stop = threading.Event()
        self._auto_thread: Optional[threading.Thread] = None
        self._reconnect_at = 0.0
        self._nav_lock = threading.Lock()
        self._sync_cv = threading.Condition()
        self._sync_want = None
        self._sync_abort = False
        self._sync_thread = None
        self._ppos = None
        # оценка «играет/пауза»: протокол этого не сообщает — смотрим, идёт ли время трека
        self._pp_pos: Optional[int] = None
        self._pp_title = ""
        self._pp_change = 0.0                   # когда позиция менялась в последний раз
        self._pp_cmd: Optional[Tuple[bool, float]] = None   # (играет?, до какого момента верим своей команде)

    # ---- поиск / выбор ----
    def discover(self, timeout: float = 3.0, announce_ip: str = "") -> List[ReceiverInfo]:
        self.last_error = ""
        try:
            recs = discover(timeout=timeout, announce_ip=announce_ip or self.announce_ip)
        except Exception as e:                  # noqa: BLE001
            self.last_error = str(e)
            log.exception("pioneer discover")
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
                            log.info("auto-selected Pioneer %s %s", recs[0].model, recs[0].host)
                    else:
                        c = self.client()
                        if c is not None and not c.connected:
                            log.info("Pioneer %s offline → reconnect", self.active.host)
                            self.force_reconnect()
                except Exception:               # noqa: BLE001
                    log.exception("pioneer auto-discover")
                self._auto_stop.wait(5.0 if first else interval)
                first = False

        self._auto_thread = threading.Thread(target=loop, name="pioneer-auto", daemon=True)
        self._auto_thread.start()
        log.info("Pioneer auto-discovery started (every %ss)", interval)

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
            self._client = PioneerClient(self.active.host, self.active.port)
            try:
                self._client.connect()
            except PioneerError as e:
                self.last_error = str(e)

    def client(self) -> Optional[PioneerClient]:
        with self._lock:
            if self._client is None and self.active:
                self._client = PioneerClient(self.active.host, self.active.port)
            return self._client

    def force_reconnect(self) -> bool:
        if not self.active:
            return False
        with self._lock:
            host, port = self.active.host, self.active.port
            if self._client is not None:
                self._client.close()          # ресивер принимает одно соединение — освобождаем своё
        info = detect(host, port)
        if info is None:
            return False
        with self._lock:
            info.model = self.active.model or info.model
            self.active = info
            self._reconnect()
        return bool(self._client and self._client.connected)

    def is_online(self, max_age: float = 15.0) -> bool:
        """Не открывает лишних соединений (ресивер принимает одно): смотрим на живость нашего сокета."""
        c = self._client
        if not self.active or c is None:
            return False
        if c.connected and (time.time() - c.last_rx) < 150.0:
            return True
        if time.time() >= self._reconnect_at:         # не чаще, чем раз в 20 с
            self._reconnect_at = time.time() + 20.0
            threading.Thread(target=self.force_reconnect, name="pioneer-online", daemon=True).start()
        return bool(c.connected)

    # ---- состояние ----
    def _state_dict(self, c: PioneerClient) -> dict:
        st = c.state
        ins, modes = tables(self.generation)
        names = dict(INPUTS)
        names.update(dict(ins))
        names.update({k: v for k, v in st.input_names.items() if v})
        inputs = [{"id": k, "text": f"{k} · {names.get(k, v)}"} for k, v in ins]
        lm = [{"id": k, "text": v} for k, v in modes]
        lm_text = dict(modes)
        gen = GENERATIONS.get((self.generation or "").upper())
        pm = (st.playing_mode or "").lower()
        zones = {}
        for n in ("2", "3"):
            if st.zone_present.get(n):
                z = dict(st.zones.get(n) or {})
                z["input_name"] = names.get(z.get("input"), z.get("input") or "")
                z["vol_db"] = vol_db(z.get("volume"), n)
                zones["zone" + n] = z
        return {
            "power": st.power, "volume": st.volume, "vol_max": VOL_RAW_MAX, "vol_db": vol_db(st.volume),
            "mute": st.mute, "input": st.input, "input_name": names.get(st.input, st.input or ""),
            "listening": st.listening,
            "listening_name": lm_text.get(st.listening or "", LISTENING.get(st.listening or "", st.listening or "")),
            "playing_mode": st.playing_mode,
            "playing_mode_name": LM_NAMES.get(pm, st.playing_mode or ""),
            "hdmi_out": st.hdmi_out, "hdmi_audio": st.hdmi_audio, "pqls": st.pqls,
            "generation": self.generation if gen else "all",
            "generation_text": (f"{self.generation.upper()} ({gen['models']})" if gen else "все FY11–FY16"),
            "display": st.display, "zones": zones, "inputs": inputs, "programs": lm,
            "proto": "pioneer", "model": (self.active.model if self.active else "") or "Pioneer",
            "port": c.port, "max_db": self.max_db,
            "protocol": PROTOCOL_TITLE, "years": PROTOCOL_YEARS,
            "net": self._net_dict(c),
            "sleep": st.sleep, "sleep_ok": st.sleep_ok,
        }

    @staticmethod
    def _net_fam(c: PioneerClient) -> str:
        return "I" if c.state.input in USB_INPUTS else "H"

    def _net_dict(self, c: PioneerClient) -> dict:
        """Каталог/плеер NET или USB (семейство выбирается по текущему входу) в виде для страницы."""
        st = c.state
        fam = self._net_fam(c)
        ns = st.net[fam]
        lines = [{"n": n, "idx": (ns.first + n - 1) if ns.first else n, "focus": bool(l["focus"]), "type": l["type"],
                  "kind": _NET_KIND.get(l["type"], "other"), "text": l["text"]}
                 for n, l in sorted(ns.lines.items())]
        pl = ns.play
        br = pl.get(29) or ""
        if not br and (pl.get(27) or "").isdigit():
            br = f"{int(pl[27]) // 1000} kbit/s"
        pos = _clock_seconds(pl.get(23, ""))
        play = {"title": pl.get(20) or pl.get(32, ""), "artist": pl.get(21, ""), "album": pl.get(22) or pl.get(33, ""),
                "genre": pl.get(24, ""), "format": pl.get(26, ""), "bitrate": br, "dur": pl.get(34, ""),
                "pos": pl.get(23, ""), "pos_sec": pos,
                "age": round(time.time() - ns.play_ts, 1) if ns.play_ts else None}
        usable = st.input in NET_INPUTS or st.input in USB_INPUTS
        return {"fam": fam, "family": "USB / iPod" if fam == "I" else "NET", "available": usable,
                "screen": "list" if ns.screen_type == 1 else ("play" if ns.screen_type >= 2 else "none"),
                "screen_type": ns.screen_type, "name": ns.name, "visible": ns.visible, "first": ns.first,
                "last": ns.last, "total": ns.total, "lines": lines, "play": play,
                "can_top": bool(ns.keys[0]), "can_back": bool(ns.keys[2]),
                "age": round(time.time() - ns.ts, 1) if ns.ts else None}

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

    def _refresh_play(self, c: PioneerClient, max_age: float = 1.8) -> None:
        """Перечитать экран «играет» (там идёт время трека), если данные устарели. Не мешает идущей команде."""
        st = c.state
        if st.power is False or not c.connected or (st.input not in NET_INPUTS and st.input not in USB_INPUTS):
            return
        fam = self._net_fam(c)
        ns = st.net[fam]
        if ns.screen_type == 1 or time.time() - ns.ts < max_age:      # список на экране / данные свежие
            return
        if not c._lock.acquire(blocking=False):
            return
        try:
            with c._cv:
                since = c._seq
            c.send(f"?GA{fam}")
            c.net_settle(fam, since, 1.3, quiet=0.25)
        except PioneerError:
            pass
        finally:
            c._lock.release()

    def _play_info(self, c: PioneerClient) -> dict:
        """{pos, dur, playing, age, src} — экран NET/USB, а если на экране список — по UPnP (если есть рендерер)."""
        st = c.state
        fam = self._net_fam(c)
        ns = st.net[fam]
        now = time.time()
        pos = dur = None
        playing: Optional[bool] = None
        age = 0.0
        src = ""
        if ns.screen_type >= 2:
            pos, dur = _pos_dur(ns.play)
            if pos is not None:
                src = "net"
                age = max(0.0, now - ns.play_ts) if ns.play_ts else 0.0
        if pos is None and self.active:
            try:
                from . import renderer_control as rc
                u = rc.position_info(self.active.host)
            except Exception:                   # noqa: BLE001
                u = None
            if u and u.get("pos") is not None:
                pos, dur, src = u["pos"], u.get("dur"), "upnp"
                stt = (u.get("state") or "").upper()
                if stt:
                    playing = stt == "PLAYING"
        title = ns.play.get(20) or ns.play.get(32) or ""
        if src == "net":
            if title != self._pp_title:                         # новый трек
                self._pp_title, self._pp_pos, self._pp_change = title, pos, now
            elif pos != self._pp_pos:
                self._pp_pos, self._pp_change = pos, ns.play_ts or now
            # время не менялось дольше 2,5 с при свежих данных → пауза
            fresh = (now - (ns.play_ts or 0)) < 4.0
            if fresh or ns.play_ts:
                playing = (now - self._pp_change) < 2.6 if self._pp_change else None
        if self._pp_cmd and now < self._pp_cmd[1]:             # только что сами поставили на паузу / запустили
            playing = self._pp_cmd[0]
        return {"pos": pos, "dur": dur, "playing": playing, "age": age, "src": src}

    def now_playing(self) -> dict:
        if not self.active:
            return {"ok": False, "online": False}
        if not self.is_online():
            return {"ok": False, "online": False, "host": self.active.host}
        c = self.client()
        self._refresh_play(c)
        d = self._state_dict(c)
        pl = (d.get("net") or {}).get("play") or {}
        info = self._play_info(c)
        has_t = info["pos"] is not None and (info["dur"] or 0) > 0
        return {
            "ok": True, "online": True, "host": self.active.host, "model": self.active.model or "",
            "title": pl.get("title") or d.get("display") or d.get("input_name") or "",
            "artist": pl.get("artist") or "", "album": pl.get("album") or "",
            "playing": info["playing"] if (has_t or info["playing"] is not None) else None,
            "volume": c.state.volume, "mute": c.state.mute, "cover": "", "quality": pl.get("format") or "",
            "source": d.get("input_name") or "", "repeat": None, "shuffle": None, "stream": False,
            "pos": info["pos"] if has_t else None, "dur": info["dur"] if has_t else None,
            "pos_age": round(info["age"], 2) if (has_t and info["playing"] is not False) else 0.0,
            "vol_max": VOL_RAW_MAX, "power": c.state.power, "control_only": True, "sleep_ok": c.state.sleep_ok,
            "vol_db_zero": 161, "vol_db_step": 0.5,      # плеер показывает громкость в дБ (161 = 0 дБ, шаг 0,5)
            "input": d.get("input") or "",
            "net_input": (d.get("input") in NET_INPUT_CODES) if d.get("input") else None,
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
                except PioneerError:
                    if not self.force_reconnect():
                        raise
                    c = self.client()
                return self._cmd_run(c, name, arg)
        except PioneerError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:                  # noqa: BLE001
            log.exception("pioneer cmd %s", name)
            return {"ok": False, "error": str(e)}

    def _ok(self, c: PioneerClient, **extra) -> dict:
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

    def _cmd_run(self, c: PioneerClient, name: str, arg: str) -> dict:
        st = c.state
        st.errors = ""
        zone = "main"
        mz = re.fullmatch(r"z([23])_(.+)", name)
        if mz:
            zone, name = mz.group(1), mz.group(2)
        z = ZONES[zone]
        zd = (lambda k: getattr(st, k)) if zone == "main" else (lambda k: (st.zones.get(zone) or {}).get(k))

        if name == "status":
            c.refresh()
            return self._ok(c)
        if name == "power_on":
            # из режима ожидания: сначала CR и ~100 мс (будим процессор), PO без ответа — ещё раз
            c.send("")
            time.sleep(0.1)
            if c.request(z["pon"], ("PWR", "APR", "BPR"), timeout=2.5) is None:
                c.request(z["pon"], ("PWR", "APR", "BPR"), timeout=2.5)
        elif name == "power_off":
            c.request(z["poff"], ("PWR", "APR", "BPR"), timeout=2.5)
        elif name == "power_toggle":
            c.request(z["q_pw"], ("PWR", "APR", "BPR"))
            on = zd("power")
            c.request(z["poff"] if on else z["pon"], ("PWR", "APR", "BPR"), timeout=2.5)
        elif name in ("vol_up", "vol_down"):
            n = self._steps(arg)
            if zone == "main" and name == "vol_up":
                if st.volume is None:
                    c.request("?V", ("VOL",))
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
            if zone == "main":
                raw = db_to_raw(val) if name == "vol_set_db" else int(val)
                raw = max(0, min(raw, self._cap_raw()))
                r = c.request(f"{raw:03d}{z['vset']}", ("VOL", "E0"), timeout=1.2)
                if r is not None and r.startswith("E0"):
                    # модель не ставит громкость числом (VSX-S510 и др.) — доводим шагами VU/VD
                    st.errors = ""
                    self._vol_by_steps(c, raw)
            else:
                raw = db_to_raw(val, zone) if name == "vol_set_db" else int(val)
                c.send(f"{max(0, min(raw, ZVOL_RAW_MAX)):02d}{z['vset']}")
            time.sleep(0.2)
        elif name in ("mute", "unmute", "mute_toggle"):
            want = (not zd("mute")) if name == "mute_toggle" else (name == "mute")
            c.request(z["mon"] if want else z["moff"], ("MUT", "Z2MUT", "Z3MUT"))
        elif name in ("input", "select_input"):
            code = arg.strip()
            if code.lower() in ("next", "+"):
                c.send("FU")
            elif code.lower() in ("prev", "-"):
                c.send("FD")
            elif re.fullmatch(r"\d{2}", code):
                c.request(f"{code}{z['fn']}", ("FN", "Z2F", "Z3F"))
            else:
                return {"ok": False, "error": "вход — двухзначный код, например 04 (DVD) или 25 (BD)"}
        elif name in ("listening", "listening_mode", "sound_program") and zone == "main":
            if not re.fullmatch(r"[0-9a-fA-F]{4}", arg):
                return {"ok": False, "error": "режим — 4 цифры, например 0010"}
            c.request(f"{arg}SR", ("SR",))
        elif name == "sleep" and zone == "main":
            try:
                mins = int(float(arg or 0))
            except ValueError:
                return {"ok": False, "error": "минуты сна — число (0 — выключить)"}
            if st.sleep_ok is False:
                return {"ok": False, "error": "эта модель не принимает таймер сна по сети — только с пульта"}
            # у Pioneer только 30 / 60 / 90 минут: округляем вверх до ближайшего
            mins = 0 if mins <= 0 else min(90, -(-mins // 30) * 30)
            r = c.request(f"{mins:03d}SAB", ("SAB", "E0", "B0"), timeout=1.5)
            if r is not None and r.startswith("E0"):
                st.sleep_ok = False
                st.errors = ""
                return {"ok": False, "error": "эта модель не принимает таймер сна по сети — только с пульта"}
            if r is None:
                c.request("?SAB", ("SAB",), timeout=1.0)
            return self._ok(c, sleep=mins)
        elif name in ("hdmi_out", "hdmi_audio", "pqls") and zone == "main":
            suffix, hi = {"hdmi_out": ("HDO", 2), "hdmi_audio": ("HO", 1), "pqls": ("PQ", 1)}[name]
            if not re.fullmatch(r"\d", arg) or int(arg) > hi:
                return {"ok": False, "error": f"значение 0…{hi}"}
            c.request(f"{arg}{suffix}", (suffix,))
        elif name in ("play", "pause", "stop", "next", "prev", "rev", "fwd", "repeat", "shuffle") and zone == "main":
            return self._transport(c, name)
        elif name == "seek" and zone == "main":
            return self._seek(c, arg)
        elif name.startswith("net_") and zone == "main":
            return self._net_cmd(c, name, arg)
        elif name == "raw":
            if not arg:
                return {"ok": False, "error": "пустая команда"}
            lines = c.raw(arg.upper() if re.fullmatch(r"[?\w]+", arg) else arg)
            txt = "\n".join(lines) if lines else "(ответа нет — неизвестная команда молчит)"
            return {"ok": True, "response": txt, "replies": lines}
        elif name == "display":
            c.request("?FL", ("FL",))
            return self._ok(c, response=st.display)
        else:
            return {"ok": False, "error": f"неизвестная команда: {name}"}
        if st.errors:
            err, st.errors = st.errors, ""
            return {"ok": False, "error": err}
        return self._ok(c)

    def _vol_by_steps(self, c: PioneerClient, target: int) -> None:
        """Громкость шагами VU/VD до target (для моделей без «nnnVL»). Не дольше ~80 шагов; стоп, если не двигается."""
        st = c.state
        if st.volume is None:
            c.request("?V", ("VOL",), timeout=1.0)
        for _ in range(80):
            cur = st.volume
            if cur is None or cur == target:
                break
            up = target > cur
            if c.request("VU" if up else "VD", ("VOL",), timeout=1.0) is None or st.volume == cur:
                break                                  # ответа нет / не сдвинулась — дальше не толкаем
            if (up and st.volume >= target) or (not up and st.volume <= target):
                break

    # ---- каталоги NET / USB ----
    _NW = {"up": 26, "down": 27, "right": 28, "left": 29, "enter": 30, "back": 31,
           "play": 10, "pause": 11, "stop": 20, "prev": 12, "next": 13, "rev": 14, "fwd": 15,
           "repeat": 34, "random": 35, "fav_add": 32, "fav_remove": 33}
    _IP = {"up": 13, "down": 14, "right": 15, "left": 16, "enter": 17, "back": 19,
           "play": 0, "pause": 1, "stop": 2, "prev": 3, "next": 4, "rev": 5, "fwd": 6, "repeat": 7, "random": 8}

    _UPNP = {"play": "play", "pause": "pause", "stop": "stop", "next": "next", "prev": "previous"}

    def _transport(self, c: PioneerClient, name: str) -> dict:
        """play / pause / stop / next / prev / repeat / shuffle для веб-плеера. У протокола нет «переключателя» паузы,
        поэтому «pause» = пауза, если играет, и play, если стоит. Не вышло по тексту — пробуем UPnP AVTransport."""
        st = c.state
        if st.power is False:
            return {"ok": False, "error": "ресивер выключен"}
        if st.input is None:
            c.request("?F", ("FN",))
        act = name
        if name == "pause":
            self._refresh_play(c, max_age=0.8)
            pl = self._play_info(c)["playing"]
            act = "play" if pl is False else "pause"
        err = ""
        done = False
        if st.input in NET_INPUTS or st.input in USB_INPUTS:
            fam = self._net_fam(c)
            tbl = self._NW if fam == "H" else self._IP
            key = {"shuffle": "random"}.get(act, act)
            if key in tbl:
                st.errors = ""
                c.send(f"{tbl[key]:02d}{'NW' if fam == 'H' else 'IP'}")
                time.sleep(0.5)
                if st.errors:
                    err, st.errors = st.errors, ""
                else:
                    done = True
            else:
                err = "команда недоступна для этого входа"
        else:
            err = "выберите вход NET или USB"
        if act in ("play", "pause") and done:
            # проверка: пауза должна остановить время трека; если время бежит — ресивер команду не принял → UPnP
            ns = st.net[self._net_fam(c)]
            before = _pos_dur(ns.play)[0]
            if before is not None:
                time.sleep(1.4)
                self._refresh_play(c, max_age=0.0)
                after = _pos_dur(ns.play)[0]
                if after is not None and ((act == "pause" and after > before) or (act == "play" and after == before)):
                    done, err = False, "ресивер не отреагировал на кнопку"
        if not done and act in self._UPNP and self.active:
            try:
                from . import renderer_control as rc
                ok, msg = rc.control(self.active.host, self._UPNP[act])
            except Exception as e:              # noqa: BLE001
                ok, msg = False, str(e)
            if ok:
                done = True
            else:
                err = f"{err}; UPnP: {msg}" if err else msg
        if not done:
            return {"ok": False, "error": err or "команда не выполнена"}
        if act in ("play", "pause"):
            self._pp_cmd = (act == "play", time.time() + 3.5)
        threading.Thread(target=lambda: (time.sleep(0.6), self._refresh_play(c, max_age=0.0)),
                         name="pioneer-play-refresh", daemon=True).start()
        return self._ok(c)

    def _seek(self, c: PioneerClient, arg: str) -> dict:
        """Перемотка на позицию (сек). В текстовом протоколе Pioneer команды перемотки по времени нет — используем
        UPnP AVTransport Seek рендерера ресивера (если он доступен); проверяем по времени трека."""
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
            return {"ok": False,
                    "error": "этот Pioneer не поддерживает перемотку по времени "
                             "(в текстовом протоколе такой команды нет, UPnP: " + str(msg)[:120] + ")"}
        self._pp_pos, self._pp_change = None, time.time()
        threading.Thread(target=lambda: (time.sleep(0.8), self._refresh_play(c, max_age=0.0)),
                         name="pioneer-seek-refresh", daemon=True).start()
        return self._ok(c)

    def _net_go(self, c: PioneerClient, fam: str, cmd: str, timeout: float = 2.5) -> bool:
        with c._cv:
            since = c._seq
        c.send(cmd)
        return c.net_settle(fam, since, timeout)

    def _net_cmd(self, c: PioneerClient, name: str, arg: str) -> dict:
        st = c.state
        if st.power is False:
            return {"ok": False, "error": "ресивер выключен"}
        if st.input is None:
            c.request("?F", ("FN",))
        if st.input not in NET_INPUTS and st.input not in USB_INPUTS:
            return {"ok": False, "error": "выберите вход NET (Internet Radio, Media Server, Favorites…) или USB"}
        fam = self._net_fam(c)
        ns = st.net[fam]
        q = {"H": "?GAH", "I": "?GAI"}[fam]
        sub = name[4:]

        def done(**extra) -> dict:
            return self._ok(c, net=self._net_dict(c), **extra)

        def go(cmd: str, timeout: float = 2.5) -> bool:
            with c._cv:
                since = c._seq
            c.send(cmd)
            return c.net_settle(fam, since, timeout)

        if sub == "refresh":
            go(q, 3.0)
            return done()
        if sub == "select":                                    # открыть папку / запустить строку страницы
            try:
                n = int(arg)
            except ValueError:
                return {"ok": False, "error": "номер строки на странице"}
            if n < 1 or n > max(ns.visible, 1):
                return {"ok": False, "error": f"строка 1…{max(ns.visible, 1)}"}
            go(f"{n:02d}GF{fam}", 6.0)
            return done()
        if sub == "page":                                      # next | prev | first | номер первой строки страницы
            vis = ns.visible or 8
            if arg in ("next", "prev", "first", ""):
                if arg == "next":
                    pos = ns.first + vis
                    pos = 1 if pos > ns.total else pos
                elif arg == "prev":
                    pos = ns.first - vis
                    pos = ((max(ns.total, 1) - 1) // vis) * vis + 1 if pos < 1 else pos
                else:
                    pos = 1
            else:
                try:
                    pos = max(1, int(arg))
                except ValueError:
                    return {"ok": False, "error": "page: next | prev | first | номер строки"}
            go(f"{pos:05d}GG{fam}")
            return done()
        if sub == "open":                                      # открыть пункт по общему номеру (из «весь список»)
            try:
                idx = int(arg)
            except ValueError:
                return {"ok": False, "error": "номер пункта списка"}
            vis = ns.visible or 8
            if ns.screen_type != 1 or not (ns.first <= idx <= ns.last):
                go(f"{((idx - 1) // vis) * vis + 1:05d}GG{fam}")
            if not (ns.first <= idx <= ns.last):
                return {"ok": False, "error": "пункт не найден на странице (список изменился?)"}
            go(f"{idx - ns.first + 1:02d}GF{fam}", 6.0)
            return done()
        if sub == "all":                                       # весь список папки постранично (до arg пунктов, по умолчанию 160)
            return self._net_all(c, fam, int(arg) if arg.isdigit() else 160)
        if sub == "key":
            code = (self._NW if fam == "H" else self._IP).get(arg)
            if code is None or arg in ("play", "pause", "stop", "prev", "next", "rev", "fwd", "repeat", "random",
                                       "fav_add", "fav_remove"):
                return {"ok": False, "error": "клавиша: up | down | left | right | enter | back"}
            go(f"{code:02d}{'NW' if fam == 'H' else 'IP'}", 2.0)
            return done()
        if sub in ("play", "pause", "stop", "prev", "next", "rev", "fwd", "repeat", "random", "fav_add", "fav_remove"):
            tbl = self._NW if fam == "H" else self._IP
            if sub not in tbl or (fam == "I" and sub.startswith("fav")):
                return {"ok": False, "error": "эта команда есть только у NET"}
            c.send(f"{tbl[sub]:02d}{'NW' if fam == 'H' else 'IP'}")
            time.sleep(0.5)
            go(q, 2.0)                                          # перечитать экран «играет»
            return done()
        return {"ok": False, "error": f"неизвестная команда: {name}"}

    def _net_all(self, c: PioneerClient, fam: str, limit: int) -> dict:
        """Прочитать весь список текущей папки (страницы по 8 строк) и вернуть на прежнюю страницу."""
        ns = c.state.net[fam]
        if ns.screen_type != 1:
            return {"ok": False, "error": "сейчас открыт не список (идёт воспроизведение или меню)"}
        vis = ns.visible or 8
        total, back = ns.total, ns.first or 1
        limit = max(vis, min(limit, 500))
        items: Dict[int, dict] = {}

        def grab() -> None:
            for n, l in list(ns.lines.items()):
                items[ns.first + n - 1] = {"idx": ns.first + n - 1, "type": l["type"],
                                           "kind": _NET_KIND.get(l["type"], "other"), "text": l["text"]}

        pos = 1
        while pos <= min(total, limit):
            if ns.first != pos or ns.screen_type != 1:
                with c._cv:
                    since = c._seq
                c.send(f"{pos:05d}GG{fam}")
                if not c.net_settle(fam, since, 1.5, 0.25):
                    break
            if ns.screen_type != 1:
                break
            grab()
            pos = ns.first + vis
        if back != ns.first and ns.screen_type == 1:
            with c._cv:
                since = c._seq
            c.send(f"{back:05d}GG{fam}")
            c.net_settle(fam, since, 1.5, 0.25)
        out = [items[k] for k in sorted(items)]
        return self._ok(c, net=self._net_dict(c), items=out, total=total, truncated=len(out) < total)

    # ---- запуск трека из каталогов эмулятора: меню Media Server на самом ресивере ----
    def _net_find(self, c: PioneerClient, title: str, hint: Optional[int], server: bool = False,
                  want_dir: Optional[bool] = None, aliases=()) -> Tuple[Optional[int], str, int, List[str]]:
        """Найти пункт текущего списка по названию. Возвращает (общий номер пункта, текст, всего, увиденные названия).

        hint — номер пункта в папке каталога (с 0): страницу с ним смотрим первой."""
        fam = "H"
        ns = c.state.net[fam]
        match = _server_ok if server else _title_ok
        vis = ns.visible or 8
        total = ns.total
        starts = list(range(1, max(total, 1) + 1, vis))
        if hint is not None and 0 <= hint < total:
            hs = (hint // vis) * vis + 1
            if hs in starts:
                starts.remove(hs)
                starts.insert(0, hs)
        seen = []
        wanted = _menu_names(title, want_dir is False)
        for t in aliases:
            wanted.update(_menu_names(t))
        candidates = []
        for st in starts:
            if ns.first != st or ns.screen_type != 1:
                if not self._net_go(c, fam, f"{st:05d}GG{fam}", 4.0):
                    break
            if ns.screen_type != 1:
                break
            if not any(row["text"].strip() for row in ns.lines.values()):
                self._net_go(c, fam, "?GAH", 2.0)
            for n, line in sorted(list(ns.lines.items())):
                txt = line["text"].strip()
                idx = ns.first + n - 1
                if not txt or idx < 1 or idx > ns.total or n < 1 or idx > ns.last:
                    continue
                seen.append(txt)
                if want_dir is True and line["type"] != 1:
                    continue
                if want_dir is False and line["type"] not in (2, 5):
                    continue
                names = _menu_names(txt)
                if not names:
                    continue
                if _nt(txt) == _nt(title):
                    rank = 4
                elif names & wanted:
                    rank = 3
                elif (server and match(txt, title)) or any(
                        len(v) >= 6 and w.startswith(v) for v in names for w in wanted):
                    rank = 2
                elif want_dir is False and not aliases and match(txt, title):
                    rank = 1
                else:
                    continue
                candidates.append((rank, hint == idx-1, idx, txt))
            if candidates and max(candidates)[:2] >= (3, True):
                break
            if server and any(v[0] == 4 for v in candidates):
                break
        if candidates:
            candidates.sort(reverse=True)
            best = candidates[0]
            if len(candidates) == 1 or candidates[1][:2] != best[:2]:
                return best[2], best[3], total, seen
        log.info("pioneer nav: экран %r, найдено %d совпадений, строки %r", ns.name, len(candidates), seen[:8])
        return None, "", total, seen

    def _net_open_idx(self, c: PioneerClient, idx: int) -> bool:
        fam = "H"
        ns = c.state.net[fam]
        vis = ns.visible or 8
        if ns.screen_type != 1 or not (ns.first <= idx <= ns.last):
            self._net_go(c, fam, f"{((idx - 1) // vis) * vis + 1:05d}GG{fam}", 4.0)
        if not (ns.first <= idx <= ns.last):
            return False
        return self._net_go(c, fam, f"{idx - ns.first + 1:02d}GF{fam}", 8.0)

    def _net_to_root(self, c: PioneerClient) -> None:
        """Вернуться в корень меню Media Server (RETURN, пока экран меняется)."""
        fam = "H"
        ns = c.state.net[fam]
        self._net_go(c, fam, "?GAH", 3.0)
        stuck = 0
        for _ in range(16):
            if ns.screen_type == 1 and not ns.keys[2]:
                break                                           # RETURN недоступен — выше некуда
            prev = (ns.name, ns.first, ns.total, ns.screen_type)
            self._net_go(c, fam, "31NW", 2.5)
            stuck = stuck + 1 if (ns.name, ns.first, ns.total, ns.screen_type) == prev else 0
            if stuck >= 2:
                break

    def _p_set_pos(self, c: PioneerClient, trail: List[dict]) -> None:
        self._ppos = {"ts": time.time(), "host": self.active.host if self.active else "",
                      "trail": [{"title": n.get("title"), "index": n.get("index")} for n in trail]}

    def _p_resume(self, c: PioneerClient, trail: List[dict]) -> Optional[int]:
        """Ресивер уже в папке нашего сервера (запомнили при прошлой навигации)? → сколько папок пути уже открыто;
        лишние уровни закрываем RETURN. Не уверены в положении — None (идём с корня)."""
        pos = getattr(self, "_ppos", None)
        host = self.active.host if self.active else ""
        if not pos or pos.get("host") != host or time.time() - pos.get("ts", 0) > 900:
            return None
        cur = pos.get("trail") or []
        ns = c.state.net["H"]
        self._net_go(c, "H", "?GAH", 3.0)
        if ns.screen_type >= 2:                                  # экран «играет» — RETURN к списку папки
            self._net_go(c, "H", "31NW", 3.0)
            self._net_go(c, "H", "?GAH", 3.0)
        if ns.screen_type != 1:
            return None
        depth = len(cur)
        if depth > 0 and not _title_ok(ns.name or "", cur[-1].get("title") or "") \
                and not _title_ok(cur[-1].get("title") or "", ns.name or ""):
            return None                                          # стоим не там, где помним
        k = 0
        while k < min(depth, len(trail)) and _title_ok(cur[k].get("title") or "", trail[k].get("title") or "") \
                and (cur[k].get("index") in (None, trail[k].get("index")) or trail[k].get("index") is None):
            k += 1
        for left in range(depth - k):
            if not ns.keys[2]:
                return None
            prev = (ns.name, ns.first, ns.total)
            self._net_go(c, "H", "31NW", 3.0)
            if (ns.name, ns.first, ns.total) == prev:
                return None
        if depth > k:
            self._net_go(c, "H", "?GAH", 3.0)
            if k > 0 and not (_title_ok(ns.name or "", cur[k - 1].get("title") or "")
                              or _title_ok(cur[k - 1].get("title") or "", ns.name or "")):
                return None
        self._p_set_pos(c, cur[:k])
        log.info("pioneer: ресивер уже в «%s» — общий путь %d из %d папок", ns.name, k, len(trail))
        return k

    def pause_before_switch(self) -> bool:
        """Перед переключением трека — пауза, если играет (чтобы музыка не тянулась, пока ресивер ходит по меню)."""
        try:
            c = self.client()
            if not c or c.state.power is False:
                return False
            if c.state.input not in NET_INPUTS and c.state.input not in USB_INPUTS:
                return False
            self._refresh_play(c, max_age=0.8)
            if self._play_info(c).get("playing") is not True:
                return False
            r = self._transport(c, "pause")
            if r.get("ok"):
                log.info("pioneer: перед переключением трека — пауза")
            return bool(r.get("ok"))
        except Exception:                      # noqa: BLE001 — пауза необязательна
            log.debug("pioneer: пауза перед переключением не удалась", exc_info=True)
            return False

    def _nav(self, c: PioneerClient, trail: List[dict], track: Optional[dict], hint: str,
             sync_only: bool = False) -> dict:
        res = self._nav_once(c, trail, track, hint, True, sync_only)
        if not res.get("ok") and getattr(self, "_p_resumed", False) and not res.get("aborted"):
            log.warning("pioneer: путь от текущего места не удался (%s) — повторяю с корня", res.get("error"))
            self._ppos = None
            res = self._nav_once(c, trail, track, hint, False, sync_only)
        if not res.get("ok"):
            self._ppos = None
        return res

    def _nav_once(self, c: PioneerClient, trail: List[dict], track: Optional[dict], hint: str,
                  use_resume: bool, sync_only: bool = False) -> dict:
        st = c.state
        fam = "H"
        ns = st.net[fam]
        c.connect()
        self._p_resumed = False
        if st.power is None:
            c.request("?P", ("PWR",))
        if sync_only and (st.power is False or st.input != "44"):
            return {"ok": False, "error": "ресивер выключен или не на входе Media Server (синхронизация пропущена)"}
        if st.power is False:
            c.request("PO", ("PWR",), 2.5)
            time.sleep(5.0)                                     # ресиверу нужно время после включения
        if st.input != "44":
            r = c.request("44FN", ("FN",), timeout=3.5)
            if r is None or not r.startswith("FN"):
                return {"ok": False, "error": "вход Media Server (44) недоступен у этой модели или ресивер не ответил"}
            time.sleep(1.2)
        k0 = self._p_resume(c, trail) if use_resume else None
        if k0 is not None:
            self._p_resumed = True
        else:
            self._ppos = None
            k0 = 0
            self._net_to_root(c)
        # 1) сервер (если после RETURN оказались в верхнем меню — заходим в Media Server и ищем снова)
        opened = self._p_resumed
        for _ in range(0 if self._p_resumed else 4):
            idx, txt, total, seen = self._net_find(c, hint, None, server=True, want_dir=True)
            if idx is not None:
                if not self._net_open_idx(c, idx):
                    return {"ok": False, "error": f"не удалось открыть сервер «{txt}»"}
                opened = True
                break
            ms, _t, _n, _s = self._net_find(c, "Media Server", None, want_dir=True)
            if ms is not None and self._net_open_idx(c, ms):
                continue
            break
        if not opened:
            return {"ok": False, "error": f"сервер «{hint}» не найден на ресивере (видны: {', '.join(seen[:12]) or 'пусто'})"}
        if not self._p_resumed:
            self._p_set_pos(c, [])
        # 2) папки по пути каталога
        for ti in range(k0, len(trail)):
            node = trail[ti]
            if sync_only and getattr(self, "_sync_abort", False):
                return {"ok": False, "aborted": True, "error": "прервано"}
            idx, txt, total, seen = self._net_find(c, node.get("title") or "", node.get("index"), want_dir=True)
            if idx is None:
                return {"ok": False, "error": f"папка «{node.get('title')}» не определена на ресивере "
                                              f"(экран {ns.name}, видны: {', '.join(seen[:8]) or 'пусто'})"}
            if not self._net_open_idx(c, idx):
                return {"ok": False, "error": f"не удалось открыть папку «{node.get('title')}»"}
            self._p_set_pos(c, trail[:ti + 1])
        if track is None:
            return {"ok": True, "synced": True}
        # 3) трек
        ttl = track.get("title") or ""
        idx, txt, total, seen = self._net_find(c, ttl, track.get("index"), want_dir=False,
                                               aliases=track.get("aliases") or ())
        if idx is None:
            return {"ok": False, "error": f"трек «{ttl}» не определён (видны: {', '.join(seen[:8]) or 'пусто'})"}
        if not self._net_open_idx(c, idx):
            return {"ok": False, "error": f"ресивер не открыл трек «{ttl}»"}
        end = time.time() + 15.0
        while time.time() < end:
            if ns.screen_type >= 2:
                time.sleep(1.0)
                self._net_go(c, fam, "?GAH", 2.0)
                return {"ok": True, "title": ns.play.get(20) or ttl}
            time.sleep(0.5)
        return {"ok": False, "error": "ресивер не начал воспроизведение (экран «играет» не появился)"}

    def play_server_path(self, trail, track, server_hint: str = "DLNA") -> dict:
        c = self.client()
        if not c:
            return {"ok": False, "error": "ресивер не выбран"}
        if not self._nav_lock.acquire(timeout=45):
            return {"ok": False, "error": "ресивер занят другой командой"}
        try:
            self._sync_abort = True                           # фоновая синхронизация уступает воспроизведению
            self.pause_before_switch()
            with c._lock:
                return self._nav(c, [dict(n) for n in (trail or [])], track, server_hint or "DLNA")
        except PioneerError as e:
            return {"ok": False, "error": str(e)}
        finally:
            self._nav_lock.release()

    def play_url(self, stream_url: str, title: str = "Track") -> dict:
        # прямой UPnP-push старые Pioneer не принимают надёжно — сразу идём через меню Media Server
        return {"ok": False, "error": "UPnP-push для старых Pioneer не используется"}

    def _sync_run(self, trail, server_hint: str, lock_timeout: float) -> bool:
        c = self.client()
        if not c or not self.active:
            return False
        if not self._nav_lock.acquire(timeout=lock_timeout):
            log.info("синхронизация каталога (Pioneer): ресивер занят")
            return False
        try:
            self._sync_abort = False
            with c._lock:
                res = self._nav(c, [dict(n) for n in (trail or [])], None, server_hint or "DLNA", sync_only=True)
            if not res.get("ok") and not res.get("aborted"):
                log.info("синхронизация каталога (Pioneer) не удалась: %s", res.get("error"))
            return bool(res.get("ok"))
        except PioneerError as e:
            log.info("синхронизация каталога (Pioneer): %s", e)
            return False
        except Exception:                                    # noqa: BLE001
            log.exception("pioneer sync")
            return False
        finally:
            self._nav_lock.release()

    def sync_browse(self, trail, server_hint: str = "DLNA") -> bool:
        """Веб-каталог открыл папку → ресивер открывает её же (фоном, с задержкой-«дебаунсом»; от текущего места)."""
        if not self.active:
            return False
        with self._sync_cv:
            self._sync_want = ([dict(n) for n in (trail or [])], server_hint)
            self._sync_abort = True
            if self._sync_thread is None or not self._sync_thread.is_alive():
                self._sync_thread = threading.Thread(target=self._sync_worker, name="pioneer-sync", daemon=True)
                self._sync_thread.start()
        return True

    def _sync_worker(self) -> None:
        while True:
            time.sleep(0.9)
            with self._sync_cv:
                want, self._sync_want = self._sync_want, None
            if not want:
                return
            if not self._sync_run(want[0], want[1], 8.0):
                with self._sync_cv:
                    pass

    def sync_browse_wait(self, trail, server_hint: str = "DLNA", timeout: float = 60.0) -> bool:
        if not self.active:
            return False
        with self._sync_cv:
            self._sync_want = None
            self._sync_abort = True
        return self._sync_run(trail, server_hint, timeout)


manager = PioneerManager()
