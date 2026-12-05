"""Скачивание треков и альбомов со стримингов (Deezer, Яндекс.Музыка, Звук, КИОН, DriveMusic, Zaycev).

Папка сохранения задаётся в Настройки → Загрузки (config.yaml: ``download.dir``); пусто — скачивание выключено.

Раскладка (в имени файла номера трека нет — он вшивается в теги):
    <папка>/<Стриминг>/<Исполнитель> - <Трек>.flac                                  — отдельный трек
    <папка>/<Стриминг>/<Исполнитель>/<Исполнитель> - <Трек>.flac                    — то же, если включено
                                                                                       «папка для исполнителя» (по умолчанию выкл.)
    <папка>/<Стриминг>/<Исполнитель>/<Альбом>/<Исполнитель> - <Трек>.flac          — альбом целиком
    <папка>/<Стриминг>/Плейлисты/<Плейлист>/<Исполнитель> - <Трек>.flac            — играющий плейлист / каталог
    <папка>/akniga.org/<Автор>/<Книга>/<Книга>.mp3 или 01. <Глава>.mp3 …            — аудиокнига (одним файлом / по главам)

Поток берётся из тех же клиентов, что отдают музыку ресиверу (``client.open_stream``): расшифровка Deezer и
авторизация остаются на стороне клиента. Формат выбирается временной подменой ``client.quality`` на время
открытия потока; итоговое расширение определяется по тому, что реально отдал сервис (если FLAC недоступен и
сервис вернул MP3 — файл будет .mp3).

Теги и обложка (``tagger.py``): после загрузки в каждый MP3/FLAC вшиваются все доступные теги и обложка 500x500.
Если файл уже лежит в папке (в том числе со старым именем «01. Исполнитель - Трек») и тегов в нём нет — он НЕ
перекачивается: проверяется, переименовывается в новый формат, и в него только дописываются теги.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

from . import tagger

log = logging.getLogger("dlna_emu.download")

SITE_LABELS = {
    "deezer": "Deezer", "yandex": "Яндекс.Музыка", "zvuk": "Звук", "kion": "КИОН Музыка",
    "drivemusic": "DriveMusic", "zaycev": "Zaycev.net", "akniga": "akniga.org",
}

# (id формата, подпись, значение client.quality)
FORMATS: Dict[str, List[Tuple[str, str, str]]] = {
    "deezer": [("flac", "FLAC", "flac"), ("mp3_320", "MP3 320", "mp3_320"), ("mp3_128", "MP3 128", "mp3_128")],
    "yandex": [("flac", "FLAC", "flac"), ("mp3", "MP3", "mp3_320")],
    "kion": [("flac", "FLAC", "flac"), ("mp3", "MP3", "mp3_320")],
    "zvuk": [("flac", "FLAC", "flac"), ("mp3_320", "MP3 320", "mp3_320"), ("mp3_128", "MP3 128", "mp3_128")],
    "drivemusic": [("mp3", "MP3", "")],
    "zaycev": [("mp3", "MP3", "")],
    # аудиокниги: книга одним MP3 или нарезка по главам (без перекодирования, нужен ffmpeg)
    "akniga": [("book", "Одним файлом", ""), ("chapters", "По главам (ffmpeg)", "")],
}

# «ступень» качества: при нехватке запрошенного формата берётся лучший из доступных не выше запрошенного
_TIER = {"flac": 3, "mp3_320": 2, "mp3": 2, "mp3_128": 1}
TIER_LABELS = {"flac": "FLAC", "mp3_320": "MP3 320", "mp3_128": "MP3 128"}


def tiers_for(site: str) -> List[str]:
    """Ступени качества площадки: подмножество flac / mp3_320 / mp3_128 (по убыванию)."""
    got = {("mp3_320" if f == "mp3" else f) for f, _l, _q in FORMATS.get((site or "").lower(), []) if f in _TIER}
    return [t for t in ("flac", "mp3_320", "mp3_128") if t in got]


def resolve_format(site: str, tier: str) -> str:
    """Формат площадки под запрошенную ступень: нет FLAC — берём лучшее из доступного (MP3 320 → MP3 128)."""
    fm = [f for f, _l, _q in FORMATS.get((site or "").lower(), []) if f in _TIER]
    if not fm:
        return ""
    want = _TIER.get(tier, 3)
    ok = [f for f in fm if _TIER[f] <= want]
    return max(ok, key=lambda f: _TIER[f]) if ok else min(fm, key=lambda f: _TIER[f])


_MIME_EXT = {
    "audio/flac": "flac", "audio/x-flac": "flac", "audio/mpeg": "mp3", "audio/mp3": "mp3",
    "audio/mp4": "m4a", "audio/aac": "m4a", "audio/x-m4a": "m4a", "audio/ogg": "ogg", "audio/wav": "wav",
}


def formats_for(site: str, client=None) -> List[dict]:
    """Доступные форматы площадки. У akniga «по главам» скрыт, если у клиента нет ffmpeg."""
    site = (site or "").lower()
    out = [{"id": f, "label": l} for f, l, _q in FORMATS.get(site, [])]
    if site == "akniga" and client is not None and not getattr(client, "ffmpeg_ok", False):
        out = [f for f in out if f["id"] != "chapters"]
    return out


def sanitize(name: str, default: str = "_") -> str:
    """Имя файла/папки: без запрещённых символов, без точек и пробелов по краям, ограниченной длины."""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip().strip(".").strip()
    return (s[:120].rstrip(". ") or default)


def _sniff_ext(head: bytes) -> str:
    if head[:4] == b"fLaC":
        return "flac"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    if head[4:8] == b"ftyp":
        return "m4a"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"RIFF":
        return "wav"
    return ""


def _expected_len(resp) -> int:
    """Размер, который обещал сервер (Content-Length ответа); 0 — неизвестно / ответ сжат."""
    try:
        h = getattr(resp, "headers", None) or {}
        if h.get("Content-Encoding") or h.get("content-encoding"):
            return 0
        v = h.get("Content-Length") or h.get("content-length")
        return int(v) if v and int(v) > 0 else 0
    except Exception:                                       # noqa: BLE001
        return 0


def _chunks(result):
    """Нормализация результата open_stream разных клиентов → (итератор байтов, mime, закрыть(), ожидаемый размер)."""
    if not result:
        return None
    if isinstance(result, tuple) and len(result) == 4:        # Deezer: (data, mime, clen, is_resp)
        data, mime, _clen, is_resp = result
        if data is None:
            return None
        if is_resp:
            return data.iter_content(chunk_size=64 * 1024), mime, data.close, _expected_len(data)
        return iter(data), mime, (lambda: None), 0
    if isinstance(result, tuple) and len(result) == 3:
        a, b, c = result
        if hasattr(a, "iter_content"):                         # (response, mime, clen)
            return a.iter_content(chunk_size=64 * 1024), b, a.close, _expected_len(a)
        if a is None:
            return None
        if isinstance(c, bool):                                # (data, mime, is_resp)
            return ((a.iter_content(chunk_size=64 * 1024), b, a.close, _expected_len(a)) if c
                    else (iter(a), b, (lambda: None), 0))
        return iter(a), b, (lambda: None), 0
    return None


class DownloadError(Exception):
    pass


class DownloadManager:
    def __init__(self, get_dir: Callable[[], str], get_client: Callable[[str], object],
                 get_artist_folder: Callable[[], bool] = lambda: False,
                 get_threads: Callable[[], int] = lambda: 3):
        self._get_threads = get_threads
        self._clock = threading.Lock()                      # счётчики задания (байты, готово, активные)
        self._mlock = threading.Lock()                      # файл-манифест в папке
        self._get_dir = get_dir
        self._get_artist_folder = get_artist_folder
        self._get_client = get_client
        self.jobs: Dict[str, dict] = {}
        self._order: List[str] = []
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._queue: List[str] = []
        self._worker: Optional[threading.Thread] = None
        self._qlocks: Dict[str, threading.Lock] = {}

    # ---- настройки ----
    def base_dir(self) -> str:
        return (self._get_dir() or "").strip()

    def enabled(self) -> bool:
        return bool(self.base_dir())

    def threads(self) -> int:
        try:
            return max(1, min(10, int(self._get_threads())))
        except Exception:                                   # noqa: BLE001
            return 3

    # ---- очередь ----
    def enqueue(self, kind: str, site: str, ident: str, fmt: str = "", artist: str = "", title: str = "",
                album: str = "", page_url: str = "", items: Optional[list] = None) -> dict:
        site = (site or "").lower()
        if not self.enabled():
            return {"ok": False, "error": "папка для загрузок не задана (Настройки → Загрузки)"}
        if kind == "tracks":                                  # пакет из каталога: площадки задаются у каждого трека
            items = [it for it in (items or []) if it.get("site") in FORMATS and it.get("site") != "akniga"
                     and str(it.get("id") or "").strip() and self._get_client(it["site"]) is not None]
            if not items:
                return {"ok": False, "error": "среди выбранных нет треков, которые можно скачать"}
            return self._enqueue_job({"kind": "tracks", "site": site, "ident": title, "fmt": fmt, "artist": "", "title": title,
                                      "album": "", "page_url": "", "label": title or "Каталог", "items": items,
                                      "total": len(items)})
        if site not in FORMATS:
            return {"ok": False, "error": f"скачивание для «{site}» не поддерживается"}
        if kind not in ("track", "album", "album_of_track", "book", "playlist") or not str(ident or "").strip():
            return {"ok": False, "error": "не указан трек, альбом, плейлист или книга"}
        if kind == "playlist" and not items:
            return {"ok": False, "error": "в плейлисте нет треков для скачивания"}
        if (kind == "book") != (site == "akniga"):
            return {"ok": False, "error": "эта кнопка не подходит для выбранного источника"}
        if self._get_client(site) is None:
            return {"ok": False, "error": f"источник «{SITE_LABELS.get(site, site)}» недоступен"}
        job = {"kind": kind, "site": site, "ident": str(ident), "fmt": fmt, "artist": artist,
               "title": title, "album": album, "page_url": page_url, "label": title or album or str(ident)}
        if kind == "playlist":
            job["items"] = list(items or [])
        return self._enqueue_job(job)

    def _enqueue_job(self, job: dict) -> dict:
        jid = uuid.uuid4().hex[:10]
        job.update({"id": jid, "state": "queued", "done": 0, "files": [], "error": "", "created": time.time(),
                    "bytes": 0, "failed": 0, "current": "", "active": [], "skipped": 0, "redl": 0,
                    "tagged": 0, "tagfail": 0,
                    "speed": 0.0, "threads": 1})
        job.setdefault("total", 0)
        with self._cv:
            self.jobs[jid] = job
            self._order.append(jid)
            while len(self._order) > 40:
                old = self._order.pop(0)
                if self.jobs.get(old, {}).get("state") in ("done", "error"):
                    self.jobs.pop(old, None)
                else:
                    self._order.append(old)
                    break
            self._queue.append(jid)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, name="downloader", daemon=True)
                self._worker.start()
            self._cv.notify()
        return {"ok": True, "job": jid}

    def snapshot(self) -> List[dict]:
        now = time.monotonic()
        out = []
        with self._lock:
            for j in reversed(self._order):
                job = self.jobs.get(j)
                if not job:
                    continue
                with self._clock:
                    d = {k: v for k, v in job.items() if k != "items" and not k.startswith("_")}
                    d["files"] = list(job["files"])[-3:]
                    d["active"] = list(job.get("active") or [])
                    if job.get("state") != "running" or now - job.get("_st", now) > 4:
                        d["speed"] = 0.0                    # простой / завершено — скорость не показываем
                out.append(d)
        return out

    def _add_bytes(self, job: dict, n: int) -> None:
        """Счётчик байтов задания + скользящая скорость (раз в секунду, со сглаживанием)."""
        now = time.monotonic()
        with self._clock:
            job["bytes"] += n
            st = job.get("_st")
            if st is None:
                job["_st"], job["_sb"], job["speed"] = now, job["bytes"], 0.0
                return
            dt = now - st
            if dt >= 1.0:
                inst = (job["bytes"] - job["_sb"]) / dt
                job["speed"] = inst if not job.get("speed") else job["speed"] * 0.4 + inst * 0.6
                job["_st"], job["_sb"] = now, job["bytes"]

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._queue:
                    if not self._cv.wait(timeout=60):
                        if not self._queue:
                            return                          # простой — поток завершается, запустится заново
                jid = self._queue.pop(0)
                job = self.jobs.get(jid)
            if not job:
                continue
            job["state"] = "running"
            job["started"] = time.time()
            job["_st"], job["_sb"], job["speed"] = time.monotonic(), job.get("bytes", 0), 0.0
            try:
                if job["kind"] == "track":
                    self._job_track(job)
                elif job["kind"] == "book":
                    self._job_book(job)
                elif job["kind"] == "playlist":
                    self._job_playlist(job)
                elif job["kind"] == "tracks":
                    self._job_tracks(job)
                else:
                    self._job_album(job)
                job["state"] = "done"
            except DownloadError as e:
                job["state"], job["error"] = "error", str(e)
                log.warning("download %s: %s", job["label"], e)
            except Exception as e:                          # noqa: BLE001
                job["state"], job["error"] = "error", str(e) or e.__class__.__name__
                log.exception("download %s", job["label"])
            job["finished"] = time.time()

    # ---- метаданные ----
    def _meta_track(self, site: str, tid: str) -> dict:
        """artist/title/album/album_id одного трека (best effort)."""
        cl = self._get_client(site)
        out = {"artist": "", "title": "", "album": "", "album_id": ""}
        try:
            if site == "deezer":
                r = cl.session.get(f"https://api.deezer.com/track/{tid}", timeout=8).json()
                out.update(artist=(r.get("artist") or {}).get("name") or "", title=r.get("title") or "",
                           album=(r.get("album") or {}).get("title") or "",
                           album_id=str((r.get("album") or {}).get("id") or ""))
            elif site in ("yandex", "kion"):
                t = (cl._tracks_by_ids([tid]) or {}).get(str(tid))
                if t:
                    out.update(artist=t.artist, title=t.title, album=t.album, album_id=str(t.album_id or ""))
            elif site == "zvuk":
                lst = cl.get_tracks_by_ids([tid]) or []
                if lst:
                    t = lst[0]
                    out.update(artist=t.artist, title=t.title, album=t.album,
                               album_id=str(getattr(t, "release_id", "") or t.album_id or ""))
        except Exception as e:                              # noqa: BLE001
            log.debug("meta %s/%s: %s", site, tid, e)
        return out

    def _album_tracks(self, site: str, album_id: str) -> list:
        cl = self._get_client(site)
        if site == "zvuk":
            return list(cl.get_release_tracks(album_id) or [])
        if hasattr(cl, "get_album_tracks"):
            return list(cl.get_album_tracks(album_id) or [])
        raise DownloadError("у этого источника нет списка треков альбома")

    # ---- задания ----
    def _job_track(self, job: dict) -> None:
        site, tid = job["site"], job["ident"]
        artist, title = job["artist"], job["title"]
        if not (artist and title):                          # недостающее — из метаданных сервиса
            meta = self._meta_track(site, tid)
            artist = artist or meta["artist"] or "Unknown Artist"
            title = title or meta["title"] or str(tid)
        job["total"] = 1
        d = os.path.join(self.base_dir(), sanitize(SITE_LABELS.get(site, site)))
        if self._get_artist_folder():                       # опция «создавать папку исполнителя» (по умолчанию выкл.)
            d = os.path.join(d, sanitize(artist, "Unknown Artist"))
        stem = f"{sanitize(artist)} - {sanitize(title)}"
        path = self._fetch(job, d, stem, site, tid, job["fmt"], job["page_url"],
                           hints={"artist": artist, "title": title})
        job["files"].append(path)
        job["done"] = 1

    def _job_album(self, job: dict) -> None:
        site, aid = job["site"], job["ident"]
        if job["kind"] == "album_of_track":
            aid = self._meta_track(site, job["ident"]).get("album_id")
            if not aid:
                raise DownloadError("не удалось определить альбом этого трека")
        tracks = self._album_tracks(site, str(aid))
        if not tracks:
            raise DownloadError("в альбоме нет треков")
        first = tracks[0]
        artist = job["artist"] or getattr(first, "artist", "") or "Unknown Artist"
        album = job["album"] or getattr(first, "album", "") or f"Album {aid}"
        job["label"] = f"{artist} — {album}"
        job["total"] = len(tracks)
        d = os.path.join(self.base_dir(), sanitize(SITE_LABELS.get(site, site)), sanitize(artist, "Unknown Artist"),
                         sanitize(album, "Album"))
        failed = 0
        used: set = set()
        for n, tr in enumerate(tracks, 1):
            t_artist = (getattr(tr, "artist", "") or artist).strip()
            t_title = (getattr(tr, "title", "") or str(tr.id)).strip()
            stem = self._uniq(used, f"{sanitize(t_artist)} - {sanitize(t_title)}")
            hints = {"artist": t_artist, "title": t_title, "album": album, "albumartist": job["artist"] or "",
                     "track": n, "tracktotal": len(tracks)}
            try:
                job["files"].append(self._fetch(job, d, stem, site, str(tr.id), job["fmt"],
                                                getattr(tr, "page_url", "") or "", hints=hints,
                                                alts=[sanitize(t_title)]))
            except DownloadError as e:
                failed += 1
                log.warning("album track %s: %s", tr.id, e)
            job["done"] = n
        if failed and failed == len(tracks):
            raise DownloadError("ни один трек альбома не скачался")
        if failed:
            job["error"] = f"не скачано треков: {failed}"

    def _job_playlist(self, job: dict) -> None:
        """Играющий плейлист: items = [{id, artist, title, page_url}] (собраны веб-панелью из списка ресивера)."""
        site = job["site"]
        items = job.get("items") or []
        name = (job["title"] or job["ident"] or "Плейлист").strip()
        job["label"] = name
        job["total"] = len(items)
        d = os.path.join(self.base_dir(), sanitize(SITE_LABELS.get(site, site)), "Плейлисты", sanitize(name, "Плейлист"))
        failed = 0
        used: set = set()
        for n, it in enumerate(items, 1):
            artist, title = (it.get("artist") or "").strip(), (it.get("title") or "").strip()
            tid = str(it.get("id") or "")
            if not (artist and title):
                meta = self._meta_track(site, tid)
                artist, title = artist or meta["artist"], title or meta["title"]
            stem = self._uniq(used, (f"{sanitize(artist)} - " if artist else "") + sanitize(title or tid))
            try:
                job["files"].append(self._fetch(job, d, stem, site, tid, job["fmt"], it.get("page_url") or "",
                                                hints={"artist": artist, "title": title}))
            except DownloadError as e:
                failed += 1
                log.warning("playlist track %s: %s", tid, e)
            job["done"] = n
        if failed and failed == len(items):
            raise DownloadError("ни один трек плейлиста не скачался")
        if failed:
            job["error"] = f"не скачано треков: {failed}"

    # ---- манифест: размеры полностью скачанных файлов (по нему отличаем целые файлы от оборванных) ----
    _MAN = ".dlna_emu_dl.json"

    def _man_load(self, directory: str) -> dict:
        try:
            with open(os.path.join(directory, self._MAN), "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _man_write(self, directory: str, d: dict) -> None:
        """Запись манифеста (вызывать под self._mlock)."""
        tmp = os.path.join(directory, self._MAN + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(directory, self._MAN))
        except OSError as e:
            log.debug("манифест %s: %s", directory, e)

    def _man_set(self, directory: str, name: str, size: int) -> None:
        with self._mlock:
            d = self._man_load(directory)
            d[name] = int(size)
            self._man_write(directory, d)

    def _verify(self, path: str, man: dict) -> bool:
        """Файл цел: есть, не пустой, с правильным заголовком аудио и (если известен) тем же размером, что при загрузке.
        Размер мог измениться из-за вшитых тегов — файл с нашим маркером (дописан целиком) считаем целым."""
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                head = f.read(12)
        except OSError:
            return False
        if size < 1024 or not _sniff_ext(head):
            return False
        rec = man.get(os.path.basename(path))
        if rec is None or size == rec:
            return True
        return tagger.has_marker(path)             # маркер любой версии: файл дописан целиком нашей программой

    _AUDIO_EXT = ("flac", "mp3", "m4a", "ogg", "wav")
    _NUM_PREFIX = re.compile(r"^\d{1,4}\.\s+(.*)$")

    @staticmethod
    def _uniq(used: set, stem: str) -> str:
        """Два трека с одинаковым «Исполнитель - Название» в одном задании не должны затирать друг друга."""
        base, n, key = stem, 1, stem.casefold()
        while key in used:
            n += 1
            stem = f"{base} ({n})"
            key = stem.casefold()
        used.add(key)
        return stem

    def _legacy_names(self, directory: str, stems: List[str]) -> List[str]:
        """Файлы старого формата «01. <stem>.ext» (номер трека в имени), у которых после номера — один из stems."""
        want = {x.casefold() for x in stems if x}
        out = []
        try:
            names = os.listdir(directory)
        except OSError:
            return out
        for name in names:
            base, dot, ext = name.rpartition(".")
            if not dot or ext.lower() not in self._AUDIO_EXT:
                continue
            m = self._NUM_PREFIX.match(base)
            if m and m.group(1).strip().casefold() in want:
                out.append(name)
        return sorted(out)

    def _existing(self, directory: str, stem: str, man: dict, alts: Tuple[str, ...] = ()) -> Tuple[str, bool]:
        """(путь целого файла или "", найден ли повреждённый и удалён). Оборванные файлы удаляются — их скачают заново.
        Файл со старым именем «01. …» признаётся тем же треком и переименовывается в новый формат (без номера)."""
        broken = False
        found = ""
        for ext in self._AUDIO_EXT:
            p = os.path.join(directory, f"{stem}.{ext}")
            if not os.path.isfile(p):
                continue
            if not found and self._verify(p, man):
                found = p
            else:
                broken = True
                self._rm(p)
        for name in self._legacy_names(directory, [stem, *alts]):
            old = os.path.join(directory, name)
            if not os.path.isfile(old):
                continue
            ext = name.rpartition(".")[2].lower()
            if found or not self._verify(old, man):
                if not found:
                    broken = True
                    self._rm(old)
                continue                                    # новое имя уже есть — старый дубль не трогаем
            new = os.path.join(directory, f"{stem}.{ext}")
            try:
                os.replace(old, new)
            except OSError as e:
                log.warning("не удалось переименовать %s: %s", old, e)
                found = old
                continue
            rec = man.get(name)
            with self._mlock:
                m2 = self._man_load(directory)
                m2.pop(name, None)
                m2[os.path.basename(new)] = int(rec) if rec is not None else os.path.getsize(new)
                self._man_write(directory, m2)
            man.pop(name, None)
            man[os.path.basename(new)] = m2[os.path.basename(new)]
            log.info("переименован (без номера): %s → %s", name, os.path.basename(new))
            found = new
        return found, broken

    def _clean_parts(self, directory: str) -> int:
        """Хвосты прерванных загрузок (.*.part) — удаляем: очередь одна, активных заданий в папке нет."""
        n = 0
        try:
            for name in os.listdir(directory):
                if name.startswith(".") and name.endswith(".part"):
                    self._rm(os.path.join(directory, name))
                    n += 1
        except OSError:
            pass
        return n

    def _job_tracks(self, job: dict) -> None:
        """Выбранные галочками треки каталога: items = [{site, id, artist, title, page_url, n}].
        Качество — ступень (flac / mp3_320 / mp3_128): на каждой площадке берётся лучший доступный формат не выше
        выбранного. Качает несколько треков одновременно (Настройки → Загрузки → потоков). Перед загрузкой каждый
        уже лежащий файл проверяется (в ``_fetch``): целые не перекачиваются (им только дописываются теги),
        оборванные удаляются и качаются заново; ошибки сети — до 3 попыток. Имя: «Исполнитель - Трек» (без номера)."""
        items = job.get("items") or []
        sites = {it["site"] for it in items}
        name = (job["title"] or "Каталог").strip()
        job["total"] = len(items)
        if len(sites) == 1:
            site0 = next(iter(sites))
            d = os.path.join(self.base_dir(), sanitize(SITE_LABELS.get(site0, site0)), "Плейлисты", sanitize(name, "Каталог"))
        else:
            d = os.path.join(self.base_dir(), "Каталоги", sanitize(name, "Каталог"))
        os.makedirs(d, exist_ok=True)
        stale = self._clean_parts(d)
        if stale:
            job["redl"] += stale                            # недокачанные хвосты прошлых запусков
        workers = min(self.threads(), max(1, len(items)))
        job["threads"] = workers
        used: set = set()
        ulock = threading.Lock()

        def work(k: int, it: dict) -> None:
            site, tid = it["site"], str(it["id"])
            artist, title = (it.get("artist") or "").strip(), (it.get("title") or "").strip()
            label = f"{artist} — {title}" if artist and title else (title or tid)
            with self._clock:
                job["active"].append(label)
            try:
                if not (artist and title):
                    meta = self._meta_track(site, tid)
                    artist, title = artist or meta["artist"], title or meta["title"]
                with ulock:
                    stem = self._uniq(used, (f"{sanitize(artist)} - " if artist else "") + sanitize(title or tid))
                fmt = resolve_format(site, job["fmt"])
                last: Optional[Exception] = None
                for attempt in range(1, 4):
                    try:
                        path = self._fetch(job, d, stem, site, tid, fmt, it.get("page_url") or "",
                                           hints={"artist": artist, "title": title})
                        with self._clock:
                            job["files"].append(path)
                        return
                    except Exception as e:                  # noqa: BLE001
                        last = e
                        log.warning("catalog track %s/%s (попытка %d): %s", site, tid, attempt, e)
                        if attempt < 3:
                            time.sleep(2 * attempt)
                with self._clock:
                    job["failed"] += 1
                log.warning("catalog track %s/%s не скачан: %s", site, tid, last)
            finally:
                with self._clock:
                    job["done"] += 1
                    try:
                        job["active"].remove(label)
                    except ValueError:
                        pass

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dl") as ex:
            futs = [ex.submit(work, k, it) for k, it in enumerate(items, 1)]
            for f in futs:
                try:
                    f.result()
                except Exception:                           # noqa: BLE001
                    log.exception("download worker")
        job["active"] = []
        job["speed"] = 0.0
        if job["failed"] and job["failed"] == len(items):
            raise DownloadError("ни один трек не скачался")
        if job["failed"]:
            job["error"] = f"не скачано треков: {job['failed']}"

    # ---- аудиокниги (akniga.org) ----
    def _job_book(self, job: dict) -> None:
        cl = self._get_client("akniga")
        ident = str(job["ident"]).split(":")[0].strip()        # «bid:индекс главы» (страница «Сейчас играет») → bid
        book = None
        try:
            book = cl.book_by_bid(ident) if ident.isdigit() else cl.get_book(ident)
        except Exception as e:                              # noqa: BLE001
            log.debug("akniga meta %s: %s", ident, e)
        if book is None or not getattr(book, "mp3", ""):
            raise DownloadError("не удалось получить ссылку на книгу (закрыта по подписке или недоступна)")
        chapters = job["fmt"] == "chapters"
        ff = getattr(cl, "_ffmpeg", "") or shutil.which("ffmpeg") or ""
        if chapters and not (ff and os.path.isfile(ff)):
            raise DownloadError("для нарезки по главам нужен ffmpeg (путь задаётся в настройках akniga.org)")
        author = (book.author or "").strip() or "Unknown Author"
        title = (book.title or job["title"] or f"Book {ident}").strip()
        job["label"] = f"{author} — {title}"
        d = os.path.join(self.base_dir(), sanitize(SITE_LABELS["akniga"]), sanitize(author, "Unknown Author"),
                         sanitize(title, "Book"))
        os.makedirs(d, exist_ok=True)
        chs = [c for c in (book.chapters or [])] if chapters else []
        job["total"] = max(1, len(chs)) if chapters else 1
        whole = os.path.join(d, f"{sanitize(title, 'Book')}.mp3")
        if not chapters:
            if os.path.exists(whole):
                job["files"].append(whole); job["done"] = 1
                return
            self._akniga_download(cl, job, ident, whole)
            job["files"].append(whole); job["done"] = 1
            return
        if not chs:                                         # глав нет — отдаём целиком
            self._akniga_download(cl, job, ident, whole)
            job["files"].append(whole); job["done"] = 1
            return
        tmp = os.path.join(d, f".{job['id']}.book.part")
        try:
            self._akniga_download(cl, job, ident, tmp)
            width = max(2, len(str(len(chs))))
            for n, ch in enumerate(chs, 1):
                name = sanitize(getattr(ch, "title", "") or f"Глава {n}")
                out = os.path.join(d, f"{n:0{width}d}. {name}.mp3")
                if os.path.exists(out):
                    job["files"].append(out); job["done"] = n
                    continue
                cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
                if ch.start > 0:
                    cmd += ["-ss", f"{ch.start:.3f}"]
                cmd += ["-i", tmp]
                if ch.end > ch.start:
                    cmd += ["-t", f"{ch.end - ch.start:.3f}"]
                cmd += ["-vn", "-c:a", "copy", "-map_metadata", "-1",
                        "-metadata", f"title={getattr(ch, 'title', '') or name}", "-metadata", f"album={title}",
                        "-metadata", f"artist={author}", "-metadata", f"track={n}",
                        "-f", "mp3", out + ".part"]
                try:
                    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, timeout=600)
                except Exception as e:                      # noqa: BLE001
                    self._rm(out + ".part")
                    raise DownloadError(f"ffmpeg: {e}") from e
                if r.returncode != 0 or not os.path.exists(out + ".part") or os.path.getsize(out + ".part") < 512:
                    self._rm(out + ".part")
                    raise DownloadError("ffmpeg не смог вырезать главу: " + (r.stderr or b"").decode("utf-8", "replace")[-200:])
                os.replace(out + ".part", out)
                job["files"].append(out); job["done"] = n
        finally:
            self._rm(tmp)

    def _akniga_download(self, cl, job: dict, bid: str, dest: str) -> None:
        r = cl.open_mp3(bid)
        if r is None:
            raise DownloadError("источник не отдал файл книги")
        tmp = dest + ".part" if not dest.endswith(".part") else dest
        try:
            with open(tmp, "wb") as f:
                for ch in r.iter_content(chunk_size=256 * 1024):
                    if ch:
                        f.write(ch)
                        self._add_bytes(job, len(ch))
        except Exception as e:                              # noqa: BLE001
            self._rm(tmp)
            raise DownloadError(f"обрыв загрузки: {e}") from e
        finally:
            try:
                r.close()
            except Exception:                               # noqa: BLE001
                pass
        if os.path.getsize(tmp) < 1024:
            self._rm(tmp)
            raise DownloadError("получен пустой файл")
        if tmp != dest:
            os.replace(tmp, dest)

    # ---- скачивание файла ----
    def _tag(self, job: dict, path: str, site: str, tid: str, hints: Optional[dict]) -> None:
        """Вшивает теги и обложку 500x500 (если ещё не вшиты). Сбой тегов не считается сбоем загрузки."""
        try:
            if tagger.is_tagged(path):
                return                                      # теги текущей версии уже вшиты
            old_ver = tagger.marker_version(path)           # '' — тегов нет; иначе — обновляем теги без перекачки
            hints = dict(hints or {})
            if job.get("kind") == "track" and job.get("page_url") and not hints.get("page_url"):
                hints["page_url"] = job["page_url"]          # страница трека → тег SOURCE
            meta, cover = tagger.collect(site, tid, self._get_client(site), hints)
            if not meta.get("title") and not meta.get("artist"):
                with self._clock:
                    job["tagfail"] += 1
                log.warning("теги %s: нет данных о треке", os.path.basename(path))
                return
            if tagger.write_tags(path, meta, cover):
                self._man_set(os.path.dirname(path), os.path.basename(path), os.path.getsize(path))
                with self._clock:
                    job["tagged"] += 1
                log.info("теги %s%s: %s", "обновлены (были v%s)" % old_ver if old_ver else "вшиты",
                         "" if cover else ", без обложки", os.path.basename(path))
        except Exception as e:                              # noqa: BLE001
            with self._clock:
                job["tagfail"] += 1
            log.warning("теги %s: %s", os.path.basename(path), e)

    def _fetch(self, job: dict, directory: str, stem: str, site: str, tid: str, fmt: str, page_url: str = "",
               hints: Optional[dict] = None, alts: Optional[list] = None) -> str:
        """Файл есть и цел — не качаем, только дописываем теги; иначе скачиваем и тегируем."""
        os.makedirs(directory, exist_ok=True)
        have, broken = self._existing(directory, stem, self._man_load(directory), tuple(alts or ()))
        if have:
            with self._clock:
                job["skipped"] += 1
            self._tag(job, have, site, tid, hints)
            return have
        if broken:
            with self._clock:
                job["redl"] += 1                            # файл был, но оборван — качаем заново
        path = self._download_file(job, directory, stem, site, tid, fmt, page_url)
        self._tag(job, path, site, tid, hints)
        return path

    def _download_file(self, job: dict, directory: str, stem: str, site: str, tid: str, fmt: str,
                       page_url: str = "") -> str:
        cl = self._get_client(site)
        want = next((q for f, _l, q in FORMATS.get(site, []) if f == fmt), None)
        with self._mlock:
            lock = self._qlocks.setdefault(site, threading.Lock())
        with lock:                                           # подмена quality — только на время открытия потока
            old = getattr(cl, "quality", None)
            try:
                if want and hasattr(cl, "quality"):
                    cl.quality = want
                if site == "drivemusic" and page_url and hasattr(cl, "register_track"):
                    cl.register_track(tid, page_url)
                result = cl.open_stream(tid)
            finally:
                if want and hasattr(cl, "quality"):
                    cl.quality = old
        norm = _chunks(result)
        if norm is None:
            raise DownloadError("сервис не отдал поток (нет доступа или трек недоступен)")
        it, mime, close, expected = norm
        os.makedirs(directory, exist_ok=True)
        tmp = os.path.join(directory, "." + sanitize(stem)[:60] + f".{job['id']}.part")
        ext = _MIME_EXT.get((mime or "").split(";")[0].strip().lower(), "")
        head = b""
        written = 0
        try:
            with open(tmp, "wb") as f:
                for ch in it:
                    if not ch:
                        continue
                    written += len(ch)
                    if len(head) < 12:
                        head += ch[: 12 - len(head)]
                    f.write(ch)
                    self._add_bytes(job, len(ch))
        except Exception as e:                               # noqa: BLE001
            self._rm(tmp)
            raise DownloadError(f"обрыв загрузки: {e}") from e
        finally:
            try:
                close()
            except Exception:                                # noqa: BLE001
                pass
        if os.path.getsize(tmp) < 1024:
            self._rm(tmp)
            raise DownloadError("получен пустой файл")
        if expected and written < expected:                  # поток закончился раньше, чем обещал сервер
            self._rm(tmp)
            raise DownloadError(f"поток оборван: получено {written} из {expected} байт")
        ext = _sniff_ext(head) or ext or "mp3"
        final = os.path.join(directory, f"{stem}.{ext}")
        if os.path.exists(final):                            # уже скачано ранее — не затираем
            self._rm(tmp)
            return final
        os.replace(tmp, final)
        self._man_set(directory, os.path.basename(final), os.path.getsize(final))
        log.info("скачано: %s", final)
        return final

    @staticmethod
    def _rm(p: str) -> None:
        try:
            os.remove(p)
        except OSError:
            pass
