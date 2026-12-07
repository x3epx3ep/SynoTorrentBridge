"""Shared release dialogs for Settings and the notification area."""
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from PIL import Image, ImageTk

from . import __version__, registry_win, theme, updater, winsync
from .config import load_config, save_config
from .dpi import px
from .gui import run_bg

PROJECT = "https://github.com/" + updater.GITHUB_REPO
log = logging.getLogger("updates")


def release_ui(root):
    if not hasattr(root, "_release_ui"):
        root._release_ui = ReleaseUI(root)
    return root._release_ui


def notes_text(notes):
    text = re.sub(r"^#{1,6}\s+", "", notes, flags=re.M)
    text = re.sub(r"^[-*] ", "•  ", text, flags=re.M)
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    return text.replace("**", "").replace("`", "").strip() or "Описание выпуска пока не добавлено."


def should_offer(tag, manual, cfg):
    return manual or cfg.get("skip_release") != tag


def remember(**fields):
    cfg = load_config()
    cfg.update(fields)
    save_config(cfg)


def window(parent, title):
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=theme.BG)
    win.resizable(False, False)
    icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "icon.ico"
    win.iconbitmap(str(icon))
    previous = parent.grab_current()
    if previous:
        win.transient(previous)
        win.grab_set()

        def restore(event):
            if event.widget is win and previous.winfo_exists():
                previous.grab_set()
        win.bind("<Destroy>", restore)
    win.lift()
    win.focus_force()
    return win


def label(parent, text, size=10, bold=False, color=theme.TEXT, **kwargs):
    return tk.Label(parent, text=text, font=(theme.FONT, size, "bold" if bold else "normal"),
                    fg=color, bg=parent["bg"], justify="left", anchor="w", **kwargs)


