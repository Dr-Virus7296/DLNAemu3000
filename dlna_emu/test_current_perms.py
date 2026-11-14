import os, stat, sys, tempfile, logging
_here = os.path.dirname(os.path.abspath(__file__))
for _d in (_here, os.path.dirname(_here)):          # корень проекта или папка пакета dlna_emu рядом/выше
    if os.path.isdir(os.path.join(_d, "dlna_emu")):
        sys.path.insert(0, _d)
        break
import importlib, types
from unittest import mock
class _Finder:           # в песочнице нет сторонних пакетов проекта — подставляем заглушки
    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in ("Crypto", "requests", "yaml", "mutagen", "aiohttp", "bs4", "lxml", "PIL", "cryptography", "urllib3", "certifi", "yandex_music", "pydantic"):
            import importlib.machinery as m
            return m.ModuleSpec(name, self, is_package=True)
    def create_module(self, spec): return mock.MagicMock(__path__=[], __name__=spec.name)
    def exec_module(self, module): pass
try:
    import Crypto  # noqa
except ImportError:
    sys.meta_path.insert(0, _Finder())
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
from dlna_emu.content import ContentTree as T
d = tempfile.mkdtemp()
mode = lambda p: oct(stat.S_IMODE(os.stat(p).st_mode))
t = T.__new__(T); t._current_dir = d
for n, m in (("current_deezer@10.0.0.5.json", 0o666), ("current_yandex@10.0.0.5.json", 0o644),
             ("recent_playlists.json", 0o600), ("current_ok.json", 0o777), ("other.json", 0o600)):
    p = os.path.join(d, n); open(p, "w").write("[]"); os.chmod(p, m)
print("исправлено:", t._fix_current_perms())
for n in sorted(os.listdir(d)): print(f"  {n:34} {mode(os.path.join(d, n))}")
assert all(mode(os.path.join(d, n)) == "0o777" for n in os.listdir(d) if n != "other.json")
assert mode(os.path.join(d, "other.json")) == "0o600"          # чужие файлы не трогаем
print("повторный проход:", t._fix_current_perms())             # 0 — уже ок
# запись нового файла и перезапись существующего с 666
p = os.path.join(d, "current_new.json"); T._write_json_file(p, [{"a": 1}]); print("новый:", mode(p)); assert mode(p) == "0o777"
os.chmod(p, 0o666); T._write_json_file(p, [{"a": 2}]); print("после записи поверх 666:", mode(p)); assert mode(p) == "0o777"
# имитация «чужого» файла: chmod на исходном пути запрещён
p2 = os.path.join(d, "current_foreign.json"); open(p2, "w").write("[1]"); os.chmod(p2, 0o666)
real = os.chmod
def fake(path, m, *a, **k):
    if path == p2: raise PermissionError(1, "Operation not permitted")
    return real(path, m, *a, **k)
os.chmod = fake
try: ok = T._ensure_mode(p2)
finally: os.chmod = real
print("чужой файл через копию:", ok, mode(p2), open(p2).read()); assert ok and mode(p2) == "0o777" and open(p2).read() == "[1]"

# --- проверка при КАЖДОМ обращении (через замок текущего плейлиста и истории)
from dlna_emu.content import _PermLock
t2 = T.__new__(T); t2._current_dir = d
t2._recent_path = os.path.join(d, "recent_playlists.json")
t2._current = {"deezer@10.0.0.5": []}
t2._current_lock = _PermLock(t2._check_current_perms); t2._recent_lock = _PermLock(t2._check_current_perms)
cf = os.path.join(d, "current_deezer@10.0.0.5.json"); rf = t2._recent_path
for lock, f in ((t2._current_lock, cf), (t2._recent_lock, rf)):
    for bad in (0o666, 0o600, 0o644):
        os.chmod(f, bad)
        with lock:                       # любое обращение к спискам
            with lock:                   # вложенный вход не должен ломаться
                pass
        assert mode(f) == "0o777", (f, mode(f))
print("права чинятся при каждом обращении к текущему плейлисту и истории")
# кэш «ФС без chmod»: повторных попыток нет
T._perm_nochmod.add(cf); os.chmod(cf, 0o666); t2._check_current_perms(); assert mode(cf) == "0o666"; T._perm_nochmod.discard(cf)
print("OK")
