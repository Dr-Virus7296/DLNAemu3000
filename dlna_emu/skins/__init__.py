"""Скины веб-панели — каждый скин это отдельная папка.

Где лежат скины
  * встроенные:        <пакет>/skins/<id>/            (default, winamp, …)
  * пользовательские:  <папка с config.yaml>/skins/<id>/   или  .../skins/<id>.css (один файл)
Пользовательский скин не может подменить встроенный id. Новые папки/файлы подхватываются без
перезапуска сервера — достаточно обновить страницу.

Структура папки скина
    <id>/
      skin.json      необязательно: {"name": "...", "description": "...", "files": ["a.css", "b.css"], "order": 10}
                     (order — место в списке скинов: меньше — выше; без него — в конце)
      *.css          модули стиля; без "files" в skin.json берутся все *.css по алфавиту
      assets/…       картинки и шрифты (png, jpg, gif, webp, svg, woff, woff2, ttf, otf)

Модули склеиваются по порядку и подключаются ПОСЛЕ основной таблицы стилей панели. В CSS работают
две подстановки:
  §            → html[data-skin="<id>"]  (префикс повышает специфичность: страницы несут свои <style>,
                  которые идут после скина; перед правилами скина ставьте §)
  @skin/       → /skins/<id>/            (адрес файлов папки, напр. url(@skin/assets/bg.png))
Почти всё оформление панели держится на переменных :root (--bg, --card, --text, --acc, --line …,
начало _CSS в webui.py), поэтому простейший скин — один файл:
    :root[data-skin="my"][data-theme]{ --bg:#101820; --card:#18222e; --text:#e8f0f8; --acc:#4da3ff; }
([data-theme] перебивает светлую тему.)

Выбранный скин хранится в cookie ``dlna-skin``; на <html> ставится data-skin="<id>".
"""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

DEFAULT_SKIN = "default"
COOKIE_NAME = "dlna-skin"
_ID_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
_NAME_RE = re.compile(r"^\s*/\*\s*name\s*:\s*(.+?)\s*\*/", re.I)
_ASSET_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".woff", ".woff2", ".ttf", ".otf"}
_MAX_BYTES = 2 * 1024 * 1024
_BUILTIN_DIR = os.path.dirname(os.path.abspath(__file__))


def skins_dir(config_path: str) -> str:
    """Папка пользовательских скинов рядом с config.yaml."""
    return os.path.join(os.path.dirname(os.path.abspath(config_path or "config.yaml")) or ".", "skins")


def clean_id(skin_id) -> str:
    s = str(skin_id or "").strip().lower()
    return s if _ID_RE.match(s) else ""


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _scan(base: str, builtin: bool) -> Dict[str, dict]:
    """{id: {name, description, root, files, builtin}} для папки со скинами."""
    out: Dict[str, dict] = {}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for fn in names:
        p = os.path.join(base, fn)
        try:
            if os.path.isdir(p):
                sid = clean_id(fn)
                if not sid or fn.startswith(("_", ".")):
                    continue
                info = {"name": fn, "description": "", "root": p, "files": None, "builtin": builtin, "folder": True,
                        "order": 9999}
                mf = os.path.join(p, "skin.json")
                if os.path.isfile(mf):
                    try:
                        m = json.loads(_read(mf))
                        info["name"] = str(m.get("name") or fn)
                        info["description"] = str(m.get("description") or "")
                        try:
                            info["order"] = int(m.get("order", 9999))
                        except (TypeError, ValueError):
                            pass
                        if isinstance(m.get("files"), list):
                            info["files"] = [str(x) for x in m["files"]]
                    except (OSError, ValueError) as e:
                        log.warning("skin %s: skin.json: %s", fn, e)
                if info["files"] is None:
                    info["files"] = sorted(x for x in os.listdir(p) if x.lower().endswith(".css"))
                out[sid] = info
            elif not builtin and fn.lower().endswith(".css"):
                sid = clean_id(os.path.splitext(fn)[0])
                if not sid or os.path.getsize(p) > _MAX_BYTES:
                    continue
                m = _NAME_RE.match(_read(p).split("\n", 1)[0])
                out[sid] = {"name": m.group(1) if m else os.path.splitext(fn)[0], "description": "",
                            "root": base, "files": [fn], "builtin": False, "folder": False, "order": 9999}
        except OSError as e:
            log.warning("skin %s: %s", fn, e)
    return out


def _all(config_path: str) -> Dict[str, dict]:
    res = _scan(_BUILTIN_DIR, True)
    res.setdefault(DEFAULT_SKIN, {"name": "Default", "description": "", "root": "", "files": [], "builtin": True, "folder": False})
    for sid, info in _scan(skins_dir(config_path), False).items():
        res.setdefault(sid, info)          # встроенные id занять нельзя
    return res


def list_skins(config_path: str) -> List[dict]:
    """[{id, name, description, builtin}]: default, затем остальные встроенные, затем пользовательские."""
    al = _all(config_path)
    # порядок: «order» из skin.json (скины одного стиля рядом), без него — в конце по алфавиту
    order = sorted(al, key=lambda k: (k != DEFAULT_SKIN, al[k].get("order", 9999), not al[k]["builtin"], k))
    return [{"id": k, "name": al[k]["name"], "description": al[k]["description"], "builtin": al[k]["builtin"]}
            for k in order]


def resolve(skin_id, config_path: str) -> str:
    """Существующий id скина или DEFAULT_SKIN."""
    sid = clean_id(skin_id)
    return sid if sid and sid in _all(config_path) else DEFAULT_SKIN


def _inside(root: str, path: str) -> bool:
    r, p = os.path.realpath(root), os.path.realpath(path)
    return p == r or p.startswith(r + os.sep)


def get_css(skin_id, config_path: str) -> Optional[str]:
    """Склеенный CSS скина (None — скина нет)."""
    sid = clean_id(skin_id)
    info = _all(config_path).get(sid) if sid else None
    if info is None:
        return None
    chunks = []
    for f in info["files"]:
        p = os.path.join(info["root"], f)
        if not f.lower().endswith(".css") or not _inside(info["root"], p):
            continue
        try:
            if os.path.getsize(p) <= _MAX_BYTES:
                chunks.append(_read(p))
        except OSError as e:
            log.warning("skin %s/%s: %s", sid, f, e)
    css = "\n".join(chunks)
    base = f"/skins/{sid}/"
    return css.replace("§", f'html[data-skin="{sid}"]').replace("@skin/", base)


def get_asset(skin_id, rel_path: str, config_path: str) -> Optional[Tuple[bytes, str]]:
    """Файл из папки скина (картинка/шрифт) → (байты, mime) или None. Скины-одиночные .css файлы без ассетов."""
    sid = clean_id(skin_id)
    info = _all(config_path).get(sid) if sid else None
    if info is None or not info.get("folder"):
        return None
    parts = [x for x in (rel_path or "").split("/") if x not in ("", ".")]
    if not parts or ".." in parts or os.path.splitext(parts[-1])[1].lower() not in _ASSET_EXT:
        return None
    root = info["root"]
    p = os.path.join(root, *parts)
    if not _inside(root, p) or not os.path.isfile(p):
        return None
    try:
        if os.path.getsize(p) > _MAX_BYTES:
            return None
        with open(p, "rb") as f:
            return f.read(), (mimetypes.guess_type(p)[0] or "application/octet-stream")
    except OSError:
        return None


def skin_from_cookie(cookie_header: str) -> str:
    """Достаёт id скина из заголовка Cookie (без проверки существования)."""
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE_NAME:
            return clean_id(v)
    return ""
