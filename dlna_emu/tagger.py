"""Теги и обложка для скачанных файлов (MP3 — ID3v2.3, FLAC — Vorbis comment + PICTURE, M4A — ilst).

Площадки часто отдают «голый» поток без тегов. После загрузки (или при повторной загрузке уже лежащего файла —
тогда файл НЕ перекачивается, только дописываются теги) сюда передаётся файл, и мы:

  * собираем максимум метаданных: исполнитель, название, альбом, исполнитель альбома, номер трека / всего,
    диск, год и дата, жанр, лейбл, ISRC, BPM (что отдаёт конкретная площадка — см. ``collect``);
  * скачиваем обложку и приводим её к 500x500 JPEG (по центру обрезаем до квадрата; нужен Pillow);
  * переписываем теги атомарно (временный файл + replace), аудио-данные не трогаем.

Файл, в который мы уже вшили теги, помечается служебным тегом ``DLNA_EMU_TAGS`` — по нему повторные запуски
понимают, что делать нечего. Без внешних зависимостей, кроме необязательного Pillow (как и в covers.py).
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import struct
import time
from typing import Dict, List, Optional, Tuple

import requests

try:                      # необязательно: без Pillow обложка вшивается как есть (без приведения к 500x500)
    from PIL import Image  # type: ignore
except Exception:         # pragma: no cover
    Image = None          # type: ignore

log = logging.getLogger("dlna_emu.tagger")

COVER_PX = 500
MARKER = "DLNA_EMU_TAGS"
MARKER_VER = "3"     # 3: тег SOURCE — ссылка на страницу трека на площадке, откуда он скачан
#                      2: исполнители «A & B», «(feat. …)» в названии, тег ARTISTS. Файл с маркером другой версии
#                      при повторной загрузке получает теги заново (аудио не перекачивается)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

Meta = Dict[str, str]
ARTISTS_SEP = "\x1f"          # разделитель списка в meta["artists"] (значения meta — строки)
_HTTP = requests.Session()
_HTTP.headers["User-Agent"] = UA
_warned_pil = False


# ============================================================ обложка

def _sniff_img(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:4] == b"RIFF" or data[:3] == b"GIF"


def prepare_cover(data: bytes, px: int = COVER_PX) -> Optional[bytes]:
    """Любая картинка → квадратный baseline-JPEG px×px (обрезка по центру, затем масштабирование)."""
    global _warned_pil
    if not data or not _sniff_img(data):
        return None
    if Image is None:
        if not _warned_pil:
            _warned_pil = True
            log.warning("Pillow не установлен — обложка вшивается без приведения к %dx%d (pip install pillow)", px, px)
        return data
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        w, h = im.size
        if w != h:                                          # центральный квадрат — без искажения пропорций
            s = min(w, h)
            l, t = (w - s) // 2, (h - s) // 2
            im = im.crop((l, t, l + s, t + s))
        if im.size != (px, px):
            im = im.resize((px, px), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=92, progressive=False, optimize=True)
        return out.getvalue()
    except Exception as e:                                  # noqa: BLE001
        log.debug("cover prepare: %s", e)
        return None


def _get_bytes(url: str, referer: str = "", limit: int = 12 * 1024 * 1024) -> Optional[bytes]:
    if not url:
        return None
    try:
        r = _HTTP.get(url, timeout=15, stream=True, headers={"Referer": referer} if referer else None)
        try:
            if r.status_code >= 400:
                return None
            buf = bytearray()
            for ch in r.iter_content(65536):
                buf.extend(ch)
                if len(buf) > limit:
                    return None
        finally:
            r.close()
        data = bytes(buf)
        return data if _sniff_img(data) else None
    except Exception as e:                                  # noqa: BLE001
        log.debug("cover GET %s: %s", url, e)
        return None


# ============================================================ запись: ID3v2.3

def _id3_size(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def _frame(fid: str, body: bytes) -> bytes:
    return fid.encode("ascii") + struct.pack(">I", len(body)) + b"\x00\x00" + body


def _t(s: str) -> bytes:                                    # UTF-16 с BOM — единственная юникод-кодировка ID3v2.3
    return b"\x01" + b"\xff\xfe" + s.encode("utf-16-le")


def _skip_id3v2(f) -> int:
    f.seek(0)
    h = f.read(10)
    if len(h) == 10 and h[:3] == b"ID3" and h[3] in (2, 3, 4) and all(b < 0x80 for b in h[6:10]):
        size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
        return 10 + size + (10 if h[5] & 0x10 else 0)
    return 0


def _ascii_url(u: str) -> str:
    """URL только из ASCII (кириллица в пути — %XX): WOAS в ID3 хранится в latin-1."""
    from urllib.parse import quote
    return quote(u, safe=":/?#[]@!$&'()*+,;=%-._~")


def _id3_frames(meta: Meta, cover: Optional[bytes]) -> bytes:
    fr: List[bytes] = []
    txt = {"TIT2": "title", "TPE1": "artist", "TALB": "album", "TPE2": "albumartist", "TCON": "genre",
           "TPUB": "label", "TSRC": "isrc", "TBPM": "bpm"}
    for fid, key in txt.items():
        if meta.get(key):
            fr.append(_frame(fid, _t(meta[key])))
    if meta.get("track"):
        fr.append(_frame("TRCK", _t(meta["track"] + (f"/{meta['tracktotal']}" if meta.get("tracktotal") else ""))))
    if meta.get("disc"):
        fr.append(_frame("TPOS", _t(meta["disc"] + (f"/{meta['disctotal']}" if meta.get("disctotal") else ""))))
    date = meta.get("date") or ""
    m = re.match(r"(\d{4})(?:-(\d{2})-(\d{2}))?", date)
    if m:
        fr.append(_frame("TYER", _t(m.group(1))))
        if m.group(2):
            fr.append(_frame("TDAT", _t(m.group(3) + m.group(2))))        # DDMM
    arts = [x for x in (meta.get("artists") or "").split(ARTISTS_SEP) if x]
    if arts:                                                # TXXX:ARTISTS — все исполнители (UTF-16, значения через «; »)
        fr.append(_frame("TXXX", b"\x01\xff\xfe" + "ARTISTS".encode("utf-16-le") + b"\x00\x00"
                         + b"\xff\xfe" + "; ".join(arts).encode("utf-16-le")))
    src = meta.get("source") or ""
    if src:                                                 # SOURCE — откуда скачан трек: TXXX:SOURCE + стандартный WOAS
        fr.append(_frame("TXXX", b"\x01\xff\xfe" + "SOURCE".encode("utf-16-le") + b"\x00\x00"
                         + b"\xff\xfe" + src.encode("utf-16-le")))
        fr.append(_frame("WOAS", _ascii_url(src).encode("latin-1")))
    fr.append(_frame("TXXX", b"\x00" + MARKER.encode() + b"\x00" + MARKER_VER.encode()))
    if cover:
        mime = b"image/png" if cover[:4] == b"\x89PNG" else b"image/jpeg"
        fr.append(_frame("APIC", b"\x00" + mime + b"\x00" + b"\x03" + b"\x00" + cover))
    return b"".join(fr)


def _write_mp3(path: str, meta: Meta, cover: Optional[bytes]) -> None:
    body = _id3_frames(meta, cover) + b"\x00" * 512                        # небольшой запас под правки плеерами
    head = b"ID3" + b"\x03\x00" + b"\x00" + _id3_size(len(body))
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            skip = _skip_id3v2(src)
            src.seek(skip)
            dst.write(head)
            dst.write(body)
            shutil.copyfileobj(src, dst, 1024 * 1024)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ запись: FLAC

def _vorbis_block(meta: Meta) -> bytes:
    vendor = b"dlna_emu"
    pairs: List[Tuple[str, str]] = []
    mp = [("TITLE", "title"), ("ARTIST", "artist"), ("ALBUM", "album"), ("ALBUMARTIST", "albumartist"),
          ("GENRE", "genre"), ("ORGANIZATION", "label"), ("ISRC", "isrc"), ("BPM", "bpm"), ("DATE", "date")]
    for k, key in mp:
        if meta.get(key):
            pairs.append((k, meta[key]))
    if meta.get("track"):
        pairs.append(("TRACKNUMBER", meta["track"]))
        if meta.get("tracktotal"):
            pairs += [("TRACKTOTAL", meta["tracktotal"]), ("TOTALTRACKS", meta["tracktotal"])]
    if meta.get("disc"):
        pairs.append(("DISCNUMBER", meta["disc"]))
        if meta.get("disctotal"):
            pairs += [("DISCTOTAL", meta["disctotal"]), ("TOTALDISCS", meta["disctotal"])]
    for a_ in (meta.get("artists") or "").split(ARTISTS_SEP):
        if a_:
            pairs.append(("ARTISTS", a_))                   # по одному полю ARTISTS на исполнителя
    if meta.get("source"):
        pairs.append(("SOURCE", meta["source"]))
    pairs.append((MARKER, MARKER_VER))
    out = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(pairs))
    for k, v in pairs:
        e = f"{k}={v}".encode("utf-8")
        out += struct.pack("<I", len(e)) + e
    return out


def _picture_block(cover: bytes) -> bytes:
    mime = b"image/png" if cover[:4] == b"\x89PNG" else b"image/jpeg"
    w = h = 0
    if Image is not None:
        try:
            w, h = Image.open(io.BytesIO(cover)).size
        except Exception:                                   # noqa: BLE001
            pass
    return (struct.pack(">I", 3) + struct.pack(">I", len(mime)) + mime + struct.pack(">I", 0)
            + struct.pack(">IIII", w, h, 24, 0) + struct.pack(">I", len(cover)) + cover)


def _flac_blocks(f) -> Optional[List[Tuple[int, int, int]]]:
    """[(тип, смещение данных, длина)] всех метаданных-блоков; f после вызова стоит на начале аудио-кадров."""
    f.seek(0)
    if f.read(4) != b"fLaC":
        return None
    blocks = []
    while True:
        h = f.read(4)
        if len(h) < 4:
            return None
        last, typ, ln = bool(h[0] & 0x80), h[0] & 0x7F, int.from_bytes(h[1:4], "big")
        blocks.append((typ, f.tell(), ln))
        f.seek(ln, 1)
        if last:
            return blocks


def _write_flac(path: str, meta: Meta, cover: Optional[bytes]) -> None:
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            blocks = _flac_blocks(src)
            if not blocks:
                raise ValueError("не FLAC")
            audio_at = src.tell()
            keep = []
            for typ, off, ln in blocks:
                if typ in (1, 4, 6):                          # PADDING, VORBIS_COMMENT, PICTURE — пересоздаём
                    continue
                src.seek(off)
                keep.append((typ, src.read(ln)))
            keep.append((4, _vorbis_block(meta)))
            if cover:
                keep.append((6, _picture_block(cover)))
            keep.append((1, b"\x00" * 256))
            dst.write(b"fLaC")
            for i, (typ, data) in enumerate(keep):
                dst.write(bytes([(0x80 if i == len(keep) - 1 else 0) | typ]) + len(data).to_bytes(3, "big"))
                dst.write(data)
            src.seek(audio_at)
            shutil.copyfileobj(src, dst, 1024 * 1024)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ запись: M4A / MP4 (атомы ilst)

def _atom(typ: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + typ + body


def _data_atom(flags: int, payload: bytes) -> bytes:
    return _atom(b"data", struct.pack(">II", flags, 0) + payload)


def _ilst(meta: Meta, cover: Optional[bytes]) -> bytes:
    items: List[bytes] = []
    txt = [(b"\xa9nam", "title"), (b"\xa9ART", "artist"), (b"\xa9alb", "album"), (b"aART", "albumartist"),
           (b"\xa9gen", "genre")]
    for typ, key in txt:
        if meta.get(key):
            items.append(_atom(typ, _data_atom(1, meta[key].encode("utf-8"))))
    if meta.get("date"):
        items.append(_atom(b"\xa9day", _data_atom(1, meta["date"].encode("utf-8"))))

    def num(v) -> int:
        try:
            return max(0, min(65535, int(v)))
        except (TypeError, ValueError):
            return 0
    if meta.get("track"):
        items.append(_atom(b"trkn", _data_atom(0, struct.pack(">HHHH", 0, num(meta["track"]), num(meta.get("tracktotal")), 0))))
    if meta.get("disc"):
        items.append(_atom(b"disk", _data_atom(0, struct.pack(">HHH", 0, num(meta["disc"]), num(meta.get("disctotal"))))))
    if meta.get("bpm") and num(meta["bpm"]):
        items.append(_atom(b"tmpo", _data_atom(21, struct.pack(">H", num(meta["bpm"])))))

    def free(name: str, val: str) -> bytes:
        return _atom(b"----", _atom(b"mean", b"\x00\x00\x00\x00" + b"com.apple.iTunes")
                     + _atom(b"name", b"\x00\x00\x00\x00" + name.encode()) + _data_atom(1, val.encode("utf-8")))
    if meta.get("label"):
        items.append(free("LABEL", meta["label"]))
    if meta.get("isrc"):
        items.append(free("ISRC", meta["isrc"]))
    arts = [x for x in (meta.get("artists") or "").split(ARTISTS_SEP) if x]
    if arts:
        items.append(free("ARTISTS", "; ".join(arts)))
    if meta.get("source"):
        items.append(free("SOURCE", meta["source"]))
    items.append(free(MARKER, MARKER_VER))
    if cover:
        items.append(_atom(b"covr", _data_atom(14 if cover[:4] == b"\x89PNG" else 13, cover)))
    return _atom(b"ilst", b"".join(items))


def _mp4_children(buf: bytes, start: int, end: int):
    """[(тип, начало атома, конец атома, начало тела)] — вложенные атомы в buf[start:end]."""
    out, p = [], start
    while p + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[p:p + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", buf[p + 8:p + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - p
        if size < hdr or p + size > end:
            break
        out.append((typ, p, p + size, p + hdr))
        p += size
    return out


def _mp4_top(f, total: int):
    """Атомы верхнего уровня файла: [(тип, смещение, размер)] — без чтения тел."""
    out, p = [], 0
    while p + 8 <= total:
        f.seek(p)
        h = f.read(16)
        size, typ = struct.unpack(">I4s", h[:8])
        if size == 1:
            size = struct.unpack(">Q", h[8:16])[0]
        elif size == 0:
            size = total - p
        if size < 8 or p + size > total:
            break
        out.append((typ, p, size))
        p += size
    return out


def _shift_offsets(moov: bytearray, delta: int) -> None:
    """Сдвиг таблиц смещений чанков (stco/co64) на delta — когда moov лежит перед mdat и меняет размер."""
    def walk(start: int, end: int, path: Tuple[bytes, ...]) -> None:
        for typ, a, b, body in _mp4_children(bytes(moov), start, end):
            if typ in (b"trak", b"mdia", b"minf", b"stbl"):
                walk(body, b, path + (typ,))
            elif typ in (b"stco", b"co64"):
                n = struct.unpack(">I", moov[body + 4:body + 8])[0]
                w, fmt = (4, ">I") if typ == b"stco" else (8, ">Q")
                for i in range(n):
                    o = body + 8 + i * w
                    moov[o:o + w] = struct.pack(fmt, struct.unpack(fmt, moov[o:o + w])[0] + delta)
    walk(8, len(moov), ())


def _write_m4a(path: str, meta: Meta, cover: Optional[bytes]) -> None:
    total = os.path.getsize(path)
    tmp = path + ".tag.tmp"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            top = _mp4_top(src, total)
            moov_i = next((i for i, a in enumerate(top) if a[0] == b"moov"), -1)
            if moov_i < 0:
                raise ValueError("нет moov")
            _t, moff, msize = top[moov_i]
            src.seek(moff)
            old = src.read(msize)
            if old[4:8] != b"moov" or struct.unpack(">I", old[:4])[0] == 1:
                raise ValueError("moov с 64-битным размером не поддерживается")
            hdlr = _atom(b"hdlr", b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + b"mdir" + b"appl" + b"\x00" * 8 + b"\x00")
            new_meta = _atom(b"meta", b"\x00\x00\x00\x00" + hdlr + _ilst(meta, cover))
            kids = _mp4_children(old, 8, len(old))
            body = b""
            udta_done = False
            for typ, a, b, bd in kids:
                if typ == b"udta":                          # старый meta внутри udta заменяем, остальное сохраняем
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
                        raise ValueError("файл оборван")
                    dst.write(chunk)
                    left -= len(chunk)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ============================================================ публичное API: запись / проверка

def write_tags(path: str, meta: Meta, cover_jpeg: Optional[bytes]) -> bool:
    """Вшивает теги и обложку. True — записано; False — формат не поддерживается (ogg/wav остаются как есть)."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head[:4] == b"fLaC":
        _write_flac(path, meta, cover_jpeg)
        return True
    if head[4:8] == b"ftyp":
        _write_m4a(path, meta, cover_jpeg)
        return True
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        _write_mp3(path, meta, cover_jpeg)
        return True
    return False


