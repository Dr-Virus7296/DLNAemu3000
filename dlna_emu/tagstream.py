"""Транслит тегов (артист / трек / альбом …), которые ресивер читает из самого аудиопотока.

Ресивер не только берёт названия из DIDL (списки папок), но и после начала воспроизведения сам читает
теги из файла/потока (ID3v2/ID3v1 в MP3, Vorbis comment во FLAC, ilst в M4A) и показывает их на дисплее.
Если в настройках включён «Транслит», то на лету, при отдаче потока ресиверу, мы подменяем кириллицу в этих
тегах латиницей. Файлы на USB и потоки площадок не меняются, веб-панель видит оригинальные названия.

Главное правило — **размер потока не меняется ни на байт**: Content-Length, Range, перемотка и
смещения внутри файла остаются прежними. Для этого переписанный заголовок тегов дополняется
до исходной длины (ID3 — нулевым padding, FLAC — блоком PADDING, M4A — атомом ``free``).
Если новые теги всё же не влезают (почти не бывает), сначала выбрасывается встроенная обложка
(ресивер берёт обложку из DIDL, albumArtURI), а если и так не влезает — теги отдаются как были.

Любая ошибка разбора → данные уходят без изменений: поток из-за тегов не ломается.

Форматы: MP3 (ID3v2.2/2.3/2.4 + ID3v1 в конце), FLAC, M4A/MP4/AAC-в-mp4. Остальное (ogg, wav, «голый» AAC и т.п.)
отдаётся как есть.
"""
from __future__ import annotations

import logging
import re
import struct
from typing import List, Optional, Tuple

from .translit import translit_always

log = logging.getLogger("dlna_emu.tagstream")

HEAD_CAP = 16 * 1024 * 1024          # больше этого заголовок не буферизуем (отдаём как есть)
_CYR_RE = re.compile("[Ѐ-ӿ]")


def _has_cyr(s: str) -> bool:
    return bool(_CYR_RE.search(s))


# ============================================================ ID3v2

_ID3_TEXT_V3 = {b"TIT1", b"TIT2", b"TIT3", b"TPE1", b"TPE2", b"TPE3", b"TCOM", b"TALB", b"TCON"}
_ID3_TEXT_V2 = {b"TT1", b"TT2", b"TT3", b"TP1", b"TP2", b"TP3", b"TCM", b"TAL", b"TCO"}
# что можно выбросить, если теги не влезли (обложка и прочий «вес»)
_ID3_DROPPABLE = {b"APIC", b"PIC", b"GEOB", b"GEO", b"PRIV", b"USLT", b"ULT", b"SYLT", b"SLT", b"COMM",
                  b"COM", b"UFID", b"UFI", b"TXXX", b"TXX", b"WXXX", b"WXX", b"MCDI", b"MCI"}


def _syncsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _to_syncsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def _dec_latin(b: bytes) -> str:
    """ISO-8859-1 в ID3 часто врёт: русские теги там лежат в cp1251."""
    if any(x >= 0x80 for x in b):
        try:
            t = b.decode("cp1251")
            na = [c for c in t if ord(c) > 127]
            if na and sum(1 for c in na if "Ѐ" <= c <= "ӿ") * 2 >= len(na):
                return t
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


def _id3_decode(enc: int, data: bytes) -> str:
    if enc == 0:
        return _dec_latin(data)
    if enc == 1:
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return data.decode("utf-16").replace("﻿", "")
        return data.decode("utf-16-le")
    if enc == 2:
        return data.decode("utf-16-be")
    if enc == 3:
        return data.decode("utf-8")
    raise ValueError("enc")


def _id3_new_text(data: bytes, ver: int) -> Optional[bytes]:
    """Тело текстового кадра (байт кодировки + текст) → то же с транслитом; None — менять нечего."""
    if len(data) < 2:
        return None
    try:
        txt = _id3_decode(data[0], data[1:])
    except Exception:                                       # noqa: BLE001
        return None
    if not _has_cyr(txt):
        return None
    new = translit_always(txt)
    try:
        return b"\x00" + new.encode("latin-1")             # самый совместимый вариант
    except UnicodeEncodeError:
        pass
    if ver == 4:
        return b"\x03" + new.encode("utf-8")
    return b"\x01\xff\xfe" + new.encode("utf-16-le")


