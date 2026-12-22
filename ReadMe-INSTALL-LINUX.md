# DLNA-emu на Linux, NAS и мини-ПК

Для первого запуска нужны Python 3, виртуальное окружение и папка `dlna_emu` с файлом `__main__.py`. Примеры рассчитаны на обычного пользователя с домашним каталогом, Python 3.12 или 3.13 и рабочей папкой `~/dlna-emu`. Для NAS без systemd используйте планировщик производителя.

**При обновлении** сначала остановите сервер. Сохраните копию рабочей папки с конфигом, JSON, радио и плейлистами. Обновляйте код внутри `dlna_emu`. Существующий `config.yaml` оставьте на месте. Если версия Python не менялась, начните с проверки импортов в разделе 2.

## 1. Системные пакеты

Выберите команды для своего дистрибутива. FFmpeg используется для глав Akniga и перекодирования. Если эти функции не нужны, пакет можно пропустить.

**Debian / Ubuntu**

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip unzip ffmpeg
```

**Fedora**

```bash
sudo dnf install python3 python3-pip unzip ffmpeg-free
```

**Arch Linux**

```bash
sudo pacman -S --needed python python-pip unzip ffmpeg
```

Для NAS проверьте наличие Python, модуля `venv` и FFmpeg в репозитории производителя. Если пакет запускается в контейнере, обеспечьте доступ к каталогу музыки и прохождение SSDP в домашнюю сеть.

## 2. Распакуйте сервер и создайте окружение

Для новой установки поместите архив `dlna_emu.zip` в домашнюю папку. Если архив уже распакован, сразу перейдите в каталог, содержащий папку `dlna_emu`.

```bash
mkdir -p "$HOME/dlna-emu"
cd "$HOME/dlna-emu"
unzip "$HOME/dlna_emu.zip"
ls dlna_emu/__main__.py
mkdir -p radio Music
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install requests PyYAML pycryptodome Pillow
```

В архиве только с пакетом нет `requirements.txt`. Для полного комплекта с собственной спецификацией зависимостей используйте `.venv/bin/python -m pip install -r requirements.txt`. Не запускайте pip через sudo.

- `requests` выполняет запросы к площадкам и WebDAV.
- `PyYAML` читает и сохраняет вложенные настройки.
- `pycryptodome` предоставляет модуль `Crypto` для аудиокниг и музыки.
- `Pillow` обрабатывает обложки.

Проверьте окружение из рабочей папки:

```bash
.venv/bin/python -c "import sys, ssl, requests, yaml, Crypto.Cipher.AES, PIL.Image, dlna_emu.server; print(sys.version, ssl.OPENSSL_VERSION)"
command -v ffmpeg
ip -4 addr
```

Если система обновила основную версию Python и окружение перестало запускаться, создайте новое окружение и повторите установку зависимостей. Не переносите `.venv` между машинами.

## 3. Настройте config.yaml

Подставьте IP сетевой карты, через которую виден ресивер. Адрес `192.168.1.50` служит примером. Если у машины один интерфейс, можно убрать строку `announce_ip` и проверить автоматически выбранный адрес в логе. Укажите реальный каталог музыки. В примере он находится внутри рабочей папки.

```bash
cd "$HOME/dlna-emu"
umask 077
nano config.yaml
```

Подойдёт любой текстовый редактор. Сохраните в UTF-8, отступы делайте пробелами.

```yaml
server:
  name: "DLNA-emu Linux"
  announce_ip: "192.168.1.50"
  port: 8200
  ffmpeg: "ffmpeg"
web:
  enabled: true
  port: 8088
radio:
  folder: "./radio"
files:
  roots:
    - "./Music"
  playlists:
    enabled: true
    store: "emulator"
akniga:
  enabled: true
  chapter_kbps: 128