def marker_version(path: str) -> str:
    """Версия служебного маркера в файле ('' — наших тегов нет; '1' — теги старой версии)."""
    try:
        with open(path, "rb") as f:
            head = f.read(10)
            blob = b""
            if head[:4] == b"fLaC":
                for typ, off, ln in _flac_blocks(f) or []:
                    if typ == 4 and ln < 4 * 1024 * 1024:
                        f.seek(off)
                        blob = f.read(ln)
                        break
                m = re.search(MARKER.encode() + rb"=(\d+)", blob)
            elif head[4:8] == b"ftyp":
                for typ, off, size in _mp4_top(f, os.path.getsize(path)):
                    if typ == b"moov" and size < 64 * 1024 * 1024:
                        f.seek(off)
                        blob = f.read(size)
                        break
                m = re.search(MARKER.encode() + rb".{4}data.{8}(\d+)", blob, re.S)
            elif head[:3] == b"ID3":
                n = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
                f.seek(10)
                blob = f.read(min(n, 16 * 1024 * 1024))
                m = re.search(MARKER.encode() + rb"\x00(\d+)", blob)
            else:
                return ""
            if m:
                return m.group(1).decode()
            return "1" if MARKER.encode() in blob else ""
    except Exception as e:                                  # noqa: BLE001
        log.debug("marker_version %s: %s", path, e)
    return ""


