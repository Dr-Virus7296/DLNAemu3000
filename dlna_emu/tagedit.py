"""Редактор тегов локальных файлов (как puddletag): правит ТОЛЬКО указанные поля, всё остальное сохраняет.

В отличие от ``tagger.write_tags`` (который пересобирает теги целиком под скачанные треки), здесь существующие
кадры/комментарии/атомы — обложка, ReplayGain, прочие поля — остаются нетронутыми. Без внешних зависимостей.

Форматы: MP3 (ID3v2.3 / v2.4; файл без ID3v2 получает новый тег v2.3), FLAC (Vorbis comment), M4A/MP4 (ilst).
Остальные (ogg, opus, wav, wma, ape …) — теги не поддерживаются, но переименовать/удалить такие файлы можно.

Поля: title, artist, album, albumartist, genre, date, track, disc, composer, comment.
track / disc — «3» или «3/12». Пустая строка в ``changes`` удаляет поле.
Обложка: ключ ``_cover`` в ``changes`` — bytes (JPEG/PNG) заменяет вшитую обложку, пустые bytes (b"") — удаляют её.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
from typing import Dict, List, Optional, Tuple

from . import tagger
from .tagger import (_atom, _data_atom, _fix_text, _flac_blocks, _id3_size, _id3_text, _mp4_children, _mp4_top,
                     _shift_offsets)

FIELDS = ["title", "artist", "album", "albumartist", "genre", "date", "track", "disc", "composer", "comment"]
FIELD_LABELS = {
    "title": "Название", "artist": "Исполнитель", "album": "Альбом", "albumartist": "Исполнитель альбома",
    "genre": "Жанр", "date": "Год / дата", "track": "Трек №", "disc": "Диск №", "composer": "Композитор",
    "comment": "Комментарий",
}
TAG_EXT = {".mp3", ".flac", ".m4a", ".mp4", ".m4b", ".aac"}   # .aac бывает контейнером MP4 — определяем по содержимому


class TagEditError(Exception):
    pass


def _img_mime(data: bytes) -> str:
    """MIME вшиваемой обложки; только JPEG и PNG (их понимают все плееры и ресиверы)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    raise TagEditError("обложка должна быть JPEG или PNG")


# ============================================================ определение формата

