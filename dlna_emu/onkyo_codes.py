"""Таблицы кодов eISCP (Onkyo / Integra / Pioneer) по спецификации ISCP v1.38.

Ресивер принимает не всё: набор входов и режимов зависит от модели. Поэтому в веб-панели
показываем полный справочник, а неподдерживаемое ресивер просто игнорирует (ответа нет).
"""
from __future__ import annotations

from typing import Dict, Optional

# SLI / SLZ / SL3 — выбор источника
INPUTS: Dict[str, str] = {
    "00": "VIDEO1 · VCR/DVR",
    "01": "VIDEO2 · CBL/SAT",
    "02": "VIDEO3 · GAME",
    "03": "VIDEO4 · AUX",
    "04": "VIDEO5 · AUX2/GAME2",
    "05": "VIDEO6 · PC",
    "06": "VIDEO7",
    "10": "BD/DVD",
    "11": "STRM BOX",
    "12": "TV",
    "20": "TAPE1 · TV/TAPE",
    "21": "TAPE2",
    "22": "PHONO",
    "23": "CD · TV/CD",
    "24": "FM",
    "25": "AM",
    "26": "TUNER",
    "27": "MUSIC SERVER (DLNA)",
    "28": "INTERNET RADIO",
    "29": "USB (передний)",
    "2A": "USB (задний)",
    "2B": "NETWORK (NET)",
    "2C": "USB (переключение)",
    "2D": "AirPlay",
    "2E": "Bluetooth",
    "2F": "USB DAC",
    "30": "MULTI CH",
    "31": "XM",
    "32": "SIRIUS",
    "33": "DAB",
    "40": "Universal PORT",
    "41": "LINE",
    "42": "LINE2",
    "44": "OPTICAL",
    "55": "HDMI 5",
    "56": "HDMI 6",
    "57": "HDMI 7",
    "80": "SOURCE",
}

# Входы, у которых есть сетевые метаданные (NTI/NAT/NAL/NJA): музыкальный сервер, интернет-радио, USB, NET, AirPlay.
# На остальных (TV, CD, BD/DVD, Bluetooth …) «играет» внешний источник — названия трека у ресивера нет.
NET_META_INPUTS = frozenset({"27", "28", "29", "2A", "2B", "2C", "2D"})

# LMD — режим прослушивания
LISTENING: Dict[str, str] = {
    "00": "STEREO",
    "01": "DIRECT",
    "02": "SURROUND",
    "03": "FILM / Game-RPG",
    "04": "THX",
    "05": "ACTION / Game-Action",
    "06": "MUSICAL / Game-Rock",
    "07": "MONO MOVIE",
    "08": "ORCHESTRA",
    "09": "UNPLUGGED",
    "0A": "STUDIO-MIX",
    "0B": "TV LOGIC",
    "0C": "ALL CH STEREO",
    "0D": "THEATER-DIMENSIONAL",
    "0E": "ENHANCED 7 / Game-Sports",
    "0F": "MONO",
    "11": "PURE AUDIO",
    "12": "MULTIPLEX",
    "13": "FULL MONO",
    "14": "DOLBY VIRTUAL",
    "15": "DTS Surround Sensation",
    "16": "Audyssey DSX",
    "1F": "Whole House",
    "40": "Straight Decode / 5.1ch Surround",
    "41": "Dolby EX / DTS ES",
    "42": "THX Cinema",
    "43": "THX Surround EX",
    "44": "THX Music",
    "45": "THX Games",
    "50": "THX U2/S2 Cinema",
    "51": "THX U2/S2 Music",
    "52": "THX U2/S2 Games",
    "80": "Dolby Atmos / Dolby Surround (PLII Movie)",
    "81": "PLII Music",
    "82": "DTS:X / Neural:X (Neo:6 Cinema)",
    "83": "Neo:6 Music",
    "84": "Dolby Surround THX Cinema",
    "85": "DTS Neural:X THX Cinema",
    "86": "PLII Game",
    "87": "Neural Surround",
    "88": "Neural THX",
    "89": "Dolby Surround THX Games (PLII THX Games)",
    "8A": "DTS Neural:X THX Games (Neo:6 THX Games)",
    "8B": "Dolby Surround THX Music (PLII THX Music)",
    "8C": "DTS Neural:X THX Music (Neo:6 THX Music)",
    "8D": "Neural THX Cinema",
    "8E": "Neural THX Music",
    "8F": "Neural THX Games",
    "90": "PLIIz Height",
    "91": "Neo:6 Cinema + DTS Surround Sensation",
    "92": "Neo:6 Music + DTS Surround Sensation",
    "93": "Neural Digital Music",
    "94": "PLIIz Height + THX Cinema",
    "95": "PLIIz Height + THX Music",
    "96": "PLIIz Height + THX Games",
    "97": "PLIIz Height + THX U2/S2 Cinema",
    "98": "PLIIz Height + THX U2/S2 Music",
    "99": "PLIIz Height + THX U2/S2 Games",
    "FF": "Auto Surround",
}