def is_tagged(path: str) -> bool:
    """Теги этой версии программы уже вшиты (старая версия маркера — False: теги надо обновить)."""
    return marker_version(path) == MARKER_VER


def has_marker(path: str) -> bool:
    """Файл с нашим маркером любой версии (признак того, что файл дописан целиком нашей программой)."""
    return bool(marker_version(path))


def read_summary(path: str) -> Dict[str, str]:
    """Для отладки/проверки: основные теги файла (FLAC и ID3v2.3)."""
    out: Dict[str, str] = {}
    with open(path, "rb") as f:
        head = f.read(10)
        if head[:4] == b"fLaC":
            for typ, off, ln in _flac_blocks(f) or []:
                f.seek(off)
                d = f.read(ln)
                if typ == 4:
                    p = 4 + struct.unpack("<I", d[:4])[0]
                    n = struct.unpack("<I", d[p:p + 4])[0]
                    p += 4
                    for _ in range(n):
                        l = struct.unpack("<I", d[p:p + 4])[0]
                        k, _, v = d[p + 4:p + 4 + l].decode("utf-8", "replace").partition("=")
                        out[k.upper()] = v
                        p += 4 + l
                elif typ == 6:
                    out["PICTURE"] = f"{len(d)} bytes"
            return out
        if head[:3] == b"ID3":
            n = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
            d = f.read(n)
            p = 0
            while p + 10 <= len(d) and d[p] != 0:
                fid = d[p:p + 4].decode("latin-1")
                ln = struct.unpack(">I", d[p + 4:p + 8])[0]
                b = d[p + 10:p + 10 + ln]
                if fid == "APIC":
                    out[fid] = f"{len(b)} bytes"
                elif b[:1] == b"\x01":
                    out[fid] = b[1:].decode("utf-16", "replace")
                else:
                    out[fid] = b[1:].decode("latin-1", "replace")
                p += 10 + ln
    return out



