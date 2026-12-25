# Установка и настройка DLNA-emu на OpenWrt 25.12.x

Пошаговая инструкция по установке, настройке и автозапуску **DLNA-emu** на роутере с OpenWrt.

---

## 1. Установка Python и библиотек

Подключитесь к роутеру по SSH и выполните:

```bash
apk update
apk add python3 python3-requests python3-yaml python3-cryptodome
```

Проверьте версию Python:

```bash
python3 --version
```

Проверьте наличие необходимых библиотек:

```bash
python3 -c "import requests, yaml; from Crypto.Cipher import AES; print('Основные библиотеки OK')"
```

**Ожидаемый результат:**

```
Основные библиотеки OK
```

Установите распаковщик ZIP:

```bash
apk update
apk add unzip
```

---

## 2. Передача архива с компьютера

Скопируйте архив `DLNA-emu.zip` с компьютера на роутер.

Команда выполняется в **Windows PowerShell**:

> Вместо `192.168.2.1` подставьте IP вашего роутера,  
> вместо `C:\tmp\DLNA-emu\` — путь к папке с архивом.

```powershell
scp -O "C:\tmp\DLNA-emu\dlna-emu-3000.zip" root@192.168.2.1:/root/
```

Флаг `-O` включает старый режим SCP — он необходим для совместимости с SSH-сервером роутера.

Проверьте наличие архива на роутере:

```bash
ls -lh "/root/dlna-emu-3000.zip"
```

---

## 3. Размещение программы

Создайте каталог:

```bash
mkdir -p /opt/dlna-emu
```

Распакуйте архив в этот каталог:

```bash
unzip -q "/root/dlna-emu-3000.zip" -d /opt/dlna-emu
```

В итоге программа будет находиться здесь:

```
/opt/dlna-emu
```

Проверьте импорт:

```bash
cd /opt/dlna-emu
python3 -c "import dlna_emu.server; print('DLNA-emu import OK')"
```

---

## 4. Настройка `config.yaml`

Основной файл настроек:

```
/opt/dlna-emu/config.yaml
```

### Раздел `server`

```yaml
server:
  name: "DLNA-emu"
  host: "0.0.0.0"
  port: 8200
  announce_ip: "192.168.2.1"
```

- **`announce_ip`** — IP-адрес роутера в локальной сети, через который WiiM Pro будет обращаться к DLNA-серверу.  
  В примере: `192.168.2.1`.

Веб-интерфейс использует порт **8088**.

### Раздел `yandex`

Вставьте свой OAuth-токен Яндекс Музыки:

```yaml
yandex:
  token: "ВАШ_ТОКЕН"
  quality: "flac"
```

---

## 5. Первый запуск и проверка

Запустите вручную:

```bash
cd /opt/dlna-emu
python3 -u -m dlna_emu -c config.yaml
```

При успешном запуске в сообщениях появятся адреса DLNA-сервера и веб-интерфейса.

Для выхода из ручного запуска нажмите **Ctrl+C**.

### Проверка в браузере

| Сервис          | Адрес                      |
|-----------------|----------------------------|
| Веб-интерфейс   | http://192.168.2.1:8088   |
| DLNA-сервер     | http://192.168.2.1:8200   |

---

## 6. Создание службы автозапуска

Чтобы DLNA-emu автоматически запускался после перезагрузки роутера, создаём службу OpenWrt через **procd**.

Откройте файл:

```bash
vi /etc/init.d/dlna-emu
```

Вставьте следующее содержимое:

```sh
#!/bin/sh /etc/rc.common
START=95
STOP=10
USE_PROCD=1
start_service() {
    procd_open_instance
    procd_set_param command /usr/bin/python3 -u -m dlna_emu -c /opt/dlna-emu/config.yaml
    procd_set_param env PYTHONPATH=/opt/dlna-emu
    procd_set_param respawn 3600 5 5
    procd_set_param stdout 1
    procd_set_param stderr 1
    procd_close_instance
}
```

Установите права на выполнение:

```bash
chmod 755 /etc/init.d/dlna-emu
```

---

## 7. Включение автозапуска и запуск службы

Выполните один раз:

```bash
/etc/init.d/dlna-emu enable
/etc/init.d/dlna-emu start
```

- Первая команда включает автоматический запуск при загрузке роутера.
- Вторая запускает сервер немедленно.

Проверьте состояние:

```bash
/etc/init.d/dlna-emu status
```

**Ожидаемый результат:** `running`

Проверьте TCP-порты:

```bash
netstat -lntp | grep -E ':8200|:8088'
```

Должны отображаться порты **8200** и **8088** в состоянии `LISTEN`.

---

## 8. Если сервер остановился

Для перезапуска службы выполните:

```bash
/etc/init.d/dlna-emu restart
```

---

## 9. Проверка автозапуска после перезагрузки

Перезагрузите роутер:

```bash
reboot
```

После загрузки проверьте:

```bash
/etc/init.d/dlna-emu status
```

Если отображается `running` — автозапуск работает.

---

## Основные команды на каждый день

| Действие              | Команда                          |
|-----------------------|----------------------------------|
| Проверить состояние   | `/etc/init.d/dlna-emu status`    |
| Запустить             | `/etc/init.d/dlna-emu start`     |
| Остановить            | `/etc/init.d/dlna-emu stop`      |
| Перезапустить         | `/etc/init.d/dlna-emu restart`   |
| Включить автозапуск   | `/etc/init.d/dlna-emu enable`    |
| Отключить автозапуск  | `/etc/init.d/dlna-emu disable`   |

> **Важно:** после первоначальной настройки автозапуск уже включён.  
> При обычной работе ничего запускать вручную не требуется.  
> Если сервер остановился — достаточно команды `restart`.