def detect(path: str) -> str:
    """'mp3' | 'flac' | 'm4a' | '' — по содержимому, не по расширению."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return ""
    if head[:4] == b"fLaC":
        return "flac"
    if head[4:8] == b"ftyp":
        return "m4a"
    if head[:3] == b"ID3":
        return "mp3"
    if len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and path.lower().endswith(".mp3"):
        return "mp3"
    return ""


def _split_num(v: str) -> Tuple[str, str]:
    m = re.match(r"\s*(\d+)\s*(?:/\s*(\d+))?", v or "")
    return (m.group(1), m.group(2) or "") if m else ("", "")


def _atomic_replace(path: str, tmp: str) -> None:
    try:
        st = os.stat(path)
        os.chmod(tmp, st.st_mode & 0o7777)
    except OSError:
        pass
    os.replace(tmp, path)


# ============================================================ MP3 (ID3v2.3 / v2.4)

_ID3_TEXT = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2", "genre": "TCON",
             "composer": "TCOM", "track": "TRCK", "disc": "TPOS"}


def _id3_parse(f) -> Tuple[int, List[Tuple[str, bytes]], int]:
    """(версия, [(id кадра, тело)], смещение начала аудио). Нет тега → (0, [], 0)."""
    f.seek(0)
    h = f.read(10)
    if len(h) < 10 or h[:3] != b"ID3":
        return 0, [], 0
    ver = h[3]
    if ver not in (3, 4):
        raise TagEditError(f"ID3v2.{ver} не поддерживается (нужен v2.3 или v2.4)")
    if h[5] & 0xD0:
        raise TagEditError("ID3-тег с unsynchronisation / расширенным заголовком / footer не поддерживается")
    if any(b >= 0x80 for b in h[6:10]):
        raise TagEditError("повреждён заголовок ID3")
    size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
    data = f.read(size)
    frames: List[Tuple[str, bytes]] = []
    p = 0
    while p + 10 <= len(data) and data[p] != 0:
        fid = data[p:p + 4].decode("latin-1")
        if ver == 4:
            b = data[p + 4:p + 8]
            ln = (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]
        else:
            ln = struct.unpack(">I", data[p + 4:p + 8])[0]
        if ln < 0 or p + 10 + ln > len(data):
            break
        frames.append((fid, data[p:p + 10 + ln]))             # храним кадр целиком (с заголовком) — нетронутые пишем как есть
        p += 10 + ln
    return ver, frames, 10 + size


def _frame_body(raw: bytes) -> bytes:
    return raw[10:]


def _comm_text(body: bytes) -> str:
    if len(body) < 5:
        return ""
    enc, rest = body[0], body[4:]
    if enc in (1, 2):
        i = 0
        while i + 1 < len(rest) and not (rest[i] == 0 and rest[i + 1] == 0):
            i += 2
        text = rest[i + 2:]
    else:
        text = rest.partition(b"\x00")[2]
    return _fix_text(text, enc).strip("\x00 ").strip()


def _mk_id3_frame(ver: int, fid: str, body: bytes) -> bytes:
    size = _id3_size(len(body)) if ver == 4 else struct.pack(">I", len(body))
    return fid.encode("ascii") + size + b"\x00\x00" + body


def _id3_text_body(ver: int, text: str) -> bytes:
    return b"\x03" + text.encode("utf-8") if ver == 4 else b"\x01\xff\xfe" + text.encode("utf-16-le")


def _id3_comm_body(ver: int, text: str) -> bytes:
    if ver == 4:
        return b"\x03eng\x00" + text.encode("utf-8")
    return b"\x01eng" + b"\xff\xfe\x00\x00" + b"\xff\xfe" + text.encode("utf-16-le")


def _read_mp3(path: str) -> Dict[str, str]:
    out = {k: "" for k in FIELDS}
    out["_cover"] = ""
    with open(path, "rb") as f:
        ver, frames, _ = _id3_parse(f)
    byid: Dict[str, bytes] = {}
    for fid, raw in frames:
        if fid == "COMM":
            if not out["comment"]:
                out["comment"] = _comm_text(_frame_body(raw))
        elif fid == "APIC":
            out["_cover"] = "1"
        else:
            byid.setdefault(fid, raw)
    for key, fid in _ID3_TEXT.items():
        if fid in byid:
            out[key] = _id3_text(_frame_body(byid[fid]))
    out["date"] = _id3_text(_frame_body(byid["TDRC"])) if "TDRC" in byid else (
        _id3_text(_frame_body(byid["TYER"])) if "TYER" in byid else "")
    return out


def _write_mp3(path: str, changes: Dict[str, str]) -> None:
    with open(path, "rb") as f:
        ver, frames, audio_at = _id3_parse(f)
    new_tag = ver == 0
    ver = ver or 3
    drop = set()
    add: List[bytes] = []
    for key, val in changes.items():
        if key == "_cover":
            drop.add("APIC")
            if val:
                add.append(_mk_id3_frame(ver, "APIC", b"\x00" + _img_mime(val).encode("ascii") + b"\x00\x03\x00" + val))
            continue
        val = (val or "").strip()
        if key in _ID3_TEXT:
            fid = _ID3_TEXT[key]
            drop.add(fid)
            if val:
                add.append(_mk_id3_frame(ver, fid, _id3_text_body(ver, val)))
        elif key == "date":
            drop.update(("TDRC", "TYER", "TDAT", "TIME", "TRDA"))
            if val:
                if ver == 4:
                    add.append(_mk_id3_frame(4, "TDRC", _id3_text_body(4, val)))
                else:
                    m = re.match(r"(\d{4})(?:-(\d{2})-(\d{2}))?", val)
                    add.append(_mk_id3_frame(3, "TYER", _id3_text_body(3, m.group(1) if m else val)))
                    if m and m.group(2):
                        add.append(_mk_id3_frame(3, "TDAT", _id3_text_body(3, m.group(3) + m.group(2))))
        elif key == "comment":
            drop.add("COMM")
            if val:
                add.append(_mk_id3_frame(ver, "COMM", _id3_comm_body(ver, val)))
    body = b"".join(raw for fid, raw in frames if fid not in drop) + b"".join(add) + b"\x00" * 1024
    head = b"ID3" + bytes([ver, 0]) + b"\x00" + _id3_size(len(body))
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            dst.write(head)
            dst.write(body)
            src.seek(0 if new_tag else audio_at)
            shutil.copyfileobj(src, dst, 1024 * 1024)
        _atomic_replace(path, tmp)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ FLAC (Vorbis comment)

_VORBIS = {"title": "TITLE", "artist": "ARTIST", "album": "ALBUM", "albumartist": "ALBUMARTIST", "genre": "GENRE",
           "date": "DATE", "composer": "COMPOSER", "comment": "COMMENT"}


def _vorbis_parse(d: bytes) -> Tuple[bytes, List[Tuple[str, str]]]:
    p = 0
    vl = struct.unpack("<I", d[p:p + 4])[0]
    vendor = d[4:4 + vl]
    p = 4 + vl
    n = struct.unpack("<I", d[p:p + 4])[0]
    p += 4
    items: List[Tuple[str, str]] = []
    for _ in range(n):
        ln = struct.unpack("<I", d[p:p + 4])[0]
        k, _, v = d[p + 4:p + 4 + ln].decode("utf-8", "replace").partition("=")
        items.append((k, v))
        p += 4 + ln
    return vendor, items


def _vorbis_build(vendor: bytes, items: List[Tuple[str, str]]) -> bytes:
    out = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(items))
    for k, v in items:
        e = f"{k}={v}".encode("utf-8")
        out += struct.pack("<I", len(e)) + e
    return out


def _flac_read_vorbis(f) -> Tuple[Optional[Tuple[bytes, List[Tuple[str, str]]]], bool]:
    blocks = _flac_blocks(f)
    if not blocks:
        raise TagEditError("не FLAC")
    vc, cover = None, False
    for typ, off, ln in blocks:
        if typ == 4 and vc is None:
            f.seek(off)
            vc = _vorbis_parse(f.read(ln))
        elif typ == 6:
            cover = True
    return vc, cover


def _read_flac(path: str) -> Dict[str, str]:
    out = {k: "" for k in FIELDS}
    with open(path, "rb") as f:
        vc, cover = _flac_read_vorbis(f)
    out["_cover"] = "1" if cover else ""
    if not vc:
        return out
    kv: Dict[str, str] = {}
    for k, v in vc[1]:
        kv.setdefault(k.upper(), v)
    for key, name in _VORBIS.items():
        out[key] = kv.get(name, "")
    for key, num, tot in (("track", "TRACKNUMBER", ("TRACKTOTAL", "TOTALTRACKS")),
                          ("disc", "DISCNUMBER", ("DISCTOTAL", "TOTALDISCS"))):
        v = kv.get(num, "")
        t = next((kv[x] for x in tot if kv.get(x)), "")
        out[key] = v if ("/" in v or not t) else f"{v}/{t}"
    return out


def _write_flac(path: str, changes: Dict[str, str]) -> None:
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            blocks = _flac_blocks(src)
            if not blocks:
                raise TagEditError("не FLAC")
            audio_at = src.tell()
            keep: List[Tuple[int, bytes]] = []
            vendor, items, vi = b"dlna_emu", [], -1
            for typ, off, ln in blocks:
                src.seek(off)
                data = src.read(ln)
                if typ == 1:                                   # PADDING — пересоздадим
                    continue
                if typ == 6 and "_cover" in changes:           # PICTURE — заменяем / удаляем вместе со всеми старыми
                    continue
                if typ == 4 and vi < 0:
                    vendor, items = _vorbis_parse(data)
                    vi = len(keep)
                    keep.append((4, b""))
                    continue
                keep.append((typ, data))
            if vi < 0:
                vi = 1 if keep else 0
                keep.insert(vi, (4, b""))

            def drop(*names: str) -> None:
                nonlocal items
                up = {n.upper() for n in names}
                items = [(k, v) for k, v in items if k.upper() not in up]

            for key, val in changes.items():
                if key == "_cover":
                    continue
                val = (val or "").strip()
                if key in _VORBIS:
                    drop(_VORBIS[key])
                    if val:
                        items.append((_VORBIS[key], val))
                elif key in ("track", "disc"):
                    num, tot = ("TRACKNUMBER", ("TRACKTOTAL", "TOTALTRACKS")) if key == "track" else \
                        ("DISCNUMBER", ("DISCTOTAL", "TOTALDISCS"))
                    n, t = _split_num(val)
                    drop(num)
                    if not val:
                        drop(*tot)
                    elif n:
                        items.append((num, n))
                        if t:
                            drop(*tot)
                            items += [(tot[0], t), (tot[1], t)]
                    else:
                        items.append((num, val))
            keep[vi] = (4, _vorbis_build(vendor, items))
            if changes.get("_cover"):
                _img_mime(changes["_cover"])
                keep.append((6, tagger._picture_block(changes["_cover"])))
            keep.append((1, b"\x00" * 1024))
            dst.write(b"fLaC")
            for i, (typ, data) in enumerate(keep):
                dst.write(bytes([(0x80 if i == len(keep) - 1 else 0) | typ]) + len(data).to_bytes(3, "big"))
                dst.write(data)
            src.seek(audio_at)
            shutil.copyfileobj(src, dst, 1024 * 1024)
        _atomic_replace(path, tmp)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ M4A / MP4 (ilst)

_ILST_TEXT = {"title": b"\xa9nam", "artist": b"\xa9ART", "album": b"\xa9alb", "albumartist": b"aART",
              "genre": b"\xa9gen", "date": b"\xa9day", "composer": b"\xa9wrt", "comment": b"\xa9cmt"}


def _m4a_locate(buf: bytes) -> Tuple[Optional[Tuple[int, int, int]], Optional[Tuple[int, int, int]],
                                    Optional[Tuple[int, int, int]]]:
    """(udta, meta, ilst) как (начало атома, конец, начало тела) внутри moov-буфера; найденные или None."""
    udta = meta = ilst = None
    for typ, a, b, body in _mp4_children(buf, 8, len(buf)):
        if typ == b"udta":
            udta = (a, b, body)
            for t2, a2, b2, body2 in _mp4_children(buf, body, b):
                if t2 == b"meta":
                    meta = (a2, b2, body2)
                    for t3, a3, b3, body3 in _mp4_children(buf, body2 + 4, b2):
                        if t3 == b"ilst":
                            ilst = (a3, b3, body3)
            break
    return udta, meta, ilst


def _m4a_read_moov(f, total: int):
    top = _mp4_top(f, total)
    mi = next((i for i, a in enumerate(top) if a[0] == b"moov"), -1)
    if mi < 0:
        raise TagEditError("в файле нет moov")
    _t, moff, msize = top[mi]
    f.seek(moff)
    old = f.read(msize)
    if old[4:8] != b"moov" or struct.unpack(">I", old[:4])[0] == 1:
        raise TagEditError("moov с 64-битным размером не поддерживается")
    return top, mi, moff, old


def _ilst_item_text(buf: bytes, a: int, b: int, body: int) -> str:
    for t, x, y, bd in _mp4_children(buf, body, b):
        if t == b"data":
            return buf[bd + 8:y].decode("utf-8", "replace").strip()
    return ""


def _ilst_item_num(buf: bytes, a: int, b: int, body: int) -> str:
    for t, x, y, bd in _mp4_children(buf, body, b):
        if t == b"data":
            p = buf[bd + 8:y]
            if len(p) >= 6:
                n, tot = struct.unpack(">HH", p[2:6])
                return (f"{n}/{tot}" if tot else str(n)) if n else ""
    return ""


def _read_m4a(path: str) -> Dict[str, str]:
    out = {k: "" for k in FIELDS}
    out["_cover"] = ""
    with open(path, "rb") as f:
        _top, _mi, _off, old = _m4a_read_moov(f, os.path.getsize(path))
    _u, _m, ilst = _m4a_locate(old)
    if not ilst:
        return out
    for typ, a, b, body in _mp4_children(old, ilst[2], ilst[1]):
        for key, t in _ILST_TEXT.items():
            if typ == t:
                out[key] = _ilst_item_text(old, a, b, body)
        if typ == b"trkn":
            out["track"] = _ilst_item_num(old, a, b, body)
        elif typ == b"disk":
            out["disc"] = _ilst_item_num(old, a, b, body)
        elif typ == b"covr":
            out["_cover"] = "1"
    return out


def _write_m4a(path: str, changes: Dict[str, str]) -> None:
    total = os.path.getsize(path)
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            top, moov_i, moff, old = _m4a_read_moov(src, total)
            udta, meta, ilst = _m4a_locate(old)
            kept: List[bytes] = []
            if ilst:
                kept = [old[a:b] for typ, a, b, _bd in _mp4_children(old, ilst[2], ilst[1])]
            drop = set()
            add: List[bytes] = []
            for key, val in changes.items():
                if key == "_cover":
                    drop.add(b"covr")
                    if val:
                        add.append(_atom(b"covr", _data_atom(14 if _img_mime(val) == "image/png" else 13, val)))
                    continue
                val = (val or "").strip()
                if key in _ILST_TEXT:
                    drop.add(_ILST_TEXT[key])
                    if key == "genre":
                        drop.add(b"gnre")
                    if val:
                        add.append(_atom(_ILST_TEXT[key], _data_atom(1, val.encode("utf-8"))))
                elif key in ("track", "disc"):
                    typ = b"trkn" if key == "track" else b"disk"
                    drop.add(typ)
                    n, t = _split_num(val)
                    if n:
                        n_i, t_i = min(65535, int(n)), min(65535, int(t or 0))
                        payload = (struct.pack(">HHHH", 0, n_i, t_i, 0) if key == "track"
                                   else struct.pack(">HHH", 0, n_i, t_i))
                        add.append(_atom(typ, _data_atom(0, payload)))
            kept = [x for x in kept if x[4:8] not in drop]
            new_ilst = _atom(b"ilst", b"".join(kept) + b"".join(add))
            # meta: сохраняем все дочерние атомы (hdlr и т.п.), кроме ilst/free; без meta — создаём как tagger
            if meta:
                others = b"".join(old[a:b] for t2, a, b, _bd in _mp4_children(old, meta[2] + 4, meta[1])
                                  if t2 not in (b"ilst", b"free"))
                new_meta = _atom(b"meta", old[meta[2]:meta[2] + 4] + others + new_ilst)
            else:
                hdlr = _atom(b"hdlr", b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + b"mdir" + b"appl" + b"\x00" * 8 + b"\x00")
                new_meta = _atom(b"meta", b"\x00\x00\x00\x00" + hdlr + new_ilst)
            body = b""
            udta_done = False
            for typ, a, b, bd in _mp4_children(old, 8, len(old)):
                if typ == b"udta":
                    inner = b"".join(old[x:y] for t2, x, y, _b in _mp4_children(old, bd, b) if t2 != b"meta")
                    body += _atom(b"udta", inner + new_meta)
                    udta_done = True
                else:
                    body += old[a:b]
            if not udta_done:
                body += _atom(b"udta", new_meta)
            new = bytearray(_atom(b"moov", body))
            mdat_after = any(t == b"mdat" and off > moff for t, off, _s in top)
            if mdat_after and len(new) != len(old):
                _shift_offsets(new, len(new) - len(old))
            for i, (typ, off, size) in enumerate(top):
                if i == moov_i:
                    dst.write(bytes(new))
                    continue
                src.seek(off)
                left = size
                while left > 0:
                    chunk = src.read(min(left, 1024 * 1024))
                    if not chunk:
                        raise TagEditError("файл оборван")
                    dst.write(chunk)
                    left -= len(chunk)
        _atomic_replace(path, tmp)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ публичное API

def read_fields(path: str) -> Dict[str, str]:
    """Поля тегов файла + служебные «_format» ('' — теги не поддерживаются), «_cover» ('1' — есть обложка)."""
    fmt = detect(path)
    base = {k: "" for k in FIELDS}
    base["_format"] = fmt
    base["_cover"] = ""
    if not fmt:
        return base
    try:
        d = {"mp3": _read_mp3, "flac": _read_flac, "m4a": _read_m4a}[fmt](path)
    except TagEditError:
        raise
    except Exception as e:                                       # noqa: BLE001
        raise TagEditError(f"не удалось прочитать теги: {e}") from e
    d["_format"] = fmt
    return d


def read_cover(path: str) -> Optional[bytes]:
    """Вшитая в файл обложка (как есть) или None."""
    from .covers import embedded_cover
    return embedded_cover(path)


def write_fields(path: str, changes: Dict[str, object]) -> None:
    """Записать изменения (только ключи из FIELDS; '' — удалить поле; «_cover»: bytes — заменить обложку, b"" — удалить).
    Бросает TagEditError."""
    ch: Dict[str, object] = {k: (v if isinstance(v, str) else str(v)) for k, v in changes.items() if k in FIELDS}
    if isinstance(changes.get("_cover"), (bytes, bytearray)):
        ch["_cover"] = bytes(changes["_cover"])                 # b"" — удалить обложку
        if ch["_cover"]:
            _img_mime(ch["_cover"])
    if not ch:
        return
    fmt = detect(path)
    if not fmt:
        raise TagEditError("формат не поддерживается для тегов (поддерживаются MP3, FLAC, M4A)")
    try:
        {"mp3": _write_mp3, "flac": _write_flac, "m4a": _write_m4a}[fmt](path, ch)
    except TagEditError:
        raise
    except Exception as e:                                       # noqa: BLE001
        raise TagEditError(f"запись тегов не удалась: {e}") from e


# ============================================================ шаблоны имён (как «Теги ↔ Имя файла» в puddletag)

_PLACEHOLDER = re.compile(r"%(\w+)%")
_ALIASES = {"year": "date", "artist": "artist", "title": "title", "album": "album", "track": "track",
            "tracknumber": "track", "disc": "disc", "genre": "genre", "albumartist": "albumartist",
            "composer": "composer", "comment": "comment", "date": "date"}


def parse_pattern(pattern: str, name: str) -> Dict[str, str]:
    """Имя файла (без расширения) → поля по шаблону вида «%artist% - %title%». Не подошло — пустой словарь."""
    pos, rx, seen = 0, "", []
    for m in _PLACEHOLDER.finditer(pattern):
        key = _ALIASES.get(m.group(1).lower())
        rx += re.escape(pattern[pos:m.start()])
        if key and key not in seen:
            rx += f"(?P<{key}>.+?)"
            seen.append(key)
        else:
            rx += ".+?"
        pos = m.end()
    rx += re.escape(pattern[pos:])
    mm = re.fullmatch(rx, name.strip())
    if not mm:
        return {}
    return {k: (v or "").strip() for k, v in mm.groupdict().items() if (v or "").strip()}


def format_pattern(pattern: str, fields: Dict[str, str]) -> str:
    """Шаблон «%track% - %title%» + теги → имя файла (без расширения). track дополняется нулём до 2 знаков."""
    def sub(m):
        key = _ALIASES.get(m.group(1).lower())
        v = (fields.get(key) or "").strip() if key else ""
        if key in ("track", "disc") and v:
            n, _t = _split_num(v)
            v = n.zfill(2) if n else v
        return v
    return _PLACEHOLDER.sub(sub, pattern)


_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def clean_filename(name: str) -> str:
    """Безопасное имя файла/папки: без разделителей путей и символов, недопустимых на FAT/NTFS; без точек/пробелов по краям."""
    n = _BAD.sub("_", (name or "")).strip().strip(".").strip()
    return re.sub(r"\s{2,}", " ", n)