# ============================================================ чтение тегов (для сверки с USB)

def _fix_text(b: bytes, enc: int) -> str:
    """Текст ID3 по байту кодировки; «latin-1» с кириллицей в cp1251 (частая беда старых тегов) чиним."""
    try:
        if enc == 1:
            return b.decode("utf-16", "replace")
        if enc == 2:
            return b.decode("utf-16-be", "replace")
        if enc == 3:
            return b.decode("utf-8", "replace")
    except Exception:                                       # noqa: BLE001
        return ""
    hi = sum(1 for x in b if x >= 0x80)
    if hi >= 2:
        try:
            t = b.decode("cp1251")
            non_ascii = [c for c in t if ord(c) > 127]
            if non_ascii and sum(1 for c in non_ascii if "\u0400" <= c <= "\u04ff") * 2 >= len(non_ascii):
                return t
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1", "replace")


def _id3_text(body: bytes) -> str:
    if not body:
        return ""
    enc, data = body[0], body[1:]
    if enc in (1, 2):
        step = 2
        parts = []
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            bom, data = data[:2], data[2:]
        else:
            bom = b""
        i = 0
        while i <= len(data):
            j = i
            while j + 1 < len(data) and not (data[j] == 0 and data[j + 1] == 0):
                j += 2
            parts.append(data[i:j])
            i = j + 2
            if j + 1 >= len(data):
                break
        txts = [_fix_text(bom + p if p else p, enc) for p in parts if p]
    else:
        txts = [_fix_text(p, enc) for p in data.split(b"\x00") if p]
    return ", ".join(t.strip() for t in txts if t.strip())


