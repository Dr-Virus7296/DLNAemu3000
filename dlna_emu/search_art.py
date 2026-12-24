"""Картинки для результатов поиска: фото исполнителей, обложки альбомов и треков.

Берём ссылку, которую дала сама площадка; если её нет — ищем по имени: открытый API Deezer,
потом Яндекс.Музыка, потом Звук (только точное совпадение: чужая картинка хуже, чем значок)."""
from __future__ import annotations

import html
import logging
import re
import threading
import time
from urllib.parse import quote

import requests

log = logging.getLogger(__name__)

SIZE = "200x200"
_cache: dict = {}
_lock = threading.Lock()
_others = threading.BoundedSemaphore(2)     # Яндекс и Звук не заваливаем запросами с целой страницы разом
_FIELDS = ("picture", "cover", "cover_uri", "image", "picture_medium", "cover_medium", "avatar")


def _get(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, "")


def direct_url(obj, kind: str) -> str:
    """Ссылка на картинку из объекта площадки или ""."""
    for f in _FIELDS:
        v = _get(obj, f) if obj is not None else ""
        if not v or not isinstance(v, str):
            continue
        v = v.strip().replace("{size}", SIZE).replace("%%", SIZE)
        if re.search(r"/images/(artist|cover)//", v):   # заглушка Deezer «без картинки»
            continue
        if v.startswith(("http://", "https://")):
            return v
        if v.startswith("//"):
            return "https:" + v
        if v.startswith(("avatars.yandex.net/", "avatars.mds.yandex.net/")):
            return "https://" + v
        if re.fullmatch(r"[0-9a-f]{32}", v):          # Deezer отдаёт только хэш
            folder = "artist" if kind == "artist" else "cover"
            return f"https://e-cdns-images.dzcdn.net/images/{folder}/{v}/{SIZE}-000000-80-0-0.jpg"
    return ""


def src(kind: str, obj, name: str, artist: str = "") -> str:
    return direct_url(obj, kind) or (f"/api/art?kind={kind}&name={quote(name or '')}&artist={quote(artist or '')}")


def tag(kind: str, obj, name: str, artist: str = "", icon: str = "🎵") -> str:
    """Миниатюра; пока не загрузилась (или картинки нет) — виден значок."""
    round_ = " round" if kind == "artist" else ""
    url = src(kind, obj, name, artist)
    spare = src(kind, None, name, artist)          # если ссылка площадки не открылась
    fb = f' data-fb="{html.escape(spare)}"' if spare != url else ""
    return (f'<span class="s-art{round_}">{icon}<img loading="lazy" alt="" referrerpolicy="no-referrer" '
            f'src="{html.escape(url)}"{fb} onerror="if(this.dataset.fb){{this.src=this.dataset.fb;'
            f'delete this.dataset.fb}}else this.remove()"></span>')


def _norm(s: str) -> str:
    s = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", s or "").lower().replace("ё", "е")
    return re.sub(r"[\W_]+", "", s)


def _matches(kind: str, item, name: str, artist: str) -> bool:
    if _norm(_get(item, "name") or _get(item, "title")) != name:
        return False
    if kind == "artist" or not artist:
        return True
    ra = _get(item, "artist")
    ra = _norm(ra.get("name") if isinstance(ra, dict) else ra)
    return bool(ra) and (ra in artist or artist in ra)


def _deezer(kind: str, query: str, name: str, artist: str) -> str:
    r = requests.get(f"https://api.deezer.com/search/{kind}", params={"q": query, "limit": 10}, timeout=5)
    r.raise_for_status()
    for it in r.json().get("data") or []:
        if not _matches(kind, it, name, artist):
            continue
        for url in (it.get("picture_medium"), it.get("cover_medium"), (it.get("album") or {}).get("cover_medium")):
            url = direct_url({"picture": url}, kind)
            if url:
                return url
    return ""


def _platform(cl, kind: str, query: str, name: str, artist: str) -> str:
    """Яндекс / Звук через их клиента (нужен токен в настройках)."""
    if cl is None or not getattr(cl, "enabled", False) or getattr(cl, "pause_message", ""):
        return ""
    search = getattr(cl, {"artist": "search_artists", "album": "search_albums"}.get(kind, "search_tracks"))
    with _others:
        items = search(query, limit=10) or []
    for it in items:
        if _matches(kind, it, name, artist):
            url = direct_url(it, kind)
            if url:
                return url
    return ""


def resolve(kind: str, name: str, artist: str = "", clients=()) -> str:
    """Поиск картинки по имени: Deezer → clients по порядку (Яндекс, Звук); "" — не нашли. С кэшем."""
    kind = kind if kind in ("artist", "album", "track") else "track"
    if not _norm(name):
        return ""
    key = (kind, _norm(name), _norm(artist))
    with _lock:
        hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    query = f"{artist} {name}".strip()
    url, ttl = "", 3600
    sources = [lambda: _deezer(kind, query, key[1], key[2])]
    sources += [lambda c=c: _platform(c, kind, query, key[1], key[2]) for c in clients]
    for source in sources:
        try:
            url = source()
        except Exception as e:   # noqa: BLE001 — сбой одного источника не мешает следующему
            log.debug("art: %s %s: %s", kind, name, e)
            ttl = 120
        if url:
            ttl = 86400
            break
    with _lock:
        if len(_cache) > 3000:
            _cache.clear()
        _cache[key] = (time.time() + ttl, url)
    return url
