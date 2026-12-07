"""Точка входа SynoTorrentBridge.

Использование:
  SynoTorrentBridge.exe  "magnet:?xt=..."   — добавить magnet
  SynoTorrentBridge.exe  "C:\\...\\file.torrent" — добавить торрент-файл
  SynoTorrentBridge.exe  --settings          — окно настроек
  SynoTorrentBridge.exe  --register          — включить перехват magnet/.torrent
  SynoTorrentBridge.exe  --unregister        — выключить перехват
  SynoTorrentBridge.exe  --monitor           — фоновый монитор уведомлений (автозагрузка)
  SynoTorrentBridge.exe  --uninstall         — удалить программу и все её следы
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from .config import APP_DIR, LOG_PATH

LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


def _rotate_log() -> None:
    """Ротация при старте: bridge.log → bridge.log.1 → … → .3.

    Делается до открытия файла, а не RotatingFileHandler'ом: журнал пишут
    сразу несколько процессов (окно + монитор), и переименование открытого
    файла в Windows не удалось бы."""
    try:
        if not LOG_PATH.exists() or LOG_PATH.stat().st_size < LOG_MAX_BYTES:
            return
        for i in range(LOG_BACKUPS, 0, -1):
            src = LOG_PATH.with_name(f"{LOG_PATH.name}.{i - 1}") if i > 1 else LOG_PATH
            dst = LOG_PATH.with_name(f"{LOG_PATH.name}.{i}")
            if src.exists():
                os.replace(src, dst)
    except OSError:
        pass  # файл занят другим процессом — повернём в следующий раз


def _setup_logging() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    _rotate_log()
    handlers: list = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if sys.stderr is not None:  # в собранном exe без консоли stderr нет
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def _housekeeping(repair: bool) -> None:
    """Уборка после обновления и починка путей, если exe переместили."""
    if not getattr(sys, "frozen", False):
        return
    from . import __version__, registry_win, updater
    updater.cleanup_leftovers()
    # SYNO_BRIDGE_NO_REPAIR=1 — для проверок копий exe, чтобы не перетянуть
    # на тестовую копию перехват и автозагрузку настоящей установки
    if repair and not os.environ.get("SYNO_BRIDGE_NO_REPAIR"):
        registry_win.repair_paths(__version__)


def main(argv: list | None = None) -> int:
    from . import dpi
    dpi.enable()  # до любого tk.Tk(): иначе на экранах 150–200 % интерфейс мелкий
    _setup_logging()
    args = list(sys.argv[1:] if argv is None else argv)
    log = logging.getLogger("main")
    from . import __version__
    log.info("Запуск %s, аргументов: %d", __version__, len(args))

    cmd = args[0] if args else ""
    if cmd == "--apply-update" and len(args) >= 4:
        # режим второй стадии обновления: нас запустила старая версия
        from . import updater
        try:
            updater.apply_update(args[1], int(args[2]), args[3])
        except Exception as e:  # noqa: BLE001
            log.exception("Обновление не применено")
            try:
                import tkinter as tk
                from tkinter import messagebox
                r = tk.Tk()
                r.withdraw()
                messagebox.showerror("Обновление SynoTorrentBridge",
                                     f"Не удалось установить обновление:\n{e}\n\n"
                                     f"Прежняя версия осталась на месте: {args[1]}")
                r.destroy()
            except Exception:  # noqa: BLE001
                pass
            return 1
        return 0

    if cmd in ("--setup-stop", "--setup-configure", "--setup-remove"):
        from . import registry_win as rw, winsync
        if cmd == "--setup-stop":
            winsync.signals().close_all()
            return 0
        if not rw.installed():
            return 2
        if cmd == "--setup-remove":
            winsync.signals().close_all()
            rw.unregister()
            rw.set_autostart(False)
        else:
            winsync.stop_monitor()  # also handles migration from a portable monitor
            if "preserve" in args:
                rw.repair_paths(__version__)
                rw.unregister_app()
                return 0
            if "associate" in args:
                rw.register()
            elif rw.is_registered():
                rw.unregister()
            rw.set_autostart("monitor" in args)
            rw.unregister_app()  # remove the legacy portable uninstall entry
        return 0

    from . import winsync
    winsync.scope_monitor()
    if winsync.signals().closing():
        return 0
    if cmd not in ("--uninstall", "--unregister"):
        try:
            # монитор пути не чинит: его запускает автозагрузка, и он не должен
            # перетягивать перехват на себя, если копий программы несколько
            _housekeeping(repair=cmd not in ("--monitor", "--tray"))
        except Exception:  # noqa: BLE001
            log.exception("Уборка при старте")

    from . import registry_win
    from . import gui

    if cmd in ("", "--settings", "-s", "--monitor", "--tray"):
        from . import monitor
        monitor.run(settings=cmd not in ("--monitor", "--tray"),
                    force_monitor=cmd == "--monitor" and not registry_win.installed())
        return 0
    if cmd == "--register":
        registry_win.register()
        registry_win.register_app(__version__)
        print("Перехват magnet: и .torrent включён.")
        return 0
    if cmd == "--unregister":
        registry_win.unregister()
        print("Перехват выключен.")
        return 0
    if cmd == "--uninstall":
        if registry_win.installed():
            import subprocess
            subprocess.Popen([str(Path(sys.executable).with_name("unins000.exe"))],
                             env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
            return 0
        from . import uninstall
        uninstall.run()
        return 0

    if registry_win.installed() and not winsync.monitor_running():
        import subprocess
        subprocess.Popen([sys.executable, "--tray"],
                         env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
    source = cmd.strip().strip('"')
    if source.lower().startswith("magnet:"):
        gui.run_add(source)
        return 0
    if Path(source).is_file():
        gui.run_add(str(Path(source).resolve()))
        return 0

    print(f"Не понимаю аргумент: {source}\nОжидается magnet-ссылка, путь к .torrent или --settings.")
    gui.open_settings()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
