"""Тексты песен для караоке: LRCLIB (https://lrclib.net) → строки с таймкодами.

Запросы идут с самого эмулятора (а не из браузера): у браузера может не быть доступа в интернет,
а так результат ещё и кэшируется в памяти (на диск ничего не пишем — роутерная флешка).

Чтобы не показать текст другой песни, результат принимается только если совпало название
(и длительность, когда она известна). Нет уверенного совпадения — «текст не найден».
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import requests

from . import lyrics_sources

log = logging.getLogger(__name__)

API = "https://lrclib.net/api"
UA = "dlna-emu (karaoke lyrics; +https://lrclib.net)"   # LRCLIB просит узнаваемый User-Agent
HTTP_TIMEOUT = (6.0, 20.0)     # соединение, ответ: LRCLIB бывает очень медленным
DUR_TOLERANCE = 3.0          # допустимая разница длительности, с
MAX_CACHE = 150

TTL_FOUND = 14 * 24 * 3600   # нашли — держим две недели
TTL_MISS = 6 * 3600          # нет в базе — повторять не чаще раза в 6 часов
TTL_ERR = 60                 # сбой сети — через минуту можно пробовать снова

_cache: "OrderedDict[str, Tuple[float, dict]]" = OrderedDict()
_cache_lock = threading.Lock()
_inflight: Dict[str, threading.Lock] = {}
_inflight_lock = threading.Lock()


# ---------------------------------------------------------------------------
#  Нормализация названий
# ---------------------------------------------------------------------------

_EXT_RE = re.compile(r"\.(flac|mp3|m4a|aac|ogg|opus|wav|wma|ape|alac|dsf|dff)$", re.I)
_NUM_RE = re.compile(r"^\s*\(?\d{1,3}\)?\s*[.\-_)]+\s+")                 # «01. », «1 - »
_BRACKETS_RE = re.compile(r"\s*[\(\[][^)\]]*[\)\]]")
_EDITION_RE = re.compile(
    r"\s*[\(\[][^)\]]*(remaster|remix|version|edit|live|feat\.?|ft\.?|radio|mono|stereo|deluxe|bonus|"
    r"explicit|clean|acoustic|demo)[^)\]]*[\)\]]\s*$", re.I)
_DASH_EDITION_RE = re.compile(r"\s+-\s+(\d{4}\s+)?(remaster(ed)?|single version|radio edit|live|mono|stereo)\b.*$", re.I)


def _norm(s: str) -> str:
    """Для сравнения: без скобок, регистра, ё/е и знаков препинания."""
    s = _BRACKETS_RE.sub("", s or "").lower().replace("ё", "е")
    return re.sub(r"[\W_]+", "", s, flags=re.UNICODE)


def clean_title(t: str) -> str:
    """Название трека без расширения файла, номера и пометок вроде «(Remastered 2011)»."""
    t = _EXT_RE.sub("", (t or "").strip())
    t = _NUM_RE.sub("", t)
    for _ in range(3):
        n = _EDITION_RE.sub("", t)
        n = _DASH_EDITION_RE.sub("", n)
        if n == t:
            break
        t = n
    return t.strip()


def primary_artist(a: str) -> str:
    """«A feat. B», «A, B», «A & B» → «A»."""
    a = (a or "").strip()
    return re.split(r"\s*(?:,|;|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bx\b|&| и )\s*", a, maxsplit=1, flags=re.I)[0].strip()


# ---------------------------------------------------------------------------
#  Разбор LRC
# ---------------------------------------------------------------------------

_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_TAG_RE = re.compile(r"^\[([a-zA-Z#]+):([^\]]*)\]\s*$")


def parse_lrc(text: str) -> List[List]:
    """LRC → [[секунды, строка], ...] по возрастанию времени.

    Несколько меток на строке («[00:10.0][01:20.0] припев») разворачиваются в несколько строк;
    пустые строки сохраняются (пауза/проигрыш); [offset:±мс] применяется.
    """
    out: List[Tuple[float, int, str]] = []
    offset = 0.0
    n = 0
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _TAG_RE.match(line)
        if m and not _TS_RE.match(line):
            if m.group(1).lower() == "offset":
                try:
                    offset = float(m.group(2).strip()) / 1000.0
                except ValueError:
                    pass
            continue
        stamps = list(_TS_RE.finditer(line))
        if not stamps:
            continue
        body = _WORD_TS_RE.sub("", line[stamps[-1].end():]).strip()
        for st in stamps:
            mm, ss, frac = int(st.group(1)), int(st.group(2)), st.group(3)
            t = mm * 60 + ss + (float("0." + frac) if frac else 0.0)
            out.append((t, n, body))
            n += 1
    out.sort(key=lambda x: (x[0], x[1]))
    return [[round(max(0.0, t - offset), 3), body] for t, _, body in out]


# ---------------------------------------------------------------------------
#  Запросы к LRCLIB
# ---------------------------------------------------------------------------

def _get_json(path: str, params: dict):
    """GET → (status, json|None). Сетевые ошибки пробрасываются."""
    for attempt in (1, 2):
        try:
            r = requests.get(f"{API}/{path}", params=params, timeout=HTTP_TIMEOUT,
                             headers={"User-Agent": UA, "Accept": "application/json"})
        except requests.RequestException as e:
            log.warning("lyrics: LRCLIB %s, попытка %d: %s", path, attempt, e)
            if attempt == 2:
                raise
            continue
        if r.status_code < 500 or attempt == 2:
            break
    if r.status_code != 200:
        return r.status_code, None
    try:
        return 200, r.json()
    except ValueError:
        return 200, None


def _dur_ok(rec: dict, dur: int) -> bool:
    if not dur:
        return True
    try:
        d = float(rec.get("duration") or 0)
    except (TypeError, ValueError):
        return True
    return d <= 0 or abs(d - dur) <= DUR_TOLERANCE


def _pick(results, title: str, artist: str, album: str, dur: int) -> Optional[dict]:
    """Лучший кандидат из поиска — только если это действительно этот трек."""
    nt, na, nal = _norm(title), _norm(artist), _norm(album)
    best, best_score = None, 0.0
    for r in results or []:
        if not isinstance(r, dict):
            continue
        rt = _norm(r.get("trackName") or r.get("name") or "")
        if not rt or not nt:
            continue
        exact = rt == nt
        if not exact and not (min(len(rt), len(nt)) >= 4 and (rt in nt or nt in rt)):
            continue
        if not _dur_ok(r, dur):
            continue
        ra = _norm(r.get("artistName") or "")
        if na and ra and not (na in ra or ra in na):
            continue
        has_sync = bool(r.get("syncedLyrics"))
        has_any = has_sync or bool(r.get("plainLyrics")) or bool(r.get("instrumental"))
        if not has_any:
            continue
        score = (4.0 if has_sync else 0.0) + (2.0 if exact else 0.0)
        if dur and r.get("duration"):
            score += max(0.0, (DUR_TOLERANCE - abs(float(r["duration"]) - dur)) / DUR_TOLERANCE)
        if nal and nal == _norm(r.get("albumName") or ""):
            score += 1.0
        if score > best_score:
            best, best_score = r, score
    return best


def _lookup(artist: str, title: str, album: str, dur: int) -> Optional[dict]:
    t_clean = clean_title(title) or title
    a_main = primary_artist(artist) or artist
    tried = 0
    error = None          # сбой одного запроса не отменяет остальные
    plain = None          # найден только простой текст — держим про запас, ищем с таймкодами

    def get(a: str, t: str, alb: str) -> Optional[dict]:
        nonlocal tried
        tried += 1
        params = {"artist_name": a, "track_name": t}
        if alb:
            params["album_name"] = alb
        if dur:
            params["duration"] = dur
        nonlocal error
        if error is not None:
            return None
        try:
            st, js = _get_json("get", params)
        except requests.RequestException as e:
            error = e
            return None
        if st == 200 and isinstance(js, dict) and _dur_ok(js, dur) and (
                js.get("syncedLyrics") or js.get("plainLyrics") or js.get("instrumental")):
            if js.get("syncedLyrics") or js.get("instrumental"):
                return js
            nonlocal plain
            plain = plain or js
        return None

    # 1) точное совпадение (артист, название, альбом, длительность)
    if a_main and t_clean:
        rec = get(a_main, t_clean, album)
        if rec is None and album:
            rec = get(a_main, t_clean, "")           # альбом в тегах мог отличаться
        if rec is not None:
            return rec
    # 2) поиск: по полям, затем свободный
    queries = []
    if t_clean:
        q = {"track_name": t_clean}
        if a_main:
            q["artist_name"] = a_main
        queries.append(q)
        queries.append({"q": f"{a_main} {t_clean}".strip()})
    for q in queries:
        try:
            st, js = _get_json("search", q)
        except requests.RequestException as e:
            error = e
            continue
        if st == 200 and isinstance(js, list):
            rec = _pick(js, t_clean, a_main, album, dur)
            if rec is not None:
                if rec.get("syncedLyrics") or rec.get("instrumental"):
                    return rec
                plain = plain or rec
    if plain is not None:
        return plain
    if error is not None:
        raise error
    return None


def _shape(rec: dict) -> dict:
    synced = parse_lrc(rec.get("syncedLyrics") or "")
    plain = (rec.get("plainLyrics") or "").strip()
    if not plain and synced:
        plain = "\n".join(s for _, s in synced if s)
    return {
        "ok": True, "found": True, "source": "LRCLIB", "id": rec.get("id"),
        "title": rec.get("trackName") or "", "artist": rec.get("artistName") or "",
        "album": rec.get("albumName") or "", "duration": rec.get("duration") or 0,
        "instrumental": bool(rec.get("instrumental")),
        "synced": synced or None, "plain": plain or None,
    }


# ---------------------------------------------------------------------------
#  Публичный вход (с кэшем)
# ---------------------------------------------------------------------------

def _cache_get(key: str) -> Optional[dict]:
    with _cache_lock:
        item = _cache.get(key)
        if not item:
            return None
        exp, val = item
        if exp < time.time():
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return val


def _cache_put(key: str, val: dict, ttl: float) -> None:
    with _cache_lock:
        _cache[key] = (time.time() + ttl, val)
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHE:
            _cache.popitem(last=False)


def get_lyrics(artist: str, title: str, album: str = "", duration: float = 0, refresh: bool = False) -> dict:
    """Текст трека: {"ok", "found", "synced": [[t, строка], ...] | None, "plain", "source", ...}."""
    artist, title, album = (artist or "").strip(), (title or "").strip(), (album or "").strip()
    try:
        dur = int(round(float(duration or 0)))
    except (TypeError, ValueError):
        dur = 0
    # «KoЯn» → «Korn»: одиночные декоративные буквы мешают поиску
    if re.search(r"[A-Za-z]", artist):
        artist = re.sub(r"(?<=[A-Za-z])Я|Я(?=[A-Za-z])", "r", artist)
    # в title иногда приходит «Группа — Трек»
    if artist:
        m = re.match(r"(.+?)\s+[—–-]\s+(.+)$", title)
        if m and _norm(m.group(1).replace("Я", "r")) == _norm(artist):
            title = m.group(2)
    if not title:
        return {"ok": True, "found": False, "reason": "нет названия"}
    key = f"{_norm(artist)}|{_norm(clean_title(title))}|{dur // 2}"
    old = _cache_get(key)
    if old is not None and not refresh:
        return old
    # один и тот же трек одновременно не ищем дважды
    with _inflight_lock:
        lk = _inflight.setdefault(key, threading.Lock())
    with lk:
        hit = _cache_get(key)
        if hit is not None and not refresh:
            return hit
        try:
            res = _search(artist, title, album, dur)
        except Exception:   # noqa: BLE001
            log.exception("lyrics: сбой поиска")
            return {"ok": False, "error": "сбой поиска текста"}
        finally:
            with _inflight_lock:
                _inflight.pop(key, None)
        # повторный поиск не должен стирать уже найденный текст из-за сбоя
        if not res.get("found") and old and old.get("found"):
            return old
        _cache_put(key, res, TTL_FOUND if res.get("found") else TTL_MISS if res["ok"] else TTL_ERR)
        return res


def _search(artist: str, title: str, album: str, dur: int) -> dict:
    """LRCLIB, а если там пусто или он недоступен — запасные источники."""
    failed = False
    rec, source = None, "LRCLIB"
    try:
        rec = _lookup(artist, title, album, dur)
    except requests.RequestException as e:
        log.warning("lyrics: LRCLIB недоступен: %s", e)
        failed = True
    if rec is None or not (rec.get("syncedLyrics") or rec.get("instrumental")):
        t = clean_title(title) or title
        other, other_source, other_failed = lyrics_sources.lookup(
            primary_artist(artist) or artist, t, dur, synced_only=rec is not None)
        failed = failed or other_failed
        if other is not None:
            rec, source = other, other_source
    if rec is None:
        log.info("lyrics: не найден: %s — %s", artist, title)
        if failed:
            return {"ok": False, "error": "Не найдено, часть источников недоступна"}
        return {"ok": True, "found": False, "reason": "не найден"}
    res = _shape(rec)
    res["source"] = source
    log.info("lyrics: %s — %s: найдено в %s", artist, title, source)
    return res
