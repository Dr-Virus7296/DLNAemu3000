"""Провайдер radio — ветка ContentDirectory."""
from __future__ import annotations

import logging
from typing import List

from .base import ServiceProvider
from ..content_ids import *  # noqa: F401,F403

log = logging.getLogger("dlna_emu.content.radio")


VT_FOLDERS = {"Format": "Жанры", "Location": "Страны", "Language": "Языки"}


class RadioProvider(ServiceProvider):
    root_id = "radio"

    def handles(self, object_id: str) -> bool:
        return object_id == "radio" or object_id.startswith("radio:")

    def children(self, object_id: str) -> List[str]:
        if object_id == RADIO:
            # Radio → [⭐ Ваше популярное радио] · 📻 vTuner (недавние + каталог) · ⭐ Избранное (M3U-плейлисты)
            items = []
            if self.t.radio.popular_active():
                items.append(self.t._container(
                    RADIO_POPULAR, RADIO, "⭐ Ваше популярное радио",
                    len(self.t.radio.popular_stations()),
                ))
            items.append(self.t._container(RADIO_VT, RADIO, "📻 vTuner", self._vt_root_count()))
            items.append(self.t._container(RADIO_FAV, RADIO, "⭐ Избранное", len(self.t.radio.list_playlists())))
            return items
        if object_id == RADIO_FAV:
            return [self.t._container(f"radio:{pl.id}", RADIO_FAV, pl.title, len(pl.stations))
                    for pl in self.t.radio.list_playlists()]
        if object_id == RADIO_VT or object_id.startswith(RADIO_VT + ":"):
            return self._vt_children(object_id)
        if object_id == RADIO_POPULAR:
            out = []
            for rank, (pid, i, st) in enumerate(self.t.radio.popular_stations(), 1):
                # тот же oid и /stream/radio/<pid>/<i>, что и в плейлисте: проксирование,
                # обложки и учёт прослушивания работают без отдельной логики
                url = f"{self.t.base_url}/stream/radio/{pid}/{i}"
                out.append(self.t._item(f"radio:{pid}:{i}", object_id, f"{rank}. {st.name}", url))
            return out
        if object_id.startswith("radio:"):
            parts = object_id.split(":")
            if len(parts) == 2:
                pl = self.t.radio.get_playlist(parts[1])
                if not pl:
                    return []
                out = []
                for i, st in enumerate(pl.stations):
                    oid = f"radio:{parts[1]}:{i}"
                    url = f"{self.t.base_url}/stream/radio/{parts[1]}/{i}"
                    title = f"{i + 1}. {st.name}"
                    out.append(self.t._item(oid, object_id, title, url))
                return out


        return []

    # ---------- каталог vTuner: Жанры/Страны/Языки → категория → станции ----------

    def _vt_children(self, object_id: str) -> List[str]:
        """Radio → vTuner: «Недавние» + Жанры/Страны/Языки. Глубже — дерево сайта (группы, категории, «Страница N»)."""
        from .. import vtuner_client as vtc
        from urllib.parse import quote
        parts = object_id.split(":")          # radio : __vt__ : <Format|Location|Language> [: токены g/c/p…]
        try:
            if len(parts) == 2:
                out = []
                rec = self.t.radio.vtuner_playlist()            # «🔎 Недавние» — первой (пока пусто — папки нет)
                if rec is not None:
                    out.append(self.t._container(f"radio:{rec.id}", object_id, rec.title, len(rec.stations)))
                out += [self.t._container(f"{RADIO_VT}:{key}", object_id, title, 0)
                        for key, title in VT_FOLDERS.items()]
                return out
            bt = parts[2]
            if bt not in VT_FOLDERS:
                return []
            folders, stations = vtc.browse(vtc.shared(), bt, parts[3:])
            out = [self.t._container(f"{RADIO_VT}:{bt}:" + ":".join(f["tok"]), object_id, f["title"], f["count"])
                   for f in folders]
            for st in stations:
                title = f"{st.name} · {st.bitrate}k" if st.bitrate else st.name
                url = f"{self.t.base_url}/stream/vt/{st.id}/{st.k}?n={quote(st.name, safe='')}"
                out.append(self.t._item(f"{RADIO_VT}:st:{st.id}", object_id, title, url))
            return out
        except Exception as e:                  # noqa: BLE001 — сайт недоступен: пустая папка, а не ошибка ресиверу
            log.warning("radio vtuner browse %s: %s", object_id, e)
            return []

    def _vt_root_count(self) -> int:
        return len(VT_FOLDERS) + (1 if self.t.radio.vtuner_playlist() is not None else 0)

    def _radio_count(self) -> int:
        return 2 + (1 if self.t.radio.popular_active() else 0)      # vTuner + Избранное (+ популярное)
