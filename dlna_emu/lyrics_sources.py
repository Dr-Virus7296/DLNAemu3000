"""Запасные источники текстов, когда в LRCLIB пусто: NetEase (с таймкодами), Genius и lyrics.ovh (простой текст)."""
from __future__ import annotations

import html
import logging
import re
from typing import Optional
from urllib.parse import quote

import requests

log = logging.getLogger(__name__)

TIMEOUT = 6.0
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"


def _norm(s: str) -> str:
    s = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", s or "").lower().replace("ё", "е")
    return re.sub(r"[\W_]+", "", s)


def _same(title: str, artist: str, rt: str, ra: str) -> bool:
    """Строго: чужой текст хуже, чем никакого."""
    nt, na, rt, ra = _norm(title), _norm(artist), _norm(rt), _norm(ra)
    if not nt or rt != nt:
        return False
    return not na or (bool(ra) and (na in ra or ra in na))


def _get(url: str, **kw):
    headers = {"User-Agent": UA}
    headers.update(kw.pop("headers", {}))
    r = requests.get(url, timeout=TIMEOUT, headers=headers, **kw)
    r.raise_for_status()
    return r


def netease(artist: str, title: str, dur: int) -> Optional[dict]:
    ref = {"Referer": "https://music.163.com/"}
    js = _get("https://music.163.com/api/search/get", headers=ref,
              params={"s": f"{artist} {title}".strip(), "type": 1, "limit": 10}).json()
    for s in ((js.get("result") or {}).get("songs") or []):
        ra = " ".join(a.get("name") or "" for a in (s.get("artists") or []))
        if not _same(title, artist, s.get("name"), ra):
            continue
        d = (s.get("duration") or 0) / 1000.0
        if dur and d and abs(d - dur) > 5:
            continue
        ly = _get("https://music.163.com/api/song/lyric", headers=ref,
                  params={"id": s["id"], "lv": 1}).json()
        text = ((ly.get("lrc") or {}).get("lyric") or "").strip()
        # служебные строки «作词 : …», «作曲 : …» — не текст песни
        text = "\n".join(l for l in text.splitlines() if not re.search(r"(作词|作曲|编曲|制作人)\s*[:：]", l))
        if not text or "纯音乐" in text:
            continue
        if re.search(r"\[\d+:\d\d", text):
            return {"trackName": title, "artistName": artist, "syncedLyrics": text}
        return {"trackName": title, "artistName": artist, "plainLyrics": text}
    return None


class _Blocks:
    """Текст из <div data-lyrics-container> страницы Genius (с учётом вложенных div)."""

    @staticmethod
    def extract(page: str) -> str:
        from html.parser import HTMLParser
        out = []

        class P(HTMLParser):
            depth = 0
            skip = 0

            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == "br":
                    if self.depth and not self.skip:
                        out.append("\n")
                    return
                if tag != "div":
                    return
                if self.skip:
                    self.skip += 1
                elif self.depth and a.get("data-exclude-from-selection") == "true":
                    self.skip = 1
                elif self.depth:
                    self.depth += 1
                elif a.get("data-lyrics-container") == "true":
                    self.depth = 1

            def handle_endtag(self, tag):
                if tag != "div":
                    return
                if self.skip:
                    self.skip -= 1
                elif self.depth:
                    self.depth -= 1
                    if not self.depth:
                        out.append("\n")

            def handle_data(self, data):
                if self.depth and not self.skip:
                    out.append(data)

        P(convert_charrefs=True).feed(page)
        return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def genius(artist: str, title: str, dur: int) -> Optional[dict]:
    js = _get("https://genius.com/api/search/multi", params={"q": f"{artist} {title}".strip()}).json()
    for sec in ((js.get("response") or {}).get("sections") or []):
        for hit in sec.get("hits") or []:
            r = hit.get("result") or {}
            if hit.get("type") != "song" or not _same(
                    title, artist, r.get("title"), (r.get("primary_artist") or {}).get("name")):
                continue
            text = _Blocks.extract(_get(r["url"]).text)
            if text:
                return {"trackName": title, "artistName": artist, "plainLyrics": html.unescape(text)}
    return None


def lyrics_ovh(artist: str, title: str, dur: int) -> Optional[dict]:
    if not artist:
        return None
    r = requests.get(f"https://api.lyrics.ovh/v1/{quote(artist, safe='')}/{quote(title, safe='')}", timeout=TIMEOUT)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    text = (r.json().get("lyrics") or "").strip()
    return {"trackName": title, "artistName": artist, "plainLyrics": text} if text else None


SOURCES = (("NetEase", netease), ("Genius", genius), ("lyrics.ovh", lyrics_ovh))


SYNCED = ("NetEase",)        # кто вообще умеет отдавать таймкоды


def lookup(artist: str, title: str, dur: int, synced_only: bool = False):
    """(запись | None, название источника, были ли сбои сети). Текст с таймкодами важнее простого."""
    failed = False
    plain, plain_name = None, ""
    for name, fn in SOURCES:
        if (synced_only or plain) and name not in SYNCED:
            continue
        try:
            rec = fn(artist, title, dur)
        except Exception as e:   # noqa: BLE001
            log.info("lyrics: %s: %s", name, e)
            failed = True
            continue
        if not rec:
            continue
        if rec.get("syncedLyrics"):
            return rec, name, failed
        if not synced_only and not plain:
            plain, plain_name = rec, name
    return plain, plain_name, failed
