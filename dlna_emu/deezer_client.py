"""Deezer через ARL: плейлисты аккаунта + URL потока для прокси."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import requests

from .deezer_explore import DeezerExploreMixin
from .deezer_cdn import STALL_WEIGHT, get_cdn_health, host_of

log = logging.getLogger("dlna_emu.deezer")

# Если CDN молчит дольше — считаем это обрывом (раньше было 180 с, трек «вис» на минуты)
CDN_READ_TIMEOUT = 30
# Сколько раз за один трек пробуем продолжить поток с другого CDN
CDN_MAX_RESUMES = 4
# Сколько «подвисаний» за один трек терпим, прежде чем переключиться на другой CDN на лету
CDN_STALLS_SWITCH = 3
# «Медленный» CDN: данные идут без длинных пауз, но медленнее, чем их проигрывает ресивер (у него кончается буфер,
# звук заикается). Окно наблюдения — CDN_SLOW_WINDOW с; окно «медленное», если почти всё время ждали CDN
# (≥ CDN_SLOW_BUSY) и получили меньше, чем нужно для воспроизведения. CDN_SLOW_SWITCH таких окон подряд — смена CDN.
CDN_SLOW_WINDOW = 8.0
CDN_SLOW_BUSY = 0.85
CDN_SLOW_SWITCH = 2
# байт/с, нужных для воспроизведения, если длительность трека неизвестна
_FMT_NEED_BPS = {"FLAC": 125_000, "MP3_320": 40_000, "MP3_256": 32_000, "MP3_192": 24_000, "MP3_128": 16_000,
                 "MP3_64": 8_000}

GW = "https://www.deezer.com/ajax/gw-light.php"
API = "https://api.deezer.com"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

QUALITY_MAP = {
    "mp3_128": "MP3_128",
    "mp3_320": "MP3_320",
    "flac": "FLAC",
}

# Названия жанров публичного API по-русски (остальные — как отдал API)
GENRE_RU = {
    132: "Поп", 116: "Рэп / Хип-хоп", 152: "Рок", 113: "Танцевальная", 165: "R&B",
    85: "Альтернатива", 106: "Электронная", 129: "Джаз", 98: "Классика", 464: "Метал",
    144: "Регги", 466: "Фолк", 169: "Соул и фанк", 153: "Блюз", 197: "Латиноамериканская",
    95: "Детская", 173: "Кино и игры", 75: "Бразильская", 2: "Африканская", 16: "Азиатская",
}

# ----- Flow (moods / genres) -----
# Партия к Deezer: 3 трека. В каталоге ресивера — 100 слотов (см. content_ids.FLOW_MAX_CACHE).
FLOW_BATCH = 3
FLOW_MAX_CACHE = 100       # совпадает с content_ids.FLOW_MAX_CACHE (слоты плейлиста)
FLOW_TREE_MAX_CACHE = 100
FLOW_MIN_AHEAD = 3
FLOW_TTL = 7200            # 2 ч — слоты привязаны к позиции, не сбрасывать часто
FLOW_STALE_SEC = 7200.0    # idle-сброс только после долгого простоя (иначе индексы «плывут»)


@dataclass
class DzTrack:
    id: str
    title: str
    artist: str
    duration: int = 0
    album: str = ""
    album_id: str = ""


@dataclass
class DzPlaylist:
    id: str
    title: str
    track_count: int = 0
    tracks: List[DzTrack] = field(default_factory=list)


class DeezerClient(DeezerExploreMixin):
    def __init__(
        self,
        arl: str,
        quality: str = "mp3_128",
        cache_sec: int = 300,
        unavailable_path: Optional[str] = None,
        unavailable_ttl_sec: int = 7 * 24 * 3600,
    ):
        self.arl = (arl or "").strip()
        self._login_lock = threading.Lock()
        self.login_status = ("unknown", 0, 0.0)  # исход, гостевые ответы подряд, время проверки
        # "auto" | "flac" | "mp3_320" | "mp3_128" — из config.yaml
        q = (quality or "auto").strip().lower()
        if q in ("mp3", "320"):
            q = "mp3_320"
        elif q in ("128",):
            q = "mp3_128"
        elif q in ("hires", "lossless", "hq"):
            q = "flac"
        self.quality = q if q in ("auto", "flac", "mp3_320", "mp3_128") else "auto"
        self.cache_sec = cache_sec
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"})
        if self.arl:
            self.session.cookies.set("arl", self.arl, domain=".deezer.com")
        self._api_token: Optional[str] = None
        self._user_id: Optional[str] = None
        self._user_name: Optional[str] = None
        self._playlists_cache: Tuple[float, List[DzPlaylist]] = (0.0, [])
        self._explore_cache: Tuple[float, List[DzPlaylist]] = (0.0, [])
        self._explore_lock = threading.Lock()
        self._tracks_cache: Dict[str, Tuple[float, List[DzTrack]]] = {}

        # Возможности аккаунта (из USER.OPTIONS после login)
        self._can_flac = True
        self._can_320 = True

        # Flow-кэш (отдельный список на каждый genre/mood)
        self._flow_cache: Dict[str, List] = {}
        self._flow_cache_ts: Dict[str, float] = {}
        self._flow_last_access: Dict[str, float] = {}
        self._flow_playing_key: Optional[str] = None  # что сейчас играет (не browse)
        self.flow_ttl = FLOW_TTL

        # Чёрный список недоступных треков — заполняется при 2002/CDN fail
        # tid -> timestamp (когда добавили); после unavailable_ttl_sec запись игнорируется
        self._unavailable: Dict[str, float] = {}
        self._unavailable_path = (unavailable_path or "").strip() or None
        self._unavailable_ttl = max(0, int(unavailable_ttl_sec or 0))
        self._cdn_fails: Dict[str, int] = {}
        self._load_unavailable()

    @property
    def enabled(self) -> bool:
        return bool(self.arl)

    def _gw(self, method: str, payload: Optional[dict] = None, api_token: str = "") -> dict:
        params = {
            "method": method,
            "input": "3",
            "api_version": "1.0",
            "api_token": api_token or self._api_token or "",
        }
        r = self.session.post(GW, params=params, json=payload or {}, timeout=25)
        r.raise_for_status()
        data = r.json()
        if data.get("error"):
            log.warning("gw %s error: %s", method, data.get("error"))
        return data

    def login(self) -> bool:
        with self._login_lock:
            return self._login_locked()

    def _login_locked(self) -> bool:
        if not self.arl:
            log.info("Deezer ARL not set — Deezer folder disabled")
            return False
        try:
            data = self._gw("deezer.getUserData", api_token="")
            results = data.get("results") or {}
            token = results.get("checkForm") or results.get("checkFormLogin") or ""
            user = results.get("USER") or {}
            uid = user.get("USER_ID", results.get("USER_ID"))
            if not data.get("error") and str(uid) == "0":
                self._api_token = self._user_id = self._license_token = ""
                self.login_status = ("guest", self.login_status[1] + 1, time.time())
                log.warning("Deezer returned a guest profile")
                return False
            if data.get("error") or not token or not str(uid).isdigit() or int(uid) <= 0:
                self.login_status = ("unverified", 0, time.time())
                log.warning("Deezer profile could not be verified")
                return False
            self._api_token = token
            self._user_id = str(uid)
            self._user_name = (
                user.get("BLOG_NAME")
                or user.get("USER_NAME")
                or (user.get("FIRSTNAME") or "")
                or "Deezer"
            )
            opts = user.get("OPTIONS") or {}
            self._license_token = opts.get("license_token") or ""
            self._license_ts = time.time()
            if self._license_token:
                log.info("license_token OK (len=%d)", len(self._license_token))
            else:
                log.warning("license_token missing in getUserData")
            # права на качество (web + mobile) — чтобы не долбить FLAC на free
            wq = opts.get("web_sound_quality") or {}
            mq = opts.get("mobile_sound_quality") or {}
            self._can_flac = bool(wq.get("lossless") or mq.get("lossless"))
            self._can_320 = bool(
                wq.get("high") or mq.get("high") or self._can_flac
            )
            log.info(
                "Deezer quality caps: flac=%s mp3_320=%s (cfg=%s)",
                self._can_flac, self._can_320, self.quality,
            )
            self.login_status = ("ok", 0, time.time())
            log.info("Deezer login OK user=%s id=%s", self._user_name, self._user_id)
            return True
        except Exception as e:
            self.login_status = ("unverified", 0, time.time())
            log.error("Deezer login: %s", type(e).__name__)
            return False

    def ensure_login(self) -> bool:
        if self._api_token and self._user_id:
            return True
        return self.login()

    # ========================================================================
    #  Плейлисты / треки плейлистов
    # ========================================================================

    def get_playlists(self) -> List[DzPlaylist]:
        if not self.ensure_login():
            return []
        now = time.time()
        ts, cached = self._playlists_cache
        if cached and now - ts < self.cache_sec:
            return cached

        playlists: List[DzPlaylist] = []
        try:
            data = self._gw(
                "deezer.pageProfile",
                {"user_id": self._user_id, "tab": "playlists", "nb": 100},
            )
            results = data.get("results") or {}
            tab = results.get("TAB") or results.get("playlists") or {}
            items = tab.get("data") or results.get("data") or []
            if isinstance(tab, dict) and "data" in tab:
                items = tab["data"]
            for it in items:
                pid = str(it.get("PLAYLIST_ID") or it.get("id") or "")
                title = (it.get("TITLE") or it.get("title") or "Playlist").strip()
                nb = int(it.get("NB_SONG") or it.get("nb_tracks") or 0)
                if pid:
                    playlists.append(DzPlaylist(id=pid, title=title, track_count=nb))
        except Exception as e:
            log.warning("pageProfile playlists: %s", e)

        if not playlists and self._user_id:
            try:
                r = self.session.get(
                    f"{API}/user/{self._user_id}/playlists",
                    params={"limit": 100},
                    timeout=20,
                )
                for it in (r.json().get("data") or []):
                    playlists.append(
                        DzPlaylist(
                            id=str(it.get("id")),
                            title=(it.get("title") or "Playlist").strip(),
                            track_count=int(it.get("nb_tracks") or 0),
                        )
                    )
            except Exception as e:
                log.warning("api playlists: %s", e)

        playlists.insert(
            0,
            DzPlaylist(id="0", title="❤ Любимые треки", track_count=0),
        )
        self._playlists_cache = (now, playlists)
        log.info("Deezer playlists: %d", len(playlists))
        return playlists

    def get_track_meta(self, track_id: str) -> Optional[DzTrack]:
        """Название/исполнитель одного трека (публичный API, без авторизации)."""
        try:
            r = self.session.get(f"{API}/track/{track_id}", timeout=5)
            d = r.json() if r.ok else {}
        except Exception:
            return None
        if not isinstance(d, dict) or not d.get("title"):
            return None
        return DzTrack(
            id=str(track_id),
            title=d.get("title") or "",
            artist=((d.get("artist") or {}).get("name") or ""),
            duration=int(d.get("duration") or 0),
            album=((d.get("album") or {}).get("title") or ""),
        )

    def _loved_fallback(self) -> list:
        """Любимые треки через song.getFavoriteIds + song.getListData (если pageProfile ничего не отдал)."""
        try:
            ids = self._gw("song.getFavoriteIds", {"nb": 2000, "start": 0})
            lst = (ids.get("results") or {}).get("data") or []
            sng = [str(x.get("SNG_ID")) for x in lst if x.get("SNG_ID")]
            if not sng:
                return []
            out: list = []
            for i in range(0, len(sng), 200):
                d = self._gw("song.getListData", {"sng_ids": sng[i:i + 200]})
                out.extend((d.get("results") or {}).get("data") or [])
            log.info("Deezer loved (fallback): %d", len(out))
            return out
        except Exception as e:
            log.warning("loved fallback: %s", e)
            return []

    def get_tracks(self, playlist_id: str) -> List[DzTrack]:
        if not self.ensure_login():
            return []
        now = time.time()
        cached = self._tracks_cache.get(playlist_id)
        if cached and now - cached[0] < self.cache_sec:
            return cached[1]

        tracks: List[DzTrack] = []
        try:
            if playlist_id == "0":
                data = self._gw(
                    "deezer.pageProfile",
                    {"user_id": self._user_id, "tab": "loved", "nb": 200},
                )
                results = data.get("results") or {}
                tab = results.get("TAB") or {}
                # раскладка ответа зависит от версии API: TAB.loved.data либо TAB.data
                items = ((tab.get("loved") or {}).get("data") if isinstance(tab.get("loved"), dict) else None) \
                    or tab.get("data") or (results.get("loved") or {}).get("data") or results.get("data") or []
                if not items:
                    items = self._loved_fallback()
            else:
                data = self._gw(
                    "deezer.pagePlaylist",
                    {"playlist_id": playlist_id, "nb": 500},
                )
                results = data.get("results") or {}
                songs = results.get("SONGS") or results.get("songs") or {}
                items = songs.get("data") or results.get("data") or []

            for it in items:
                tid = str(it.get("SNG_ID") or it.get("id") or "")
                if not tid:
                    continue
                title = (it.get("SNG_TITLE") or it.get("title") or "").strip()
                artist = (
                    it.get("ART_NAME")
                    or (it.get("artist") or {}).get("name")
                    or ""
                )
                if isinstance(artist, dict):
                    artist = artist.get("name") or ""
                artist = str(artist).strip()
                duration = int(it.get("DURATION") or it.get("duration") or 0)
                album = (it.get("ALB_TITLE") or it.get("album", {}).get("title") or "")
                if isinstance(album, dict):
                    album = album.get("title") or ""
                tracks.append(
                    DzTrack(
                        id=tid,
                        title=title or tid,
                        artist=str(artist),
                        duration=duration,
                        album=str(album),
                    )
                )
        except Exception as e:
            log.warning("get_tracks %s: %s", playlist_id, e)

        if not tracks and playlist_id != "0":
            try:
                index = 0
                while True:
                    r = self.session.get(
                        f"{API}/playlist/{playlist_id}/tracks",
                        params={"limit": 100, "index": index},
                        timeout=20,
                    )
                    data = r.json()
                    batch = data.get("data") or []
                    if not batch:
                        break
                    for it in batch:
                        artist = it.get("artist") or {}
                        tracks.append(
                            DzTrack(
                                id=str(it.get("id")),
                                title=(it.get("title") or "").strip(),
                                artist=(artist.get("name") or "").strip(),
                                duration=int(it.get("duration") or 0),
                                album=(it.get("album") or {}).get("title") or "",
                            )
                        )
                    if len(batch) < 100:
                        break
                    index += 100
            except Exception as e:
                log.warning("api tracks: %s", e)

        if self._unavailable:
            before = len(tracks)
            tracks = [t for t in tracks if not self._is_unavailable(t.id)]
            if before != len(tracks):
                log.info(
                    "playlist %s: скрыто недоступных: %d",
                    playlist_id, before - len(tracks),
                )

        if tracks:                      # пустой ответ (сбой API) не кэшируем — иначе «пусто» держится 5 минут
            self._tracks_cache[playlist_id] = (now, tracks)
        log.info("Deezer playlist %s tracks: %d", playlist_id, len(tracks))
        return tracks

    # ========================================================================
    #  Поиск треков
    # ========================================================================

    def search_tracks(self, query: str, limit: int = 100) -> List[DzTrack]:
        q = (query or "").strip()
        if not q:
            return []
        tracks: List[DzTrack] = []
        seen: set = set()

        if self.ensure_login():
            try:
                data = self._gw("search.music", {
                    "query": q, "type": "track", "filter": "TRACK", "nb": limit, "start": 0,
                })
                results = data.get("results") or {}
                items = (
                    results.get("TRACK") or
                    results.get("track") or
                    results.get("data") or
                    []
                )
                if isinstance(items, dict):
                    items = items.get("data") or []
                for it in items[:limit]:
                    tid = str(it.get("SNG_ID") or it.get("id") or "")
                    if not tid or tid in seen:
                        continue
                    seen.add(tid)
                    artist = it.get("ART_NAME") or ""
                    if not artist and isinstance(it.get("artist"), dict):
                        artist = it["artist"].get("name") or ""
                    album = it.get("ALB_TITLE") or ""
                    if not album and isinstance(it.get("album"), dict):
                        album = it["album"].get("title") or ""
                    tracks.append(DzTrack(
                        id=tid,
                        title=(it.get("SNG_TITLE") or it.get("title") or "").strip(),
                        artist=str(artist).strip(),
                        duration=int(it.get("DURATION") or it.get("duration") or 0),
                        album=str(album).strip(),
                        album_id=str(it.get("ALB_ID") or (it.get("album") or {}).get("id") or ""),
                    ))
            except Exception as e:
                log.warning("search gw: %s", e)

        if not tracks:
            try:
                r = self.session.get(
                    f"{API}/search",
                    params={"q": q, "limit": min(limit, 100)},
                    timeout=20,
                )
                for it in (r.json().get("data") or []):
                    tid = str(it.get("id") or "")
                    if not tid or tid in seen:
                        continue
                    seen.add(tid)
                    tracks.append(DzTrack(
                        id=tid,
                        title=(it.get("title") or "").strip(),
                        artist=((it.get("artist") or {}).get("name") or "").strip(),
                        duration=int(it.get("duration") or 0),
                        album_id=str((it.get("album") or {}).get("id") or ""),
                        album=((it.get("album") or {}).get("title") or "").strip(),
                    ))
            except Exception as e:
                log.warning("search api: %s", e)

        if self._unavailable:
            tracks = [t for t in tracks if not self._is_unavailable(t.id)]
        log.info("Deezer search %r: %d tracks", q, len(tracks))
        return tracks

    # ========================================================================
    #  Поиск артистов / альбомов
    # ========================================================================

    def search_artists(self, query: str, limit: int = 20) -> List[dict]:
        q = (query or "").strip()
        if not q:
            return []
        out: List[dict] = []
        seen: set = set()

        # 1) gw-light — тот же путь, что и search_tracks; работает с ARL.
        if self.ensure_login():
            try:
                data = self._gw("search.music", {
                    "query": q, "type": "artist", "filter": "ARTIST", "nb": limit, "start": 0,
                })
                results = data.get("results") or {}
                items = (
                    results.get("ARTIST") or
                    results.get("artist") or
                    results.get("data") or
                    []
                )
                if isinstance(items, dict):
                    items = items.get("data") or []
                for it in items[:limit]:
                    aid = str(it.get("ART_ID") or it.get("id") or "")
                    name = (it.get("ART_NAME") or it.get("name") or "").strip()
                    if not aid or not name or aid in seen:
                        continue
                    seen.add(aid)
                    out.append({
                        "id": aid,
                        "name": name,
                        "nb_album": int(it.get("NB_ALBUM") or it.get("nb_album") or 0),
                        "picture": it.get("ART_PICTURE") or it.get("picture_medium") or "",
                    })
            except Exception as e:
                log.warning("search_artists gw: %s", e)

        # 2) публичный api как fallback / дополнение
        if not out:
            try:
                r = self.session.get(
                    f"{API}/search/artist",
                    params={"q": q, "limit": min(limit, 50)},
                    timeout=20,
                )
                if r.status_code != 200:
                    log.warning(
                        "search_artists api HTTP %s: %s",
                        r.status_code, (r.text or "")[:200],
                    )
                else:
                    for it in (r.json().get("data") or []):
                        aid = str(it.get("id") or "")
                        if not aid or aid in seen:
                            continue
                        seen.add(aid)
                        out.append({
                            "id": aid,
                            "name": (it.get("name") or "").strip(),
                            "nb_album": int(it.get("nb_album") or 0),
                            "picture": it.get("picture_medium") or "",
                        })
            except Exception as e:
                log.warning("search_artists api: %s", e)

        log.info("Deezer search artists %r: %d", q, len(out))
        return out

    def search_albums(self, query: str, limit: int = 20) -> List[dict]:
        q = (query or "").strip()
        if not q:
            return []
        out: List[dict] = []
        seen: set = set()

        # 1) gw-light
        if self.ensure_login():
            try:
                data = self._gw("search.music", {
                    "query": q, "type": "album", "filter": "ALBUM", "nb": limit, "start": 0,
                })
                results = data.get("results") or {}
                items = (
                    results.get("ALBUM") or
                    results.get("album") or
                    results.get("data") or
                    []
                )
                if isinstance(items, dict):
                    items = items.get("data") or []
                for it in items[:limit]:
                    aid = str(it.get("ALB_ID") or it.get("id") or "")
                    title = (it.get("ALB_TITLE") or it.get("title") or "").strip()
                    if not aid or not title or aid in seen:
                        continue
                    seen.add(aid)
                    artist = (
                        it.get("ART_NAME")
                        or (it.get("artist") or {}).get("name")
                        or ""
                    )
                    if isinstance(artist, dict):
                        artist = artist.get("name") or ""
                    out.append({
                        "id": aid,
                        "title": title,
                        "artist": str(artist).strip(),
                        "nb_tracks": int(it.get("NB_TRACK") or it.get("nb_tracks") or 0),
                        "cover": it.get("ALB_PICTURE") or it.get("cover_medium") or "",
                    })
            except Exception as e:
                log.warning("search_albums gw: %s", e)

        # 2) публичный api
        if not out:
            try:
                r = self.session.get(
                    f"{API}/search/album",
                    params={"q": q, "limit": min(limit, 50)},
                    timeout=20,
                )
                if r.status_code != 200:
                    log.warning(
                        "search_albums api HTTP %s: %s",
                        r.status_code, (r.text or "")[:200],
                    )
                else:
                    for it in (r.json().get("data") or []):
                        aid = str(it.get("id") or "")
                        if not aid or aid in seen:
                            continue
                        seen.add(aid)
                        out.append({
                            "id": aid,
                            "title": (it.get("title") or "").strip(),
                            "artist": ((it.get("artist") or {}).get("name") or "").strip(),
                            "nb_tracks": int(it.get("nb_tracks") or 0),
                            "cover": it.get("cover_medium") or "",
                        })
            except Exception as e:
                log.warning("search_albums api: %s", e)

        log.info("Deezer search albums %r: %d", q, len(out))
        return out

    # ========================================================================
    #  Артист / альбом
    # ========================================================================

    def get_artist_albums(self, artist_id: str, limit: int = 50) -> List[dict]:
        aid = str(artist_id or "").strip()
        if not aid:
            return []
        out: List[dict] = []
        seen: set = set()
        index = 0
        while len(out) < limit:
            try:
                r = self.session.get(
                    f"{API}/artist/{aid}/albums",
                    params={"limit": min(100, limit - len(out)), "index": index},
                    timeout=20,
                )
                batch = (r.json().get("data") or [])
            except Exception as e:
                log.warning("get_artist_albums %s: %s", aid, e)
                break
            if not batch:
                break
            for it in batch:
                alb_id = str(it.get("id") or "")
                if not alb_id or alb_id in seen:
                    continue
                seen.add(alb_id)
                out.append({
                    "id": alb_id,
                    "title": (it.get("title") or "").strip(),
                    "release_date": it.get("release_date") or "",
                    "nb_tracks": int(it.get("nb_tracks") or 0),
                    "cover": it.get("cover_medium") or "",
                    "record_type": (it.get("record_type") or "").lower(),
                })
            if len(batch) < 100:
                break
            index += len(batch)
        log.info("artist %s albums: %d", aid, len(out))
        return out

    def get_artist_top_tracks(self, artist_id: str, limit: int = 50) -> List[DzTrack]:
        aid = str(artist_id or "").strip()
        if not aid:
            return []
        tracks: List[DzTrack] = []
        try:
            r = self.session.get(
                f"{API}/artist/{aid}/top",
                params={"limit": min(limit, 100)},
                timeout=20,
            )
            for it in (r.json().get("data") or []):
                tid = str(it.get("id") or "")
                if not tid:
                    continue
                tracks.append(DzTrack(
                    id=tid,
                    title=(it.get("title") or "").strip(),
                    artist=((it.get("artist") or {}).get("name") or "").strip(),
                    duration=int(it.get("duration") or 0),
                    album_id=str((it.get("album") or {}).get("id") or ""),
                    album=((it.get("album") or {}).get("title") or "").strip(),
                ))
        except Exception as e:
            log.warning("get_artist_top_tracks %s: %s", aid, e)
        if self._unavailable:
            tracks = [t for t in tracks if not self._is_unavailable(t.id)]
        log.info("artist %s top tracks: %d", aid, len(tracks))
        return tracks

    def get_album_tracks(self, album_id: str) -> List[DzTrack]:
        aid = str(album_id or "").strip()
        if not aid:
            return []
        tracks: List[DzTrack] = []
        try:
            r = self.session.get(f"{API}/album/{aid}", timeout=20)
            data = r.json() or {}
            album_title = (data.get("title") or "").strip()
            for it in (data.get("tracks", {}).get("data") or []):
                tid = str(it.get("id") or "")
                if not tid:
                    continue
                tracks.append(DzTrack(
                    id=tid,
                    title=(it.get("title") or "").strip(),
                    artist=((it.get("artist") or {}).get("name") or "").strip(),
                    duration=int(it.get("duration") or 0),
                    album=album_title, album_id=aid,
                ))
        except Exception as e:
            log.warning("get_album_tracks %s: %s", aid, e)
        if self._unavailable:
            tracks = [t for t in tracks if not self._is_unavailable(t.id)]
        log.info("album %s tracks: %d", aid, len(tracks))
        return tracks

    # ========================================================================
    #  Flow (moods / genres)
    # ========================================================================

    def _auth_jwt(self) -> Optional[str]:
        try:
            r = self.session.post(
                "https://auth.deezer.com/login/renew?jo=p&rto=c&i=c",
                timeout=15,
            )
            return (r.json() or {}).get("jwt") or (r.json() or {}).get("access_token")
        except Exception as e:
            log.debug("jwt: %s", e)
            return None

    def _flow_configs(self) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
        """Настроения и жанры Flow. ID — как в web-плеере (с дефисами)."""
        moods: List[Dict[str, str]] = []
        genres: List[Dict[str, str]] = []
        jwt = self._auth_jwt()
        if jwt:
            q = """
            { me { flowConfigs {
              moods { edges { node { id title } } }
              genres { edges { node { id title } } }
            } } }
            """
            try:
                r = self.session.post(
                    "https://pipe.deezer.com/api",
                    headers={
                        "Authorization": f"Bearer {jwt}",
                        "Content-Type": "application/json",
                    },
                    json={"query": q},
                    timeout=20,
                )
                data = (r.json() or {}).get("data") or {}
                fc = (data.get("me") or {}).get("flowConfigs") or {}
                for e in ((fc.get("moods") or {}).get("edges") or []):
                    n = e.get("node") or {}
                    if n.get("id"):
                        moods.append({"id": str(n["id"]), "title": (n.get("title") or n["id"]).strip()})
                for e in ((fc.get("genres") or {}).get("edges") or []):
                    n = e.get("node") or {}
                    if n.get("id"):
                        genres.append({"id": str(n["id"]), "title": (n.get("title") or n["id"]).strip()})
            except Exception as e:
                log.warning("flowConfigs GraphQL: %s", e)

        if not moods:
            moods = [
                {"id": "",                   "title": "Flow"},
                {"id": "mood-happy",         "title": "Радостное"},
                {"id": "mood-motivational",  "title": "Тренировка"},
                {"id": "mood-chill",         "title": "Чиллаут"},
                {"id": "mood-discovery",     "title": "Находка"},
                {"id": "mood-party",         "title": "Вечеринка"},
                {"id": "mood-focus",         "title": "Концентрация"},
                {"id": "mood-melancholy",    "title": "Грустное"},
                {"id": "mood-love",          "title": "Любовь"},
            ]
        else:
            if not any(m.get("id") in ("", "default", None) for m in moods):
                moods.insert(0, {"id": "", "title": "Flow"})

        if not genres:
            genres = [
                {"id": "",                   "title": "Flow"},
                {"id": "discovery",          "title": "Находка"},
                {"id": "genre-danceedm",     "title": "Танцпол/EDM"},
                {"id": "genre-rap",          "title": "Рэп"},
                {"id": "genre-electronic",   "title": "Электронная"},
                {"id": "genre-house",        "title": "Хаус"},
                {"id": "genre-metal",        "title": "Метал"},
                {"id": "genre-rock",         "title": "Рок"},
                {"id": "genre-pop",          "title": "Поп"},
            ]
        return moods, genres

    def get_flow_tracks(
        self,
        config_id: str = "",
        limit: int = FLOW_BATCH,
        *,
        append: bool = True,
        max_cache: int = FLOW_MAX_CACHE,
    ) -> List[DzTrack]:
        """Одна порция flow-треков с автосбросом по idle > 60 сек и TTL 30 мин."""
        if not self.ensure_login() or not self._user_id:
            return []

        key = config_id or "default"
        now = time.time()

        if not hasattr(self, "_flow_cache"):
            self._flow_cache = {}
        if not hasattr(self, "_flow_cache_ts"):
            self._flow_cache_ts = {}
        if not hasattr(self, "_flow_last_access"):
            self._flow_last_access = {}
        # Idle-триггер
        last_access = self._flow_last_access.get(key, 0.0)
        if self._flow_cache.get(key) and last_access:
            idle = now - last_access
            if idle > FLOW_STALE_SEC:
                log.info(
                    "Flow config=%r idle %.0fs > %ds — resetting",
                    key, idle, FLOW_STALE_SEC,
                )
                self._flow_cache.pop(key, None)
                self._flow_cache_ts.pop(key, None)

        # TTL-триггер
        ts = self._flow_cache_ts.get(key, 0.0)
        if self._flow_cache.get(key) and (now - ts) > self.flow_ttl:
            log.info(
                "Flow config=%r TTL expired (%.0fs) — resetting",
                key, now - ts,
            )
            self._flow_cache.pop(key, None)
            self._flow_cache_ts.pop(key, None)

        self._flow_last_access[key] = now

        def _fetch_batch() -> List[DzTrack]:
            batch: List[DzTrack] = []
            payload: dict = {"user_id": self._user_id}
            if config_id:
                payload["config_id"] = config_id
            try:
                data = self._gw("radio.getUserRadio", payload)
                results = data.get("results") or {}
                items = results if isinstance(results, list) else (results.get("data") or [])
                for it in items[:limit]:
                    tid = str(it.get("SNG_ID") or it.get("id") or "")
                    if not tid:
                        continue
                    title = (it.get("SNG_TITLE") or it.get("title") or "").strip()
                    artist = (it.get("ART_NAME") or "").strip()
                    if not artist and isinstance(it.get("artist"), dict):
                        artist = (it["artist"].get("name") or "").strip()
                    duration = int(it.get("DURATION") or it.get("duration") or 0)
                    album = it.get("ALB_TITLE") or ""
                    if isinstance(album, dict):
                        album = album.get("title") or ""
                    batch.append(DzTrack(
                        id=tid, title=title or tid, artist=str(artist),
                        duration=duration, album=str(album),
                    ))
            except Exception as e:
                log.warning("Flow config=%r: %s", config_id, e)

            if not batch and not config_id:
                try:
                    r = self.session.get(
                        f"{API}/user/{self._user_id}/flow",
                        params={"limit": limit}, timeout=20,
                    )
                    for it in (r.json().get("data") or []):
                        artist = it.get("artist") or {}
                        batch.append(DzTrack(
                            id=str(it.get("id")),
                            title=(it.get("title") or "").strip(),
                            artist=(artist.get("name") or "").strip(),
                            duration=int(it.get("duration") or 0),
                            album=(it.get("album") or {}).get("title") or "",
                        ))
                except Exception as e:
                    log.warning("Flow API: %s", e)
            return batch

        existing = list(self._flow_cache.get(key) or [])
        seen = {t.id for t in existing}

        if not existing or append:
            # Не режем начало кэша: индексы слотов (0..99) должны оставаться стабильными
            # для ресиверов, которые один раз прочитали каталог и дальше идут по списку.
            if len(existing) >= max_cache:
                log.info(
                    "Deezer Flow config=%r cache=%d (full, no fetch)",
                    key, len(existing),
                )
            else:
                batch = _fetch_batch()
                added = 0
                for t in batch:
                    if len(existing) >= max_cache:
                        break
                    if t.id not in seen:
                        existing.append(t)
                        seen.add(t.id)
                        added += 1
                self._flow_cache[key] = existing
                self._flow_cache_ts[key] = time.time()
                log.info(
                    "Deezer Flow config=%r cache=%d (+%d new)",
                    key, len(existing), added,
                )
        else:
            log.info("Deezer Flow config=%r cache=%d (no fetch)", key, len(existing))

        return list(self._flow_cache.get(key) or [])

    def ensure_flow_buffer(self, config_id: str = "", min_ahead: int = FLOW_MIN_AHEAD, from_index: int = 0) -> List[DzTrack]:
        tracks = self.get_flow_tracks(config_id, append=False, max_cache=FLOW_TREE_MAX_CACHE)
        if len(tracks) >= FLOW_TREE_MAX_CACHE:
            return tracks
        remaining = len(tracks) - from_index
        if remaining < min_ahead:
            tracks = self.get_flow_tracks(config_id, append=True, max_cache=FLOW_TREE_MAX_CACHE)
        return tracks

    def activate_flow_playback(self, config_id: str) -> None:
        """Вызвать при старте воспроизведения слота Flow.

        Сбрасывает кэш *других* категорий только когда реально включили
        другой Flow-плейлист. Уход в меню, пока metal ещё играет — кэш metal
        не трогаем.
        """
        key = config_id or "default"
        if not hasattr(self, "_flow_playing_key"):
            self._flow_playing_key = None
        if not hasattr(self, "_flow_cache"):
            return
        prev = self._flow_playing_key
        if prev is not None and prev != key:
            for k in list(self._flow_cache.keys()):
                if k == key:
                    continue
                self._flow_cache.pop(k, None)
                self._flow_cache_ts.pop(k, None)
                self._flow_last_access.pop(k, None)
                log.info(
                    "Flow config=%r — сброс (включили другой плейлист → %r)",
                    k, key,
                )
        self._flow_playing_key = key

    def ensure_flow_index(self, config_id: str, index: int) -> Optional[DzTrack]:

        """Гарантировать трек в слоте index: догружать партиями по FLOW_BATCH.

        Индексы стабильны (начало кэша не выкидывается). Нужно для ресиверов,
        которые один раз прочитали 100 слотов и дальше играют по URL слота.
        """
        if index < 0:
            return None
        max_cache = FLOW_TREE_MAX_CACHE
        if index >= max_cache:
            return None
        tracks = self.get_flow_tracks(
            config_id, limit=FLOW_BATCH, append=False, max_cache=max_cache,
        )
        grew = 0
        while len(tracks) <= index and grew < 40:
            before = len(tracks)
            tracks = self.get_flow_tracks(
                config_id, limit=FLOW_BATCH, append=True, max_cache=max_cache,
            )
            grew += 1
            if len(tracks) == before:
                break
        if 0 <= index < len(tracks):
            return tracks[index]
        return None

    def reset_flow_cache(self, config_id: Optional[str] = None) -> None:
        """Сбросить кэш Flow. Без аргумента — весь."""
        if not hasattr(self, "_flow_cache_ts"):
            self._flow_cache_ts = {}
        if not hasattr(self, "_flow_last_access"):
            self._flow_last_access = {}
        if config_id is None:
            self._flow_cache.clear()
            self._flow_cache_ts.clear()
            self._flow_last_access.clear()
            self._flow_playing_key = None
            log.info("Flow cache: reset all")
        else:
            key = config_id or "default"
            self._flow_cache.pop(key, None)
            self._flow_cache_ts.pop(key, None)
            self._flow_last_access.pop(key, None)
            if getattr(self, "_flow_playing_key", None) == key:
                self._flow_playing_key = None
            log.info("Flow cache: reset %r", key)

    # ========================================================================
    #  License / token
    # ========================================================================

    def _get_license_token(self) -> str:
        if getattr(self, "_license_token", None) and getattr(self, "_license_ts", 0):
            if time.time() - self._license_ts < 6 * 3600:
                return self._license_token or ""
        try:
            data = self._gw("deezer.getUserData", api_token="")
            results = data.get("results") or {}
            tok = results.get("checkForm") or results.get("checkFormLogin")
            if tok:
                self._api_token = tok
            lt = (
                (results.get("USER") or {}).get("OPTIONS") or {}
            ).get("license_token") or results.get("license_token") or ""
            self._license_token = lt
            self._license_ts = time.time()
            if not lt:
                log.warning("license_token empty — check ARL / Premium")
            return lt
        except Exception as e:
            log.warning("license_token: %s", e)
            return ""

    # ========================================================================
    #  Genres / Charts / Explore
    # ========================================================================

    def get_genres(self) -> List[dict]:
        """Список музыкальных жанров (без «Все»)."""
        cache_key = "_genres_cache"
        cached = getattr(self, cache_key, None)
        if cached and time.time() - cached[0] < max(self.cache_sec, 3600):
            return cached[1]
        out: List[dict] = []
        try:
            r = self.session.get(f"{API}/genre", timeout=20)
            for it in (r.json().get("data") or []):
                gid = it.get("id")
                if gid is None or int(gid) == 0:
                    continue
                name = GENRE_RU.get(int(gid)) or (it.get("name") or "").strip()
                if not name:
                    continue
                out.append({"id": int(gid), "name": name})
        except Exception as e:
            log.warning("get_genres: %s", e)
        if out:
            setattr(self, cache_key, (time.time(), out))
        log.info("Deezer genres: %d", len(out))
        return out

    def get_chart_page(
        self,
        kind: str = "playlists",
        genre_id: int = 0,
        limit: int = 50,
        index: int = 0,
    ) -> Tuple[List[dict], int]:
        """Чарты: kind = tracks | albums | playlists | artists | releases (свежие релизы).

        Возвращает (элементы страницы, всего) — «всего» нужно для пагинации без пустых страниц.
        """
        kind = (kind or "playlists").strip().lower()
        if kind not in ("tracks", "albums", "playlists", "artists", "releases"):
            kind = "playlists"
        gid = int(genre_id or 0)
        limit = min(100, max(1, int(limit)))
        index = max(0, int(index))
        ck = (kind, gid, limit, index)
        cache = self.__dict__.setdefault("_chart_cache", {})
        hit = cache.get(ck)
        if hit and time.time() - hit[0] < 600:
            return hit[1], hit[2]
        path = "/editorial/0/releases" if kind == "releases" else f"/chart/{gid}/{kind}"
        out: List[dict] = []
        total = 0
        try:
            r = self.session.get(f"{API}{path}", params={"limit": limit, "index": index}, timeout=20)
            j = r.json() or {}
            total = int(j.get("total") or 0)
            for it in (j.get("data") or []):
                item_id = str(it.get("id") or "")
                if not item_id:
                    continue
                if kind == "tracks":
                    out.append({
                        "id": item_id,
                        "title": (it.get("title") or "").strip(),
                        "artist": ((it.get("artist") or {}).get("name") or "").strip(),
                        "duration": int(it.get("duration") or 0),
                        "album": ((it.get("album") or {}).get("title") or "").strip(),
                        "nb_tracks": 0,
                    })
                elif kind in ("albums", "releases"):
                    out.append({
                        "id": item_id,
                        "title": (it.get("title") or "").strip(),
                        "artist": ((it.get("artist") or {}).get("name") or "").strip(),
                        "nb_tracks": int(it.get("nb_tracks") or 0),
                        "release_date": it.get("release_date") or "",
                    })
                elif kind == "artists":
                    out.append({
                        "id": item_id,
                        "title": (it.get("name") or "").strip(),
                        "nb_tracks": 0,
                    })
                else:  # playlists
                    nb = int(it.get("nb_tracks") or 0)
                    title = (it.get("title") or "Playlist").strip()
                    out.append({
                        "id": item_id,
                        "title": title,
                        "nb_tracks": nb,
                        "track_count": nb,
                    })
                    # запоминаем название — иначе «Текущий плейлист» станет «Плейлист 123»
                    self.__dict__.setdefault("_pl_titles", {})[item_id] = title
        except Exception as e:
            log.warning("get_chart %s/%s: %s", gid, kind, e)
            return out, 0          # ошибку не кэшируем
        if not total:
            total = index + len(out)
        cache[ck] = (time.time(), out, total)
        return out, total

    def get_chart(
        self,
        kind: str = "playlists",
        genre_id: int = 0,
        limit: int = 50,
        index: int = 0,
    ) -> List[dict]:
        return self.get_chart_page(kind, genre_id, limit, index)[0]

    def playlist_title_cached(self, pl_id: str) -> str:
        return (self.__dict__.get("_pl_titles") or {}).get(str(pl_id), "")

    def get_editorial_selection(self, limit: int = 30) -> List[dict]:
        """Редакционная подборка альбомов (editorial/0/selection)."""
        out: List[dict] = []
        try:
            r = self.session.get(
                f"{API}/editorial/0/selection",
                params={"limit": min(100, max(1, limit))},
                timeout=20,
            )
            for it in (r.json().get("data") or []):
                aid = str(it.get("id") or "")
                if not aid:
                    continue
                out.append({
                    "id": aid,
                    "title": (it.get("title") or "").strip(),
                    "artist": ((it.get("artist") or {}).get("name") or "").strip(),
                    "nb_tracks": int(it.get("nb_tracks") or 0),
                    "release_date": it.get("release_date") or "",
                })
        except Exception as e:
            log.warning("get_editorial_selection: %s", e)
        return out

    def get_explore(self) -> List[DzPlaylist]:
        """Плейлисты глобального чарта (для обратной совместимости)."""
        ttl = max(self.cache_sec, 1800)
        ts, cached = self._explore_cache
        if cached and time.time() - ts < ttl:
            return cached
        with self._explore_lock:
            ts, cached = self._explore_cache
            if cached and time.time() - ts < ttl:
                return cached
            out = self._get_explore_uncached()
            if out:
                self._explore_cache = (time.time(), out)
            elif cached:
                return cached
            return out

    def _get_explore_uncached(self) -> List[DzPlaylist]:
        if not self.ensure_login():
            return []
        out: List[DzPlaylist] = []
        seen = set()
        for it in self.get_chart("playlists", 0, limit=50):
            pid = str(it.get("id") or "")
            if pid and pid not in seen:
                seen.add(pid)
                out.append(DzPlaylist(
                    id=pid,
                    title=(it.get("title") or "Chart").strip(),
                    track_count=int(it.get("nb_tracks") or it.get("track_count") or 0),
                ))
        # Добавляем по несколько плейлистов из основных жанров
        for genre_id in (132, 116, 152, 113, 165, 85, 106, 129):
            for it in self.get_chart("playlists", genre_id, limit=8):
                pid = str(it.get("id") or "")
                if pid and pid not in seen:
                    seen.add(pid)
                    out.append(DzPlaylist(
                        id=pid,
                        title=(it.get("title") or "Playlist").strip(),
                        track_count=int(it.get("nb_tracks") or it.get("track_count") or 0),
                    ))
        # Отбрасываем пустые (без треков) — иначе «каталоги без песен»
        out = [pl for pl in out if pl.track_count > 0]
        log.info("Deezer explore: %d playlists", len(out))
        return out

    # ========================================================================
    #  Стриминг
    # ========================================================================

    @staticmethod
    def _blowfish_key(track_id: str) -> bytes:
        sec = b"g4el58wc0zvf9na1"
        m = hashlib.md5(str(track_id).encode()).hexdigest().encode()
        return bytes([m[i] ^ m[i + 16] ^ sec[i] for i in range(16)])

    def _track_token(self, track_id: str) -> Optional[str]:
        try:
            data = self._gw("song.getListData", {
                "sng_ids": [int(track_id) if str(track_id).isdigit() else track_id],
            })
            results = data.get("results") or {}
            items = results.get("data") if isinstance(results, dict) else results
            if isinstance(items, dict):
                items = [items]
            if not items:
                items = []
            for it in items:
                sid = str(it.get("SNG_ID") or it.get("id") or "")
                if sid == str(track_id) or not sid:
                    try:   # длительность — чтобы знать, с какой скоростью ресивер расходует поток
                        dur = int(it.get("DURATION") or it.get("duration") or 0)
                        if dur > 0:
                            cache = self.__dict__.setdefault("_dur_cache", {})
                            if len(cache) > 3000:
                                cache.clear()
                            cache[str(track_id)] = dur
                    except (TypeError, ValueError):
                        pass
                    tok = it.get("TRACK_TOKEN") or it.get("track_token")
                    if not tok and it.get("FALLBACK"):
                        tok = it["FALLBACK"].get("TRACK_TOKEN")
                    if tok:
                        return tok
            if items:
                it = items[0]
                return (
                    it.get("TRACK_TOKEN")
                    or (it.get("FALLBACK") or {}).get("TRACK_TOKEN")
                )
        except Exception as e:
            log.debug("track_token: %s", e)
        try:
            data = self._gw("song.getData", {"sng_id": str(track_id)})
            results = data.get("results") or {}
            return (
                results.get("TRACK_TOKEN")
                or (results.get("FALLBACK") or {}).get("TRACK_TOKEN")
            )
        except Exception as e:
            log.debug("song.getData: %s", e)
        return None

    def _load_unavailable(self) -> None:
        """Прочитать чёрный список с диска (если путь задан)."""
        path = self._unavailable_path
        if not path:
            return
        try:
            import os
            if not os.path.isfile(path):
                return
            now = time.time()
            ttl = self._unavailable_ttl
            loaded = 0
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    # формат: tid  или  tid<TAB>unix_ts
                    parts = line.split()
                    tid = parts[0]
                    ts = float(parts[1]) if len(parts) > 1 else now
                    if ttl and (now - ts) > ttl:
                        continue
                    self._unavailable[tid] = ts
                    loaded += 1
            if loaded:
                log.info("Deezer unavailable: loaded %d ids from %s", loaded, path)
        except Exception as e:
            log.debug("load unavailable: %s", e)

    def _is_unavailable(self, track_id: str) -> bool:
        tid = str(track_id)
        ts = self._unavailable.get(tid)
        if ts is None:
            return False
        if self._unavailable_ttl and (time.time() - ts) > self._unavailable_ttl:
            self._unavailable.pop(tid, None)
            return False
        return True

    def _add_unavailable(self, track_id: str) -> None:
        tid = str(track_id)
        now = time.time()
        if tid in self._unavailable:
            self._unavailable[tid] = now  # обновить ts
            return
        self._unavailable[tid] = now
        path = self._unavailable_path
        if not path:
            return
        try:
            import os
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{tid}\t{int(now)}\n")
        except Exception:
            pass

    def _media_formats(self) -> List[Tuple[str, str]]:
        """Порядок форматов: preferred quality + возможности аккаунта, затем запасные."""
        q = (getattr(self, "quality", None) or "auto").lower()
        can_flac = getattr(self, "_can_flac", True)
        can_320 = getattr(self, "_can_320", True)

        candidates: List[Tuple[str, str]] = []
        if can_flac:
            candidates.append(("FLAC", "audio/flac"))
        if can_320:
            candidates.append(("MP3_320", "audio/mpeg"))
        candidates.append(("MP3_128", "audio/mpeg"))

        if not candidates:
            candidates = [("MP3_128", "audio/mpeg")]

        if q in ("mp3_128", "mp3_320", "flac"):
            want = QUALITY_MAP.get(q, "FLAC")
            preferred = [(f, m) for f, m in candidates if f == want]
            rest = [(f, m) for f, m in candidates if f != want]
            # если preferred нет прав — просто rest (уже отфильтрованный)
            return preferred + rest if preferred else rest
        # auto: лучшее доступное первым
        return candidates

    def preferred_mime(self) -> str:
        """Mime для DIDL (browse) — по конфигу/возможностям, без запроса трека."""
        fmts = self._media_formats()
        return fmts[0][1] if fmts else "audio/mpeg"

    def get_media_url(
        self,
        track_id: str,
        *,
        formats: Optional[List[Tuple[str, str]]] = None,
        blacklist_on_fail: bool = True,
    ) -> Optional[Tuple[str, str, bool, str]]:
        """Лучший (с учётом блокировок CDN) URL потока: (url, mime, needs_decrypt, tid)."""
        info = self._get_sources(track_id, formats=formats, blacklist_on_fail=blacklist_on_fail)
        if not info:
            return None
        urls, mime, tid = info
        return get_cdn_health().order(urls)[0], mime, True, tid

    def _get_sources(
        self,
        track_id: str,
        *,
        formats: Optional[List[Tuple[str, str]]] = None,
        blacklist_on_fail: bool = True,
    ) -> Optional[Tuple[List[str], str, str]]:
        """Все CDN-источники трека: ([url, ...], mime, tid)."""
        if not self.ensure_login():
            return None
        if self._is_unavailable(track_id):
            log.info("track %s — в чёрном списке, пропускаем", track_id)
            return None

        lic = self._get_license_token()
        if not lic:
            log.warning("no license_token")
            return None
        token = self._track_token(track_id)
        if not token:
            log.warning("no TRACK_TOKEN for %s", track_id)
            return None

        fmt_list = formats or self._media_formats()
        last_errs: list = []
        for fmt, mime in fmt_list:
            try:
                mr = self.session.post(
                    "https://media.deezer.com/v1/get_url",
                    json={
                        "license_token": lic,
                        "media": [{
                            "type": "FULL",
                            "formats": [{"cipher": "BF_CBC_STRIPE", "format": fmt}],
                        }],
                        "track_tokens": [token],
                    },
                    timeout=20,
                )
                if mr.status_code != 200:
                    log.debug("get_url HTTP %s fmt=%s", mr.status_code, fmt)
                    continue
                j = mr.json()
                block = (j.get("data") or [{}])[0]
                media = block.get("media") or []
                errs = block.get("errors") or []
                if errs:
                    last_errs = errs
                if not media:
                    log.debug("get_url no media fmt=%s err=%s", fmt, errs)
                    continue
                sources = media[0].get("sources") or []
                urls = [
                    sr["url"] for sr in sources
                    if isinstance(sr, dict) and sr.get("url")
                ]
                if urls:
                    log.info(
                        "track %s -> %s (CDN: %s)", track_id, fmt,
                        ", ".join(host_of(u) for u in urls),
                    )
                    return urls, mime, str(track_id)
            except Exception as e:
                log.debug("get_url %s: %s", fmt, e)

        no_rights = any(
            isinstance(e, dict) and e.get("code") == 2002 for e in last_errs
        )
        if no_rights:
            # license мог протухнуть — сбросить кэш и дать шанс на следующем запросе
            self._license_token = ""
            self._license_ts = 0
            log.warning(
                "track %s: no sufficient rights (license refresh scheduled)", track_id,
            )
        if blacklist_on_fail:
            if no_rights:
                log.warning(
                    "track %s: no sufficient rights — в чёрный список", track_id,
                )
            else:
                log.warning(
                    "track %s: недоступен для стрима (geo/licensing) — в чёрный список",
                    track_id,
                )
            self._add_unavailable(track_id)
        return None

    def _cdn_open(self, url: str, attempts: int = 2, range_from: int = 0):
        """Открыть CDN-URL с ретраями. range_from>0 — докачка с этого байта.

        Если хост не отвечает / отдаёт 5xx — это учитывается как обрыв CDN
        (при частых обрывах хост блокируется). 403/404/410/416 — это протухшая
        ссылка, а не вина CDN: не считаем.
        """
        host = host_of(url)
        r = None
        host_fault = False
        for attempt in range(attempts):
            headers = {"User-Agent": UA, "Accept": "*/*", "Connection": "close"}
            if range_from > 0:
                headers["Range"] = f"bytes={range_from}-"
            try:
                r = self.session.get(
                    url, stream=True, timeout=(25, CDN_READ_TIMEOUT), headers=headers,
                )
                code = r.status_code
                if code == 200 or (code == 206 and range_from > 0):
                    return r
                log.warning("cdn %s HTTP %s (попытка %d/%d)", host, code, attempt + 1, attempts)
                try:
                    r.close()
                except Exception:
                    pass
                r = None
                if code in (403, 404, 410, 416):
                    return None  # ссылка протухла / нет прав — другой формат
                host_fault = True
            except Exception as e:
                host_fault = True
                log.warning("cdn %s connect (попытка %d/%d): %s", host, attempt + 1, attempts, e)
                time.sleep(0.4 * (attempt + 1))
        if host_fault:
            get_cdn_health().report_failure(host, "connect/HTTP")
        return None

    @staticmethod
    def _raw_iter(resp, skip: int = 0):
        """Сырые байты ответа; skip — отбросить первые N (если CDN проигнорировал Range)."""
        for raw in resp.iter_content(chunk_size=8192):
            if not raw:
                continue
            if skip:
                if len(raw) <= skip:
                    skip -= len(raw)
                    continue
                raw = raw[skip:]
                skip = 0
            yield raw

    def _cdn_resume(self, tid: str, fmt: str, mime: str, urls: List[str],
                    failed: set, offset: int, allow_failed: bool = True):
        """Продолжить поток с байта offset на другом CDN. → (resp, итератор, host) | None.

        allow_failed=False — не возвращаться на хосты из failed (плановое переключение
        при подвисаниях: если лучшего источника нет, остаёмся на текущем).
        """
        cdn = get_cdn_health()

        def _try(cands: List[str]):
            for u in cands:
                r = self._cdn_open(u, attempts=1, range_from=offset)
                if r is None:
                    failed.add(host_of(u))
                    continue
                skip = offset if r.status_code == 200 else 0
                return r, self._raw_iter(r, skip), host_of(u)
            return None

        # 1) другие хосты из того же ответа get_url
        res = _try([u for u in cdn.order(urls) if host_of(u) not in failed])
        if res:
            return res
        # 2) свежие ссылки (новый get_url), снова сначала «чистые» хосты
        info = self._get_sources(tid, formats=[(fmt, mime)], blacklist_on_fail=False)
        if info:
            fresh = cdn.order(info[0])
            res = _try([u for u in fresh if host_of(u) not in failed])
            if res:
                return res
            # 3) совсем крайний случай — повторить даже упавшие хосты
            if allow_failed:
                res = _try(fresh)
                if res:
                    return res
        return None

    def open_stream(self, track_id: str):
        """Открыть поток. При сбое CDN — другой источник, затем другой формат.

        Если поток рвётся посреди трека, он дозапрашивается (Range) с другого CDN
        и клиент получает непрерывный звук; хосты с частыми обрывами блокируются
        (см. deezer_cdn.CdnHealth).
        """
        if self._is_unavailable(track_id):
            log.info("track %s — в чёрном списке, пропускаем", track_id)
            return None, None, None, False

        cdn = get_cdn_health()
        formats = self._media_formats()
        last_tid = str(track_id)
        tried_fmt: List[str] = []

        for i, (fmt, mime) in enumerate(formats):
            info = self._get_sources(
                track_id,
                formats=[(fmt, mime)],
                blacklist_on_fail=(i == len(formats) - 1),
            )
            if not info:
                continue
            urls, mime, tid = info
            last_tid = tid
            tried_fmt.append(fmt)

            r = None
            first_url = ""
            failed_hosts: set = set()
            for url in cdn.order(urls):
                r = self._cdn_open(url, attempts=2)
                if r is not None:
                    first_url = url
                    break
                failed_hosts.add(host_of(url))
                log.warning("track %s: CDN %s недоступен fmt=%s — пробуем следующий источник",
                            tid, host_of(url), fmt)
            if r is None:
                log.warning("track %s: все CDN fail fmt=%s — пробуем другой формат", tid, fmt)
                continue

            try:
                cl_hdr = r.headers.get("Content-Length")
                content_length = int(cl_hdr) if cl_hdr and cl_hdr.isdigit() else None

                key = self._blowfish_key(tid)
                iv = bytes.fromhex("0001020304050607")
                chunk_size = 2048

                def gen(_r=r, _url=first_url, _key=key, _iv=iv, _cs=chunk_size,
                        _fmt=fmt, _mime=mime, _urls=urls, _tid=tid,
                        _total=content_length, _failed=failed_hosts):
                    try:
                        from Crypto.Cipher import Blowfish
                    except ImportError:
                        from Cryptodome.Cipher import Blowfish
                    cur = _r
                    cur_it = self._raw_iter(cur)
                    cur_host = host_of(_url)
                    stall_lim = cdn.stall_sec
                    got_data = False    # первый кусок (ожидание ответа CDN) за «подвисание» не считаем
                    stalls = 0
                    # скорость, нужная ресиверу: размер файла / длительность (с запасом 5 %), иначе — по формату
                    _dur = (getattr(self, "_dur_cache", {}) or {}).get(str(track_id)) \
                        or (getattr(self, "_dur_cache", {}) or {}).get(str(_tid)) or 0
                    need_bps = (_total / _dur * 1.05) if (_total and _dur) else \
                        _FMT_NEED_BPS.get(str(_fmt).upper(), 40_000)
                    win_t0 = time.monotonic()
                    win_wait = 0.0      # сколько в окне ждали данные от CDN
                    win_bytes = 0
                    slow_wins = 0
                    buf = b""
                    sent = 0            # байт отдано клиенту (кратно _cs) = точка докачки
                    block_index = 0
                    resumes = 0
                    try:
                        while True:
                            try:
                                while True:
                                    t0 = time.monotonic()
                                    try:
                                        raw = next(cur_it)
                                    except StopIteration:
                                        break
                                    # Меряем только ожидание данных от CDN (не запись клиенту),
                                    # так что медленный ресивер подвисанием не считается.
                                    wait = time.monotonic() - t0
                                    if got_data and stall_lim and wait >= stall_lim:
                                        stalls += 1
                                        cdn.report_failure(cur_host, f"пауза {wait:.2f}с", STALL_WEIGHT)
                                        if stalls >= CDN_STALLS_SWITCH:
                                            nxt = self._cdn_resume(
                                                _tid, _fmt, _mime, _urls,
                                                set(_failed) | {cur_host}, sent,
                                                allow_failed=False,
                                            )
                                            stalls = 0
                                            if nxt is not None:
                                                try:
                                                    cur.close()
                                                except Exception:
                                                    pass
                                                _failed.add(cur_host)
                                                cur, cur_it, new_host = nxt
                                                log.warning(
                                                    "track %s: частые подвисания — переключаемся "
                                                    "на %s с %d байта (вместо %s)",
                                                    _tid, new_host, sent, cur_host)
                                                cur_host = new_host
                                                buf = b""
                                                got_data = False
                                                continue
                                    # --- скорость CDN (см. CDN_SLOW_*): медленный поток без явных пауз
                                    if got_data:
                                        win_wait += wait
                                        win_bytes += len(raw)
                                    now_m = time.monotonic()
                                    if now_m - win_t0 >= CDN_SLOW_WINDOW:
                                        span = now_m - win_t0
                                        busy = win_wait / span
                                        rate = win_bytes / span
                                        if got_data and busy >= CDN_SLOW_BUSY and rate < need_bps:
                                            slow_wins += 1
                                            cdn.report_failure(
                                                cur_host, f"медленно {rate / 1024:.0f} КБ/с при нужных "
                                                f"{need_bps / 1024:.0f}", STALL_WEIGHT)
                                        else:
                                            slow_wins = 0
                                        win_t0, win_wait, win_bytes = now_m, 0.0, 0
                                        if slow_wins >= CDN_SLOW_SWITCH:
                                            slow_wins = 0
                                            nxt = self._cdn_resume(
                                                _tid, _fmt, _mime, _urls,
                                                set(_failed) | {cur_host}, sent,
                                                allow_failed=False,
                                            )
                                            if nxt is not None:
                                                try:
                                                    cur.close()
                                                except Exception:
                                                    pass
                                                _failed.add(cur_host)
                                                cur, cur_it, new_host = nxt
                                                log.warning(
                                                    "track %s: CDN %s медленнее воспроизведения — переключаемся "
                                                    "на %s с %d байта", _tid, cur_host, new_host, sent)
                                                cur_host = new_host
                                                buf = b""
                                                got_data = False
                                                stalls = 0
                                                continue
                                    got_data = True
                                    buf += raw
                                    while len(buf) >= _cs:
                                        chunk = buf[:_cs]
                                        buf = buf[_cs:]
                                        if block_index % 3 == 0:
                                            chunk = Blowfish.new(
                                                _key, Blowfish.MODE_CBC, _iv
                                            ).decrypt(chunk)
                                        block_index += 1
                                        sent += _cs
                                        yield chunk
                                if _total and sent + len(buf) < _total:
                                    raise IOError(
                                        f"поток оборвался: {sent + len(buf)}/{_total} байт"
                                    )
                                break  # трек дочитан
                            except Exception as e:  # обрыв / таймаут / короткий ответ
                                cdn.report_failure(cur_host, f"{type(e).__name__}: {e}")
                                _failed.add(cur_host)
                                try:
                                    cur.close()
                                except Exception:
                                    pass
                                buf = b""  # неполный блок перечитаем с границы sent
                                resumes += 1
                                nxt = (
                                    self._cdn_resume(_tid, _fmt, _mime, _urls, _failed, sent)
                                    if resumes <= CDN_MAX_RESUMES else None
                                )
                                if nxt is None:
                                    log.error("track %s: поток оборван на %d байтах, докачать не удалось",
                                              _tid, sent)
                                    raise
                                cur, cur_it, new_host = nxt
                                log.warning("track %s: докачка с %d байта через %s (вместо %s)",
                                            _tid, sent, new_host, cur_host)
                                cur_host = new_host
                                got_data = False
                                stalls = 0
                        if buf:
                            if len(buf) == _cs and block_index % 3 == 0:
                                buf = Blowfish.new(
                                    _key, Blowfish.MODE_CBC, _iv
                                ).decrypt(buf)
                            yield buf
                    finally:
                        try:
                            cur.close()
                        except Exception:
                            pass

                self._cdn_fails.pop(str(tid), None)
                return gen(), mime, content_length, False
            except Exception as e:
                log.warning("open_stream fmt=%s: %s", fmt, e)
                try:
                    r.close()
                except Exception:
                    pass

        try:
            r = self.session.get(f"{API}/track/{track_id}", timeout=15)
            preview = (r.json() or {}).get("preview")
            if preview:
                log.warning(
                    "track %s: only preview (cdn failed: %s)", track_id, tried_fmt
                )
                pr = self.session.get(preview, stream=True, timeout=30)
                if pr.status_code == 200:
                    cl = pr.headers.get("Content-Length")
                    return pr, "audio/mpeg", int(cl) if cl else None, True
        except Exception:
            pass

        fails = self._cdn_fails.get(str(last_tid), 0) + 1
        self._cdn_fails[str(last_tid)] = fails
        if fails >= 4:
            log.warning(
                "track %s: CDN не отдаёт поток (%d раз) — в чёрный список",
                last_tid, fails,
            )
            self._add_unavailable(last_tid)
        return None, None, None, False
