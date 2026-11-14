import os, sys, tempfile, types
from unittest import mock
_here = os.path.dirname(os.path.abspath(__file__))
for _d in (_here, os.path.dirname(_here)):
    if os.path.isdir(os.path.join(_d, "dlna_emu")):
        sys.path.insert(0, _d); break
class _Finder:           # в песочнице нет сторонних пакетов проекта — подставляем заглушки
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("Crypto", "requests", "yaml", "mutagen", "aiohttp", "bs4", "lxml", "PIL", "cryptography", "urllib3", "certifi", "yandex_music", "pydantic"):
            import importlib.machinery as m
            return m.ModuleSpec(name, self, is_package=True)
    def create_module(self, spec): return mock.MagicMock(__path__=[], __name__=spec.name)
    def exec_module(self, module): pass
try:
    import Crypto  # noqa
except ImportError:
    sys.meta_path.insert(0, _Finder())
from dlna_emu import webui as W
from dlna_emu.files_lib import FilesLibrary
from dlna_emu.netstorage import NetEntry

root = tempfile.mkdtemp()
album = os.path.join(root, "Rock", "Electric Callboy - Crystals"); other = os.path.join(root, "Rock", "Other")
os.makedirs(album); os.makedirs(other); os.makedirs(os.path.join(root, "Jazz"))
names = [f"{n:02d}. Track {n}.flac" for n in range(1, 51)]          # 50 файлов: больше старого лимита 40
for n in names: open(os.path.join(album, n), "w").close()
open(os.path.join(other, "x.mp3"), "w").close(); open(os.path.join(album, "cover.jpg"), "w").close()

class FakeStorage:
    name = "NAS"; sid = "abc12345"
    def list_dir(self, rel=""):
        return {"": [NetEntry("Music", True), NetEntry("a.mp3", False)],
                "Music": [NetEntry("B", True), NetEntry("01.flac", False), NetEntry("note.txt", False)]}.get(rel, [])
class FakeMgr:
    def all(self): return [FakeStorage()]
    def get(self, sid): return FakeStorage() if sid == "abc12345" else None
tree = types.SimpleNamespace(files=FilesLibrary([root]), netstorage=FakeMgr(), covers_svc=None)
W._STATE["tree"] = tree

# 1) «Далее»: весь список, с первого трека, без лимита 40
cur = os.path.join(album, names[2])                                  # играет трек 3
r = W._folder_queue(tree, {"path": cur, "track_id": "x"}, "usb")
print("всего:", r["total"], "показано:", len(r["items"]), "index:", r["index"], "browse:", r["browse"][:12])
assert len(r["items"]) == 50 and r["items"][0]["title"].startswith("01.") and r["items"][2]["current"] and sum(i["current"] for i in r["items"]) == 1
assert r["browse"] == "file|" + album
# старое поведение по-прежнему доступно через limit
r2 = W._folder_queue(tree, {"path": cur, "track_id": "x"}, "usb", limit=40)
assert len(r2["items"]) == 40 and r2["items"][0]["current"]
# 2) обзор: из альбома вверх, в соседнюю папку, в корни
b = W._queue_browse("h", "file|" + album)
print("альбом: dirs", [d["title"] for d in b["dirs"]], "files", len(b["files"]), "parent", b["parent"][:20])
assert b["parent"] == "file|" + os.path.join(root, "Rock") and len(b["files"]) == 50
b = W._queue_browse("h", b["parent"]); print("Rock:", [d["title"] for d in b["dirs"]], "parent == корень:", b["parent"] == "file|" + root)
assert {d["title"] for d in b["dirs"]} == {"Electric Callboy - Crystals", "Other"}
b = W._queue_browse("h", "file|" + other); assert b["files"][0]["key"] == "file|" + os.path.join(other, "x.mp3")
b = W._queue_browse("h", "file|" + root); print("корень единственный → parent:", b["parent"]); assert b["parent"] is None
b = W._queue_browse("h", "file|/etc"); print("вне корней:", b.get("ok"), b.get("reason")); assert not b["ok"]
# 3) NAS: список хранилищ → корень → подпапка → вверх
b = W._queue_browse("h", "net|"); assert b["dirs"] == [{"title": "NAS", "dir": "net|abc12345"}]
b = W._queue_browse("h", "net|abc12345"); assert b["parent"] == "net|" and [d["title"] for d in b["dirs"]] == ["Music"] and [f["key"] for f in b["files"]] == ["net|abc12345/a.mp3"]
b = W._queue_browse("h", "net|abc12345/Music"); assert b["parent"] == "net|abc12345" and b["files"][0]["key"] == "net|abc12345/Music/01.flac" and len(b["files"]) == 1
b = W._queue_browse("h", "net|abc12345/Music/B"); assert b["parent"] == "net|abc12345/Music"
# NAS «Далее»
r = W._folder_queue(tree, {"track_id": "abc12345/Music/01.flac"}, "net")
assert r["browse"] == "net|abc12345/Music" and r["items"][0]["current"]
print("ALL OK")
