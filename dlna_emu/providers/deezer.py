"""Провайдер deezer — ветка ContentDirectory."""
from __future__ import annotations

import logging
from typing import List

from .base import ServiceProvider
from ..content_ids import *  # noqa: F401,F403

log = logging.getLogger("dlna_emu.content.deezer")


class DeezerProvider(ServiceProvider):
    root_id = "deezer"

    def _mime(self) -> str:
        """Реальный предпочтительный mime по quality/возможностям аккаунта."""
        dz = getattr(self.t, "deezer", None)
        if dz is not None and hasattr(dz, "preferred_mime"):
            try:
                return dz.preferred_mime()
            except Exception:
                pass
        return "audio/flac"

    # Сколько элементов на «страницу» в длинных списках (ресиверы плохо едят 100+)
    PAGE_SIZE = 40

    def children(self, object_id: str) -> List[str]:
        if object_id == DEEZER:
            items = []
            items.extend([
                self.t._container(DZ_SAVED, DEEZER, "🔍 Мои поиски",
                                len(self.t.saved_searches())),
                self.t._container(DZ_FAV, DEEZER, "⭐ Избранное", len(self.t.site_favorites("deezer"))),
                self.t._container(DZ_FLOW, DEEZER, "Flow", 2),
                self.t._container(DZ_MINE, DEEZER, "Мои плейлисты", 0),
                self.t._container(DZ_EXPLORE, DEEZER, "Подборки", 4),
            ])
            return items
        if object_id == "deezer:current" or object_id.startswith("deezer:current:"):
            return self.t._current_children("deezer", object_id)

        if object_id == DZ_FLOW:
            return [
                self.t._container(DZ_FLOW_MOODS, DZ_FLOW, "Настроения", 0),
                self.t._container(DZ_FLOW_GENRES, DZ_FLOW, "Жанры", 0),
            ]
        if object_id == DZ_FLOW_MOODS:
            moods, _ = self.t.deezer._flow_configs()
            return [
                self.t._container(
                    f"deezer:flowcfg:{m['id'] or 'default'}",
                    DZ_FLOW_MOODS,
                    m["title"],
                    FLOW_MAX_CACHE,
                )
                for m in moods
            ]
        if object_id == DZ_FLOW_GENRES:
            _, genres = self.t.deezer._flow_configs()
            return [
                self.t._container(
                    f"deezer:flowcfg:{g['id'] or 'default'}",
                    DZ_FLOW_GENRES,
                    g["title"],
                    FLOW_MAX_CACHE,
                )
                for g in genres
            ]
        if object_id.startswith("deezer:flowcfg:"):
            return []

        if object_id in (DZ_SAVED, DZ_FAV):
            saved = (self.t.site_favorites("deezer") if object_id == DZ_FAV
                     else self.t._hist(self.t._saved, self.t._saved_lock))
            out = []
            for s in saved:
                if s["type"] == "artist":
                    out.append(self.t._container(
                        f"deezer:saved:artist:{s['artist_id']}",
                        object_id,
                        f"👤 {s['title']}",
                        0,
                    ))
                elif s["type"] == "album":
                    out.append(self.t._container(
                        f"deezer:saved:album:{s['album_id']}",
                        object_id,
                        f"💿 {s['title']}",
                        0,
                    ))
                elif s["type"] == "track" and s.get("track_id"):
                    out.append(self.t._item(
                        f"deezer:tr:{s['track_id']}", object_id, s.get("title") or str(s["track_id"]),
                        f"{self.t.base_url}/stream/deezer/{s['track_id']}",
                        mime=self._mime(), artist=s.get("artist") or "",
                        duration=s.get("duration") or 0, album=s.get("album") or "",
                    ))
            return out

        if object_id.startswith("deezer:saved:artist:"):
            artist_id = object_id.split(":")[-1]
            return self._artist_contents(artist_id, object_id)

        if object_id.startswith("deezer:saved:album:"):
            album_id = object_id.split(":")[-1]
            return self._album_contents(album_id, object_id)

        if object_id.startswith("deezer:artist:") and object_id.endswith(":albums"):
            artist_id = object_id.split(":")[-2]
            albums = self.t.deezer.get_artist_albums(artist_id, limit=50)
            out = []
            for al in albums:
                title = al["title"]
                if al.get("release_date"):
                    year = al["release_date"][:4]
                    if year:
                        title = f"{title} ({year})"
                out.append(self.t._container(
                    f"deezer:album:{al['id']}",
                    object_id,
                    f"💿 {title}",
                    al.get("nb_tracks") or 0,
                ))
            return out

        if object_id.startswith("deezer:artist:"):
            artist_id = object_id.split(":")[-1]
            return self._artist_contents(artist_id, object_id)

        if object_id.startswith("deezer:album:"):
            album_id = object_id.split(":")[-1]
            return self._album_contents(album_id, object_id)

        if object_id == DZ_MINE:
            return [
                self.t._container(f"deezer:pl:{pl.id}", DZ_MINE, pl.title, pl.track_count)
                for pl in self.t.deezer.get_playlists()
                if pl.track_count > 0 or True  # свои плейлисты показываем всегда
            ]

        # ---------- Подборки (как разделы на сайте) ----------
        if object_id == DZ_EXPLORE:
            dz = self.t.deezer
            secs, genres, tabs = dz.explore_data()
            if not secs:                      # сайт не ответил — публичное API
                return [
                    self.t._container(DZ_CHART_PLAYLISTS, DZ_EXPLORE, "Сегодняшние хиты", 0),
                    self.t._container(DZ_CHART_ALBUMS, DZ_EXPLORE, "Альбомы недели", 0),
                    self.t._container(DZ_GENRES, DZ_EXPLORE, "Жанры", len(dz.get_genres())),
                ]
            out = []
            for sec in secs:
                if sec.get("genres"):
                    out.append(self.t._container(DZ_GENRES, DZ_EXPLORE, "Жанры", len(genres)))
                else:
                    out.append(self.t._container(f"{DZ_XSEC_PREFIX}{sec['key']}", DZ_EXPLORE,
                                                 sec["title"], len(sec["items"])))
            for tab in tabs:                  # Originals
                out.append(self.t._container(f"{DZ_CH_PREFIX}{tab['slug']}", DZ_EXPLORE, tab["title"], 0))
            return out
        if object_id == DZ_CHART_PLAYLISTS:
            return self._paginated("playlists", 0, object_id)
        if object_id == DZ_CHART_ALBUMS:
            return self._paginated("albums", 0, object_id)
        if object_id == DZ_NEW_RELEASES:
            return self._paginated("releases", 0, object_id)

        # ---------- Жанры (вкладка «Смотреть все» → «Жанры») ----------
        if object_id == DZ_GENRES:
            chans = self.t.deezer.genres_checked() if self.t.deezer.explore_sections() else []
            if chans:
                return [self.t._container(f"{DZ_CH_PREFIX}{g['slug']}", DZ_GENRES, g["title"], g.get("count") or 0)
                        for g in chans]
            return [
                self.t._container(f"{DZ_GENRE_PREFIX}{g['id']}", DZ_GENRES, g["name"], 0)
                for g in self.t.deezer.get_genres()
            ]
        if object_id.startswith(DZ_CH_PREFIX):
            slug = object_id[len(DZ_CH_PREFIX):]
            secs = self.t.deezer.channel_sections(slug)
            if secs:
                return [self.t._container(f"{DZ_XSEC_PREFIX}{x['key']}", object_id, x["title"], len(x["items"]))
                        for x in secs]
            from ..deezer_explore import SLUG_GID
            gid = SLUG_GID.get(slug)          # запасной вариант: чарты жанра
            return self._genre_children(str(gid), object_id) if gid else []
        if object_id.startswith(DZ_XSEC_PREFIX):
            return self._xsec_children(object_id[len(DZ_XSEC_PREFIX):], object_id)
        if object_id.startswith(DZ_XP_PREFIX):
            key, _, n = object_id[len(DZ_XP_PREFIX):].rpartition(":")
            return self._xsec_page(key, self._to_int(n), object_id)
        if object_id.startswith(DZ_STL_PREFIX):
            return self._stl_children(object_id[len(DZ_STL_PREFIX):], object_id)
        if object_id.startswith(DZ_GENRE_PREFIX):
            return self._genre_children(object_id[len(DZ_GENRE_PREFIX):], object_id)
        for prefix, kind in ((DZ_GENRE_TR_PREFIX, "tracks"), (DZ_GENRE_AL_PREFIX, "albums"),
                             (DZ_GENRE_PL_PREFIX, "playlists"), (DZ_GENRE_AR_PREFIX, "artists")):
            if object_id.startswith(prefix):
                gid = self._to_int(object_id[len(prefix):])
                return self._paginated(kind, gid, object_id) if gid is not None else []

        # ---------- Страница длинного списка ----------
        if object_id.startswith(DZ_PAGE_PREFIX):
            return self._page_children(object_id)

        if object_id.startswith("deezer:pl:"):
            pl_id = object_id.split(":")[-1]
            pl_title = self._playlist_title(pl_id)
            tracks = self.t.deezer.get_tracks(pl_id)
            out = []
            track_dicts = []
            for tr in tracks:
                oid = f"deezer:tr:{tr.id}"
                url = f"{self.t.base_url}/stream/deezer/{tr.id}"
                title = f"{tr.artist} — {tr.title}" if tr.artist else tr.title
                out.append(
                    self.t._item(
                        oid,
                        object_id,
                        title,
                        url,
                        mime=self._mime(),
                        artist=tr.artist,
                        duration=tr.duration,
                        album=tr.album,
                    )
                )
                track_dicts.append({
                    "oid": oid, "title": title, "url": url,
                    "mime": self._mime(), "artist": tr.artist or "",
                    "duration": tr.duration or 0, "album": tr.album or "",
                })
            if track_dicts:
                self.t.set_current_playlist("deezer", pl_title, track_dicts)
            return out

        return []

    # ------------------------------------------------------------------
    #  Вспомогательные: чарты, пагинация, заголовки
    # ------------------------------------------------------------------

    def _playlist_title(self, pl_id: str) -> str:
        pl_title = self.t.deezer.playlist_title_cached(pl_id)   # из чартов/жанров
        if not pl_title:
            try:
                for src in (self.t.deezer.get_playlists, self.t.deezer.get_explore):
                    for pl in (src() or []):
                        if str(getattr(pl, "id", "")) == str(pl_id):
                            pl_title = (getattr(pl, "title", None) or "").strip()
                            break
                    if pl_title:
                        break
            except Exception:
                pass
        if pl_id == "0" and not pl_title:
            pl_title = "Любимые треки"
        return pl_title or f"Плейлист {pl_id}"

    # ---------- рубрики сайта (page.get) ----------

    def _entities(self, items: list, parent_id: str) -> List[str]:
        out = []
        for it in items:
            t = it["type"]
            if t == "playlist":
                out.append(self.t._container(f"deezer:pl:{it['id']}", parent_id, it["title"], it.get("count") or 0))
            elif t == "album":
                out.append(self.t._container(f"deezer:album:{it['id']}", parent_id, f"💿 {it['title']}", 0))
            elif t == "stl":
                out.append(self.t._container(f"{DZ_STL_PREFIX}{it['id']}", parent_id, it["title"], 0))
            elif t == "artist":
                out.append(self.t._container(f"deezer:artist:{it['id']}", parent_id, f"👤 {it['title']}", 0))
        return out

    def _xsec_children(self, key: str, parent_id: str) -> List[str]:
        sec = self.t.deezer.section_by_key(key)
        if not sec:
            return []
        items = self.t.deezer.section_full_items(sec)
        if len(items) <= self.PAGE_SIZE:
            return self._entities(items, parent_id)
        pages = min(12, (len(items) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        return [self.t._container(f"{DZ_XP_PREFIX}{key}:{i}", parent_id, f"Страница {i + 1}",
                                  min(self.PAGE_SIZE, len(items) - i * self.PAGE_SIZE)) for i in range(pages)]

    def _xsec_page(self, key: str, n, parent_id: str) -> List[str]:
        sec = self.t.deezer.section_by_key(key)
        if not sec or n is None or n < 0:
            return []
        items = self.t.deezer.section_full_items(sec)
        return self._entities(items[n * self.PAGE_SIZE:(n + 1) * self.PAGE_SIZE], parent_id)

    def _stl_children(self, stl_id: str, parent_id: str) -> List[str]:
        tracks = self.t.deezer.smart_tracks(stl_id)
        title = self.t.deezer.stl_titles.get(stl_id) or f"Подборка {stl_id}"
        return self._render("tracks", 0, tracks, parent_id, 0, label=title)

    @staticmethod
    def _to_int(v: str):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _genre_name(self, gid: int) -> str:
        if gid == 0:
            return "Сегодняшние хиты"
        for g in self.t.deezer.get_genres():
            if g["id"] == gid:
                return g["name"]
        return f"Жанр {gid}"

    def _genre_children(self, gid_s: str, parent_id: str) -> List[str]:
        """Внутри жанра — только непустые разделы (число элементов узнаём параллельно)."""
        gid = self._to_int(gid_s)
        if gid is None:
            return []
        kinds = (("tracks", DZ_GENRE_TR_PREFIX, "🎵 Хиты"), ("albums", DZ_GENRE_AL_PREFIX, "💿 Альбомы"),
                 ("playlists", DZ_GENRE_PL_PREFIX, "📋 Плейлисты"), ("artists", DZ_GENRE_AR_PREFIX, "👤 Артисты"))
        from concurrent.futures import ThreadPoolExecutor
        dz = self.t.deezer
        with ThreadPoolExecutor(max_workers=4) as ex:
            totals = list(ex.map(lambda k: dz.get_chart_page(k[0], gid, limit=1, index=0)[1], kinds))
        return [self.t._container(f"{prefix}{gid}", parent_id, title, total)
                for (kind, prefix, title), total in zip(kinds, totals) if total > 0]

    def _paginated(self, kind: str, gid: int, parent_id: str) -> List[str]:
        """≤ PAGE_SIZE элементов — сразу список; больше — плоский набор «Страница N» (без пустых)."""
        items, total = self.t.deezer.get_chart_page(kind, gid, limit=self.PAGE_SIZE, index=0)
        if total <= self.PAGE_SIZE:
            return self._render(kind, gid, items, parent_id, 0)
        pages = min(10, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        return [
            self.t._container(
                f"{DZ_PAGE_PREFIX}{kind}:{gid}:{i * self.PAGE_SIZE}", parent_id,
                f"Страница {i + 1}", min(self.PAGE_SIZE, total - i * self.PAGE_SIZE))
            for i in range(pages)
        ]

    def _page_children(self, object_id: str) -> List[str]:
        """deezer:page:{kind}:{genre_id}:{offset}"""
        parts = object_id[len(DZ_PAGE_PREFIX):].split(":")
        if len(parts) != 3:
            return []
        kind, gid, off = parts[0], self._to_int(parts[1]), self._to_int(parts[2])
        if gid is None or off is None or kind not in ("tracks", "albums", "playlists", "artists", "releases"):
            return []
        items, _total = self.t.deezer.get_chart_page(kind, gid, limit=self.PAGE_SIZE, index=off)
        return self._render(kind, gid, items, object_id, off)

    def _render(self, kind: str, gid: int, items: list, parent_id: str, offset: int, label: str = "") -> List[str]:
        out: List[str] = []
        if kind == "tracks":
            dicts = []
            for it in items:
                oid = f"deezer:tr:{it['id']}"
                url = f"{self.t.base_url}/stream/deezer/{it['id']}"
                title = f"{it['artist']} — {it['title']}" if it.get("artist") else it["title"]
                out.append(self.t._item(oid, parent_id, title, url, mime=self._mime(),
                                        artist=it.get("artist") or "", duration=it.get("duration") or 0,
                                        album=it.get("album") or ""))
                dicts.append({"oid": oid, "title": title, "url": url, "mime": self._mime(),
                              "artist": it.get("artist") or "", "duration": it.get("duration") or 0,
                              "album": it.get("album") or ""})
            if dicts:
                label = label or f"Хиты · {self._genre_name(gid)}"
                if offset:
                    label += f" · стр.{offset // self.PAGE_SIZE + 1}"
                self.t.set_current_playlist("deezer", label, dicts)
        elif kind in ("albums", "releases"):
            for it in items:
                title = f"{it['artist']} — {it['title']}" if it.get("artist") else it["title"]
                year = str(it.get("release_date") or "")[:4]
                if year.isdigit():
                    title = f"{title} ({year})"
                out.append(self.t._container(f"deezer:album:{it['id']}", parent_id, f"💿 {title}",
                                             it.get("nb_tracks") or 0))
        elif kind == "playlists":
            for it in items:
                nb = int(it.get("nb_tracks") or it.get("track_count") or 0)
                if nb > 0:                       # пустые плейлисты не показываем
                    out.append(self.t._container(f"deezer:pl:{it['id']}", parent_id, it["title"], nb))
        elif kind == "artists":
            for it in items:
                out.append(self.t._container(f"deezer:artist:{it['id']}", parent_id, f"👤 {it['title']}", 0))
        return out

    def _artist_contents(self, artist_id: str, parent_id: str) -> List[str]:
        out: List[str] = []
        out.append(self.t._container(
            f"deezer:artist:{artist_id}:albums",
            parent_id,
            "💿 Альбомы",
            0,
        ))
        try:
            tracks = self.t.page_artist_tracks("deezer", artist_id) or self.t.deezer.get_artist_top_tracks(artist_id, limit=50)
            track_dicts = []
            for tr in tracks:
                url = f"{self.t.base_url}/stream/deezer/{tr.id}"
                title = f"{tr.artist} — {tr.title}" if tr.artist else tr.title
                out.append(self.t._item(
                    f"deezer:tr:{tr.id}",
                    parent_id,
                    f"🎵 {title}",
                    url,
                    mime=self._mime(),
                    artist=tr.artist,
                    duration=tr.duration,
                    album=tr.album,
                ))
                track_dicts.append({
                    "oid": f"deezer:tr:{tr.id}", "title": title, "url": url,
                    "mime": self._mime(), "artist": tr.artist or "",
                    "duration": tr.duration or 0, "album": tr.album or "",
                })
            if track_dicts:   # без этого «Далее» и «Текущий плейлист» не знают список артиста
                self.t.set_current_playlist(
                    "deezer", (tracks[0].artist if tracks else "") or f"Артист {artist_id}", track_dicts)
        except Exception as e:
            log.warning("artist contents %s: %s", artist_id, e)
        return out


    def _album_contents(self, album_id: str, parent_id: str) -> List[str]:
        out: List[str] = []
        try:
            tracks = self.t.deezer.get_album_tracks(album_id)
            track_dicts = []
            for tr in tracks:
                url = f"{self.t.base_url}/stream/deezer/{tr.id}"
                title = f"{tr.artist} — {tr.title}" if tr.artist else tr.title
                out.append(self.t._item(
                    f"deezer:tr:{tr.id}",
                    parent_id,
                    title,
                    url,
                    mime=self._mime(),
                    artist=tr.artist,
                    duration=tr.duration,
                    album=tr.album,
                ))
                track_dicts.append({
                    "oid": f"deezer:tr:{tr.id}", "title": title, "url": url,
                    "mime": self._mime(), "artist": tr.artist or "",
                    "duration": tr.duration or 0, "album": tr.album or "",
                })
            if track_dicts:
                self.t.set_current_playlist(
                    "deezer", (tracks[0].album if tracks else "") or f"Альбом {album_id}", track_dicts)
        except Exception as e:
            log.warning("album contents %s: %s", album_id, e)
        return out

    # ---------- PromoDJ ----------