def _read_id3(f) -> Dict[str, str]:
    out: Dict[str, str] = {}
    f.seek(0)
    h = f.read(10)
    if len(h) < 10 or h[:3] != b"ID3":
        return out
    ver = h[3]
    size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
    end = 10 + min(size, 32 * 1024 * 1024)
    if h[5] & 0x40 and ver >= 3:                            # расширенный заголовок
        ex = f.read(4)
        if len(ex) == 4:
            exl = ((ex[0] << 21) | (ex[1] << 14) | (ex[2] << 7) | ex[3]) if ver == 4 else int.from_bytes(ex, "big") + 4
            f.seek(10 + (exl if ver == 4 else exl))
    ids = {"TIT2": "title", "TPE1": "artist", "TALB": "album", "TPE2": "albumartist", "TRCK": "track",
           "TT2": "title", "TP1": "artist", "TAL": "album", "TP2": "albumartist", "TRK": "track"}
    while f.tell() + (6 if ver == 2 else 10) <= end:
        if ver == 2:
            fh = f.read(6)
            if len(fh) < 6 or fh[0] == 0:
                break
            fid, ln = fh[:3].decode("latin-1"), int.from_bytes(fh[3:6], "big")
        else:
            fh = f.read(10)
            if len(fh) < 10 or fh[0] == 0:
                break
            fid = fh[:4].decode("latin-1")
            ln = ((fh[4] << 21) | (fh[5] << 14) | (fh[6] << 7) | fh[7]) if ver == 4 else int.from_bytes(fh[4:8], "big")
        if ln <= 0 or f.tell() + ln > end + 1:
            break
        if fid in ids and ln < 65536:
            k = ids[fid]
            if k not in out:
                out[k] = _id3_text(f.read(ln))
        else:
            f.seek(ln, 1)
    if out.get("track"):
        out["track"] = out["track"].split("/")[0].strip()
    return out


def _read_id3v1(f, size: int) -> Dict[str, str]:
    if size < 128:
        return {}
    f.seek(size - 128)
    b = f.read(128)
    if b[:3] != b"TAG":
        return {}
    g = lambda x: _fix_text(x.split(b"\x00")[0].rstrip(), 0).strip()
    return {k: v for k, v in (("title", g(b[3:33])), ("artist", g(b[33:63])), ("album", g(b[63:93]))) if v}


def _read_flac_tags(f) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for typ, off, ln in _flac_blocks(f) or []:
        if typ != 4 or ln > 4 * 1024 * 1024:
            continue
        f.seek(off)
        d = f.read(ln)
        p = 4 + struct.unpack("<I", d[:4])[0]
        n = struct.unpack("<I", d[p:p + 4])[0]
        p += 4
        m = {"TITLE": "title", "ARTIST": "artist", "ALBUM": "album", "ALBUMARTIST": "albumartist",
             "TRACKNUMBER": "track"}
        for _ in range(n):
            l = struct.unpack("<I", d[p:p + 4])[0]
            k, _, v = d[p + 4:p + 4 + l].decode("utf-8", "replace").partition("=")
            if k.upper() in m and m[k.upper()] not in out and v.strip():
                out[m[k.upper()]] = v.strip()
            p += 4 + l
        break
    if out.get("track"):
        out["track"] = out["track"].split("/")[0].strip()
    return out


def _read_m4a_tags(f, total: int) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for typ, off, size in _mp4_top(f, total):
        if typ != b"moov" or size > 16 * 1024 * 1024:
            continue
        f.seek(off)
        buf = f.read(size)
        m = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album", b"aART": "albumartist"}

        def walk(start: int, end: int) -> None:
            for t, a, b, body in _mp4_children(buf, start, end):
                if t in (b"udta", b"meta", b"ilst"):
                    walk(body + (4 if t == b"meta" else 0), b)
                elif t in m and m[t] not in out:
                    for t2, a2, b2, bd2 in _mp4_children(buf, body, b):
                        if t2 == b"data":
                            v = buf[bd2 + 8:b2].decode("utf-8", "replace").strip()
                            if v:
                                out[m[t]] = v
        walk(8, len(buf))
        break
    return out