def _rewrite_id3v2(region: bytes, complete: bool) -> bytes:
    """region — начало потока (ID3-заголовок). complete=True: тег целиком (с padding) — полная пересборка;
    False: тег обрезан (Range) — правим только целиком уместившиеся кадры, каждый с дополнением до прежней длины."""
    n = len(region)
    if n < 10 or region[:3] != b"ID3":
        return region
    ver, flags = region[3], region[5]
    if ver not in (2, 3, 4) or flags & 0x80 or (ver == 2 and flags & 0x40):
        return region                                       # unsynchronisation / сжатие — не трогаем
    if any(b & 0x80 for b in region[6:10]):
        return region
    size = _syncsafe(region[6:10])
    body_end = 10 + size
    total = body_end + (10 if (ver == 4 and flags & 0x10) else 0)
    if complete and n < total:
        return region
    hl = 6 if ver == 2 else 10
    pos = 10
    if ver >= 3 and flags & 0x40:                           # расширенный заголовок
        if n < 14:
            return region
        exl = _syncsafe(region[10:14]) if ver == 4 else int.from_bytes(region[10:14], "big") + 4
        pos = 10 + exl
        if pos > min(n, body_end):
            return region
    prefix_end = pos
    limit = min(n, body_end)
    text_ids = _ID3_TEXT_V2 if ver == 2 else _ID3_TEXT_V3

    frames: List[list] = []          # [id, header(bytes), data(bytes), changed]
    while pos + hl <= limit:
        if region[pos] == 0:
            break
        if ver == 2:
            fid = region[pos:pos + 3]
            fsz = int.from_bytes(region[pos + 3:pos + 6], "big")
            skip = False
        else:
            fid = region[pos:pos + 4]
            if ver == 4:
                if any(b & 0x80 for b in region[pos + 4:pos + 8]):
                    return region
                fsz = _syncsafe(region[pos + 4:pos + 8])
                skip = bool(region[pos + 9] & 0x4F)
            else:
                fsz = int.from_bytes(region[pos + 4:pos + 8], "big")
                skip = bool(region[pos + 9] & 0xE0)
        if pos + hl + fsz > limit:
            if complete:
                return region                               # кадр вылез за тег — битый тег
            break                                           # обрезано Range'ем
        data = region[pos + hl:pos + hl + fsz]
        new = None
        if fid in text_ids and not skip:
            new = _id3_new_text(data, ver)
        frames.append([fid, region[pos:pos + hl], new if new is not None else data, new is not None, fsz])
        pos += hl + fsz
    frames_end = pos
    if not any(f[3] for f in frames):
        return region

    def _hdr(f: list) -> bytes:
        h = bytearray(f[1])
        ln = len(f[2])
        if ver == 2:
            h[3:6] = ln.to_bytes(3, "big")
        elif ver == 4:
            h[4:8] = _to_syncsafe(ln)
        else:
            h[4:8] = ln.to_bytes(4, "big")
        return bytes(h)

    if not complete:
        # обрезанный тег: каждый изменённый кадр — на прежнем месте и той же длины (хвост добиваем NUL)
        out = bytearray(region)
        p = prefix_end
        for f in frames:
            body_old = f[4]
            old_len = len(f[1]) + body_old
            if f[3]:
                nd = f[2]
                if len(nd) <= body_old:
                    pad = body_old - len(nd)
                    if nd[0] == 1 and pad % 2:
                        pad = -1
                    if pad >= 0:
                        nd = nd + b"\x00" * pad
                        out[p + len(f[1]):p + old_len] = nd
            p += old_len
        return bytes(out)

    # --- полный тег: пересборка + выравнивание до исходного размера ---
    rest = region[frames_end:body_end]
    if rest.strip(b"\x00"):
        return region                                       # после кадров не padding, а что-то странное
    prefix = region[10:prefix_end]

    def _size(fs: List[list]) -> int:
        return len(prefix) + sum(len(f[1]) + len(f[2]) for f in fs)

    if _size(frames) > size:
        cand = sorted((f for f in frames if f[0] in _ID3_DROPPABLE and not f[3]),
                      key=lambda f: (f[0] not in (b"APIC", b"PIC"), -len(f[2])))
        for f in cand:
            frames.remove(f)
            if _size(frames) <= size:
                break
        if _size(frames) > size:
            log.info("ID3: переписанные теги не влезли в %d Б — отдаю как есть", size)
            return region
    body = bytearray(prefix)
    for f in frames:
        body += _hdr(f) + f[2]
    body += b"\x00" * (size - len(body))
    return region[:10] + bytes(body) + region[body_end:total]


