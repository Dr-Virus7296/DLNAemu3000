"""Скины мобильного приложения — оформление Android-приложения, которое приложение грузит С СЕРВЕРА.

Как скины веб-панели (skins/): экраны и логика приложения не меняются, меняется только вид — палитра,
скругления, «металлические» кнопки, LCD-дисплей с названием трека, полоски заголовков, шрифты.
Приложение скачивает пакет скина, кэширует его в телефоне и применяет. Положили/поправили скин на
сервере — на телефонах он появляется сам, без пересборки APK: версия сверяется при каждом подключении,
а подключённым телефонам сервер шлёт SSE-событие «ui» (проверка раз в ~10 с).

Где лежат скины
  * встроенные:        <пакет>/mobile_skins/<id>/
  * пользовательские:  <папка с config.yaml>/mobile_skins/<id>/  (тот же id перекрывает встроенный —
                       скопируйте папку winamp и правьте копию, пакет трогать не нужно)

Структура папки скина
    <id>/
      skin.json   {"name": "...", "description": "...", "preview": "#00e000", "order": 10, "theme": {...}}
                  (order — место в списке скинов: меньше — выше; без него — в конце)
      fonts/…     необязательно: свои шрифты (ttf/otf), путь указывается в theme.fonts
      *.png …     необязательно: файлы попадают в пакет как есть (на будущее)

theme (всё необязательно, не указанное = как во встроенном оформлении):
    colors: bg nav card card2 stroke text dim accent accentDark onAccent   — роли палитры приложения
            lcd lcdDim lcdBg            — LCD-дисплей (название трека, время)
            hi lo                       — светлая и тёмная грани объёмных рамок
            chrome: [верх, …, низ]      — градиент «металла» для кнопок и панелей; onChrome — значки на нём
            groove: [цвет1, цвет2]      — полоски заголовка окна (чередуются через 1 dp)
    radius: 1        множитель скруглений (0 — прямые углы)
    bevel: false     объёмные 3D-рамки вместо плоской обводки
    lcdTitles: false название/время трека — моно на чёрной LCD-вставке
    glow: false      свечение LCD-текста
    uppercase: false заголовки экранов прописными
    fonts: {sans: "sans-serif" | "serif" | "monospace" | "fonts/x.ttf", mono: …}
Цвета — "#rrggbb" или "#aarrggbb".

Какой скин получает телефон
  1. выбранный в самом приложении (Настройки → Оформление), если он есть на сервере;
  2. иначе «скин для всех телефонов»: <папка конфига>/mobile_skins/active.txt (меняется без перезапуска,
     его же пишет POST /app/v1/ui/default и кнопка в приложении) → app.ui_skin в config.yaml → "default".

Эндпоинты (под тем же токеном, что и весь /app/v1)
  GET  /app/v1/ui/skins                 — {active, skins:[{id, name, description, preview, version, builtin}]}
  GET  /app/v1/ui/manifest?skin=        — {skin, name, version, files:[{path,size,sha1}]}
  GET  /app/v1/ui/bundle?skin=          — zip пакета скина (ETag/X-UI-Version = версия; If-None-Match → 304)
  GET  /app/v1/ui/file?skin=&path=      — один файл пакета
  POST /app/v1/ui/default {skin}        — сделать скин скином для всех телефонов
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import threading
import time
import zipfile
from typing import Dict, List, Optional, Tuple

log = logging.getLogger("dlna_emu.mobile_ui")

DEFAULT_SKIN = "default"
_ID_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
_EXT = {".json", ".txt", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ttf", ".otf"}
_MAX_FILE = 4 * 1024 * 1024
_MAX_BUNDLE = 24 * 1024 * 1024
_BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mobile_skins")

_lock = threading.Lock()
_sha_cache: Dict[str, Tuple[int, float, str]] = {}          # path → (size, mtime, sha1)
_ver_cache: Dict[str, Tuple[float, dict]] = {}              # skin|cfgdir → (t, manifest)
_zip_cache: Dict[str, Tuple[str, bytes]] = {}               # skin|cfgdir → (version, zip)
_VER_TTL = 2.0


# ------------------------------------------------------------------------------ пути

def _config_path() -> str:
    try:
        from . import webui
        return webui._config_path()
    except Exception:   # noqa: BLE001
        return "config.yaml"


def _cfg() -> dict:
    try:
        from . import webui
        return webui._cfg() or {}
    except Exception:   # noqa: BLE001
        return {}


def user_dir(config_path: Optional[str] = None) -> str:
    cp = config_path or _config_path()
    return os.path.join(os.path.dirname(os.path.abspath(cp)) or ".", "mobile_skins")


def clean_id(v) -> str:
    s = str(v or "").strip().lower()
    return s if _ID_RE.match(s) and not s.startswith("_") else ""


def _bases(config_path: Optional[str] = None) -> List[str]:
    """Пользовательская папка первой: её файлы перекрывают встроенные."""
    return [user_dir(config_path), _BUILTIN_DIR]


def _read_json(p: str) -> dict:
    try:
        with open(p, "r", encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError) as e:
        log.warning("mobile skin %s: %s", p, e)
        return {}


def _skin_dirs(config_path: Optional[str] = None) -> Dict[str, str]:
    """{id: папка}; пользовательская папка с тем же id выигрывает."""
    out: Dict[str, str] = {}
    for base in reversed(_bases(config_path)):         # сначала встроенные, потом перекрываем
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for fn in names:
            sid = clean_id(fn)
            p = os.path.join(base, fn)
            if sid and os.path.isdir(p) and os.path.isfile(os.path.join(p, "skin.json")):
                out[sid] = p
    return out


def _walk(root: str) -> List[str]:
    """Относительные пути (через /) допустимых файлов папки, без скрытых и служебных (_*, .*)."""
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if not d.startswith((".", "_")))
        for fn in sorted(fns):
            if fn.startswith("."):
                continue
            if os.path.splitext(fn)[1].lower() not in _EXT:
                continue
            full = os.path.join(dp, fn)
            try:
                if os.path.getsize(full) > _MAX_FILE:
                    continue
            except OSError:
                continue
            out.append(os.path.relpath(full, root).replace(os.sep, "/"))
    return out


def _sha1(path: str) -> str:
    st = os.stat(path)
    c = _sha_cache.get(path)
    if c and c[0] == st.st_size and c[1] == st.st_mtime:
        return c[2]
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    d = h.hexdigest()
    _sha_cache[path] = (st.st_size, st.st_mtime, d)
    return d


def _files_of(sid: str, config_path: Optional[str] = None) -> Optional[Tuple[dict, Dict[str, str]]]:
    """(skin.json, {путь в пакете: файл на диске}) или None."""
    root = _skin_dirs(config_path).get(sid)
    if not root:
        return None
    meta = _read_json(os.path.join(root, "skin.json"))
    files: Dict[str, str] = {}
    for rel in _walk(root):
        files[rel] = os.path.join(root, rel)
    return meta, files


# ------------------------------------------------------------------------------ манифест / версия

def manifest(skin_id, config_path: Optional[str] = None) -> Optional[dict]:
    sid = clean_id(skin_id)
    if not sid:
        return None
    key = sid + "|" + (config_path or _config_path())
    now = time.monotonic()
    with _lock:
        c = _ver_cache.get(key)
        if c and now - c[0] < _VER_TTL:
            return c[1]
        got = _files_of(sid, config_path)
        if got is None:
            _ver_cache.pop(key, None)
            return None
        meta, files = got
        items = []
        h = hashlib.sha1()
        total = 0
        for rel in sorted(files):
            p = files[rel]
            try:
                d = _sha1(p)
                size = os.path.getsize(p)
            except OSError:
                continue
            total += size
            if total > _MAX_BUNDLE:
                log.warning("mobile skin %s: пакет больше %d МБ — лишние файлы пропущены", sid, _MAX_BUNDLE >> 20)
                break
            items.append({"path": rel, "size": size, "sha1": d})
            h.update(rel.encode("utf-8") + b"\0" + d.encode("ascii") + b"\n")
        m = {
            "ok": True, "skin": sid,
            "name": str(meta.get("name") or sid),
            "description": str(meta.get("description") or ""),
            "preview": str(meta.get("preview") or ""),
            "order": int(meta.get("order", 9999)) if str(meta.get("order", "")).lstrip("-").isdigit() else 9999,
            "version": h.hexdigest()[:16],
            "files": items,
        }
        _ver_cache[key] = (now, m)
        return m


def list_skins(config_path: Optional[str] = None) -> List[dict]:
    dirs = _skin_dirs(config_path)
    ud = os.path.realpath(user_dir(config_path))
    out = []
    mans = {sid: manifest(sid, config_path) for sid in dirs}
    for sid in sorted(dirs, key=lambda k: (k != DEFAULT_SKIN, (mans[k] or {}).get("order", 9999), k)):
        m = mans[sid]
        if not m:
            continue
        out.append({"id": sid, "name": m["name"], "description": m["description"], "preview": m["preview"],
                    "version": m["version"], "builtin": not os.path.realpath(dirs[sid]).startswith(ud + os.sep)})
    return out


def active_skin(config_path: Optional[str] = None) -> str:
    """Скин по умолчанию для всех телефонов: active.txt → app.ui_skin → default (только существующие)."""
    dirs = _skin_dirs(config_path)
    cands = []
    try:
        with open(os.path.join(user_dir(config_path), "active.txt"), "r", encoding="utf-8") as f:
            cands.append(f.read().strip())
    except OSError:
        pass
    cands.append(str((_cfg().get("app") or {}).get("ui_skin") or ""))
    for c in cands:
        sid = clean_id(c)
        if sid and sid in dirs:
            return sid
    return DEFAULT_SKIN if DEFAULT_SKIN in dirs else (sorted(dirs)[0] if dirs else "")


def resolve(skin_id, config_path: Optional[str] = None) -> str:
    sid = clean_id(skin_id)
    return sid if sid and sid in _skin_dirs(config_path) else active_skin(config_path)


def set_active(skin_id, config_path: Optional[str] = None) -> dict:
    sid = clean_id(skin_id)
    if not sid or sid not in _skin_dirs(config_path):
        return {"ok": False, "error": "нет такого скина"}
    d = user_dir(config_path)
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, ".active.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(sid + "\n")
        os.replace(tmp, os.path.join(d, "active.txt"))
    except OSError as e:
        return {"ok": False, "error": "не удалось записать %s: %s" % (d, e)}
    return {"ok": True, "active": sid}


def ui_info(config_path: Optional[str] = None) -> dict:
    """Короткая сводка для /info и SSE hello: какой скин активен и его версия."""
    sid = active_skin(config_path)
    m = manifest(sid, config_path) if sid else None
    # all — отпечаток всех скинов: телефон, выбравший не «скин для всех», тоже узнаёт о правке своего скина
    allv = hashlib.sha1("|".join(s["id"] + ":" + s["version"] for s in list_skins(config_path)).encode()).hexdigest()[:12]
    return {"skin": sid, "version": (m or {}).get("version", ""), "all": allv}


def bundle(skin_id, config_path: Optional[str] = None) -> Optional[Tuple[str, bytes, dict]]:
    """(версия, zip, манифест). В zip — все файлы + ui.json (манифест)."""
    m = manifest(skin_id, config_path)
    if not m:
        return None
    key = m["skin"] + "|" + (config_path or _config_path())
    with _lock:
        c = _zip_cache.get(key)
        if c and c[0] == m["version"]:
            return c[0], c[1], m
    got = _files_of(m["skin"], config_path)
    if got is None:
        return None
    _, files = got
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for it in m["files"]:
            p = files.get(it["path"])
            if p:
                z.write(p, it["path"])
        z.writestr("ui.json", json.dumps({k: m[k] for k in ("skin", "name", "version", "files")},
                                         ensure_ascii=False))
    data = buf.getvalue()
    with _lock:
        _zip_cache[key] = (m["version"], data)
    return m["version"], data, m


def file_of(skin_id, rel: str, config_path: Optional[str] = None) -> Optional[Tuple[bytes, str]]:
    sid = clean_id(skin_id)
    parts = [x for x in (rel or "").split("/") if x not in ("", ".")]
    if not sid or not parts or ".." in parts:
        return None
    got = _files_of(sid, config_path)
    if got is None:
        return None
    p = got[1].get("/".join(parts))
    if not p or not os.path.isfile(p):
        return None
    with open(p, "rb") as f:
        return f.read(), (mimetypes.guess_type(p)[0] or "application/octet-stream")


# ------------------------------------------------------------------------------ HTTP

def _send_bytes(h, body: bytes, mime: str, etag: str = "", code: int = 200, extra: Optional[dict] = None) -> None:
    h.send_response(code)
    h.send_header("Content-Type", mime)
    h.send_header("Content-Length", str(len(body)))
    if etag:
        h.send_header("ETag", '"%s"' % etag)
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Connection", "close")
    for k, v in (extra or {}).items():
        h.send_header(k, v)
    h.end_headers()
    if getattr(h, "command", "GET") != "HEAD" and body:
        h.wfile.write(body)


def handle(h, method: str, ep: str, qs: dict, body: dict) -> None:
    """ep — часть пути после /app/v1/ui/ (авторизация уже проверена в appapi)."""
    q1 = lambda k: (qs.get(k) or [""])[0]   # noqa: E731
    if method == "GET":
        if ep == "skins":
            h._send_json({"ok": True, "active": active_skin(), "skins": list_skins()})
            return
        if ep == "manifest":
            m = manifest(resolve(q1("skin")))
            h._send_json(m if m else {"ok": False, "error": "на сервере нет скинов мобильного интерфейса"},
                         200 if m else 404)
            return
        if ep == "bundle":
            b = bundle(resolve(q1("skin")))
            if b is None:
                h._send_json({"ok": False, "error": "на сервере нет скинов мобильного интерфейса"}, 404)
                return
            ver, data, m = b
            inm = (h.headers.get("If-None-Match") or "").strip().strip('"')
            extra = {"X-UI-Skin": m["skin"], "X-UI-Version": ver}
            if inm and inm == ver:
                _send_bytes(h, b"", "application/zip", ver, 304, extra)
            else:
                _send_bytes(h, data, "application/zip", ver, 200, extra)
            return
        if ep == "file":
            got = file_of(resolve(q1("skin")), q1("path"))
            if got is None:
                h._send_json({"ok": False, "error": "нет такого файла"}, 404)
            else:
                _send_bytes(h, got[0], got[1])
            return
    elif method == "POST":
        if ep == "default":
            h._send_json(set_active(body.get("skin")))
            return
    h._send_json({"ok": False, "error": "неизвестный метод"}, 404)