def read_tags(path: str) -> Dict[str, str]:
    """{title, artist, album, albumartist, track} из тегов файла (MP3 ID3v2/v1, FLAC, M4A); пусто — если тегов нет."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(8)
            f.seek(0)
            if head[:4] == b"fLaC":
                return _read_flac_tags(f)
            if head[4:8] == b"ftyp":
                return _read_m4a_tags(f, size)
            out = _read_id3(f)
            if not (out.get("title") and out.get("artist")):
                v1 = _read_id3v1(f, size)
                for k, v in v1.items():
                    out.setdefault(k, v)
            return out
    except Exception as e:                                  # noqa: BLE001
        log.debug("read_tags %s: %s", path, e)
        return {}

# ============================================================ сбор метаданных по площадкам

def _year(s) -> str:
    m = re.search(r"(\d{4})", str(s or ""))
    return m.group(1) if m else ""


def _date(s) -> str:
    """'2019-05-24T00:00:00+03:00' / '2019-05-24' / '2019' → 'YYYY-MM-DD' или 'YYYY'."""
    m = re.match(r"\s*(\d{4})(?:-(\d{2})-(\d{2}))?", str(s or ""))
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m.group(2) else m.group(1)


def _names(v) -> str:
    out = []
    for x in v or []:
        n = (x.get("name") or x.get("title") or "") if isinstance(x, dict) else str(x or "")
        n = n.strip()
        if n and n not in out:
            out.append(n)
    return ", ".join(out)


_FEAT_WORDS = r"(?:feat\.?|ft\.?|featuring|при\s+уч(?:астии|\.)?|с\s+уч(?:астием|\.)?)"
_FEAT_BLOCK_RE = re.compile(r"[\(\[]\s*(?:" + _FEAT_WORDS + r"|with)\s+([^\)\]]+?)\s*[\)\]]", re.I)
_FEAT_TRAIL_RE = re.compile(r"\s+" + _FEAT_WORDS + r"\s+(.+?)\s*$", re.I)
_NAME_SPLIT_RE = re.compile(r"\s*(?:,|;|&|\+|\s/\s|\s+x\s+|\s+and\s+|\s+и\s+)\s*", re.I)


def _nk(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").casefold().replace("ё", "е"))


def _uniq_names(names) -> List[str]:
    out: List[str] = []
    seen = set()
    for n in names or []:
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        k = _nk(n)
        if n and k and k not in seen:
            seen.add(k)
            out.append(n)
    return out


def join_names(names) -> str:
    """['A'] → 'A'; ['A','B'] → 'A & B'; ['A','B','C'] → 'A, B & C'."""
    n = _uniq_names(names)
    if len(n) <= 2:
        return " & ".join(n)
    return ", ".join(n[:-1]) + " & " + n[-1]


def _feat_in_title(title: str) -> List[str]:
    names: List[str] = []
    for m in _FEAT_BLOCK_RE.finditer(title or ""):
        names += _NAME_SPLIT_RE.split(m.group(1))
    if not names:
        m = _FEAT_TRAIL_RE.search(title or "")
        if m:
            names += _NAME_SPLIT_RE.split(m.group(1))
    return _uniq_names(names)


def compose_names(title: str, main, feat) -> Tuple[str, str, List[str]]:
    """(строка исполнителей «A & B», название с «(feat. X)», список всех исполнителей).

    Основные исполнители (Main) идут в artist через « & »; приглашённые (Featured) — в название «Title (feat. X & Y)»,
    если их там ещё нет. Имена из «(feat. …)» в названии считаются приглашёнными и из основных убираются."""
    main0 = _uniq_names(main)
    in_title = _feat_in_title(title)
    feat_l = _uniq_names(list(feat or []) + in_title)
    fk = {_nk(x) for x in feat_l}
    main_l = [x for x in main0 if _nk(x) not in fk] or main0[:1]
    feat_l = [x for x in feat_l if _nk(x) not in {_nk(m) for m in main_l}]
    new_title = (title or "").strip()
    if feat_l and not in_title and new_title:
        new_title = f"{new_title} (feat. {join_names(feat_l)})"
    return join_names(main_l), new_title, _uniq_names(main_l + feat_l)


def _parse_artist_string(artist: str) -> Tuple[List[str], List[str]]:
    """Строка без структуры: «A feat. B & C» → (['A'], ['B', 'C']). Остальное остаётся как есть (одно имя)."""
    a = (artist or "").strip()
    if not a:
        return [], []
    m = re.search(r"\s+" + _FEAT_WORDS + r"\s+(.+)$", a, re.I)
    if m:
        return [a[:m.start()].strip()], _uniq_names(_NAME_SPLIT_RE.split(m.group(1)))
    return [a], []


def _name_list(v) -> List[str]:
    out: List[str] = []
    for x in v or []:
        n = (x.get("name") or x.get("title") or "") if isinstance(x, dict) else str(x or "")
        if n.strip():
            out.append(n.strip())
    return out


def _put_roles(meta: Meta, main, feat) -> None:
    """Сохранить роли исполнителей (collect() превратит их в artist / название / ARTISTS)."""
    m, f = _uniq_names(main), _uniq_names(feat)
    if m:
        meta["_main"] = ARTISTS_SEP.join(m)
    if f:
        meta["_feat"] = ARTISTS_SEP.join(f)


def _put(meta: Meta, key: str, val) -> None:
    v = str(val).strip() if val not in (None, "") else ""
    if v and v != "0":
        meta[key] = v


def _collect_deezer(cl, tid: str, meta: Meta) -> Optional[bytes]:
    time.sleep(0.12)                                        # публичный API: ~50 запросов / 5 с
    r = cl.session.get(f"https://api.deezer.com/track/{tid}", timeout=10).json()
    if not isinstance(r, dict) or r.get("error"):
        return None
    alb = r.get("album") or {}
    main, feat = [], []
    for c in r.get("contributors") or []:
        nm = (c.get("name") or "").strip() if isinstance(c, dict) else ""
        if nm:
            (feat if str(c.get("role") or "").lower().startswith("feat") else main).append(nm)
    _put_roles(meta, main or [(r.get("artist") or {}).get("name")], feat)
    _put(meta, "title", meta.get("title") or r.get("title"))
    _put(meta, "artist", meta.get("artist") or (r.get("artist") or {}).get("name"))
    _put(meta, "album", meta.get("album") or alb.get("title"))
    _put(meta, "track", r.get("track_position"))
    _put(meta, "disc", r.get("disk_number"))
    _put(meta, "isrc", r.get("isrc"))
    _put(meta, "bpm", int(r["bpm"]) if r.get("bpm") else "")
    _put(meta, "date", _date(r.get("release_date") or alb.get("release_date")))
    if alb.get("id"):
        time.sleep(0.12)
        try:
            a = cl.session.get(f"https://api.deezer.com/album/{alb['id']}", timeout=10).json()
            if isinstance(a, dict) and not a.get("error"):
                _put(meta, "genre", ", ".join(g.get("name", "") for g in (a.get("genres") or {}).get("data") or [] if g.get("name")))
                _put(meta, "label", a.get("label"))
                _put(meta, "tracktotal", a.get("nb_tracks"))
                _put(meta, "albumartist", (a.get("artist") or {}).get("name"))
                if not meta.get("date"):
                    _put(meta, "date", _date(a.get("release_date")))
        except Exception as e:                              # noqa: BLE001
            log.debug("deezer album meta: %s", e)
    for u in (alb.get("cover_xl"), alb.get("cover_big"), alb.get("cover_medium")):
        data = _get_bytes(u or "")
        if data:
            return data
    return None


def _collect_yandex_like(cl, tid: str, meta: Meta) -> Optional[bytes]:
    """Яндекс.Музыка и КИОН — один и тот же формат /tracks."""
    res = cl._post("/tracks", {"track-ids": str(tid), "with-positions": "False"})
    if isinstance(res, list) and res and isinstance(res[0], dict):
        t = res[0]
        albums = [a for a in (t.get("albums") or []) if isinstance(a, dict)]
        a = albums[0] if albums else {}
        main, feat, nxt_feat = [], [], False
        for it in t.get("decomposed") or []:
            if isinstance(it, str):
                nxt_feat = bool(re.search(r"feat|ft\.|при уч|featuring", it, re.I))
            elif isinstance(it, dict) and it.get("name"):
                (feat if nxt_feat else main).append(it["name"])
                nxt_feat = False
        if not main:
            main, feat = _name_list(t.get("artists")), []
        _put_roles(meta, main, feat)
        _put(meta, "title", meta.get("title") or t.get("title"))
        _put(meta, "artist", meta.get("artist") or _names(t.get("artists")))
        _put(meta, "album", meta.get("album") or a.get("title"))
        _put(meta, "albumartist", _names(a.get("artists")))
        pos = a.get("trackPosition") or {}
        _put(meta, "track", pos.get("index"))
        _put(meta, "disc", pos.get("volume"))
        _put(meta, "tracktotal", a.get("trackCount"))
        _put(meta, "genre", a.get("genre") or t.get("genre"))
        _put(meta, "date", _date(a.get("releaseDate")) or _year(a.get("year")))
        labels = a.get("labels") or []
        _put(meta, "label", _names(labels) if labels and isinstance(labels[0], dict) else ", ".join(str(x) for x in labels))
    for size in ("1000x1000", "600x600", "400x400"):
        data = _get_bytes(cl.get_cover_url(tid, size) or "")
        if data:
            return data
    return None


def _dig(d, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, "", [], {}):
            return d[k]
    return None


def _collect_zvuk(cl, tid: str, meta: Meta) -> Optional[bytes]:
    """Звук: поля берём из «tiny»-API максимально терпимо (схема нигде не задокументирована)."""
    try:
        res = cl._tiny_get("tracks", {"ids": str(tid)})
        items = res.get("tracks") if isinstance(res, dict) and "tracks" in res else res
        if isinstance(items, dict):
            items = items.get(str(tid)) or list(items.values())
        t = None
        for x in (items if isinstance(items, list) else [items]):
            if isinstance(x, dict) and str(x.get("id")) == str(tid):
                t = x
        if t:
            rel = t.get("release") if isinstance(t.get("release"), dict) else {}
            _put(meta, "track", _dig(t, "position", "track_num", "number"))
            _put(meta, "disc", _dig(t, "disc", "disc_number", "cd"))
            g = _dig(t, "genres", "genre") or _dig(rel, "genres", "genre")
            _put(meta, "genre", _names(g) if isinstance(g, list) else (g if isinstance(g, str) else ""))
            _put(meta, "date", _date(_dig(rel, "date", "release_date") or _dig(t, "release_date", "date", "year")))
            lab = _dig(rel, "label", "label_title")
            _put(meta, "label", lab.get("title") if isinstance(lab, dict) else lab)
            _put(meta, "tracktotal", _dig(rel, "tracks_count", "track_count"))
            ra = _dig(rel, "artists")
            if isinstance(ra, list):
                _put(meta, "albumartist", _names(ra))
            ta = _dig(t, "artists", "artist_names")
            if isinstance(ta, list):
                _put_roles(meta, _name_list(ta), [])
    except Exception as e:                                  # noqa: BLE001
        log.debug("zvuk meta: %s", e)
    for size in ("1000x1000", "600x600", "400x400"):
        data = _get_bytes(cl.get_cover_url(tid, size) or "", referer="https://zvuk.com/")
        if data:
            return data
    return None


_OG_RE = (
    re.compile(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', re.I),
    re.compile(r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)', re.I),
)


def _collect_drivemusic(cl, tid: str, meta: Meta) -> Optional[bytes]:
    from urllib.parse import urljoin
    page = getattr(cl, "_page_cache", {}).get(tid)
    if not page:
        return None
    body = cl._get(page, referer=cl.base)
    if not body:
        return None
    for rx in _OG_RE:
        m = rx.search(body)
        if m:
            return _get_bytes(urljoin(page, m.group(1).replace("&amp;", "&")), referer=cl.base)
    return None


def _collect_zaycev(cl, tid: str, meta: Meta) -> Optional[bytes]:
    t = cl.get_cached_track(tid) if hasattr(cl, "get_cached_track") else None
    if t is not None:
        _put(meta, "album", meta.get("album") or getattr(t, "album", ""))
    return _get_bytes(cl.get_cover_url(tid) or "", referer="https://zaycev.net/")


_COLLECTORS = {"deezer": _collect_deezer, "yandex": _collect_yandex_like, "kion": _collect_yandex_like,
               "zvuk": _collect_zvuk, "drivemusic": _collect_drivemusic, "zaycev": _collect_zaycev}


_SOURCE_TPL = {
    "deezer": "https://www.deezer.com/track/{}",
    "yandex": "https://music.yandex.ru/track/{}",
    "zvuk": "https://zvuk.com/track/{}",
    "kion": "https://music.mts.ru/track/{}",
}


def source_url(site: str, tid: str, page_url: str = "") -> str:
    """Ссылка на страницу трека на площадке, откуда он скачан (тег SOURCE). page_url (страница трека, известная
    из поиска/каталога) — точнее всего; иначе ссылка по id для площадок, где она строится из id."""
    pu = (page_url or "").strip()
    if pu.startswith(("http://", "https://")):
        return pu
    tpl = _SOURCE_TPL.get((site or "").lower())
    tid = str(tid or "").strip()
    if tpl and tid:
        return tpl.format(tid.rsplit("/", 1)[-1])
    return ""


def collect(site: str, tid: str, client, hints: Optional[dict] = None) -> Tuple[Meta, Optional[bytes]]:
    """(теги, обложка 500x500 JPEG). Всё best effort: что площадка не отдала — просто не пишется.

    ``hints`` — то, что уже известно вызывающему (artist, title, album, albumartist, track, tracktotal, disc,
    disctotal): имеет приоритет над ответом API, чтобы теги совпадали с именем файла и альбомом из списка."""
    hints = hints or {}
    meta: Meta = {}
    for k in ("title", "artist", "album", "albumartist", "track", "tracktotal", "disc", "disctotal", "date", "genre"):
        _put(meta, k, hints.get(k))
    raw: Optional[bytes] = None
    fn = _COLLECTORS.get(site)
    if fn is not None and client is not None:
        try:
            # то, что пришло из списка, не затираем: collector пишет в meta только недостающее или «только-API» поля
            api: Meta = dict(meta)
            raw = fn(client, str(tid), api)
            for k, v in api.items():
                if k in ("title", "artist", "album") and meta.get(k):
                    continue
                if k in ("track", "tracktotal", "disc", "disctotal", "albumartist") and hints.get(k):
                    continue                                 # номер из самого альбома надёжнее
                meta[k] = v
        except Exception as e:                              # noqa: BLE001
            log.warning("метаданные %s/%s: %s", site, tid, e)
    # исполнители: роли площадки (Main/Featured) → «A & B» в artist, «(feat. X)» в названии, список в ARTISTS
    main = [x for x in meta.pop("_main", "").split(ARTISTS_SEP) if x]
    feat = [x for x in meta.pop("_feat", "").split(ARTISTS_SEP) if x]
    if not main:                                            # площадка ролей не отдала — разбираем строку «A feat. B»
        main, feat2 = _parse_artist_string(meta.get("artist", ""))
        feat += feat2
    if main:
        art_s, new_title, arts = compose_names(meta.get("title", ""), main, feat)
        if art_s:
            meta["artist"] = art_s
        if new_title:
            meta["title"] = new_title
        if arts:
            meta["artists"] = ARTISTS_SEP.join(arts)
    cover = prepare_cover(raw) if raw else None
    if not meta.get("source"):
        src = source_url(site, tid, (hints or {}).get("page_url") or "")
        if src:
            meta["source"] = src
    return meta, cover



# ============================================================ теги в потоке (скачивание на телефон / в браузер)

def tag_stream(chunks, meta: Meta, cover: Optional[bytes]):
    """Вставить теги и обложку в поток MP3/FLAC на лету — без временного файла (на роутере /tmp — это ОЗУ).
    Старые теги из начала потока (ID3v2 / блоки FLAC VORBIS_COMMENT, PICTURE, PADDING) заменяются нашими.
    Другие форматы (M4A, OGG…) и всё непонятное отдаются как есть."""
    it = iter(chunks)
    buf = bytearray()
    limit = 24 * 1024 * 1024                                 # больше — не метаданные, а что-то не то: отдаём как есть

    def need(n: int) -> bool:
        while len(buf) < n:
            c = next(it, None)
            if c is None:
                return False
            if c:
                buf.extend(c)
        return True

    def passthrough():
        if buf:
            yield bytes(buf)
        for c in it:
            if c:
                yield c

    need(10)
    head = bytes(buf[:10])
    if head[:4] == b"fLaC":
        pos, blocks = 4, []
        while True:
            if not need(pos + 4):
                yield from passthrough()
                return
            h = buf[pos:pos + 4]
            last, typ, ln = bool(h[0] & 0x80), h[0] & 0x7F, int.from_bytes(h[1:4], "big")
            if pos + 4 + ln > limit or not need(pos + 4 + ln):
                yield from passthrough()
                return
            blocks.append((typ, bytes(buf[pos + 4:pos + 4 + ln])))
            pos += 4 + ln
            if last:
                break
        keep = [(t, d) for t, d in blocks if t not in (1, 4, 6)]
        keep.append((4, _vorbis_block(meta)))
        if cover:
            keep.append((6, _picture_block(cover)))
        keep.append((1, b"\x00" * 256))
        out = bytearray(b"fLaC")
        for i, (t, d) in enumerate(keep):
            out += bytes([(0x80 if i == len(keep) - 1 else 0) | t]) + len(d).to_bytes(3, "big") + d
        yield bytes(out)
        rest = bytes(buf[pos:])
        if rest:
            yield rest
        for c in it:
            if c:
                yield c
        return
    skip = 0
    if head[:3] == b"ID3" and len(head) == 10 and head[3] in (2, 3, 4) and all(b < 0x80 for b in head[6:10]):
        skip = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]) + (10 if head[5] & 0x10 else 0)
        if skip > limit or not need(skip + 2):
            yield from passthrough()
            return
        b0, b1 = buf[skip], buf[skip + 1]
        if not (b0 == 0xFF and (b1 & 0xE0) == 0xE0):
            yield from passthrough()                          # за ID3 не MP3-кадр — не трогаем
            return
    elif not (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        yield from passthrough()                              # не MP3 и не FLAC
        return
    body = _id3_frames(meta, cover) + b"\x00" * 512
    yield b"ID3" + b"\x03\x00" + b"\x00" + _id3_size(len(body)) + body
    rest = bytes(buf[skip:])
    if rest:
        yield rest
    for c in it:
        if c:
            yield c