# ============================================================ ID3v1 (последние 128 байт)

def _rewrite_id3v1(tail: bytes) -> bytes:
    if len(tail) != 128 or tail[:3] != b"TAG":
        return tail
    out = bytearray(tail)
    changed = False
    for a, b in ((3, 33), (33, 63), (63, 93)):              # title, artist, album
        raw = bytes(tail[a:b]).split(b"\x00")[0].rstrip()
        if not raw or all(x < 0x80 for x in raw):
            continue
        t = _dec_latin(raw)
        if not _has_cyr(t):
            continue
        new = translit_always(t).encode("latin-1", "replace")[:30]
        out[a:b] = new + b"\x00" * (30 - len(new))
        changed = True
    return bytes(out) if changed else tail


# ============================================================ FLAC

_VC_KEYS = {"TITLE", "ARTIST", "ALBUM", "ALBUMARTIST", "ALBUM ARTIST", "GENRE", "COMPOSER", "PERFORMER",
            "CONDUCTOR", "ENSEMBLE", "ORIGINALARTIST", "SUBTITLE", "GROUPING", "WORK", "VERSION"}


def _vc_rewrite(data: bytes, pad_vendor: int = 0, probe: bool = False) -> Optional[bytes]:
    """Vorbis comment → с транслитом (None — менять нечего). pad_vendor — добавить пробелов в vendor."""
    try:
        p = 0
        vl = struct.unpack_from("<I", data, p)[0]
        p += 4
        vendor = data[p:p + vl]
        p += vl
        cnt = struct.unpack_from("<I", data, p)[0]
        p += 4
        items: List[bytes] = []
        changed = False
        for _ in range(cnt):
            ln = struct.unpack_from("<I", data, p)[0]
            p += 4
            raw = data[p:p + ln]
            p += ln
            if len(raw) != ln:
                return None
            k, eq, v = raw.partition(b"=")
            if eq and k.decode("ascii", "ignore").upper() in _VC_KEYS:
                try:
                    vs = v.decode("utf-8")
                except UnicodeDecodeError:
                    vs = ""
                if vs and _has_cyr(vs):
                    raw = k + b"=" + translit_always(vs).encode("utf-8")
                    changed = True
            items.append(raw)
        if not changed:
            return None
        if probe:
            return b""
        tail = data[p:]
        out = struct.pack("<I", vl + pad_vendor) + vendor + b" " * pad_vendor + struct.pack("<I", len(items))
        for raw in items:
            out += struct.pack("<I", len(raw)) + raw
        return out + tail
    except Exception:                                       # noqa: BLE001
        return None


def _flac_region_len(buf: bytes) -> Optional[int]:
    """Длина «fLaC + все блоки метаданных»: None — ещё не хватает байт, -1 — не FLAC/слишком большой."""
    if buf[:4] != b"fLaC":
        return -1
    pos = 4
    while True:
        if len(buf) < pos + 4:
            return None
        last = buf[pos] & 0x80
        ln = int.from_bytes(buf[pos + 1:pos + 4], "big")
        pos += 4 + ln
        if pos > HEAD_CAP:
            return -1
        if last:
            return pos
        if len(buf) < pos:                                  # данных следующего блока ещё нет
            return None


