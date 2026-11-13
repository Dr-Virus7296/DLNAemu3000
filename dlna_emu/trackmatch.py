"""Сравнение треков по «Исполнитель — Название»: один и тот же трек или разные версии.

Один и тот же трек (по смыслу), как бы ни был записан:
    три дня дождя feat. mona - прощание
    три дня дождя - прощание (feat. mona)
    три дня дождя, mona- прощание

Разные треки (версия — часть идентичности трека):
    Джизус - девочка в классе
    Джизус - девочка в классе (remix)
    Джизус - девочка в классе (acoustic)
    Джизус - девочка в классе (remaster)

Правила:
  * соисполнители (feat./ft./при уч./with, запятая, &, «и», x, /) не важны для «какой это исполнитель» — всё
    складывается в множество исполнителей, в скобках и в самом имени исполнителя одинаково;
  * исполнители совпадают, если множества пересекаются и одно содержит другое (так «A» и «A, B» — один трек, а
    «A» и «C» — нет: одинаковое название при разных исполнителях НЕ считается совпадением);
  * из названия убираются только скобки с соисполнителями; любая другая скобка / хвост «- Remastered 2011» —
    это версия, и она должна совпасть. Нейтральные пометки (Original Mix, Album Version, Explicit) не считаются;
  * регистр, ё/е, диакритика, пунктуация и пробелы не важны.
"""

from __future__ import annotations

import re
import unicodedata
from typing import FrozenSet, List, Optional, Set, Tuple

_AUDIO_EXT_RE = re.compile(r"\.(flac|mp3|m4a|aac|ogg|opus|wav|wma|ape|alac|dsf|dff|aiff|wv|mpc)$", re.I)


def norm(s: str) -> str:
    """Для сравнения: без регистра, ё/е, диакритики, пунктуации и пробелов."""
    s = (s or "").casefold().replace("ё", "е")
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", "", s, flags=re.UNICODE)


_BR_RE = re.compile(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]")
_FEAT_RE = re.compile(
    r"^\s*(?:feat\.?|ft\.?|featuring|with|при\s+уч(?:астии|\.)?|с\s+уч(?:астием|\.)?)\s+(.+?)\s*$", re.I)
_IGNORE_RE = re.compile(r"^\s*(?:prod\.?(?:\s+by)?|produced\s+by|prod\s+by)\s+.+$", re.I)
_TRAIL_FEAT_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|при\s+уч\.?|при\s+участии)\s+(.+?)\s*$", re.I)

_ART_SPLIT_RE = re.compile(
    r"\s*[,;/&+]\s*|\s+(?:and|и|x|vs\.?|with|feat\.?|ft\.?|featuring|при\s+уч\.?|при\s+участии)\s+", re.I)
_VARIOUS = {"variousartists", "various", "va", "сборник", "разные", "разныеисполнители", "unknownartist", "unknown",
            "неизвестныйисполнитель", "неизвестен"}


def split_artists(s: str) -> Set[str]:
    """«A feat. B, C & D» → {a, b, c, d} (нормализованные)."""
    out: Set[str] = set()
    s = s or ""
    extra: List[str] = []

    def _grab(m):
        inner = m.group(1)
        mm = _FEAT_RE.match(inner)
        if mm:
            extra.append(mm.group(1))
        return " "
    s = _BR_RE.sub(_grab, s)
    for part in [s] + extra:
        for a in _ART_SPLIT_RE.split(part):
            k = norm(re.sub(r"^\s*the\s+", "", a or "", flags=re.I))
            if k and k not in _VARIOUS:
                out.add(k)
    return out


# --- версии
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_SYN = {
    "remastered": "remaster", "remastering": "remaster", "ремастер": "remaster", "ремастеринг": "remaster",
    "ремастированная": "remaster", "ремастирован": "remaster", "ремастированный": "remaster",
    "remixed": "remix", "ремикс": "remix", "edited": "edit", "mixed": "mix",
    "акустическая": "acoustic", "акустика": "acoustic", "акустический": "acoustic", "acoustique": "acoustic",
    "живая": "live", "лайв": "live", "концертная": "live", "инструментал": "instrumental",
    "инструментальная": "instrumental", "караоке": "karaoke", "кавер": "cover",
}
_DROP = {"version", "ver", "versione", "версия", "the", "a", "official", "by"}
_NEUTRAL = {"original mix", "original", "album", "explicit", "lp"}      # «Single Version» сюда не входит — это отдельная правка
_VERSION_WORDS = re.compile(
    r"remix|mix\b|edit\b|version|remaster|live\b|acoustic|instrumental|demo\b|cover\b|karaoke|radio|extended|"
    r"deluxe|bonus|reprise|session|unplugged|sped\s*up|slowed|nightcore|a\s*cappella|acapella|rework|bootleg|"
    r"re-?record|mono\b|stereo\b|ремикс|ремастер|акустик|версия|кавер|инструментал|караоке|концерт|живая|лайв",
    re.I)


