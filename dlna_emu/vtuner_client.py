"""vTuner (vtuner.com) — веб-каталог интернет-радио: жанры/страны/языки, списки станций, поиск, ссылка на поток.

Официального API у vTuner нет, поэтому разбираем HTML сайта. Парсер не привязан к конкретной вёрстке
(ищет ссылки dynampls.asp и текст рядом с ними), но при смене сайта может понадобиться правка.
Только для личного использования: запросы идут редко, с паузой и кэшем.
"""
from __future__ import annotations

import html as html_lib
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

import requests

log = logging.getLogger("dlna_emu.vtuner")

BASE = "https://vtuner.com/setupapp/guide/asp/BrowseStations/"
START_URL = BASE + "startpage.asp"
LIST_URL = BASE + "BrowsePremiumStations.asp"
SEARCH_FORM_URL = BASE + "Searchform.asp"
PLAY_URL = BASE + "dynampls.asp"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Режимы обзора (параметр sBrowseType на сайте)
BROWSE_TYPES: List[Tuple[str, str]] = [
    ("Format", "Жанры"),
    ("Location", "Страны"),
    ("Language", "Языки"),
]

SORTS: List[Tuple[str, str]] = [
    ("", "По умолчанию"),
    ("AA", "А → Я"),
    ("POP", "Популярные"),
    ("HBR", "Качество (битрейт)"),
    ("RELI", "Надёжность"),
]

# Параметры, которые мы пропускаем в запросе списка (чтобы из веба нельзя было подставить чужой адрес/мусор)
_ALLOWED_PARAMS = {
    "sCategory", "sBrowseType", "sViewBy", "sSortby", "sWhatList",
    "sNiceLang", "sNiceLOFO", "iCurrPage", "iOemId",
}

_ID_RE = re.compile(r"^\d{1,9}$")
_K_RE = re.compile(r"^[0-9a-fA-F]{16,128}$")
_FMT_RE = re.compile(r"\b([A-Za-z0-9+]{2,6})\s+(\d{1,4})\s*K\b")

# Ссылка на поток внутри страницы плеера
_STREAM_HINT_RE = re.compile(
    r"""(?:file|src|url|stream|source|href|mp3|aac)\s*["']?\s*[:=]\s*["']?(https?://[^"'\s<>\\)]+)""", re.I)
_ANY_URL_RE = re.compile(r"""(?:https?|mms|rtmp)://[^\s"'<>\\)]+""", re.I)
_SKIP_URL_PARTS = (
    "vtuner.com", "adobe.com", "macromedia.com", "w3.org", "google", "doubleclick",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".css", ".js", ".swf", ".svg", ".woff",
    "radio456.com",        # логотипы станций
)
_AUDIO_HINTS = (".mp3", ".aac", ".aacp", ".ogg", ".m4a", ".opus", ".pls", ".m3u", ".m3u8", ".asx",
                "stream", "listen", "radio", ";", "icecast", "shoutcast")


@dataclass
class VTStation:
    id: str
    k: str
    name: str
    location: str = ""
    genre: str = ""
    codec: str = ""
    bitrate: int = 0

    def as_dict(self) -> dict:
        return {"id": self.id, "k": self.k, "name": self.name, "location": self.location,
                "genre": self.genre, "codec": self.codec, "bitrate": self.bitrate}


@dataclass
class VTCategory:
    title: str
    count: int
    query: str          # строка запроса (только разрешённые параметры) — идентификатор категории
    drill: bool = False  # True: ссылка ведёт не на список станций, а на промежуточную страницу (язык → все/страны/жанры)


@dataclass
class VTGroup:
    """Раздел страницы каталога с картинкой-заголовком (Africa / Asia…, Music / Talk…); title="" — без заголовка."""
    title: str
    items: List[VTCategory] = field(default_factory=list)


@dataclass
class VTPage:
    stations: List[VTStation] = field(default_factory=list)
    page: int = 1
    pages: int = 1


@dataclass
class VTStream:
    url: str
    logo: str = ""
    title: str = ""


# ---------------------------------------------------------------- HTML → токены