def _rewrite_flac(region: bytes, complete: bool) -> bytes:
    if region[:4] != b"fLaC":
        return region
    blocks: List[list] = []                                 # [type, data]
    pos, n = 4, len(region)
    last = False
    while pos + 4 <= n:
        hb = region[pos]
        ln = int.from_bytes(region[pos + 1:pos + 4], "big")
        if pos + 4 + ln > n:
            break
        blocks.append([hb & 0x7F, region[pos + 4:pos + 4 + ln], pos])
        pos += 4 + ln
        if hb & 0x80:
            last = True
            break
    if complete and (not last or pos != n):
        return region

    if not complete:
        # обрезано Range'ем: правим VORBIS_COMMENT только если он целиком есть и новый не длиннее (vendor добиваем пробелами)
        out = bytearray(region)
        for t, d, off in blocks:
            if t == 4:
                nv = _vc_rewrite(d)
                if nv is not None and len(nv) <= len(d):
                    nv = _vc_rewrite(d, pad_vendor=len(d) - len(nv))
                    if nv is not None and len(nv) == len(d):
                        out[off + 4:off + 4 + len(d)] = nv
        return bytes(out)

    vc_idx = [i for i, b in enumerate(blocks) if b[0] == 4]
    if not vc_idx:
        return region
    changed = False
    for i in vc_idx:
        nv = _vc_rewrite(blocks[i][1])
        if nv is not None:
            blocks[i][1] = nv
            changed = True
    if not changed:
        return region

    target = n - 4                                          # без «fLaC»
    def cur() -> int:
        return sum(4 + len(b[1]) for b in blocks)

    if cur() > target:                                      # 1) съедаем PADDING
        for b in blocks:
            if b[0] == 1 and cur() > target:
                b[1] = bytes(max(0, len(b[1]) - (cur() - target)))
    if cur() > target:                                      # 2) выбрасываем обложки (PICTURE), крупные первыми
        for b in sorted((b for b in blocks if b[0] == 6), key=lambda b: -len(b[1])):
            blocks.remove(b)
            if cur() <= target:
                break
    if cur() > target:
        log.info("FLAC: переписанные теги не влезли — отдаю как есть")
        return region
    diff = target - cur()
    if diff:                                                # добиваем до прежнего размера
        pads = [b for b in blocks if b[0] == 1]
        if pads:
            pads[0][1] = bytes(len(pads[0][1]) + diff)
        elif diff >= 4:
            blocks.append([1, bytes(diff - 4), 0])
        else:                                               # 1..3 байта: добавляем в vendor первого VORBIS_COMMENT
            d = blocks[vc_idx[0]][1]
            vl = struct.unpack_from("<I", d, 0)[0]
            blocks[vc_idx[0]][1] = struct.pack("<I", vl + diff) + d[4:4 + vl] + b" " * diff + d[4 + vl:]
    out = bytearray(b"fLaC")
    for k, b in enumerate(blocks):
        out += bytes([(0x80 if k == len(blocks) - 1 else 0) | b[0]]) + len(b[1]).to_bytes(3, "big") + b[1]
    if len(out) != n:
        return region
    return bytes(out)


# ============================================================ MP4 / M4A

_MP4_TEXT = {b"\xa9nam", b"\xa9ART", b"aART", b"\xa9alb", b"\xa9gen", b"\xa9wrt", b"\xa9grp"}
_MP4_SKIPPABLE_TOP = {b"ftyp", b"free", b"skip", b"wide", b"pdin", b"styp"}


