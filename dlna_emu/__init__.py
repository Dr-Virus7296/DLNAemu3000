__version__ = "0.1.0"

# ---- читаемый лог: «%D0%9D%D0%B5+…» в адресах показываем обычными буквами
def _readable_log() -> None:
    import logging
    import re
    from urllib.parse import unquote

    encoded = re.compile(r"%[0-9A-Fa-f]{2}")
    query = re.compile(r"\?[^\s\"')]+")
    make = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = make(*args, **kwargs)
        if record.name.startswith(("dlna_emu", "urllib3")):
            try:
                text = record.getMessage()
                if encoded.search(text):
                    text = query.sub(lambda m: m.group(0).replace("+", " "), text)
                    # переводы строк и прочие управляющие символы из адреса в лог не пускаем
                    text = re.sub(r"(?:%[0-9A-Fa-f]{2})+",
                                  lambda m: "".join(c if c.isprintable() else "?" for c in unquote(m.group(0))), text)
                    record.msg, record.args = text, ()
            except Exception:   # noqa: BLE001 — лог важнее красоты
                pass
        return record

    logging.setLogRecordFactory(factory)


_readable_log()