DIMMER: Dict[str, str] = {"00": "Яркий", "01": "Приглушённый", "02": "Тёмный", "03": "Выкл. дисплей"}

# Сообщения ресивера о состоянии → поле OnkyoState (главная зона и дополнительные)
ZONES = {
    "2": {"power": "ZPW", "volume": "ZVL", "mute": "ZMT", "input": "SLZ"},
    "3": {"power": "PW3", "volume": "VL3", "mute": "MT3", "input": "SL3"},
}


def input_name(code: Optional[str]) -> str:
    code = (code or "").upper()
    return INPUTS.get(code, f"вход {code}" if code else "")


def listening_name(code: Optional[str]) -> str:
    code = (code or "").upper()
    return LISTENING.get(code, f"режим {code}" if code else "")


def resolve_input(arg: str) -> Optional[str]:
    """Код входа по коду («2B») или по названию («net», «bluetooth»)."""
    a = (arg or "").strip().upper()
    if a in INPUTS:
        return a
    low = (arg or "").strip().casefold()
    if not low:
        return None
    for code, name in INPUTS.items():
        if low == name.casefold() or low in name.casefold().split(" · "):
            return code
    for code, name in INPUTS.items():
        if low in name.casefold():
            return code
    return None


# --- звук: тон, уровни каналов -----------------------------------------------------------------
HDMI_OUT = {"00": "Выкл. (аналог)", "01": "Main", "02": "Sub", "03": "Main + Sub",
            "04": "Both (Main)", "05": "Both (Sub)"}
LATE_NIGHT = {"00": "Выкл.", "01": "Низкий", "02": "Высокий", "03": "Авто"}

# клавиши сетевого пульта NTC (NET/USB) и экранного меню OSD — только из этого списка
NTC_KEYS = ("PLAY", "STOP", "PAUSE", "P/P", "TRUP", "TRDN", "FF", "REW", "REPEAT", "RANDOM", "DISPLAY",
            "ALBUM", "ARTIST", "GENRE", "PLAYLIST", "RIGHT", "LEFT", "UP", "DOWN", "SELECT", "SETUP",
            "RETURN", "CHUP", "CHDN", "MENU", "TOP", "LIST", "MEMORY")
OSD_KEYS = ("MENU", "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "EXIT", "HOME", "QUICK")

# куда какая команда уровня (ресивер: CTL — центр, SWL — сабвуфер 1, SW2 — сабвуфер 2)
LEVEL_CMDS = {"center": "CTL", "sub1": "SWL", "sub2": "SW2"}


def fmt_tone(n: int) -> str:
    """-10..+10 → «-A»…«00»…«+A» (формат TFR)."""
    n = max(-10, min(10, int(n)))
    return "00" if n == 0 else f"{'+' if n > 0 else '-'}{abs(n):X}"


def parse_tone(raw: str):
    """«+3» / «-A» / «00» → -10..10 (None — не разобрать)."""
    raw = (raw or "").strip()
    if raw == "00":
        return 0
    if len(raw) == 2 and raw[0] in "+-":
        try:
            v = int(raw[1], 16)
        except ValueError:
            return None
        return v if raw[0] == "+" else -v
    return None


def parse_level(raw: str):
    """Уровень канала (CTL/SWL/SW2) → дБ. Форматы по спецификации: «+C»/«-C»/«00» (шаг 1 дБ),
    «+18»/«-18»/«000» (шаг 0,5 дБ). Трёхсимвольный ответ считаем шагом 0,5 дБ (у новых моделей)."""
    s = (raw or "").strip()
    if not s:
        return None
    if set(s) <= {"0"}:
        return 0.0
    sign = -1 if s[0] == "-" else 1
    digits = s[1:] if s[0] in "+-" else s
    try:
        v = int(digits, 16)
    except ValueError:
        return None
    return float(sign * v) if len(digits) == 1 else sign * v / 2.0



# --- управление телевизором и BD/DVD через HDMI CEC (ресивер пересылает по CEC) -------------------
# CTV: «Control TV over HDMI-CEC» — набор клавиш из таблицы команд eISCP (и строки есть в приложении Onkyo Controller 3.7.0).
CTV_KEYS = ("POWER", "PWRON", "PWROFF", "CHUP", "CHDN", "VLUP", "VLDN", "MUTE", "DISP", "INPUT",
            "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "CLEAR", "SETUP", "GUIDE", "PREV",
            "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "RETURN", "A", "B", "C", "D")
# CDV: команда плеера BD/DVD. Набор клавиш восстановлен по строкам приложения (в открытой таблице её нет) —
# на реальном ресивере не проверялся.
CDV_KEYS = ("POWER", "PWRON", "PWROFF", "PLAY", "STOP", "PAUSE", "SKIP.F", "SKIP.R", "REW", "FF",
            "DISC.F", "DISC.R", "TOPMENU", "MENU", "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "RETURN",
            "DISP", "AUDIO", "ANGLE", "RESUME", "SETUP", "CLEAR", "HOME")