class ReleaseUI:
    def __init__(self, root):
        self.root = root
        self.info_win = self.offer_win = self.progress = None
        self.busy = self.manual = False
        self.settings = None

    @staticmethod
    def focus(win):
        if win is None or not win.winfo_exists():
            return False
        win.deiconify()
        win.lift()
        win.focus_force()
        return True

    def about(self):
        if self.focus(self.offer_win) or self.focus(self.progress) or self.focus(self.info_win):
            return
        w = self.info_win = window(self.root, "О программе")
        card = theme.card_frame(w, fill="x", padx=px(14), pady=px(14, 0))
        head = tk.Frame(card, bg=theme.CARD)
        head.pack(fill="x", padx=px(18), pady=px(18, 10))
        folder = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        with Image.open(folder / "icon.ico") as img:
            w.logo = ImageTk.PhotoImage(img.convert("RGBA").resize(px(52, 52)), master=w)
        tk.Label(head, image=w.logo, bg=theme.CARD).pack(side="left", padx=px(0, 14))
        label(head, "SynoTorrentBridge", 16, True).pack(anchor="w")
        label(head, f"Версия {__version__}   ·   Автор x3epx3ep", color=theme.MUTED).pack(anchor="w")
        label(card, "Отправка magnet-ссылок и файлов .torrent\nв Download Station на Synology.").pack(
            anchor="w", padx=px(18), pady=px(4, 12))
        self.checked = label(card, "", 9, color=theme.MUTED)
        self.checked.pack(anchor="w", padx=px(18), pady=px(0, 16))
        self.refresh_date()
        row = tk.Frame(w, bg=theme.BG)
        row.pack(fill="x", padx=px(14), pady=px(14))
        for text, url in [("GitHub", PROJECT), ("История изменений", PROJECT + "/blob/main/CHANGELOG.md")]:
            theme.flat_button(row, text, lambda link=url: webbrowser.open(link), kind="chip").pack(
                side="left", padx=px(0, 6))
        theme.flat_button(row, "Закрыть", w.destroy, kind="accent").pack(side="right", padx=px(10, 0))
        w.bind("<Escape>", lambda _: w.destroy())

    def refresh_date(self):
        if self.info_win and self.info_win.winfo_exists():
            stamp = load_config().get("last_release_check", "ещё не выполнялась")
            self.checked.config(text=f"Последняя успешная проверка обновлений\n{stamp}")

    def status(self, text):
        if self.settings and self.settings.winfo_exists():
            self.settings.lbl_upd.config(text=text)
            self.settings.btn_upd.config(state="disabled" if self.busy else "normal")

    def check(self, manual, settings=None):
        if self.focus(self.offer_win):
            return
        if self.busy:
            self.manual |= manual
            if settings is not None:
                self.settings = settings
            if manual and settings is None and not self.focus(self.progress):
                self.show_progress("Проверка обновлений…")
            return
        self.busy, self.manual, self.settings = True, manual, settings
        if manual and settings is None:
            self.show_progress("Проверка обновлений…")
        self.status("Проверка обновлений…")

        def done(info):
            self.finish()
            try:
                remember(last_release_check=datetime.now().strftime("%d.%m.%Y в %H:%M"))
            except OSError:
                log.warning("Не удалось сохранить дату проверки")
            self.refresh_date()
            if info:
                self.status(f"Доступна версия {info['tag']}")
                if should_offer(info["tag"], self.manual, load_config()):
                    self.offer(info)
            else:
                text = f"Установлена последняя версия {__version__}."
                self.status(text)
                if self.manual and not (self.settings and self.settings.winfo_exists()):
                    messagebox.showinfo("Обновления", text, parent=self.root)

        def error(exc):
            self.finish()
            text = "Не удалось проверить обновления. " + updater.describe_error(exc)
            self.status(text if self.manual else f"Текущая версия: {__version__}")
            if self.manual and not (self.settings and self.settings.winfo_exists()):
                messagebox.showerror("Обновления", text, parent=self.root)

        run_bg(self.root, updater.check_latest, done, error)

    def show_progress(self, text):
        if not self.focus(self.progress):
            w = self.progress = window(self.root, "SynoTorrentBridge")
            w.protocol("WM_DELETE_WINDOW", lambda: None)
            self.progress_label = label(w, "", 11, True)
            self.progress_label.pack(padx=px(24), pady=px(20, 12), anchor="w")
            bar = ttk.Progressbar(w, mode="indeterminate", length=px(340))
            bar.pack(padx=px(24), pady=px(0, 20))
            bar.start()
        self.progress_label.config(text=text)

    def finish(self):
        self.busy = False
        if self.progress and self.progress.winfo_exists():
            self.progress.destroy()
        self.progress = None

    def offer(self, info):
        if self.info_win and self.info_win.winfo_exists():
            self.info_win.destroy()
        w = self.offer_win = window(self.root, "Обновление SynoTorrentBridge")
        head = tk.Frame(w, bg=theme.ACCENT)
        head.pack(fill="x")
        label(head, "Доступна новая версия", 15, True, "white").pack(
            anchor="w", padx=px(20), pady=px(16, 3))
        version = info["tag"].lstrip("vV")
        label(head, f"Установлена {__version__}    →    Доступна {version}", 10, False, "white").pack(
            anchor="w", padx=px(20), pady=px(0, 16))
        card = theme.card_frame(w, fill="both", padx=px(14), pady=px(14, 0))
        label(card, "Что нового", 11, True).pack(anchor="w", padx=px(14), pady=px(12, 6))
        box = tk.Frame(card, bg=theme.CARD)
        box.pack(fill="both", padx=px(14), pady=px(0, 12))
        text = tk.Text(box, wrap="word", width=58, height=max(4, min(10, (w.winfo_screenheight() // px(1) - 300) // 24)), font=(theme.FONT, 10),
                       bg=theme.CARD, fg=theme.TEXT, relief="flat", spacing3=px(5))
        scroll = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.insert("1.0", notes_text(info.get("notes", "")))
        text.configure(state="disabled")
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        label(w, "После установки программа перезапустится.", 9, color=theme.MUTED).pack(
            anchor="w", padx=px(16), pady=px(10, 0))
        row = tk.Frame(w, bg=theme.BG)
        row.pack(fill="x", padx=px(14), pady=px(12, 14))

        def skip():
            try:
                remember(skip_release=info["tag"])
            except OSError as exc:
                messagebox.showerror("Обновления", str(exc), parent=w)
                return
            w.destroy()

        def install():
            w.destroy()
            self.install(info)

        theme.flat_button(row, "Пропустить версию", skip, kind="chip").pack(side="left")
        theme.flat_button(row, "Обновить", install, kind="accent").pack(side="right")
        theme.flat_button(row, "Напомнить позже", w.destroy).pack(side="right", padx=px(8))
        w.bind("<Escape>", lambda _: w.destroy())

    def install(self, info):
        if not getattr(sys, "frozen", False):
            webbrowser.open(PROJECT + "/releases/latest")
            return
        self.busy = True
        self.show_progress("Скачивание и проверка файла…")
        self.status("Скачивание обновления…")
        dst = updater.temp_target()

        def failed(exc):
            self.finish()
            self.status("Обновление не установлено")
            messagebox.showerror("Обновление", str(exc), parent=self.root)

        def downloaded(_path):
            self.show_progress("Запуск обновления…")
            try:
                if registry_win.installed():
                    subprocess.Popen([dst, "/SILENT", "/NORESTART", "/UPDATE=1"],
                                     env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
                    winsync.signals().close_all()
                    return
                hs = os.path.join(tempfile.gettempdir(), f"syno_apply_{time.time_ns()}.ok")
                updater.launch_applier(dst, sys.executable, hs)
            except OSError as exc:
                failed(exc)
                return

            def ready(ok):
                if ok:
                    winsync.signals().close_all()
                    return
                failed(OSError("Новая версия не запустилась. Текущая версия сохранена."))

            run_bg(self.root, lambda: updater.wait_handshake(hs, timeout=40), ready, failed)

        run_bg(self.root, lambda: updater.download(info["url"], dst, sha256=info.get("sha256", ""),
                                                  size=info.get("size", 0)), downloaded, failed)
