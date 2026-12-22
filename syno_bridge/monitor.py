"""Фоновый монитор: уведомления о завершении закачек (запуск: --monitor).

Работает без окон, из автозагрузки (HKCU Run). Раз в POLL_SECONDS опрашивает
Download Station и показывает тост, когда задача переходит в статус «завершена».
Состояние хранится в monitor_state.json — перезапуск не порождает повторных
уведомлений.
"""

from __future__ import annotations

import json
import threading
import logging
import tkinter as tk

from . import theme, winsync
from .dpi import px
from .config import APP_DIR, load_config, is_configured
from .syno_api import LoginRefused, DS2_FINISHED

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


def profile(cfg):
    return [cfg.get(k) for k in ("host", "port", "https", "username")]


class Monitor:
    def __init__(self, root: tk.Tk, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.client = None
        saved = _load_state()
        self.state = (saved.get("tasks", {}) if isinstance(saved, dict)
                      and saved.get("profile") == profile(cfg) else {})
        self.lock = threading.Lock()
        self.blocked = False
        self.snapshot_done = bool(self.state)
        self.otp_warned = False

    def _make_client(self):
        from .gui import make_client  # фабрика клиента из GUI (без OTP-диалога)
        return make_client(self.cfg)

    def may_poll(self, manual):
        if manual:
            self.blocked = False
        return not self.blocked

    def refusal(self, exc):
        if not isinstance(exc, LoginRefused):
            return None
        self.blocked = True
        reason = "Требуется код 2FA в настройках" if exc.code in OTP_CODES else str(exc)
        if not self.otp_warned:
            show_toast(self.root, "SynoTorrentBridge", reason)
            self.otp_warned = True
        return reason

    def fetch(self):
        with self.lock:
            return self.client.list_tasks()

    def close(self, wait=False):
        def logout():
            with self.lock:
                self.client.logout(timeout=2)
        worker = threading.Thread(target=logout, daemon=True)
        worker.start()
        if wait:
            worker.join(1.2)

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
        _save_state(dict(profile=profile(self.cfg), tasks=self.state))


def is_finish_transition(old, new) -> bool:
    """Задача только что докачалась: была в работе, стала завершённой
    (в том числе сразу ушла на раздачу)."""
    return new in FINISHED and old is not None and old not in FINISHED


def station_url(cfg):
    """Launch the DSM application without embedding a session or credentials."""
    from urllib.parse import urlsplit
    from .config import base_url
    host = cfg.get("host", "").strip()
    if not host or any(c in host for c in "/\\?#@") or any(c.isspace() for c in host):
        raise ValueError("Проверьте адрес NAS в настройках.")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    url = base_url(dict(cfg, host=host))
    if not urlsplit(url).port:
        raise ValueError("Проверьте порт DSM в настройках.")
    return url + "/?launchApp=SYNO.SDS.DownloadStation.Application"


def run(settings=False, force_monitor=False) -> None:
    import time
    from .gui import SettingsDialog, run_bg, setup_root
    from .registry_win import is_autostart
    from .tray import Tray
    from .release_ui import release_ui
    from tkinter import messagebox
    import webbrowser

    signals = winsync.signals()
    if signals.closing():
        return
    lock = winsync.MonitorLock()
    if not lock.acquire():
        if settings:
            signals.open_settings()
        return
    mon = None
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

        def verified(cfg):
            # A probe may refer to unsaved credentials. Never resume an old
            # account because a different account was successfully tested.
            if mon and all(cfg.get(k) == mon.cfg.get(k) for k in
                           ("host", "port", "https", "username", "password_enc", "device_id")):
                mon.blocked = False
                mon.otp_warned = False

        def show_settings():
            nonlocal dialog
            if dialog is None or not dialog.winfo_exists():
                dialog = SettingsDialog(root)
                dialog.on_verified = verified
            else:
                dialog._update_check(manual=False)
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
            if mon and any(cfg.get(k) != mon.cfg.get(k) for k in
                           ("host", "port", "https", "verify_ssl", "username", "password_enc", "device_id")):
                mon.close()
                mon = None
            if cfg.get("read_error"):
                tray.update("Не удалось прочитать config.json")
                if manual:
                    show_settings()
                return
            if not is_configured(cfg):
                tray.update("Настройте подключение к NAS")
                if manual:
                    show_settings()
                return
            if not enabled and not manual:
                tray.update("Работает · уведомления выключены")
                return
            if mon and not mon.may_poll(manual):
                return
            if mon is None:
                mon = Monitor(root, cfg)
                mon.client = mon._make_client()
            mon.blocked = False
            busy = True
            tray.update("Проверка NAS…")

            def done(tasks):
                nonlocal busy
                mon.otp_warned = False
                busy = False
                if enabled:
                    mon.accept(tasks)
                tray.update(f"NAS доступен · задач: {len(tasks)}" +
                            ("" if enabled else " · уведомления выкл."))

            def error(exc):
                nonlocal busy, mon
                busy = False
                reason = mon.refusal(exc)
                if reason:
                    tray.update(reason)
                else:
                    tray.update("Нет связи с Download Station")
                    mon.close()
                    mon = None

            run_bg(root, mon.fetch, done, error)

        def tick():
            nonlocal deadline
            if lock.stop_requested() or signals.closing():
                root.destroy()
                return
            root.after(200, tick)
            if signals.settings_requested():
                show_settings()
            while not tray.actions.empty():
                action = tray.actions.get_nowait()
                if action == "settings":
                    show_settings()
                elif action == "check":
                    check(manual=True)
                elif action == "station":
                    try:
                        if not webbrowser.open(station_url(load_config())):
                            raise OSError("Не удалось открыть браузер.")
                    except (ValueError, OSError) as exc:
                        messagebox.showwarning("Download Station", str(exc), parent=root)
                elif action == "updates":
                    release_ui(root).check(manual=True)
                elif action == "about":
                    release_ui(root).about()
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
        if mon:
            mon.close(wait=True)
        if tray:
            tray.stop()
        lock.release()
        log.info("Программа в трее завершена")
