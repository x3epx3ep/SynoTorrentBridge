"""Фоновый монитор: уведомления о завершении закачек (запуск: --monitor).

Работает без окон, из автозагрузки (HKCU Run). Раз в POLL_SECONDS опрашивает
Download Station и показывает тост, когда задача переходит в статус «завершена».
Состояние хранится в monitor_state.json — перезапуск не порождает повторных
уведомлений.
"""

from __future__ import annotations

import json
import logging
import tkinter as tk

from . import theme, winsync
from .dpi import px
from .config import APP_DIR, load_config, is_configured
from .syno_api import SynoError, DS2_FINISHED

log = logging.getLogger("monitor")

POLL_SECONDS = 60
STATE_PATH = APP_DIR / "monitor_state.json"
FINISHED = DS2_FINISHED  # DS2: 5 — завершена, 8 — завершена и раздаётся
STOP_CHECK_MS = 1000
OTP_CODES = {403, 404, 406}


def _load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def show_toast(root: tk.Tk, title: str, text: str, timeout_ms: int = 9000) -> None:
    """Тост в правом нижнем углу; клик — закрыть."""
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.configure(bg=theme.CARD, highlightbackground=theme.BORDER,
                  highlightthickness=1)
    tk.Frame(top, bg=theme.ACCENT, width=px(4)).pack(side="left", fill="y")
    body = tk.Frame(top, bg=theme.CARD)
    body.pack(side="left", fill="both", expand=True, padx=px(12), pady=px(10))
    tk.Label(body, text=title, bg=theme.CARD, fg=theme.TEXT,
             font=(theme.FONT, 10, "bold")).pack(anchor="w")
    tk.Label(body, text=text, bg=theme.CARD, fg=theme.MUTED,
             font=(theme.FONT, 9), wraplength=px(320),
             justify="left").pack(anchor="w", pady=px(2, 0))
    top.update_idletasks()
    w, h = top.winfo_width(), top.winfo_height()
    x = top.winfo_screenwidth() - w - px(16)
    y = top.winfo_screenheight() - h - px(64)
    top.geometry(f"+{x}+{y}")
    for wgt in (top, body, *body.winfo_children()):
        wgt.bind("<Button-1>", lambda _e: top.destroy())
    top.after(timeout_ms, top.destroy)


class Monitor:
    def __init__(self, root: tk.Tk, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.client = None
        self.state = _load_state()          # task_id -> status
        self.snapshot_done = bool(self.state)
        self.otp_warned = False

    def _make_client(self):
        from .gui import make_client  # фабрика клиента из GUI (без OTP-диалога)
        return make_client(self.cfg)

    def _poll(self):
        self.accept(self.client.list_tasks())

    def accept(self, tasks):
        current = {}
        for t in tasks:
            try:
                current[str(t.get("id"))] = int(t.get("status", 0))
            except (TypeError, ValueError):
                continue  # DSM 6 отдаёт статус строкой — монитор работает только с DS2

        if not self.snapshot_done:
            # первый успешный опрос — только запоминаем, без уведомлений
            self.snapshot_done = True
        else:
            for tid, status in current.items():
                old = self.state.get(tid)
                if is_finish_transition(old, status):
                    title = next((str(t.get("title", "")) for t in tasks
                                  if str(t.get("id")) == tid), tid)
                    log.info("Завершена задача: %s", title)
                    show_toast(self.root, "Загрузка завершена ✓", title)

        self.otp_warned = False
        self.state = current
        _save_state(self.state)


def is_finish_transition(old, new) -> bool:
    """Задача только что докачалась: была в работе, стала завершённой
    (в том числе сразу ушла на раздачу)."""
    return new in FINISHED and old is not None and old not in FINISHED


def run(settings=False, force_monitor=False) -> None:
    import time
    from .gui import SettingsDialog, run_bg, setup_root
    from .registry_win import is_autostart
    from .tray import Tray

    signals = winsync.signals()
    if signals.closing():
        return
    lock = winsync.MonitorLock()
    if not lock.acquire():
        if settings:
            signals.open_settings()
        return
    tray = None
    root = None
    try:
        root = setup_root()
        tray = Tray()
        tray.start()
        dialog = None
        mon = None
        deadline = 0
        busy = False
        enabled = None

        def show_settings():
            nonlocal dialog
            if dialog is None or not dialog.winfo_exists():
                dialog = SettingsDialog(root)
            dialog.deiconify()
            dialog.lift()
            dialog.focus_force()

        def check(manual=False):
            nonlocal mon, deadline, busy, enabled
            if busy:
                return
            cfg = load_config()
            enabled = force_monitor or is_autostart()
            deadline = time.monotonic() + POLL_SECONDS
            if not is_configured(cfg):
                tray.update("Настройте подключение к NAS")
                if manual:
                    show_settings()
                return
            if not enabled and not manual:
                tray.update("Работает · уведомления выключены")
                return
            if mon is None or cfg != mon.cfg:
                mon = Monitor(root, cfg)
                mon.client = mon._make_client()
            busy = True
            tray.update("Проверка NAS…")

            def done(tasks):
                nonlocal busy
                busy = False
                if enabled:
                    mon.accept(tasks)
                tray.update(f"NAS доступен · задач: {len(tasks)}" +
                            ("" if enabled else " · уведомления выкл."))

            def error(exc):
                nonlocal busy, mon
                busy = False
                if isinstance(exc, SynoError) and exc.code in OTP_CODES:
                    tray.update("Требуется код 2FA в настройках")
                    if not mon.otp_warned:
                        show_toast(root, "SynoTorrentBridge", "Подтвердите вход в настройках.")
                        mon.otp_warned = True
                else:
                    tray.update("Нет связи с Download Station")
                    mon = None

            run_bg(root, mon.client.list_tasks, done, error)

        def tick():
            nonlocal deadline
            if lock.stop_requested() or signals.closing():
                root.destroy()
                return
            root.after(200, tick)
            if signals.settings_requested():
                show_settings()
            while not tray.actions.empty():
                if tray.actions.get_nowait() == "settings":
                    show_settings()
                else:
                    check(manual=True)
            if time.monotonic() >= deadline:
                check()

        def refresh(event):
            nonlocal deadline
            if event.widget is dialog:
                deadline = 0

        root.bind_all("<Destroy>", refresh, add="+")
        if settings:
            show_settings()
        root.after(100, tick)
        root.mainloop()
    finally:
        if tray:
            tray.stop()
        lock.release()
        log.info("Программа в трее завершена")