def _qual(text: str) -> str:
    """Нормализованная пометка версии: без годов и служебных слов, с унификацией синонимов."""
    t = _YEAR_RE.sub(" ", (text or "").casefold().replace("ё", "е"))
    toks = [_SYN.get(w, w) for w in re.findall(r"\w+", t, flags=re.UNICODE)]
    toks = [w for w in toks if w and w not in _DROP]
    return " ".join(toks)


def parse_title(raw: str) -> Tuple[str, FrozenSet[str], Set[str]]:
    """Название → (ядро, версии, дополнительные исполнители из feat.)."""
    t = _AUDIO_EXT_RE.sub("", (raw or "").strip())
    extra: Set[str] = set()
    quals: Set[str] = set()

    def _br(m):
        inner = m.group(1).strip()
        mm = _FEAT_RE.match(inner)
        if mm:
            extra.update(split_artists(mm.group(1)))
        elif _IGNORE_RE.match(inner) or not inner:
            pass
        else:
            q = _qual(inner)
            if q and q not in _NEUTRAL:
                quals.add(q)
        return " "
    t = _BR_RE.sub(_br, t)
    m = _TRAIL_FEAT_RE.search(t)
    if m:
        extra.update(split_artists(m.group(1)))
        t = t[:m.start()]
    # «Название - Remastered 2011» / «Название - Radio Edit»: хвост после дефиса, если это пометка версии
    m = re.match(r"^(.*?)\s+[-–—]\s+(.+)$", t)
    if m and _VERSION_WORDS.search(m.group(2)):
        q = _qual(m.group(2))
        if q and q not in _NEUTRAL:
            quals.add(q)
        t = m.group(1)
    return norm(t), frozenset(quals), extra


# --- имя файла
_NUM_PREFIX_RE = re.compile(r"^\s*\(?\d{1,3}\)?\s*[.\-_)]\s*(?=\S)")
_DASH_RE = re.compile(r"\s*[-–—]\s+|\s+[-–—]\s*")


def split_filename(name: str) -> Tuple[str, str]:
    """«01. Исполнитель - Трек.flac» → («Исполнитель», «Трек»); без « - » → («», «Трек»)."""
    s = _AUDIO_EXT_RE.sub("", (name or "").strip())
    s = _NUM_PREFIX_RE.sub("", s).strip()
    m = _DASH_RE.search(s)
    if not m:
        return "", s
    a, t = s[:m.start()].strip(), s[m.end():].strip()
    if not a or not t:
        return "", s
    return a, t


# --- ключ трека и сравнение
class Key:
    """Идентичность трека: ядро названия + версии + множество исполнителей (или варианты «любой из»)."""
    __slots__ = ("core", "quals", "artists", "any_of")

    def __init__(self, core: str, quals: FrozenSet[str], artists: Set[str], any_of: bool = False):
        self.core, self.quals, self.artists, self.any_of = core, quals, set(artists), any_of

    def bucket(self) -> Tuple[str, FrozenSet[str]]:
        return self.core, self.quals


def make_key(artist: str, title: str) -> Optional[Key]:
    core, quals, extra = parse_title(title)
    if len(core) < 2:
        return None
    arts = split_artists(artist) | extra
    if not arts:
        return None
    return Key(core, quals, arts)


def artists_match(a: Set[str], b: Set[str], b_any_of: bool = False) -> bool:
    """a — исполнители искомого трека, b — исполнители кандидата."""
    if not a or not b:
        return False
    if b_any_of:                                   # кандидат без тега: известны лишь названия папок — совпасть должна одна
        return bool(a & b)
    if not (a & b):
        return False
    return a <= b or b <= a


def same_track(a: Key, b: Key) -> bool:
    return a.core == b.core and a.quals == b.quals and artists_match(a.artists, b.artists, b.any_of)
