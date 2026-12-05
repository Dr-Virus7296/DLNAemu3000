"""Транслитерация кириллицы в латиницу для названий, которые видит ресивер.

Многие ресиверы (Onkyo, Yamaha) криво показывают кириллицу. Если включить транслит
(веб-панель → Настройки → «Транслит»), названия папок, треков, исполнителей и альбомов
в ответах ContentDirectory и в метаданных, которые уходят на ресивер, пишутся латиницей:

    «тринадцать карат - как дела»  →  «trinadcat karat - kak dela»

Теги, вшитые в сам аудиофайл/поток (артист, трек, альбом — их ресивер читает сам), подменяются
на лету при отдаче потока — см. ``tagstream.py``. Файлы и потоки площадок при этом не меняются.

Веб-панель всегда показывает оригинальные названия — транслит применяется только к тому,
что отдаётся устройствам.
"""
from __future__ import annotations

import html
import re
import threading
from collections import OrderedDict

_ENABLED = False
_LOCK = threading.Lock()

_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # украинский / белорусский
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "u",
}

_CYR_RE = re.compile("[\u0400-\u04ff]")


def set_enabled(value: bool) -> None:
    global _ENABLED
    with _LOCK:
        _ENABLED = bool(value)


def is_enabled() -> bool:
    return _ENABLED


# ---- обратная карта «латиница → оригинал»: веб-панель показывает то, что ресивер сообщает о себе
# (eISCP/UPnP), а там уже транслит. По этой карте возвращаем оригинальные названия. ----
_REV: "OrderedDict[str, str]" = OrderedDict()
_REV_MAX = 20000


def _norm(s: str) -> str:
    return " ".join(s.casefold().split())


def _remember(orig: str, tr: str) -> None:
    if not tr or tr == orig:
        return
    with _LOCK:
        for k in (tr, _norm(tr)):
            _REV[k] = orig
            _REV.move_to_end(k)
        while len(_REV) > _REV_MAX:
            _REV.popitem(last=False)


# Продолжение после этих символов — уже другая часть названия («… & Роки», «… feat. …», «… - live»):
# если полное название ресивера оканчивается ПЕРЕД ними, это не «обрезано дисплеем», а самостоятельное имя.
_SEP_AFTER = " &,;/+-\u2013\u2014([|"


def restore(text: str) -> str:
    """Текст, который показывает ресивер (транслит) → оригинал, если мы его транслитерировали раньше.
    Точное совпадение, затем без учёта регистра/пробелов, затем «обрезано дисплеем ресивера» (префикс).

    Префиксное совпадение осторожное: иначе исполнитель «Playingtheangel» подхватывал хвост « & Роки» от
    предыдущего трека «Playingtheangel & Роки». Префикс принимается, только если обрезка пришлась внутрь
    слова (или у текста есть «…») и все подходящие записи ведут к одному и тому же оригиналу."""
    if not text or not isinstance(text, str) or _CYR_RE.search(text):
        return text
    with _LOCK:
        hit = _REV.get(text) or _REV.get(_norm(text))
        if hit:
            return hit
        n = _norm(text)
        ellipsis = n.endswith(("\u2026", "..."))
        if ellipsis:
            n = n.rstrip(".\u2026 ")
        if len(n) >= 8:
            found = None
            for k in reversed(_REV):
                if len(k) > len(n) and k.startswith(n) and k == _norm(k):
                    if not ellipsis and k[len(n)] in _SEP_AFTER:
                        continue                      # полное имя, за которым в другом треке шло продолжение
                    if found is None:
                        found = _REV[k]
                    elif _REV[k] != found:
                        return text                   # неоднозначно — лучше показать как есть
            if found:
                return found
    return text


def restore_obj(obj):
    """restore() для всех строк внутри dict/list (ответы веб-API про «сейчас играет»)."""
    if isinstance(obj, str):
        return restore(obj)
    if isinstance(obj, dict):
        return {k: restore_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [restore_obj(v) for v in obj]
    return obj


def translit_always(text: str) -> str:
    """Транслитерация независимо от настройки."""
    if not text or not _CYR_RE.search(text):
        return text
    res = _translit_core(text)
    _remember(text, res)
    return res


def _translit_core(text: str) -> str:
    out = []
    n = len(text)
    for i, ch in enumerate(text):
        low = ch.lower()
        rep = _MAP.get(low)
        if rep is None:
            out.append(ch)
            continue
        if ch == low or not rep:
            out.append(rep)
            continue
        # заглавная буква
        if len(rep) == 1:
            out.append(rep.upper())
            continue
        # «Ж», «Ш», «Ч» …: если рядом тоже заглавная — ЖИРНЫЙ → ZHIRNYY, иначе Zhirnyy
        nxt = text[i + 1] if i + 1 < n else ""
        prv = text[i - 1] if i > 0 else ""
        if (nxt and nxt.isupper()) or (prv and prv.isupper()):
            out.append(rep.upper())
        else:
            out.append(rep.capitalize())
    return "".join(out)


def translit(text: str) -> str:
    """Транслит, если он включён в настройках; иначе исходная строка."""
    if not _ENABLED:
        return text
    return translit_always(text)


# Поля DIDL, которые показывает ресивер.
_DIDL_FIELD_RE = re.compile(
    r"(<(?P<tag>dc:title|dc:creator|dc:publisher|upnp:artist|upnp:albumArtist|upnp:album|upnp:genre|upnp:composer|upnp:conductor|upnp:author)(?:\s[^>]*)?>)"
    r"(?P<body>[^<]*)"
    r"(</(?P=tag)>)"
)


def translit_didl(didl: str) -> str:
    """Транслитерировать названия/исполнителей/альбомы внутри DIDL-Lite (XML остаётся валидным:
    латинские буквы не требуют экранирования, а уже экранированные сущности не трогаем)."""
    if not _ENABLED or not didl or not _CYR_RE.search(didl):
        return didl

    def _sub(m: "re.Match[str]") -> str:
        body = m.group("body")
        if not _CYR_RE.search(body):
            return m.group(0)
        tr = translit_always(body)
        # в DIDL текст экранирован (&amp; &quot;), а ресивер показывает его уже без экранирования — запомним и так
        raw = html.unescape(body)
        if raw != body:
            _remember(raw, html.unescape(tr))
        return m.group(1) + tr + m.group(4)

    return _DIDL_FIELD_RE.sub(_sub, didl)
