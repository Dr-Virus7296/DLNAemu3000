# DLNA-emu на Keenetic и Netcraze с Entware

Рабочий каталог — `/opt/dlna-emu`. В примерах адрес роутера в домашней сети — `192.168.1.1`. Подставьте адрес своего устройства. На роутере с работающим Entware начните с раздела 2.

## 1. Подготовьте Entware один раз

1. Уточните модель и аппаратную ревизию. Для Ultra KN-1812 в исходной установке использована архитектура **aarch64**. Образ выбирайте по документации своей модели и версии ОС.
2. В веб-интерфейсе откройте управление компонентами. Включите поддержку открытых пакетов OPKG, доступ к выбранному диску и SSH. Для USB-накопителя с ext4 нужны поддержка USB и файловой системы Ext. Перед форматированием сохраните данные.
3. В настройках OPKG выберите накопитель или поддерживаемое внутреннее хранилище. Установите Entware по [инструкции для Keenetic](https://help.keenetic.com/hc/ru) или документации своей модели Netcraze. Команды установки прошивки выполняйте в интерфейсе роутера. Команды ниже предназначены для оболочки Entware.
4. После установки подключитесь с компьютера к SSH Entware. Пример для порта 222:

```bash
ssh -p 222 root@192.168.1.1
```

Используйте порт и пароль из вашей установки. При первом входе смените начальный пароль командой `passwd`. Доступ SSH оставьте только из доверенной сети.

## 2. Проверьте роутер и зависимости

```sh
uname -m
command -v opkg
df -h /opt
opkg update
opkg list | grep -Ei '^(python3 |python3-.*(pip|requests|yaml|cryptodome|pillow) |ffmpeg |ca-certificates )'
```

Убедитесь, что `/opt` смонтирован и хватает места. Имена пакетов и наличие готовых модулей зависят от репозитория Entware. Используйте готовые пакеты из своей ветки, особенно для модулей с нативным кодом.

```sh
opkg install python3 python3-pip ca-certificates
python3 --version
python3 -m pip --version
```

Нужны `requests`, `PyYAML` и `pycryptodome`. Для обработки обложек полезен `Pillow`. Проверьте уже установленные модули:

```sh
python3 -c "import sys, ssl, requests, yaml, Crypto.Cipher.AES; print(sys.version, ssl.OPENSSL_VERSION, requests.__version__)"
```

Если импорт не проходит, установите отсутствующий пакет через `opkg`. Если в репозитории его нет и ваша установка поддерживает pip, пример для недостающих зависимостей:

```sh
python3 -m pip install requests PyYAML pycryptodome
```

При ошибке сборки нативных модулей ищите готовый пакет для архитектуры и версии Python именно этого роутера. Не копируйте окружение с компьютера. Для глав Akniga и перекодирования, если пакет доступен:

```sh
opkg install ffmpeg
command -v ffmpeg
ffmpeg -version
```

Без FFmpeg начните с радио и обычного MP3. На слабом роутере перекодирование может перегрузить процессор.

## 3. Скопируйте сервер

```sh
mkdir -p /opt/dlna-emu/radio
cd /opt/dlna-emu
```

Скопируйте распакованную папку `dlna_emu` со всеми вложенными файлами через доступный на роутере способ передачи. Для WinSCP и scp нужна поддержка соответствующего протокола в Entware. Списки станций `.m3u` или `.m3u8` положите в `/opt/dlna-emu/radio`.

Проверьте из SSH:

```sh
cd /opt/dlna-emu
ls -l dlna_emu/__main__.py
python3 -c "import dlna_emu.server; print('OK')"
```

**Обновление действующей установки.** Сначала остановите службу. Сохраните резервную копию рабочей папки и `/opt/etc/init.d/S99dlna-emu`. Замените код внутри `dlna_emu`. Сохраните конфиг, JSON с избранным, радио и плейлисты. Для работающего Entware не нужны Windows-лаунчер и Android-модули Cronet.

## 4. Создайте config.yaml

Для новой установки выполните `cd /opt/dlna-emu`, затем `umask 077` и `vi config.yaml`. Вставьте конфигурацию в UTF-8. Если файл уже есть, меняйте только нужные параметры.

```yaml
server:
  name: "DLNA-emu Keenetic"
  host: "192.168.1.1"
  announce_ip: "192.168.1.1"
  port: 8200
  ffmpeg: "/opt/bin/ffmpeg"
web:
  enabled: true
  port: 8088
radio:
  folder: "/opt/dlna-emu/radio"
  reload_on_browse: true
files:
  roots: []
akniga:
  enabled: true
  chapter_kbps: 128
```

В этом примере `server.host` ограничивает прослушивание HTTP конкретным LAN-адресом роутера. `announce_ip` задаёт адрес, который получит ресивер. Замените **оба** значения. Проверьте путь к FFmpeg командой `command -v ffmpeg`. Основное поле — `server.ffmpeg`, запасное — `akniga.ffmpeg`.

Для USB-диска укажите в `files.roots` список реальных точек монтирования с музыкой, например `["/opt/share/Music"]`, если каталог существует. Проверьте его из SSH. Для NAS см. [Сетевые хранилища](ReadMe-NETWORK-STORAGE.md).

## 5. Проверьте вручную

```sh
cd /opt/dlna-emu
chmod 600 config.yaml
python3 -u -m dlna_emu -c config.yaml
```

- С компьютера в домашней сети откройте [веб-панель](http://192.168.1.1:8088/) и [описание устройства](http://192.168.1.1:8200/description.xml). При другом IP или портах исправьте адреса.
- В **Настройках** подключите нужные сервисы. В **Радио** перечитайте списки. В **Консоли** проверьте ошибки. Конфиг содержит секреты, не открывайте папку сервера через общедоступную сетевую шару.
- На ресивере обновите **Сеть → Server / DLNA**, выберите **DLNA-emu Keenetic** и включите радиостанцию или локальный трек. Если включены другие серверы, задайте им разные имена.
- Для управления с Android откройте **Сервер → Сервер для пульта → Найти серверы в сети** и выберите роутер. Для возврата к запущенному серверу смартфона выберите **Этот телефон**.
- Перед настройкой службы остановите ручной запуск сочетанием **Ctrl+C**.

Лимит избранного Akniga — 500 книг. Для остальных площадок действует отдельный лимит до 500 записей на площадку.

## 6. Автозапуск Entware

Если уже есть рабочий `S99dlna-emu`, используйте его. Для новой установки сохраните следующий текст в `/opt/etc/init.d/S99dlna-emu` с окончаниями строк **LF**. Проверьте `command -v python3` и при необходимости измените `PY`. Скрипт хранит PID и перед остановкой сверяет команду и рабочий каталог процесса.

```sh
#!/bin/sh
PATH=/opt/bin:/opt/sbin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 077
DIR=/opt/dlna-emu
PY=/opt/bin/python3
PID=/opt/var/run/dlna-emu.pid
LOG=/opt/var/log/dlna-emu.log

running() {
    [ -s "$PID" ] || return 1
    pid=$(cat "$PID")
    case "$pid" in ''|*[!0-9]*|0|1) return 1 ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    [ "$(readlink "/proc/$pid/cwd")" = "$(readlink -f "$DIR")" ] || return 1
    tr '\000' '\n' < "/proc/$pid/cmdline" | grep -qx 'dlna_emu'
}

case "$1" in
  start)
    if running; then echo "Already running: $pid"; exit 0; fi
    mkdir -p /opt/var/run /opt/var/log || exit 1
    cd "$DIR" || exit 1
    [ -x "$PY" ] && [ -r config.yaml ] || exit 1
    (trap '' HUP; exec "$PY" -u -m dlna_emu -c config.yaml) \
        </dev/null >>"$LOG" 2>&1 &
    echo "$!" > "$PID"
    sleep 2
    running || { echo "Check $LOG"; exit 1; }
    echo "Started: $pid"
    ;;
  stop)
    if running; then
        kill "$pid" || exit 1
        n=0
        while running; do
            n=$((n + 1))
            [ "$n" -lt 15 ] || { echo "Still running: $pid"; exit 1; }
            sleep 1
        done
    fi
    rm -f "$PID"
    ;;
  restart) "$0" stop && "$0" start ;;
  status) running && echo "Running: $pid" || { echo "Not running"; exit 1; } ;;
  *) echo "Usage: $0 start|stop|restart|status"; exit 1 ;;
esac
```

Активируйте службу и проверьте журнал:

```sh
chmod 755 /opt/etc/init.d/S99dlna-emu
/opt/etc/init.d/S99dlna-emu start
/opt/etc/init.d/S99dlna-emu status
tail -n 40 /opt/var/log/dlna-emu.log
```

Для остановки используйте `/opt/etc/init.d/S99dlna-emu stop`, после изменения адреса, портов или кода — `/opt/etc/init.d/S99dlna-emu restart`. После перезагрузки роутера проверьте фактический запуск. Перенаправленный в файл вывод накапливается, настройте ротацию с учётом места на накопителе.

## Если что-то пошло не так

| Симптом | Что проверить |
|---|---|
| `opkg: not found` | Вы вошли в оболочку Entware и диск с `/opt` смонтирован |
| Ручной запуск работает, служба нет | Путь к Python, формат LF, права на запуск, доступность LAN-адреса и накопителя во время старта |
| Сервер не виден | Проверьте XML, UDP 1900, multicast, TCP 8200, гостевую изоляцию и встроенный DLNA-сервер роутера на том же порту |
| Не открывается панель | Проверьте LAN-адрес и TCP 8088. Не открывайте управление со стороны WAN |
| Пустое радио | Проверьте `radio.folder`, расширения и адреса потоков внутри списков |
| Нет звука Akniga | Проверьте FFmpeg, нагрузку и свободное место |
| Звук возвращает 418 или 429 | Дождитесь окончания паузы. По одному HTTP-коду нельзя определить действительность токена |
| Пропало избранное | Проверьте, какой конфиг загрузился, и доступ к файлам `akniga_favorites.json` и `favorites_sites.json` рядом с ним |
