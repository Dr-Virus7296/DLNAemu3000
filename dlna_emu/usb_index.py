"""База треков USB-накопителя и подмена потока стриминга файлом с USB.

Зачем: трек из Deezer / Яндекс.Музыки / Звука / КИОН / DriveMusic / Zaycev уже лежит на накопителе — тогда ресиверу
вместо потока площадки отдаётся файл с USB. Ресивер при этом ничего не замечает: он по-прежнему «играет стриминг»
(тот же URL /stream/<площадка>/<id>), а подмена происходит внутри эмулятора. Нет совпадения — играет площадка.

База
----
* Папки задаются в Настройки → «Синхронизация с USB» (пусто — корни USB из раздела «Файлы»).
* Для каждой папки хранится сигнатура: число файлов, сумма их размеров в байтах и контрольная сумма имён. Обход
  начинается с корней; у папки смотрится время изменения (дёшево), и только у изменившихся считается сигнатура и
  читаются теги новых файлов. Так видно, в какую именно папку добавился трек, и сканировать всё целиком не нужно.
  Раз в N проверок делается полная сверка сигнатур по всем папкам (ловит замену файла на месте с тем же временем).
* Теги читаются из MP3 / FLAC / M4A. Нет тегов — берётся имя файла «Исполнитель - Трек»; если в имени исполнителя нет —
  им могут быть только названия родительских папок (Исполнитель/Альбом/Трек). Совпадение одного лишь названия при
  другом исполнителе трекам не засчитывается никогда.

Предзагрузка
------------
Когда ресивер запрашивает трек, в фоне определяется, что стоит в очереди следом, и для этих треков заранее ищется файл
на USB — к моменту, когда ресивер возьмёт следующий URL, ответ уже готов.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import zlib
from collections import OrderedDict
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from . import tagger
from .trackmatch import Key, artists_match, make_key, norm, parse_title, split_artists, split_filename

log = logging.getLogger("dlna_emu.usb")

AUDIO_EXT = (".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".wma", ".aiff", ".ape", ".wv", ".mpc")
_TAGGED_EXT = (".mp3", ".flac", ".m4a")
_SKIP_DIRS = {"$recycle.bin", "system volume information", "lost+found", "@eadir", "recycler", ".trashes"}
_EXT_RANK = {".flac": 0, ".m4a": 1, ".mp3": 2}
STREAM_SITES = ("deezer", "yandex", "zvuk", "kion", "drivemusic", "zaycev", "promodj")

DEFAULTS = {"enabled": False, "dirs": "", "interval_min": 15, "deep_every": 6, "prefetch": 3}


def _sig(files: List[Tuple[str, int]]) -> List[int]:
    h = zlib.crc32("\n".join(f"{n}:{s}" for n, s in sorted(files)).encode("utf-8", "replace"))
    return [len(files), sum(s for _n, s in files), h]


def _bare_title(artist: str, title: str) -> str:
    """В списках треков название хранится как «Исполнитель — Трек»; для поиска файла нужен только «Трек»."""
    a, t = (artist or "").strip(), (title or "").strip()
    for sep in (" — ", " – ", " - "):
        if a and t.lower().startswith(a.lower() + sep):
            return t[len(a) + len(sep):].strip() or t
    # исполнителей несколько («A, B — Трек»), а в поле artist — тоже список: режем по первому « — »
    if " — " in t and a:
        head, _, tail = t.partition(" — ")
        if tail.strip() and head.strip().lower() == a.lower():
            return tail.strip()
    return t


class UsbIndex:
    def __init__(self, get_cfg: Callable[[], dict], get_roots: Callable[[], List[str]], state_path: str,
                 get_tree: Callable[[], object], get_client: Callable[[str], object]):
        self._get_cfg, self._get_roots, self._state_path = get_cfg, get_roots, state_path
        self._get_tree, self._get_client = get_tree, get_client
        self._lock = threading.RLock()
        self._files: Dict[str, dict] = {}
        self._dirs: Dict[str, dict] = {}
        self._by_dir: Dict[str, set] = {}
        self._buckets: Dict[Tuple[str, FrozenSet[str]], List[str]] = {}
        self.version = 0
        self._mcache: "OrderedDict[Tuple[str, str], Tuple[int, Optional[str], float]]" = OrderedDict()
        self._meta_cache: "OrderedDict[Tuple[str, str], Tuple[str, str, str]]" = OrderedDict()
        self._inflight: set = set()
        self._hay_key: Optional[tuple] = None
        self._hay: List[Tuple[str, str, str]] = []
        self._wake = threading.Event()
        self._deep_next = False
        self._thread: Optional[threading.Thread] = None
        self.st = {"scanning": False, "last": 0.0, "took": 0.0, "changed": [], "added": 0, "removed": 0,
                   "deep": False, "error": "", "cycles": 0}
        self._load()

    # ------------------------------------------------------------ настройки
    def cfg(self) -> dict:
        c = dict(DEFAULTS)
        try:
            c.update({k: v for k, v in (self._get_cfg() or {}).items() if v is not None})
        except Exception:                                   # noqa: BLE001
            pass
        return c

    def enabled(self) -> bool:
        return self._cfg_on() and bool(self._files)

    def roots(self) -> List[str]:
        d = self.cfg()["dirs"]
        if isinstance(d, str):
            d = [x.strip() for x in d.replace(",", "\n").splitlines()]
        out = [os.path.normpath(os.path.expanduser(x)) for x in (d or []) if x and str(x).strip()]
        if not out:
            out = [os.path.normpath(r) for r in (self._get_roots() or []) if r]
        seen, res = set(), []
        for r in out:
            if r not in seen:
                seen.add(r)
                res.append(r)
        return res

    # ------------------------------------------------------------ хранение
    def _load(self) -> None:
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if d.get("v") == 1:
                self._files, self._dirs = d.get("files") or {}, d.get("dirs") or {}
                files, self._files = self._files, {}
                for p, rec in files.items():
                    self._add_file(p, rec)
                self.st["last"] = float(d.get("last") or 0)
                log.info("usb: база загружена, треков: %d", len(self._files))
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        tmp = self._state_path + ".tmp"
        try:
            with self._lock:
                data = {"v": 1, "last": self.st["last"], "files": self._files, "dirs": self._dirs}
                raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(raw)
            os.replace(tmp, self._state_path)
        except OSError as e:
            log.warning("usb: не удалось сохранить базу: %s", e)

    def _add_file(self, path: str, rec: dict) -> None:
        with self._lock:
            self._files[path] = rec
            self._by_dir.setdefault(os.path.dirname(path), set()).add(path)
            self._bucket_add(path, rec)

    def _del_file(self, path: str) -> None:
        with self._lock:
            rec = self._files.pop(path, None)
            if rec is None:
                return
            self._bucket_del(path, rec)
            d = os.path.dirname(path)
            s_ = self._by_dir.get(d)
            if s_:
                s_.discard(path)
                if not s_:
                    self._by_dir.pop(d, None)

    def _bucket_add(self, path: str, rec: dict) -> None:
        self._buckets.setdefault((rec["co"], frozenset(rec["q"])), []).append(path)

    def _bucket_del(self, path: str, rec: dict) -> None:
        k = (rec["co"], frozenset(rec["q"]))
        lst = self._buckets.get(k)
        if lst and path in lst:
            lst.remove(path)
            if not lst:
                self._buckets.pop(k, None)

    # ------------------------------------------------------------ запись о файле
    def _make_rec(self, path: str, size: int, root: str) -> Optional[dict]:
        ext = os.path.splitext(path)[1].lower()
        tags = tagger.read_tags(path) if ext in _TAGGED_EXT else {}
        t_title, t_art = (tags.get("title") or "").strip(), (tags.get("artist") or "").strip()
        t_aart = (tags.get("albumartist") or "").strip()
        if not t_art and t_aart and norm(t_aart) not in ("variousartists", "various", "va", "сборник"):
            t_art = t_aart
        name = os.path.basename(path)
        n_art, n_title = split_filename(name)
        arts: set = set()
        any_of = False
        src = "tag"
        title = t_title
        if t_title and t_art:
            arts = split_artists(t_art)
        else:
            src = "name"
            if n_art and n_title and (not t_title or parse_title(n_title)[0] == parse_title(t_title)[0]):
                title = t_title or n_title                  # теги неполные, а в имени есть «Исполнитель - Трек»
                arts = split_artists(n_art)
                if t_art:
                    arts |= split_artists(t_art)
            elif t_title and not t_art:
                title = t_title
            else:
                title = n_title or t_title
            if not arts and t_art:
                arts = split_artists(t_art)
            if not arts:                                    # исполнителя нигде нет — только имена папок, и совпасть должна одна из них
                src = "folder"
                any_of = True
                parent = os.path.dirname(path)
                for d in (parent, os.path.dirname(parent)):
                    base = os.path.basename(d)
                    if d and os.path.normpath(d) != os.path.normpath(root) and base:
                        arts |= split_artists(base)
        if not title:
            return None
        core, quals, extra = parse_title(title)
        if len(core) < 2 or not arts:
            return None
        arts = set(arts) | ({x for x in extra} if not any_of else set())
        return {"s": size, "ar": sorted(arts), "co": core, "q": sorted(quals), "any": any_of, "src": src,
                "a": t_art or n_art, "t": title, "al": tags.get("album") or ""}

    # ------------------------------------------------------------ сканирование
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="usb-index", daemon=True)
        self._thread.start()

    def kick(self, deep: bool = False) -> None:
        """Запустить проверку сейчас (кнопка в настройках / сохранение настроек)."""
        self._deep_next = self._deep_next or deep
        self._wake.set()

    def _cfg_on(self) -> bool:
        v = self.cfg()["enabled"]
        return (v.lower() in ("1", "true", "yes", "on")) if isinstance(v, str) else bool(v)

    def _loop(self) -> None:
        time.sleep(15)                                      # дать серверу запуститься
        while True:
            try:
                if self._cfg_on():
                    every = max(1, int(self.cfg().get("deep_every") or 6))
                    deep = self._deep_next or (self.st["cycles"] > 0 and self.st["cycles"] % every == 0)
                    self._deep_next = False
                    self.scan(deep=deep)
            except Exception as e:                          # noqa: BLE001
                self.st["error"] = str(e)
                log.exception("usb scan")
            try:
                wait = max(60, int(float(self.cfg().get("interval_min") or 15) * 60))
            except (TypeError, ValueError):
                wait = 900
            self._wake.wait(timeout=wait)
            self._wake.clear()

    def scan(self, deep: bool = False) -> None:
        t0 = time.time()
        self.st.update(scanning=True, deep=deep, error="")
        changed: List[str] = []
        added = removed = 0
        seen_dirs: set = set()
        roots = [r for r in self.roots() if os.path.isdir(r)]
        try:
            for root in roots:
                stack = [root]
                while stack:
                    d = stack.pop()
                    seen_dirs.add(d)
                    try:
                        mt = os.stat(d).st_mtime_ns
                    except OSError:
                        continue
                    drec = self._dirs.get(d)
                    if drec and not deep and drec.get("mt") == mt:
                        stack.extend(os.path.join(d, x) for x in drec.get("sub") or [])
                        continue
                    files: List[Tuple[str, int]] = []
                    subs: List[str] = []
                    try:
                        with os.scandir(d) as it:
                            for e in it:
                                nm = e.name
                                try:
                                    if e.is_dir(follow_symlinks=False):
                                        if not nm.startswith(".") and nm.lower() not in _SKIP_DIRS:
                                            subs.append(nm)
                                    elif nm.lower().endswith(AUDIO_EXT) and not nm.startswith("."):
                                        files.append((nm, e.stat().st_size))
                                except OSError:
                                    continue
                    except OSError as e:
                        log.debug("usb scandir %s: %s", d, e)
                        continue
                    sig = _sig(files)
                    subs.sort()
                    same = bool(drec) and drec.get("sig") == sig and drec.get("sub") == subs
                    self._dirs[d] = {"mt": mt, "sig": sig, "sub": subs}
                    if not same:
                        a, r = self._sync_dir(d, files, root)
                        added, removed = added + a, removed + r
                        if a or r:
                            changed.append(d)
                    stack.extend(os.path.join(d, x) for x in subs)
                    time.sleep(0.01)                        # не душим накопитель, пока на нём играет музыка
            removed += self._drop_unseen(seen_dirs, roots)
        finally:
            self.st.update(scanning=False, last=time.time(), took=round(time.time() - t0, 1),
                           changed=changed[:12],
                           added=added, removed=removed)
            self.st["cycles"] += 1
        if added or removed:
            with self._lock:
                self.version += 1
            log.info("usb: +%d −%d треков, папок изменилось: %d, всего %d (%.1f с%s)", added, removed, len(changed),
                     len(self._files), self.st["took"], ", полная сверка" if deep else "")
        if added or removed or not os.path.exists(self._state_path):
            self._save()

    def _sync_dir(self, d: str, files: List[Tuple[str, int]], root: str) -> Tuple[int, int]:
        """Сверка файлов одной папки с базой: читаем теги только у новых / изменившихся по размеру."""
        added = removed = 0
        now = {os.path.join(d, n): s for n, s in files}
        with self._lock:
            old = list(self._by_dir.get(d, ()))
        for p in old:
            rec = self._files.get(p)
            if p not in now or (rec and rec.get("s") != now[p]):
                self._del_file(p)
                if p not in now:
                    removed += 1
        for p, s in now.items():
            if p in self._files:
                continue
            rec = self._make_rec(p, s, root)
            time.sleep(0.003)
            if rec:
                self._add_file(p, rec)
                added += 1
        return added, removed

    def _drop_unseen(self, seen_dirs: set, roots: List[str]) -> int:
        n = 0
        with self._lock:
            for d in [d for d in self._dirs if d not in seen_dirs]:
                if not any(d == r or d.startswith(r + os.sep) for r in roots):
                    self._dirs.pop(d, None)                 # папка больше не входит в настройки
                elif not os.path.isdir(d):
                    self._dirs.pop(d, None)
            for d in [d for d in self._by_dir if d not in seen_dirs]:
                for p in list(self._by_dir.get(d, ())):
                    self._del_file(p)
                    n += 1
        return n

    # ------------------------------------------------------------ поиск
    def find(self, artist: str, title: str, album: str = "") -> Optional[dict]:
        key = make_key(artist, title)
        if key is None:
            return None
        return self.find_key(key, album)

    def find_key(self, key: Key, album: str = "") -> Optional[dict]:
        with self._lock:
            cands = list(self._buckets.get(key.bucket(), ()))
            best = None
            for p in cands:
                rec = self._files.get(p)
                if not rec or not artists_match(key.artists, set(rec["ar"]), bool(rec.get("any"))):
                    continue
                rank = (0 if rec.get("src") == "tag" else 1,
                        0 if album and norm(album) == norm(rec.get("al") or "") else 1,
                        _EXT_RANK.get(os.path.splitext(p)[1].lower(), 9))
                if best is None or rank < best[0]:
                    best = (rank, p, rec)
        if not best:
            return None
        return {"path": best[1], **best[2]}

    # ------------------------------------------------------------ поиск по базе (быстрый поиск по локальным файлам)
    @staticmethod
    def _fold(s: str) -> str:
        return (s or "").lower().replace("ё", "е")

    def search(self, tokens: List[str], limit: int = 150) -> Tuple[List[dict], int]:
        """Поиск без обхода накопителя: каждое слово должно встретиться в пути (от корня), исполнителе, названии или альбоме.
        Слова уже приведены к нижнему регистру (ё = е). Возвращает ([{path, ...запись}], сколько найдено всего);
        сначала те, где все слова есть в имени файла / исполнителе / названии."""
        toks = [self._fold(t) for t in tokens if t]
        if not toks:
            return [], 0
        roots = sorted(self.roots(), key=len, reverse=True)
        with self._lock:
            key = (self.version, len(self._files), tuple(roots))
            if self._hay_key != key:
                rows = []
                for p, rec in self._files.items():
                    rel = p
                    for r in roots:
                        if p.startswith(r + os.sep):
                            rel = p[len(r) + 1:]
                            break
                    head = self._fold(" ".join((os.path.splitext(os.path.basename(p))[0], rec.get("a") or "", rec.get("t") or "")))
                    rows.append((p, head, self._fold(rel + " " + (rec.get("a") or "") + " " + (rec.get("t") or "")
                                                     + " " + (rec.get("al") or ""))))
                self._hay, self._hay_key = rows, key
            rows = self._hay
            hits = [(0 if all(t in head for t in toks) else 1, len(head), p)
                    for p, head, hay in rows if all(t in hay for t in toks)]
            hits.sort()
            out = [{"path": p, **self._files[p]} for _r, _l, p in hits[:limit] if p in self._files]
        return out, len(hits)

    # ------------------------------------------------------------ метаданные играющего трека
    def _track_meta(self, site: str, tid: str, ip: str, net: bool) -> Optional[Tuple[str, str, str]]:
        k = (site, tid)
        hit = self._meta_cache.get(k)
        if hit:
            return hit
        tree = self._get_tree()
        res = None
        try:
            if tree is not None:
                cands = tree._oid_candidates(site, tid)
                t = tree.find_queue_track(site, ip, lambda x: x.get("oid") in cands)
                if t and t.get("title"):
                    res = ((t.get("artist") or "").strip(), _bare_title(t.get("artist"), t.get("title")), (t.get("album") or "").strip())
        except Exception as e:                              # noqa: BLE001
            log.debug("usb meta queue: %s", e)
        if not (res and res[0] and res[1]) and net:
            res = self._net_meta(site, tid) or res
        if not (res and res[0] and res[1]) and tree is not None:
            try:
                lab = tree.known_track_label(site, tid) or ""
                if " — " in lab:
                    a, _, t2 = lab.partition(" — ")
                    res = (a.strip(), t2.strip(), "")
            except Exception:                               # noqa: BLE001
                pass
        if res and res[0] and res[1]:
            with self._lock:
                self._meta_cache[k] = res
                while len(self._meta_cache) > 5000:
                    self._meta_cache.popitem(last=False)
            return res
        return None

    def _net_meta(self, site: str, tid: str, timeout: float = 2.5) -> Optional[Tuple[str, str, str]]:
        cl = self._get_client(site)
        if cl is None:
            return None
        box: list = []

        def run() -> None:
            try:
                if site == "deezer":
                    r = cl.session.get(f"https://api.deezer.com/track/{tid}", timeout=timeout).json()
                    box.append(((r.get("artist") or {}).get("name") or "", r.get("title") or "",
                                (r.get("album") or {}).get("title") or ""))
                elif site in ("yandex", "kion"):
                    t = (cl._tracks_by_ids([tid]) or {}).get(str(tid))
                    if t:
                        box.append((t.artist, t.title, t.album))
                elif site == "zvuk":
                    lst = cl.get_tracks_by_ids([tid]) or []
                    if lst:
                        box.append((lst[0].artist, lst[0].title, lst[0].album))
                elif site in ("zaycev", "drivemusic", "promodj") and hasattr(cl, "get_cached_track"):
                    t = cl.get_cached_track(tid)
                    if t:
                        box.append((t.artist, t.title, t.album))
            except Exception as e:                          # noqa: BLE001
                log.debug("usb net meta %s/%s: %s", site, tid, e)
        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(timeout)
        return box[0] if box and box[0][0] and box[0][1] else None

    def _cache_get(self, site: str, tid: str) -> Tuple[bool, Optional[str]]:
        with self._lock:
            c = self._mcache.get((site, tid))
        if not c:
            return False, None
        ver, path, ts = c
        if ver != self.version or (path is None and time.time() - ts > 300):
            return False, None
        return True, path

    def _cache_put(self, site: str, tid: str, path: Optional[str]) -> None:
        with self._lock:                                    # вызывается из запросов ресивера и из потока предзагрузки
            self._mcache[(site, tid)] = (self.version, path, time.time())
            self._mcache.move_to_end((site, tid))
            while len(self._mcache) > 5000:
                self._mcache.popitem(last=False)

    def lookup(self, site: str, tid: str, ip: str = "", net: bool = True) -> Optional[dict]:
        """Файл на USB для трека площадки или None. Результат кэшируется (в т.ч. «нет на USB»)."""
        hit, path = self._cache_get(site, tid)
        if hit:
            rec = self._files.get(path) if path else None
            return {"path": path, **rec} if rec else None
        meta = self._track_meta(site, tid, ip, net)
        if not meta:
            return None                                     # метаданных нет — не кэшируем: возможно, появятся
        rec = self.find(meta[0], meta[1], meta[2])
        if rec and not os.path.isfile(rec["path"]):
            rec = None
        self._cache_put(site, tid, rec["path"] if rec else None)
        if rec:
            rec["artist_raw"], rec["title_raw"] = meta[0], meta[1]
        return rec

    def prefetch(self, site: str, tid: str, ip: str = "") -> None:
        """Заранее найти файлы для следующих треков очереди, пока играет текущий."""
        n = int(self.cfg().get("prefetch") or 0)
        if n <= 0 or (site, tid) in self._inflight:
            return
        self._inflight.add((site, tid))

        def run() -> None:
            try:
                tree = self._get_tree()
                q = tree.peek_queue(site, tid, ip, limit=n, include_current=False) if tree is not None else {}
                for t in q.get("tracks") or []:
                    oid = str(t.get("oid") or "")
                    nid = oid.split(":")[-1] if oid else ""
                    if not nid or self._cache_get(site, nid)[0]:
                        continue
                    a, ti = (t.get("artist") or "").strip(), _bare_title(t.get("artist"), t.get("title"))
                    if a and ti:
                        self._meta_cache[(site, nid)] = (a, ti, (t.get("album") or "").strip())
                    rec = self.lookup(site, nid, ip, net=False)
                    if rec:
                        log.info("usb: следующий трек найден на накопителе: %s", os.path.basename(rec["path"]))
            except Exception as e:                          # noqa: BLE001
                log.debug("usb prefetch: %s", e)
            finally:
                self._inflight.discard((site, tid))
        threading.Thread(target=run, name="usb-prefetch", daemon=True).start()

    # ------------------------------------------------------------ для веб-панели
    def status(self) -> dict:
        with self._lock:
            n, nd = len(self._files), len(self._dirs)
        by_src: Dict[str, int] = {}
        for r in list(self._files.values()):
            by_src[r.get("src", "?")] = by_src.get(r.get("src", "?"), 0) + 1
        return {"tracks": n, "dirs": nd, "roots": self.roots(), "by_src": by_src, **self.st}