class _Tok(HTMLParser):
    """Плоский поток: ('a', href, text) для ссылок и ('t', text) для остального текста; ещё формы."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: List[tuple] = []
        self._href: Optional[str] = None
        self._buf: List[str] = []
        self._skip = 0
        self.forms: List[dict] = []
        self._form: Optional[dict] = None
        self.imgs: List[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href"):
            self._flush_text()
            self._href = a["href"]
            self._buf = []
        elif tag == "img" and a.get("src"):
            self.imgs.append(a["src"])
            self.tokens.append(("img", a["src"]))
        elif tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(), "fields": []}
            self.forms.append(self._form)
        elif tag in ("input", "select", "textarea") and self._form is not None and a.get("name"):
            self._form["fields"].append({"tag": tag, "name": a["name"], "type": (a.get("type") or "text").lower(),
                                         "value": a.get("value", "")})
        elif tag == "option" and self._form is not None and self._form["fields"]:
            last = self._form["fields"][-1]
            if last["tag"] == "select" and (not last["value"] or "selected" in a):
                if "selected" in a or not last["value"]:
                    last["value"] = a.get("value", "")
        elif tag in ("br", "td", "tr", "p", "div", "li") and self._href is None:
            self._flush_text()

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._href is not None:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            self.tokens.append(("a", self._href, text))
            self._href, self._buf = None, []
        elif tag == "form":
            self._form = None
        elif tag in ("td", "tr", "p", "div", "li") and self._href is None:
            self._flush_text()

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        self._buf.append(data)

    def _flush_text(self) -> None:
        if self._href is not None:
            return
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            self.tokens.append(("t", text))
        self._buf = []

    def close(self):
        super().close()
        self._flush_text()


def _tokenize(page_html: str) -> _Tok:
    p = _Tok()
    try:
        p.feed(page_html or "")
        p.close()
    except Exception:           # noqa: BLE001 — битый HTML не должен ронять страницу
        log.debug("vtuner: html parse", exc_info=True)
    return p


def _clean_query(href_or_query: str) -> str:
    """Оставляет в запросе только разрешённые параметры."""
    q = href_or_query.split("?", 1)[1] if "?" in href_or_query else href_or_query
    pairs = [(k, v) for k, v in parse_qsl(q, keep_blank_values=False) if k in _ALLOWED_PARAMS and k != "iCurrPage"]
    return urlencode(pairs)


def parse_categories(page_html: str) -> List[VTCategory]:
    out, seen = [], set()
    for tok in _tokenize(page_html).tokens:
        if tok[0] != "a" or "BrowsePremiumStations.asp" not in tok[1]:
            continue
        m = re.match(r"^(.*?)\s*\(([\d.,\s]+)\)\s*$", tok[2])
        if not m:
            continue
        query = _clean_query(tok[1])
        if not query or query in seen:
            continue
        seen.add(query)
        try:
            n = int(re.sub(r"\D", "", m.group(2)) or 0)
        except ValueError:
            n = 0
        out.append(VTCategory(title=m.group(1).strip(), count=n, query=query))
    return out


_NOT_HEADER_IMGS = ("blank", "spacer", "topmain", "searchstations", "browseby")
_TITLE_WORDS = ("north", "south", "east", "west", "central", "middle", "america", "asia", "africa", "europe",
                "caribbean", "oceania", "pacific", "united", "states", "internet", "only", "australia", "other",
                "all", "by", "country", "genre", "language", "languages", "music", "talk", "television")


def _img_title(src: str) -> Optional[str]:
    """Название группы по имени файла картинки-заголовка (Music.gif → Music, 'By Country.gif' → By Country)."""
    from urllib.parse import unquote
    name = unquote(urlparse(src).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.\w{2,4}$", "", name).strip()
    low = re.sub(r"[\s_\-]", "", name).lower()
    if not low or low.startswith(_NOT_HEADER_IMGS):
        return None
    name = re.sub(r"[_\-]+", " ", name)
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)          # CentralAmerica → Central America
    if " " not in name and name.islower():                    # centralamerica → Central America
        out, rest = [], name
        while rest:
            w = next((w for w in sorted(_TITLE_WORDS, key=len, reverse=True) if rest.startswith(w)), None)
            if not w:
                out = []
                break
            out.append(w)
            rest = rest[len(w):]
        if out:
            name = " ".join(out)
    name = re.sub(r"\s+", " ", name).strip()
    return name.title() if name.islower() else name


def parse_groups(page_html: str) -> List[VTGroup]:
    """Страница каталога → группы категорий. Группа начинается с картинки-заголовка (после ссылок «Browse by …»).
    Ссылка на язык (Startpage.asp?sCategory=…&sBrowseType=Language) помечается drill=True."""
    groups: List[VTGroup] = []
    cur: Optional[VTGroup] = None
    seen_nav, seen = False, set()
    for tok in _tokenize(page_html).tokens:
        if tok[0] == "img":
            title = _img_title(tok[1]) if seen_nav else None
            if title:
                cur = VTGroup(title=title)
                groups.append(cur)
            continue
        if tok[0] != "a":
            continue
        href, text = tok[1], tok[2]
        low = href.lower()
        if "startpage.asp" in low and "sbrowsetype=" in low and "scategory=" not in low:
            seen_nav = True                                   # «Browse by Genre / Location / Language»
            continue
        drill = False
        if "browsepremiumstations.asp" in low:
            pass
        elif "startpage.asp" in low and "scategory=" in low and "sbrowsetype=language" in low:
            drill = True
        else:
            continue
        m = re.match(r"^(.*?)\s*\(([\d.,\s]+)\)\s*$", text)
        if not m:
            continue
        query = _clean_query(href)
        if not query or query in seen:
            continue
        seen.add(query)
        try:
            n = int(re.sub(r"\D", "", m.group(2)) or 0)
        except ValueError:
            n = 0
        if cur is None:
            cur = VTGroup(title="")
            groups.append(cur)
        cur.items.append(VTCategory(title=html_lib.unescape(m.group(1)).strip(), count=n, query=query, drill=drill))
    return [g for g in groups if g.items]


def parse_stations(page_html: str) -> VTPage:
    """Строки со станциями (и список страниц) со страницы списка или результатов поиска."""
    tk = _tokenize(page_html)
    stations: List[VTStation] = []
    cur: Optional[dict] = None
    pages = 1

    def finish() -> None:
        nonlocal cur
        if cur and cur.get("name"):
            stations.append(VTStation(
                id=cur["id"], k=cur["k"], name=cur["name"], location=" ".join(cur["loc"]).strip(),
                genre=cur.get("genre", ""), codec=cur.get("codec", ""), bitrate=cur.get("bitrate", 0)))
        cur = None

    for tok in tk.tokens:
        if tok[0] == "a":
            href, text = tok[1], tok[2]
            m = re.search(r"iCurrPage=(\d+)", href)
            if m and "BrowsePremiumStations" in href:
                pages = max(pages, int(m.group(1)))
            if "dynampls.asp" in href:
                qs = dict(parse_qsl(urlparse(href).query))
                if not text:               # кнопка ▶ рядом с названием — не строка
                    continue
                finish()
                if _ID_RE.match(qs.get("id", "")) and _K_RE.match(qs.get("k", "")):
                    cur = {"id": qs["id"], "k": qs["k"], "name": html_lib.unescape(text), "loc": [], "done": False}
                continue
            if (cur is not None and not cur["done"] and "sCategory=" in href
                    and "iCurrPage" not in href and "genre" not in cur):
                cur["genre"] = text
                continue
            continue
        if cur is None or cur["done"]:
            continue
        text = tok[1]
        m = _FMT_RE.search(text)
        if m and len(text) <= 14:
            cur["codec"], cur["bitrate"], cur["done"] = m.group(1).upper(), int(m.group(2)), True
            continue
        if "genre" not in cur:
            cur["loc"].append(text)
    finish()
    # страницы: если в ссылках пагинации нет номеров — одна страница
    page_nums = [int(x) for x in re.findall(r"iCurrPage=(\d+)", page_html or "")]
    if page_nums:
        pages = max(page_nums)
    return VTPage(stations=stations, page=1, pages=pages)


def extract_stream(page_html: str, content_type: str = "", final_url: str = "") -> Optional[VTStream]:
    """Ищет прямую ссылку на поток в ответе dynampls.asp (pls/m3u/asx или страница веб-плеера)."""
    ct = (content_type or "").lower()
    text = page_html or ""
    if "scpls" in ct or text.lstrip()[:10].lower().startswith("[playlist]"):
        m = re.search(r"^File\d+=(\S+)", text, re.M | re.I)
        if m:
            return VTStream(url=m.group(1).strip())
    if "mpegurl" in ct or text.lstrip().startswith("#EXTM3U"):
        for line in text.splitlines():
            line = line.strip()
            if line.startswith(("http://", "https://")):
                return VTStream(url=line)
    if "asx" in ct or text.lstrip()[:5].lower() == "<asx ":
        m = re.search(r'href\s*=\s*"([^"]+)"', text, re.I)
        if m:
            return VTStream(url=m.group(1))

    tk = _tokenize(text)
    logo = next((u for u in tk.imgs if "logo" in u.lower()), "")
    logo = urljoin(final_url or PLAY_URL, logo) if logo else ""

    def ok(u: str) -> bool:
        low = u.lower()
        return not any(s in low for s in _SKIP_URL_PARTS)

    # 1) явные подсказки: file: "...", src="...", <source>/<audio>/<embed>
    for m in _STREAM_HINT_RE.finditer(text):
        u = html_lib.unescape(m.group(1)).rstrip(".,;")
        if ok(u):
            return VTStream(url=u, logo=logo)
    # 2) любые URL, похожие на аудиопоток
    cands = [html_lib.unescape(u).rstrip(".,;") for u in _ANY_URL_RE.findall(text)]
    cands = [u for u in cands if ok(u)]
    for u in cands:
        if any(h in u.lower() for h in _AUDIO_HINTS):
            return VTStream(url=u, logo=logo)
    if cands:
        return VTStream(url=cands[0], logo=logo)
    return None


def _discover_search_form(page_html: str) -> Optional[dict]:
    """Форма поиска на Searchform.asp: action, method, имя текстового поля, остальные поля."""
    for f in _tokenize(page_html).forms:
        texts = [x for x in f["fields"] if x["tag"] == "input" and x["type"] in ("text", "search")]
        if not texts:
            continue
        return {"action": f["action"], "method": f["method"], "text": texts[0]["name"],
                "extra": {x["name"]: x["value"] for x in f["fields"]
                          if x["name"] != texts[0]["name"] and x["type"] not in ("submit", "button", "image", "reset")}}
    return None


# ---------------------------------------------------------------- раскладка по «страницам»

CHUNK = 100     # станций в одной папке «Страница N»


def layout(vt: "VTunerClient", cat: VTCategory, per_chunk: int = CHUNK) -> Tuple[int, int, int]:
    """(всего страниц vTuner, станций на странице vTuner, число «Страниц N» по per_chunk станций)."""
    first = vt.stations(cat.query, page=1)
    per_page = len(first.stations)
    if per_page <= 0:
        return (0, 0, 0)
    total_pages = max(first.pages, -(-cat.count // per_page) if cat.count else 1)
    pages_per_chunk = max(1, per_chunk // per_page)
    return (total_pages, per_page, max(1, -(-total_pages // pages_per_chunk)))


def chunk_stations(vt: "VTunerClient", cat: VTCategory, chunk: int, total_pages: int, per_page: int,
                   per_chunk: int = CHUNK) -> List[VTStation]:
    """Станции одной «Страницы N» (страницы сайта подряд; пустая страница — конец)."""
    pages_per_chunk = max(1, per_chunk // per_page)
    first = chunk * pages_per_chunk + 1
    last = min((chunk + 1) * pages_per_chunk, total_pages)
    if chunk == 0 and total_pages <= pages_per_chunk:      # без разбивки — всё, что отдаст сайт
        last = total_pages
    seen, out = set(), []
    for page in range(first, last + 1):
        res = vt.stations(cat.query, page=page)
        fresh = [s for s in res.stations if s.id not in seen]
        if not fresh:
            break
        for s in fresh:
            seen.add(s.id)
            out.append(s)
    return out


_GROUP_RU = {"by country": "По странам", "by genre": "По жанрам"}
_INLINE_GROUPS = ("all",)            # группа «All» (одна строка «All Stations») показывается строкой, без папки


def browse(vt: "VTunerClient", browse_type: str, toks: List[str], per_chunk: int = CHUNK):
    """Один «каталог» дерева vTuner по пути токенов → (папки, станции).

    Токены: g<i> — группа, c<j> — категория внутри группы, p<n> — «Страница n» длинного списка станций.
    Папка — {"tok": [токены от корня раздела], "title": подпись, "count": число вложенных}.
    Группа с единственным заголовком (список языков) не показывается папкой — её строки идут сразу.
    """
    path = [t for t in toks if t]
    chunk: Optional[int] = None
    if path and re.fullmatch(r"p\d+", path[-1]):
        chunk = int(path.pop()[1:])
    groups = vt.groups(browse_type)
    base: List[str] = []

    def row(g_i: int, c_j: int, c: VTCategory, prefix: List[str]) -> dict:
        title = c.title
        if title.lower().startswith("all stations"):
            title = "Все станции"
        return {"tok": prefix + [f"g{g_i}", f"c{c_j}"], "title": f"{title} ({c.count})", "count": c.count}

    def listing(gs: List[VTGroup], prefix: List[str]) -> List[dict]:
        if len(gs) == 1:                                       # один раздел — показываем его строки
            return [row(0, j, c, prefix) for j, c in enumerate(gs[0].items)]
        out: List[dict] = []
        for i, g in enumerate(gs):
            if g.title.lower() in _INLINE_GROUPS and len(g.items) == 1:
                out.append(row(i, 0, g.items[0], prefix))
            else:
                out.append({"tok": prefix + [f"g{i}"], "title": _GROUP_RU.get(g.title.lower(), g.title or "—"),
                            "count": len(g.items)})
        return out

    while True:
        if not path:
            return listing(groups, base), []
        gi = int(path.pop(0)[1:])
        if gi < 0 or gi >= len(groups):
            return [], []
        g = groups[gi]
        base = base + [f"g{gi}"]
        if not path:                                           # строки группы
            return [row(gi, j, c, base[:-1]) for j, c in enumerate(g.items)], []
        cj = int(path.pop(0)[1:])
        if cj < 0 or cj >= len(g.items):
            return [], []
        cat = g.items[cj]
        base = base + [f"c{cj}"]
        if cat.drill:                                          # язык → «Все станции / По странам / По жанрам»
            groups = vt.subgroups(cat.query)
            continue
        total_pages, per_page, chunks = layout(vt, cat, per_chunk)
        if per_page <= 0:
            return [], []
        if chunk is None:
            if chunks <= 1:
                return [], chunk_stations(vt, cat, 0, total_pages, per_page, per_chunk)
            est_total = max(cat.count, total_pages * per_page) if cat.count else total_pages * per_page
            return [{"tok": base + [f"p{i}"], "title": f"Страница {i + 1}",
                     "count": min(per_chunk, max(0, est_total - i * per_chunk))} for i in range(chunks)], []
        if chunk < 0 or chunk >= chunks:
            return [], []
        return [], chunk_stations(vt, cat, chunk, total_pages, per_page, per_chunk)


# ---------------------------------------------------------------- клиент

_SHARED: Optional["VTunerClient"] = None
_SHARED_LOCK = threading.Lock()


def shared() -> "VTunerClient":
    """Единый клиент на процесс (веб-интерфейс и папка Radio на ресивере делят кэш и паузу между запросами)."""
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None:
            _SHARED = VTunerClient()
        return _SHARED


class VTunerClient:
    """Потокобезопасный клиент с паузой между запросами и кэшем в памяти."""

    def __init__(self, delay: float = 1.0, timeout: float = 20.0) -> None:
        self.delay = max(0.0, float(delay))
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last = 0.0
        self._sess = requests.Session()
        self._sess.headers.update({"User-Agent": UA, "Accept-Language": "en,ru;q=0.8"})
        self._cache: Dict[str, Tuple[float, object]] = {}
        self._form: Optional[dict] = None
        self._form_ts = 0.0

    # ---- сеть
    def _get(self, url: str, **kw) -> requests.Response:
        with self._lock:
            wait = self.delay - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self._sess.get(url, timeout=self.timeout, **kw)
            finally:
                self._last = time.time()
        r.raise_for_status()
        return r

    def _post(self, url: str, data: dict) -> requests.Response:
        with self._lock:
            wait = self.delay - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self._sess.post(url, data=data, timeout=self.timeout)
            finally:
                self._last = time.time()
        r.raise_for_status()
        return r

    @staticmethod
    def _text(r: requests.Response) -> str:
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        return r.text

    def _cached(self, key: str, ttl: float, fn):
        now = time.time()
        hit = self._cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        val = fn()
        self._cache[key] = (now, val)
        if len(self._cache) > 400:                       # простая защита от разрастания
            for k_ in sorted(self._cache, key=lambda x: self._cache[x][0])[:100]:
                self._cache.pop(k_, None)
        return val

    # ---- каталог
    def groups(self, browse_type: str = "Format") -> List[VTGroup]:
        """Верхний уровень каталога: группы (Music/Talk…, Africa/Asia…) или один список языков."""
        bt = browse_type if browse_type in dict(BROWSE_TYPES) else "Format"

        def load():
            url = START_URL if bt == "Format" else BASE + "StartPage.asp?" + urlencode({"sBrowseType": bt})
            return parse_groups(self._text(self._get(url)))
        return self._cached("groups:" + bt, 6 * 3600, load)

    def subgroups(self, query: str) -> List[VTGroup]:
        """Промежуточная страница языка: «All Stations», «By Country», «By Genre»."""
        q = _clean_query(query)
        if not q:
            return []

        def load():
            return parse_groups(self._text(self._get(BASE + "Startpage.asp?" + q)))
        return self._cached("subgroups:" + q, 6 * 3600, load)

    def categories(self, browse_type: str = "Format") -> List[VTCategory]:
        """Плоский список категорий со списками станций (для простой страницы vTuner в веб-интерфейсе).
        Язык → «все станции этого языка»."""
        out: List[VTCategory] = []
        for g in self.groups(browse_type):
            for c in g.items:
                if c.drill:
                    c = VTCategory(c.title, c.count, c.query + "&sWhatList=ALL")
                out.append(c)
        return out

    def stations(self, query: str, page: int = 1, sort: str = "") -> VTPage:
        """Станции категории. query — из VTCategory.query."""
        params = dict(parse_qsl(_clean_query(query)))
        if not params.get("sCategory"):
            return VTPage()
        params.setdefault("sBrowseType", "Format")
        if sort in dict(SORTS) and sort:
            params["sSortby"] = sort
        page = max(1, int(page or 1))
        params["iCurrPage"] = str(page)
        url = LIST_URL + "?" + urlencode(params)

        def load():
            res = parse_stations(self._text(self._get(url)))
            res.page = page
            return res
        return self._cached("list:" + url, 1800, load)

    def search(self, q: str) -> List[VTStation]:
        q = (q or "").strip()
        if not q:
            return []

        def load():
            form = self._search_form()
            if not form:
                raise RuntimeError("не нашёл форму поиска на сайте vTuner")
            action = urljoin(SEARCH_FORM_URL, form["action"] or SEARCH_FORM_URL)
            host = urlparse(action).hostname or ""
            if not (host == "vtuner.com" or host.endswith(".vtuner.com")):
                raise RuntimeError("форма поиска ведёт не на vtuner.com")
            data = dict(form["extra"])
            data[form["text"]] = q
            r = self._post(action, data) if form["method"] == "post" else self._get(action, params=data)
            return parse_stations(self._text(r)).stations
        return self._cached("search:" + q.lower(), 900, load)

    def _search_form(self) -> Optional[dict]:
        if self._form and time.time() - self._form_ts < 24 * 3600:
            return self._form
        form = _discover_search_form(self._text(self._get(SEARCH_FORM_URL)))
        if form:
            self._form, self._form_ts = form, time.time()
        return form

    # ---- поток
    @staticmethod
    def play_page_url(station_id: str, k: str) -> str:
        if not _ID_RE.match(station_id or "") or not _K_RE.match(k or ""):
            raise ValueError("неверный идентификатор станции")
        return PLAY_URL + "?" + urlencode({"id": station_id, "k": k})

    def resolve(self, station_id: str, k: str) -> VTStream:
        """Прямая ссылка на поток станции (кэш на 6 часов)."""
        url = self.play_page_url(station_id, k)

        def load():
            r = self._get(url, stream=True, allow_redirects=True)
            try:
                ct = r.headers.get("Content-Type", "")
                final = r.url or url
                # редирект сразу на аудиопоток
                if ct.lower().startswith("audio/") and not any(x in ct.lower() for x in ("scpls", "mpegurl")) \
                        and "vtuner.com" not in (urlparse(final).hostname or ""):
                    return VTStream(url=final)
                body = r.raw.read(400_000, decode_content=True)
                enc = r.encoding or "utf-8"
                page = body.decode(enc, errors="replace")
            finally:
                r.close()
            res = extract_stream(page, ct, final)
            if not res:
                raise RuntimeError("не удалось найти ссылку на поток на странице станции")
            return res
        return self._cached("play:" + station_id + ":" + k, 6 * 3600, load)

    def debug_play_page(self, station_id: str, k: str, limit: int = 6000) -> dict:
        """Сырой ответ dynampls.asp — на случай, если сайт поменял вёрстку."""
        url = self.play_page_url(station_id, k)
        r = self._get(url)
        return {"url": r.url, "status": r.status_code, "content_type": r.headers.get("Content-Type", ""),
                "body": self._text(r)[:limit]}