def _mp4_kids(buf: bytes, start: int, end: int) -> List[Tuple[bytes, int, int, int]]:
    out, p = [], start
    while p + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[p:p + 8])
        hdr = 8
        if size == 1:
            if p + 16 > end:
                break
            size = struct.unpack(">Q", buf[p + 8:p + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - p
        if size < hdr or p + size > end:
            break
        out.append((typ, p, p + size, p + hdr))
        p += size
    return out


def _mp4_region_len(buf: bytes) -> Optional[int]:
    """Длина всего, что идёт до конца moov (если moov стоит раньше mdat), None — нужно больше байт, -1 — нет."""
    pos = 0
    while True:
        if len(buf) < pos + 8:
            return None
        size, typ = struct.unpack(">I4s", buf[pos:pos + 8])
        if size == 1:
            if len(buf) < pos + 16:
                return None
            size = struct.unpack(">Q", buf[pos + 8:pos + 16])[0]
        if size < 8:
            return -1
        if typ == b"moov":
            return pos + size if pos + size <= HEAD_CAP else -1
        if typ in _MP4_SKIPPABLE_TOP:
            pos += size
            if pos > HEAD_CAP:
                return -1
            continue
        return -1


def _mp4_ilst_rebuild(buf: bytes, kids, pad: int, drop_cover: bool) -> Tuple[bytes, bool]:
    """Новый ilst (с транслитом) → (байты, был ли изменён). pad — добить пробелами значение первого изменённого тега."""
    items: List[bytes] = []
    changed = False
    padded = False
    for typ, s, e, bs in kids:
        raw = buf[s:e]
        if drop_cover and typ == b"covr":
            changed = True
            continue
        if typ in _MP4_TEXT:
            sub = _mp4_kids(buf, bs, e)
            nb = b""
            ok = True
            mod = False
            for st, ss, se, sbs in sub:
                if st == b"data" and se - sbs >= 8 and struct.unpack(">I", buf[sbs:sbs + 4])[0] & 0xFFFFFF == 1:
                    try:
                        txt = buf[sbs + 8:se].decode("utf-8")
                    except UnicodeDecodeError:
                        ok = False
                        break
                    if _has_cyr(txt):
                        payload = translit_always(txt).encode("utf-8")
                        if pad and not padded:
                            payload += b" " * pad
                            padded = True
                        nb += struct.pack(">I4s", 8 + 8 + len(payload), b"data") + buf[sbs:sbs + 4] + buf[sbs + 4:sbs + 8] + payload
                        mod = True
                        continue
                nb += buf[ss:se]
            if ok and mod:
                raw = struct.pack(">I4s", 8 + len(nb), typ) + nb
                changed = True
        items.append(raw)
    body = b"".join(items)
    return struct.pack(">I4s", 8 + len(body), b"ilst") + body, changed


def _rewrite_mp4(region: bytes) -> bytes:
    kids = _mp4_kids(region, 0, len(region))
    moov = next((k for k in kids if k[0] == b"moov"), None)
    if not moov:
        return region
    udta = next((k for k in _mp4_kids(region, moov[3], moov[2]) if k[0] == b"udta"), None)
    if not udta:
        return region
    meta = next((k for k in _mp4_kids(region, udta[3], udta[2]) if k[0] == b"meta"), None)
    if not meta or meta[2] - meta[3] < 4:
        return region
    mk = _mp4_kids(region, meta[3] + 4, meta[2])           # meta — «полный» атом: 4 байта version/flags
    ilst = next((k for k in mk if k[0] == b"ilst"), None)
    if not ilst:
        return region
    avail_end = ilst[2]
    nxt = next((k for k in mk if k[1] == ilst[2] and k[0] == b"free"), None)
    if nxt:
        avail_end = nxt[2]
    avail = avail_end - ilst[1]
    items = _mp4_kids(region, ilst[3], ilst[2])
    new, changed = _mp4_ilst_rebuild(region, items, 0, False)
    if not changed:
        return region
    drop = False
    if len(new) > avail:                                    # не влезло — выбрасываем обложку (covr)
        drop = True
        new, _ = _mp4_ilst_rebuild(region, items, 0, True)
        if len(new) > avail:
            log.info("M4A: переписанные теги не влезли — отдаю как есть")
            return region
    rest = avail - len(new)
    if 0 < rest < 8:                                        # на атом free не хватает — добиваем пробелами значение тега
        new, _ = _mp4_ilst_rebuild(region, items, rest, drop)
    elif rest >= 8:
        new += struct.pack(">I4s", rest, b"free") + bytes(rest - 8)
    if len(new) != avail:
        return region
    return region[:ilst[1]] + new + region[avail_end:]


# ============================================================ определение формата и потоковый фильтр

def _sniff(buf: bytes) -> Optional[str]:
    if buf[:3] == b"ID3":
        return "id3"
    if buf[:4] == b"fLaC":
        return "flac"
    if buf[4:8] == b"ftyp":
        return "mp4"
    return None


class TagStreamFilter:
    """Потоковый фильтр тела ответа: ``feed(bytes) -> bytes`` и в конце ``finish() -> bytes``.
    Суммарная длина на выходе всегда равна длине на входе."""

    def __init__(self, start: int = 0, total: Optional[int] = None, body_len: Optional[int] = None):
        self._hs = "sniff" if start == 0 else "pass"
        self._buf = bytearray()
        self._kind: Optional[str] = None
        self._out_abs = start
        self._tail_from: Optional[int] = None
        self._tail_buf = bytearray()
        if total and body_len is not None and total >= 256 and start + body_len == total:
            self._tail_from = total - 128                   # ID3v1 — последние 128 байт файла
        self.touched = False

    # --- голова: ID3v2 / FLAC / MP4 ---
    def _release(self) -> bytes:
        data = bytes(self._buf)
        self._buf = bytearray()
        self._hs = "pass"
        return data

    def _need(self) -> Optional[int]:
        if self._kind == "id3":
            b = self._buf
            if len(b) < 10:
                return None
            size = _syncsafe(b[6:10]) if not any(x & 0x80 for x in b[6:10]) else -1
            if size < 0:
                return -1
            total = 10 + size + (10 if (b[3] == 4 and b[5] & 0x10) else 0)
            return total if total <= HEAD_CAP else -1
        if self._kind == "flac":
            return _flac_region_len(bytes(self._buf))
        return _mp4_region_len(bytes(self._buf))

    def _rewrite(self, region: bytes, complete: bool) -> bytes:
        try:
            if self._kind == "id3":
                new = _rewrite_id3v2(region, complete)
            elif self._kind == "flac":
                new = _rewrite_flac(region, complete)
            elif complete:
                new = _rewrite_mp4(region)
            else:
                new = region
            if len(new) != len(region):                     # страховка: размер менять нельзя
                log.warning("tagstream: размер изменился (%d→%d) — отдаю как было", len(region), len(new))
                return region
            if new != region:
                self.touched = True
            return new
        except Exception:                                   # noqa: BLE001
            log.exception("tagstream: сбой переписи %s — отдаю как есть", self._kind)
            return region

    def _head(self, data: bytes) -> bytes:
        if self._hs == "pass":
            return data
        self._buf += data
        if self._hs == "sniff":
            if len(self._buf) < 12:
                return b""
            self._kind = _sniff(self._buf)
            if self._kind is None:
                return self._release()
            self._hs = "collect"
        need = self._need()
        if need is not None and need < 0:
            return self._release()
        if need is None or len(self._buf) < need:
            if len(self._buf) > HEAD_CAP:
                return self._release()
            return b""
        region, rest = bytes(self._buf[:need]), bytes(self._buf[need:])
        self._buf = bytearray()
        self._hs = "pass"
        return self._rewrite(region, True) + rest

    # --- хвост: ID3v1 ---
    def _tail(self, ready: bytes) -> bytes:
        if self._tail_from is None or not ready:
            self._out_abs += len(ready)
            return ready
        a0 = self._out_abs
        self._out_abs += len(ready)
        if a0 + len(ready) <= self._tail_from:
            return ready
        cut = max(0, self._tail_from - a0)
        self._tail_buf += ready[cut:]
        return ready[:cut]

    def feed(self, data) -> bytes:
        data = bytes(data)
        if not data:
            return b""
        return self._tail(self._head(data))

    def finish(self) -> bytes:
        ready = b""
        if self._hs in ("sniff", "collect") and self._buf:
            region = bytes(self._buf)
            self._buf = bytearray()
            kind = self._kind
            self._hs = "pass"
            ready = self._rewrite(region, False) if kind else region
        out = self._tail(ready)
        if self._tail_buf:
            t = bytes(self._tail_buf)
            self._tail_buf = bytearray()
            new = _rewrite_id3v1(t) if len(t) == 128 else t
            if new != t:
                self.touched = True
            out += new
        return out


# ============================================================ обёртка над wfile (в т.ч. chunked)

class FilteredWriter:
    """Подменяет ``handler.wfile``: тело ответа пропускает через TagStreamFilter.
    Понимает ``Transfer-Encoding: chunked`` (свой разбор чанков → фильтр → новые чанки)."""

    def __init__(self, raw, filt: TagStreamFilter, chunked: bool, label: str = ""):
        self._raw = raw
        self._f = filt
        self._chunked = chunked
        self._label = label
        self._dead = False                                  # фильтр отключён после сбоя
        self._cbuf = bytearray()
        self._cstate = "size"
        self._cleft = 0
        self._done = False
        self._finished = False

    # --- публичный интерфейс файлоподобного объекта ---
    def write(self, data) -> int:
        n = len(data)
        if self._dead or self._done:
            self._raw.write(data)
            return n
        try:
            if self._chunked:
                self._write_chunked(data)
            else:
                out = self._f.feed(data)
                if out:
                    self._raw.write(out)
        except (BrokenPipeError, ConnectionError, TimeoutError, OSError):
            raise
        except Exception:                                   # noqa: BLE001
            log.exception("tagstream: сбой фильтра — дальше без транслита тегов")
            self._dead = True
            raise
        return n

    def flush(self):
        return self._raw.flush()

    def __getattr__(self, name):
        return getattr(self._raw, name)

    # --- внутреннее ---
    def _emit(self, out: bytes) -> None:
        if not out:
            return
        if self._chunked:
            self._raw.write(b"%X\r\n" % len(out) + out + b"\r\n")
        else:
            self._raw.write(out)

    def _write_chunked(self, data) -> None:
        self._cbuf += data
        while True:
            if self._cstate == "size":
                i = self._cbuf.find(b"\r\n")
                if i < 0:
                    return
                line = bytes(self._cbuf[:i])
                del self._cbuf[:i + 2]
                try:
                    n = int(line.split(b";")[0].strip() or b"0", 16)
                except ValueError:
                    self._passthrough_rest(line + b"\r\n")
                    return
                if n == 0:
                    self._emit(self._f.finish())
                    self._finished = True
                    self._done = True
                    self._raw.write(b"0\r\n" + bytes(self._cbuf))
                    self._cbuf = bytearray()
                    return
                self._cleft = n
                self._cstate = "data"
            elif self._cstate == "data":
                if not self._cbuf:
                    return
                take = min(self._cleft, len(self._cbuf))
                piece = bytes(self._cbuf[:take])
                del self._cbuf[:take]
                self._cleft -= take
                self._emit(self._f.feed(piece))
                if self._cleft == 0:
                    self._cstate = "crlf"
            else:                                           # crlf после чанка
                if len(self._cbuf) < 2:
                    return
                del self._cbuf[:2]
                self._cstate = "size"

    def _passthrough_rest(self, head: bytes) -> None:
        """Разбор chunked не удался — отдаём остаток как есть (с тем, что накопили в фильтре)."""
        self._dead = True
        try:
            self._emit(self._f.finish())
        finally:
            self._raw.write(head + bytes(self._cbuf))
            self._cbuf = bytearray()

    def finish(self) -> None:
        """Вызывается в конце ответа: дописать удержанные фильтром байты (если ответ не закрыт терминатором)."""
        if self._finished or self._dead:
            return
        self._finished = True
        out = self._f.finish()
        if out:
            self._emit(out)
        if self._f.touched:
            log.info("транслит тегов в потоке %s: переписаны теги", self._label)
