# Рабочее место технолога

На рабочем месте открывается интерфейс сервиса API. Он принимает ZIP, показывает ход расчёта, операции, ссылки на документы и проверяемые ответы по A04 и A07. Шесть этапов расчёта исполняет один воркер. GigaChat отвечает на отдельные вопросы технолога о документах. Для штатного расчёта ZIP модель не требуется.

## Готовый комплект для переноса

Распакуйте `dist/CNC-Workplace-Docker.zip` в отдельный каталог. Он содержит установщик клиента, README.txt, файлы Compose и образы Linux x86-64. Для рабочего места без выхода в интернет с уже установленным Docker выполните в распакованном каталоге:

```sh
docker load -i images.tar
docker compose up -d
```

Откройте http://127.0.0.1:18080/. Существующая модель на GPU подключается по схеме ниже. Комплект образов содержит исполняемый код и зависимости обработки STEP. Расчёты и данные загружаются пользователем отдельно.

## Linux с GPU на другой машине

Открыть туннель к уже запущенной модели в отдельном терминале:

```sh
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:8081:127.0.0.1:8081 USER@GPU_HOST
```

Из корня проекта:

```sh
docker compose -f compose.yaml -f compose.intelion.yaml up -d --build
```

Интерфейс доступен на http://127.0.0.1:18080/. В этой конфигурации API использует сеть хоста Linux для доступа к туннелю. Воркер и API хранят материалы в именованном томе. Проверка контейнеров:

```sh
docker compose -f compose.yaml -f compose.intelion.yaml ps
```

На текущем ноутбуке Docker Compose подключается к пользовательскому сокету Podman. Перед командой Compose в новом терминале:

```sh
systemctl --user start podman.socket
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/podman/podman.sock"
```

## Windows

Запустите CNC-Workplace-Setup.exe. Подставьте адрес API. Установщик создаёт ярлык в меню «Пуск» и на рабочем столе для текущего пользователя. Клиент показывает интерфейс API в системном браузере. Реальный адрес заводского сервера задаётся при установке и хранится в %LOCALAPPDATA%\CNC-Workplace\workplace.ini.

Для стенда Intelion с выданным SSH-доступом откройте терминал на Windows и оставьте туннель работающим:

```powershell
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:18080:127.0.0.1:18080 USER@GPU_HOST
```

В установщике оставьте http://127.0.0.1:18080/. Через этот туннель расчёт и модель доступны на сервере. Если API работает на самой Windows через базовый compose.yaml, укажите опубликованный порт Docker Desktop (по умолчанию 8000). Для установки без интернета достаточно заранее перенести установщик, когда сервис уже доступен в заводской сети.

Сборка клиента и установщика из корня проекта с NSIS 3:

```powershell
New-Item -ItemType Directory -Force dist
makensis /DLAUNCHER packaging/windows/workplace.nsi
makensis packaging/windows/workplace.nsi
```

## Службы Intelion

В каталоге intelion лежат применённые службы systemd. Для их переноса нужны системный пользователь cnc-workplace, проект и venv в /opt/cnc-workplace с установленными ./worker[geometry] и api/requirements.txt. Сервис модели ожидает проверенные веса и CUDA-сборку llama-server в /opt/cnc-gigachat. Службы слушают loopback. Данные API и воркера хранятся в /var/lib/cnc-workplace. На GPU реальная выдача модели проверяется запросом к /document-questions после завершённого расчёта. Проверка состояния служб:

```sh
systemctl is-active cnc-workplace-api cnc-workplace-worker cnc-gigachat20b
```
