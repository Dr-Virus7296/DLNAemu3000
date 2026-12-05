"""Deezer: «Подборки» (рубрики как на сайте) и «Жанры» через gw-light page.get.

Проверено по ответам сайта (dz_probe): тело page.get — «плоское» (PAGE/VERSION/LANG/SUPPORT/OPTIONS
на верхнем уровне), страницы: channels/explore/explore-tab, channels/{slug}, channels/module/{uuid}.
Если сайт не ответил — вызывающий код откатывается на публичное API.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple

log = logging.getLogger("dlna_emu.deezer.explore")

EXPLORE_PAGE = "channels/explore/explore-tab"
EXPLORE_TTL = 1800          # 30 мин
PAGE_SIZE = 40              # элементов на «Страница N»
MAX_PAGES = 12
GENRES_CHECK_BUDGET = 12.0  # сек на параллельную проверку «пустых» жанров
TAB_SLUGS = ("deezerexclusives",)   # из вкладок сайта нужна только Originals (квиз/радио/концерты/подкасты — нет)

_ITEMS = ["album", "artist", "artistLineUp", "channel", "livestream", "flow",
          "playlist", "radio", "show", "smarttracklist", "track", "user"]
SUPPORT = {
    "deeplink-list": ["deeplink"], "list": ["episode"],
    "grid": _ITEMS, "grid-preview-one": _ITEMS, "grid-preview-two": _ITEMS,
    "slideshow": _ITEMS, "horizontal-list": _ITEMS, "horizontal-grid": _ITEMS,
    "item-highlight": ["radio"],
    "large-card": ["album", "external_link", "livestream", "playlist", "show", "video-link"],
    "message": ["call_onboarding", "message"], "ads": [],
}

# «Смотреть все» из «Лучшее по жанрам» — запас на случай, если сайт не ответил (slug, название)
SITE_GENRES = [
    ("charts", "Хит-парады"), ("new", "Новинки"), ("rap", "Рэп"), ("pop", "Поп-музыка"), ("rock", "Рок"),
    ("rnb", "R&B"), ("dance", "Танцпол и EDM"), ("electronic", "Электронная"), ("house", "Хаус"),
    ("jazz", "Джаз"), ("classical", "Классика"), ("metal", "Метал"), ("reggae", "Регги"),
    ("alternative", "Инди и Альтернатива"), ("latin", "Латино"), ("soulfunk", "Соул и фанк"),
    ("blues", "Блюз"), ("folk", "Фолк и акустика"), ("country", "Кантри"), ("chill", "Чиллаут"),
]
# slug канала -> id жанра публичного API (запасной вариант, если страница канала не открылась)
SLUG_GID = {"pop": 132, "rap": 116, "rock": 152, "dance": 113, "rnb": 165, "alternative": 85,
            "electronic": 106, "house": 106, "jazz": 129, "classical": 98, "metal": 464, "reggae": 144,
            "folk": 466, "soulfunk": 169, "blues": 153, "latin": 197}

_GENRES_TITLE_RE = re.compile(r"жанр|genre", re.I)
_SEE_ALL = "смотреть все"


def _h(s: str) -> str:
    return hashlib.md5((s or "").encode("utf-8")).hexdigest()[:10]


def is_genres_title(title: str) -> bool:
    return bool(_GENRES_TITLE_RE.search(title or ""))


def _parse_item(it: dict) -> Optional[dict]:
    """Элемент секции → {type,id,title,count,...}. Подкасты/радио/шоу и пр. не поддерживаются."""
    typ = (it.get("type") or "").lower()
    d = it.get("data") or {}
    title = (it.get("title") or d.get("TITLE") or d.get("title") or "").strip()
    if typ == "playlist":
        pid = str(d.get("PLAYLIST_ID") or it.get("id") or "")
        return {"type": "playlist", "id": pid, "title": (d.get("TITLE") or title).strip(),
                "count": int(d.get("NB_SONG") or 0)} if pid else None
    if typ == "album":
        aid = str(d.get("ALB_ID") or it.get("id") or "")
        art, t = (d.get("ART_NAME") or "").strip(), (d.get("ALB_TITLE") or title).strip()
        year = str(d.get("ORIGINAL_RELEASE_DATE") or "")[:4]
        name = f"{art} — {t}" if art else t
        if year.isdigit():
            name += f" ({year})"
        return {"type": "album", "id": aid, "title": name, "count": 0} if aid else None
    if typ == "smarttracklist":
        return None            # персональные подборки (дайджест и т.п.) не поддерживаем
    if typ == "artist":
        rid = str(d.get("ART_ID") or it.get("id") or "")
        return {"type": "artist", "id": rid, "title": (d.get("ART_NAME") or title).strip(),
                "count": 0} if rid else None
    if typ == "channel":
        target = str(it.get("target") or d.get("target") or "")
        slug = str(d.get("slug") or "")
        if not slug and target.startswith("/channels/") and "/module/" not in target:
            slug = target.split("/")[2] if len(target.split("/")) > 2 else ""
        return {"type": "channel", "id": slug, "title": title, "count": 0} if slug else None
    return None


class DeezerExploreMixin:
    """Подмешивается в DeezerClient (нужны self._gw, self._user_id, ensure_login, _auth_jwt, session)."""

    def _ex_init(self) -> None:
        if getattr(self, "_ex_ready", False):
            return
        self._ex_ready = True
        self._ex_lock = threading.Lock()
        self._ex_data: Tuple[float, List[dict], List[dict], List[dict]] = (0.0, [], [], [])
        self._ex_chan: Dict[str, Tuple[float, List[dict]]] = {}
        self._ex_mod: Dict[str, Tuple[float, List[dict]]] = {}
        self._ex_genres_ok: Tuple[float, List[dict]] = (0.0, [])
        self._ex_stl: Dict[str, Tuple[float, List[dict]]] = {}
        self._ex_fail: set = set()          # каналы, страницу которых не удалось получить (≠ пустые)
        self.stl_titles: Dict[str, str] = {}

    # ------------------------------------------------------------------ page.get
    def _gw_page(self, page: str) -> dict:
        if not self.ensure_login():
            return {}
        body = {"PAGE": page, "VERSION": "2.5", "LANG": "ru", "SUPPORT": SUPPORT,
                "OPTIONS": {"USER_ID": self._user_id}}
        try:
            return (self._gw("page.get", body).get("results") or {})
        except Exception as e:
            log.warning("page.get %s: %s", page, e)
            return {}

    def _remember(self, items: List[dict]) -> None:
        pl = self.__dict__.setdefault("_pl_titles", {})
        for it in items:
            if it["type"] == "playlist":
                pl[it["id"]] = it["title"]
            elif it["type"] == "stl":
                self.stl_titles[it["id"]] = it["title"]

    @staticmethod
    def _sec(key: str, sec: dict, items: List[dict]) -> dict:
        rel = sec.get("related") or {}
        target = str(rel.get("target") or sec.get("target") or "")
        module = target.lstrip("/") if "/channels/module/" in target else ""
        return {"key": key, "title": (sec.get("title") or "").strip(), "items": items,
                "more": bool(sec.get("hasMoreItems")), "module": module}

    # ------------------------------------------------------------------ Подборки
    def _load_explore(self) -> Tuple[List[dict], List[dict], List[dict]]:
        res = self._gw_page(EXPLORE_PAGE)
        secs: List[dict] = []
        genres: List[dict] = []
        tabs: List[dict] = []
        for sec in (res.get("sections") or []):
            title = (sec.get("title") or "").strip()
            items = [x for x in (_parse_item(i) for i in (sec.get("items") or [])) if x]
            if not title:                                   # верхний ряд вкладок сайта
                tabs = [{"slug": x["id"], "title": x["title"]} for x in items
                        if x["type"] == "channel" and x["id"] in TAB_SLUGS]
                continue
            if title.lower() == _SEE_ALL and items and all(x["type"] == "channel" for x in items):
                genres = [{"slug": x["id"], "title": x["title"]} for x in items]
                continue
            if is_genres_title(title):                      # «Лучшее по жанрам» → папка «Жанры»
                secs.append({"key": "genres", "title": "Жанры", "genres": True, "items": [], "more": False, "module": ""})
                continue
            items = [x for x in items if x["type"] != "channel"]
            if items:
                self._remember(items)
                secs.append(self._sec(f"e.{_h(sec.get('module_id') or title)}", sec, items))
        if genres and not any(s.get("genres") for s in secs):
            secs.append({"key": "genres", "title": "Жанры", "genres": True, "items": [], "more": False, "module": ""})
        return secs, genres, tabs

    def explore_data(self) -> Tuple[List[dict], List[dict], List[dict]]:
        """(рубрики, жанры-каналы, вкладки). Пусто, если сайт не ответил."""
        self._ex_init()
        ts, secs, genres, tabs = self._ex_data
        if secs and time.time() - ts < EXPLORE_TTL:
            return secs, genres, tabs
        with self._ex_lock:
            ts, secs, genres, tabs = self._ex_data
            if secs and time.time() - ts < EXPLORE_TTL:
                return secs, genres, tabs
            n_secs, n_gen, n_tabs = self._load_explore()
            if n_secs:
                self._ex_data = (time.time(), n_secs, n_gen, n_tabs)
                log.info("explore: %d рубрик, %d жанров", len(n_secs), len(n_gen))
                # прогреваем проверку жанров в фоне, чтобы «Жанры» открывались мгновенно
                threading.Thread(target=self.genres_checked, daemon=True, name="dz-genres-warm").start()
                return n_secs, n_gen, n_tabs
            log.warning("explore: сайт не вернул рубрики (page.get %s)", EXPLORE_PAGE)
            return secs, genres, tabs          # старые данные (если были)

    def explore_sections(self) -> List[dict]:
        return self.explore_data()[0]

    # ------------------------------------------------------------------ Жанры
    def channel_sections(self, slug: str) -> List[dict]:
        """Рубрики страницы канала. Пусто = канал недоступен или без поддерживаемого содержимого."""
        self._ex_init()
        hit = self._ex_chan.get(slug)
        if hit and time.time() - hit[0] < EXPLORE_TTL:
            return hit[1]
        res = self._gw_page(f"channels/{slug}")
        out: List[dict] = []
        for sec in (res.get("sections") or []):
            title = (sec.get("title") or "").strip()
            items = [x for x in (_parse_item(i) for i in (sec.get("items") or []))
                     if x and x["type"] != "channel"]
            if title and items:
                self._remember(items)
                out.append(self._sec(f"c.{slug}.{_h(sec.get('module_id') or title)}", sec, items))
        if res:                                 # ошибку сети не кэшируем
            self._ex_chan[slug] = (time.time(), out)
            self._ex_fail.discard(slug)
        else:
            self._ex_fail.add(slug)
        return out

    def genres_checked(self) -> List[dict]:
        """Жанры «Смотреть все» без пустых: каналы проверяются параллельно (с лимитом по времени)."""
        self._ex_init()
        ts, cached = self._ex_genres_ok
        if cached and time.time() - ts < EXPLORE_TTL:
            return cached
        genres = list(self.explore_data()[1]) or [{"slug": s, "title": t} for s, t in SITE_GENRES]
        keep: Dict[str, int] = {}
        pending = {g["slug"] for g in genres}
        deadline = time.time() + GENRES_CHECK_BUDGET
        ex = ThreadPoolExecutor(max_workers=8)
        try:
            futs = {ex.submit(self.channel_sections, g["slug"]): g["slug"] for g in genres}
            try:
                for f in as_completed(futs, timeout=max(0.1, deadline - time.time())):
                    slug = futs[f]
                    pending.discard(slug)
                    try:
                        keep[slug] = len(f.result())
                    except Exception:
                        keep[slug] = -1
            except Exception:
                pass                            # не уложились — недопроверенные оставим
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        out = []
        for g in genres:
            n = keep.get(g["slug"])
            if n == 0 and g["slug"] not in self._ex_fail:
                continue                        # проверен и пуст (а не «не ответил»)
            out.append({"slug": g["slug"], "title": g["title"], "count": max(n or 0, 0)})
        complete = not pending
        if out and complete:
            self._ex_genres_ok = (time.time(), out)
        log.info("genres: %d из %d (проверка %s)", len(out), len(genres), "полная" if complete else "неполная")
        return out

    # ------------------------------------------------------------------ рубрика целиком
    def section_by_key(self, key: str) -> Optional[dict]:
        self._ex_init()
        if key.startswith("e."):
            for s in self.explore_sections():
                if s["key"] == key:
                    return s
        elif key.startswith("c."):
            parts = key.split(".")
            if len(parts) >= 3:
                for s in self.channel_sections(parts[1]):
                    if s["key"] == key:
                        return s
        return None

    def section_full_items(self, sec: dict) -> List[dict]:
        """Элементы рубрики; для «Смотреть все» (module) пробуем взять полный список."""
        items = list(sec.get("items") or [])
        mod = sec.get("module")
        if not (mod and sec.get("more")):
            return items
        hit = self._ex_mod.get(mod)
        if hit and time.time() - hit[0] < EXPLORE_TTL:
            return hit[1] or items
        res = self._gw_page(mod)
        seen, full = set(), []
        for s in (res.get("sections") or []):
            for raw in (s.get("items") or []):
                it = _parse_item(raw)
                if it and it["type"] != "channel" and (it["type"], it["id"]) not in seen:
                    seen.add((it["type"], it["id"]))
                    full.append(it)
        log.info("module %s: %d элементов (на странице рубрики было %d)", mod, len(full), len(items))
        if len(full) > len(items):
            self._remember(full)
            self._ex_mod[mod] = (time.time(), full)
            return full
        self._ex_mod[mod] = (time.time(), [])
        return items

    # ------------------------------------------------------------------ smart tracklist
    @staticmethod
    def _track_id(raw) -> str:
        """id из GraphQL: обычно число; если это base64-идентификатор вида Track:123 — достаём число."""
        sid = str(raw or "")
        if sid.isdigit():
            return sid
        import base64
        try:
            dec = base64.b64decode(sid + "=" * (-len(sid) % 4)).decode("utf-8", "ignore")
            m = re.search(r"(\d+)\s*$", dec)
            if m:
                return m.group(1)
        except Exception:
            pass
        m = re.search(r"(\d+)\s*$", sid)
        return m.group(1) if m else ""

    def _pipe(self, jwt: str, query: str, variables: dict) -> dict:
        r = self.session.post("https://pipe.deezer.com/api",
                              headers={"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"},
                              json={"query": query, "variables": variables}, timeout=25)
        return r.json() or {}

    def smart_tracks(self, stl_id: str) -> List[dict]:
        """Треки «умного» плейлиста (дайджест и т.п.) через GraphQL pipe.deezer.com."""
        self._ex_init()
        hit = self._ex_stl.get(stl_id)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        jwt = self._auth_jwt()
        if not jwt:
            log.warning("smart_tracks %s: нет JWT (auth.deezer.com)", stl_id)
            return []
        out: List[dict] = []
        # 1) треки сразу с названиями
        q1 = """query($id:String!){ smartTracklist(smartTracklistId:$id){ title
          tracks(first:200){ edges{ node{ id title duration contributorNames } } } } }"""
        try:
            j = self._pipe(jwt, q1, {"id": stl_id})
            if j.get("errors"):
                log.warning("smart_tracks %s (tracks): %s", stl_id, str(j["errors"])[:300])
            node = ((j.get("data") or {}).get("smartTracklist") or {})
            if node.get("title"):
                self.stl_titles[stl_id] = node["title"]
            for e in (((node.get("tracks") or {}).get("edges")) or []):
                n = (e or {}).get("node") or {}
                tid = self._track_id(n.get("id"))
                if tid and n.get("title"):
                    names = n.get("contributorNames") or []
                    out.append({"id": tid, "title": n["title"].strip(), "artist": ", ".join(names[:3]),
                                "duration": int(n.get("duration") or 0), "album": ""})
        except Exception as ex:
            log.warning("smart_tracks %s (tracks): %s", stl_id, ex)
        # 2) запасной путь: только id → song.getListData
        if not out:
            q2 = "query($id:String!){ smartTracklist(smartTracklistId:$id){ title rawTracks{ id } } }"
            try:
                j = self._pipe(jwt, q2, {"id": stl_id})
                if j.get("errors"):
                    log.warning("smart_tracks %s (raw): %s", stl_id, str(j["errors"])[:300])
                node = ((j.get("data") or {}).get("smartTracklist") or {})
                ids = [i for i in (self._track_id(x.get("id")) for x in (node.get("rawTracks") or [])) if i]
                rows: Dict[str, dict] = {}
                for i in range(0, len(ids), 200):
                    d = self._gw("song.getListData", {"sng_ids": ids[i:i + 200]})
                    for row in ((d.get("results") or {}).get("data") or []):
                        rows[str(row.get("SNG_ID"))] = row
                for tid in ids:
                    row = rows.get(tid)
                    if row:
                        title = f"{(row.get('SNG_TITLE') or '').strip()} {row.get('VERSION') or ''}".strip()
                        out.append({"id": tid, "title": title, "artist": (row.get("ART_NAME") or "").strip(),
                                    "duration": int(row.get("DURATION") or 0),
                                    "album": (row.get("ALB_TITLE") or "").strip()})
            except Exception as ex:
                log.warning("smart_tracks %s (raw): %s", stl_id, ex)
        log.info("smart_tracks %s: %d треков", stl_id, len(out))
        if out:
            self._ex_stl[stl_id] = (time.time(), out)
        return out

    def reset_explore_cache(self) -> None:
        self._ex_init()
        self._ex_data = (0.0, [], [], [])
        self._ex_chan.clear()
        self._ex_mod.clear()
        self._ex_genres_ok = (0.0, [])
