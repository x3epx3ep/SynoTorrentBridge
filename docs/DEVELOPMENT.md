# Commands and development · Команды и сборка

[English README](../README.md) · [Русская инструкция](../README.ru.md) · [Windows CI](../.github/workflows/windows.yml)

## Command line · Командная строка

Run the executable from its folder. Quote the path or the entire magnet URI so that the shell preserves spaces and ampersands.

Запускайте EXE из папки программы. Путь к файлу и magnet-ссылку целиком заключайте в кавычки.

| Argument / Аргумент | English | Русский |
| --- | --- | --- |
| `--settings` | Show settings (also the default) | Открыть настройки, как при запуске без аргументов |
| `--tray` | Start in the notification area | Запустить в трее без окна настроек |
| `--monitor` | Start the tray monitor. Installed copies respect the startup setting | Запустить монитор в трее. Установленная версия учитывает настройку автозапуска |
| `--register` | Register magnet and .torrent handlers | Включить перехват ссылок и файлов |
| `--unregister` | Remove handlers and restore previous associations when possible | Снять перехват и по возможности восстановить прежние ассоциации |
| `--uninstall` | Open the uninstaller | Запустить удаление |

```powershell
.\SynoTorrentBridge.exe --settings
.\SynoTorrentBridge.exe "C:\Downloads\example.torrent"
```

## Build on Windows · Сборка в Windows

Use Python 3.12 x64 with Tk and Inno Setup 6. If the compiler is outside its default location, set `$env:ISCC` to the full path to `ISCC.exe`. The application version comes from [syno_bridge/__init__.py](../syno_bridge/__init__.py).

Установите Python 3.12 x64 с Tk и Inno Setup 6. Если компилятор находится вне стандартной папки, задайте полный путь к `ISCC.exe` в переменной `$env:ISCC`. Единственный источник версии приложения — [syno_bridge/__init__.py](../syno_bridge/__init__.py).

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
.\build_installer.ps1
```

| Task / Задача | Command or file / Команда или файл |
| --- | --- |
| Run from source / Запуск без сборки | `python -m pip install -r requirements.txt` → `python main.py` |
| Standalone build only / Только отдельный EXE | `.\build_exe.bat` |
| Full build / Полная сборка | `dist\SynoTorrentBridge.exe`, `dist\SynoTorrentBridge-Setup-<version>.exe`, `dist\SHA256SUMS.txt` |

## Tests · Тесты

Run both commands. The first uses a custom test runner, the second discovers regression and tray tests. They use local fixtures. A tray icon may briefly appear.

Выполните обе команды. Первая запускает основной набор проверок, вторая — регрессионные тесты и тест трея. Подключение к NAS не нужно. На несколько секунд может появиться значок программы.

```powershell
python tests/test_all.py
python -m unittest discover -s tests -p 'test_*.py' -v
```

Additional local checks / Дополнительные локальные проверки:

- `tests/gui_smoke.py`, `tests/gui_flow_test.py`, `tests/magnet_select_test.py` — dialog layout and selection / окна и выбор файлов.
- `tests/otp_flow_test.py`, `tests/otp_settings_flow_test.py` — two-factor login / двухфакторная авторизация.
- `tests/tls_fallback_test.py` — local HTTPS with OpenSSL from Git for Windows / локальный HTTPS с OpenSSL из Git for Windows.

> **Live NAS tests / Проверки на реальном NAS**
>
> Run these separately and only on a test account. `tests/e2e_live.py` creates and removes a pending list. `tests/e2e_magnet_live.py` creates a real download task and folder and attempts cleanup. Check the NAS if interrupted.
>
> Запускайте отдельно и только с тестовой учётной записью. Первый скрипт создаёт и удаляет отложенный список. Второй создаёт настоящую задачу загрузки и папку, затем пытается удалить их. При прерывании проверьте NAS.

## Releases · Выпуск версии

Use a short English commit subject describing the change without a release number. GitHub displays the last commit subject beside each file. Check the [latest release](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest) for the published version. Keep version history in tags, release notes and the [changelog](../CHANGELOG.md).

В заголовке коммита кратко опишите изменение на английском без номера выпуска. Рядом с каждым файлом GitHub показывает заголовок последнего коммита, затронувшего этот файл. Актуальная версия указана в [последнем релизе](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest). Историю версий ведём в тегах, описаниях релизов и [журнале изменений](../CHANGELOG.md).

Use links to the latest release in both guides. CI checks these links, flags hard-coded release numbers and compares the first changelog entry with the application version.

В обеих инструкциях используйте ссылки на последний релиз. При сборке проверяются эти ссылки, отсутствие фиксированных номеров выпусков в инструкциях и совпадение первой записи журнала изменений с версией приложения.

The Windows workflow tests and builds pull requests and pushes to main. A pushed tag matching `v<version>` also creates a draft after checksum verification. Review the notes and test installation, upgrade and removal before publishing. Keep both EXEs and the checksum file together. The updater selects the exact filename for the installation mode and requires the GitHub SHA-256 digest.

GitHub Actions проверяет запросы на слияние и изменения в main. При отправке тега вида `v<версия>` номер должен совпадать с кодом. После проверки сумм создаётся черновик. Проверьте описание, установку, обновление и удаление до публикации. Оставьте в релизе оба EXE и список сумм. Механизм обновлений ищет точное имя файла и сверяет SHA-256 с данными GitHub.

## Compatibility · Совместимость

On DSM 7 the application uses `SYNO.DownloadStation2.*`. For torrent files it tries `create_list` and `Task.List.Polling download` with selected indexes. If the NAS creates a task immediately, the fallback uses `Task.BT.File`. These calls may vary by Download Station version. The monitor treats status 5 as finished and 8 as finished and seeding.

На DSM 7 для .torrent программа сначала пытается передать серверу индексы файлов до запуска задачи. Если NAS создал задачу сразу, программа меняет выбор через `Task.BT.File`. Эти вызовы зависят от версии Download Station. Монитор считает завершением переход в статус 5 или 8.

TLS verification uses Windows trust through truststore. For an untrusted root the fallback adds the Mozilla CA bundle from certifi. Use the hostname on the certificate.

Для проверки TLS программа использует хранилище Windows через truststore. При ошибке доверия к корневому сертификату повторная проверка учитывает также список Mozilla из certifi. Подключайтесь по имени из сертификата.