```

- Для внешнего диска замените `./Music` абсолютным путём, например `/mnt/music`. У пользователя службы должны быть права чтения файлов и прохода по родительским каталогам.
- Списки станций `.m3u` или `.m3u8` положите в `radio`. Локальные плейлисты при `store: emulator` сохраняются в `playlists` рядом с конфигом. В режиме `store: folder` укажите каталог в `files.playlists_folder`.
- Для [WebDAV, FTP и FTPS](ReadMe-NETWORK-STORAGE.md) используйте `network_storages`. SMB и NFS сначала смонтируйте в системе.
- Путь до FFmpeg меняется в **Настройки → Сервер**. Если служба не находит команду, подставьте в `server.ffmpeg` полный путь, который выдала `command -v ffmpeg`. Старое поле `akniga.ffmpeg` используется как запасное.

## 4. Первый запуск и проверка

```bash
cd "$HOME/dlna-emu"
chmod 600 config.yaml
.venv/bin/python -m dlna_emu -c config.yaml
```

1. Сверьте адреса `DLNA MediaServer` и `Web UI` с адресом Linux-машины. Локально откройте [веб-панель](http://127.0.0.1:8088/), с другого устройства — `http://192.168.1.50:8088/`.
2. Откройте `http://192.168.1.50:8200/description.xml` с другого устройства. В XML проверьте имя сервера.
3. На ресивере выберите **Сеть → Server / DLNA → DLNA-emu Linux**. Запустите локальный MP3, затем радиостанцию. После изменения списков выберите **Радио → Перечитать**.
4. В веб-панели подключите нужные аккаунты. Для проверки Звука откройте **Коллекция → Мне нравится** и включите трек. Ответ профиля сам по себе не проверяет доступ к музыке.
5. Нажмите **Ctrl+C** перед настройкой автозапуска. После изменения IP или портов нужен перезапуск.

## 5. Автозапуск через systemd

Узнайте имя пользователя и полный путь командами `id -un` и `pwd`. Создайте `/etc/systemd/system/dlna-emu.service` через `sudoedit`. Замените `USER` и оба пути. Символ `~` в этом файле не используется.

```ini
[Unit]
Description=DLNA-emu media server
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=USER
WorkingDirectory=/home/USER/dlna-emu
ExecStart=/home/USER/dlna-emu/.venv/bin/python -u -m dlna_emu -c config.yaml
Restart=on-failure
RestartSec=10
UMask=0077

[Install]
WantedBy=multi-user.target
```

Если папка музыки монтируется системой, добавьте в `[Unit]` строку `RequiresMountsFor=/mnt/music` с вашим путём. Для NAS без systemd в планировщике задайте ту же рабочую папку и абсолютную команду из `ExecStart`.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dlna-emu
systemctl status dlna-emu --no-pager
sudo journalctl -u dlna-emu -n 50 --no-pager
```

| Действие | Команда |
|---|---|
| Смотреть лог | `sudo journalctl -u dlna-emu -f` |
| Перезапустить после обновления | `sudo systemctl restart dlna-emu` |
| Остановить до следующего запуска | `sudo systemctl stop dlna-emu` |
| Остановить и убрать автозапуск | `sudo systemctl disable --now dlna-emu` |

После изменения самого файла службы повторите `sudo systemctl daemon-reload` и перезапустите службу.

## Диагностика

| Симптом | Что проверить |
|---|---|
| `No module named dlna_emu` | В рабочем каталоге должен быть `dlna_emu/__main__.py`. Проверьте `WorkingDirectory` |
| В терминале работает, в службе нет | Сравните пользователя, путь к Python, точку монтирования, права на конфиг и каталог данных |
| Виден XML, но сервер не обнаруживается | SSDP использует UDP 1900 и multicast. Проверьте изоляцию Wi-Fi, VLAN, VPN и адрес в `announce_ip` |
| XML или панель недоступны | Проверьте `ss -lntup`, TCP 8200 и 8088. Разрешайте доступ только с доверенной LAN. Проброс на WAN не нужен |
| Ошибка HTTP 418 или 429 | Дождитесь окончания паузы сервиса. В **Консоли** проверьте, где возник отказ. Это не доказательство истечения токена |
| Не играет глава Akniga | Проверьте `ffmpeg -version` от имени пользователя службы и путь в конфиге |
| Не сохраняются настройки или избранное | Нужна запись и в каталог конфигурации. Проверьте `akniga_favorites.json`, `favorites_sites.json` и `playlists` |

Лимит избранного Akniga — 500 книг. Для остальных площадок действует отдельный лимит до 500 записей на площадку.

Держите конфиг и резервные копии вне общедоступных папок. В них могут быть пароли и токены.
