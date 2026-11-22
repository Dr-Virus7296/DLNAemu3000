"""Коды входов (``SI``) и режимов звука (``MS``) текстового протокола Denon AVR (telnet, порт 23).

Берутся ТОЛЬКО значения, которые реально отправляют / принимают рабочие проекты-референсы:
AVRControl (SAMDestroy), DenonRemote (Perkka2), Denon_AVR-Remote (ReXx09). Ничего сверх этого не добавляется.
Код команды у Denon — сам текст: ``SIDVD``, ``MSSTEREO``. У конкретной модели доступна лишь часть значений —
лишнее ресивер молча игнорирует.
"""

from __future__ import annotations

# (код SI, подпись). HEOS-сервисов (кроме общего входа NET) здесь нет — эмулятору нужен только DLNA.
INPUTS = [
    ("PHONO", "Phono"), ("CD", "CD"), ("TUNER", "Tuner"), ("DVD", "DVD"), ("BD", "Blu-ray"), ("TV", "TV Audio"),
    ("SAT/CBL", "SAT/CBL"), ("MPLAY", "Media Player"), ("GAME", "Game"), ("GAME1", "Game 1"), ("GAME2", "Game 2"),
    ("AUX1", "AUX 1"), ("AUX2", "AUX 2"), ("AUX3", "AUX 3"), ("AUX4", "AUX 4"), ("AUX5", "AUX 5"),
    ("AUX6", "AUX 6"), ("AUX7", "AUX 7"), ("HDRADIO", "HD Radio"), ("BT", "Bluetooth"),
    ("NET", "NET"), ("SERVER", "Media Server"), ("IRADIO", "Internet Radio"), ("FAVORITES", "Favorites"),
    ("USB/IPOD", "USB / iPod"), ("USB", "USB"), ("IPD", "iPod Direct"), ("IRP", "Internet Radio (IRP)"),
    ("FVP", "Favorites (FVP)"),
]

# Режимы звука (``MS``): KNOWN_MODE_COMMANDS / SURROUND_MODES (Denon_AVR-Remote), SoundModes (DenonRemote),
# теги кнопок AVRControl.
SURROUND = [
    ("AUTO", "Auto"), ("MOVIE", "Movie"), ("MUSIC", "Music"), ("GAME", "Game"), ("DIRECT", "Direct"),
    ("PURE DIRECT", "Pure Direct"), ("STEREO", "Stereo"), ("MCH STEREO", "Multi Ch Stereo"),
    ("DOLBY DIGITAL", "Dolby Digital"), ("DOLBY SURROUND", "Dolby Surround"), ("DOLBY ATMOS", "Dolby Atmos"),
    ("DOLBY AUDIO-DSUR", "Dolby Audio - Dolby Surround"), ("DTS SURROUND", "DTS Surround"), ("DTS:X", "DTS:X"),
    ("NEURAL:X", "DTS Neural:X"), ("VIRTUAL:X", "DTS Virtual:X"), ("AURO3D", "Auro-3D"),
    ("MULTI CH IN", "Multi Ch In"), ("MULTI CH IN 7.1", "Multi Ch In 7.1"), ("MONO MOVIE", "Mono Movie"),
    ("MONO", "Mono"), ("ROCK ARENA", "Rock Arena"), ("JAZZ CLUB", "Jazz Club"), ("MATRIX", "Matrix"),
    ("VIDEO GAME", "Video Game"), ("VIRTUAL", "Virtual"),
]

INPUT_NAMES = dict(INPUTS)
SURROUND_NAMES = dict(SURROUND)

# Вход зоны 2 / 3, повторяющий главную зону (``Z2SOURCE``) — DenonRemote.
ZONE_FOLLOW = ("SOURCE", "Как главная зона")

# Сетевые входы (NET, медиасервер, интернет-радио, USB …); у остальных (TV, CD, DVD …) играет внешний источник.
NET_INPUT_NAMES = frozenset({"NET", "SERVER", "IRADIO", "FAVORITES", "USB/IPOD", "USB", "IPD", "IRP", "FVP"})
