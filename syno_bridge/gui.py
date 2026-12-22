"""GUI SynoTorrentBridge (tkinter): настройки, диалог добавления торрента."""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from . import __version__
from .bencode import (TorrentMeta, nas_path, TorrentFile, human_size, magnet_display_name,
                      magnet_info_hash)
from .config import (load_config, save_config, is_configured,
                     encrypt_password, decrypt_password, remember_destination)
from .syno_api import SynoClient, SynoError
from . import registry_win
from . import dpi, theme
from .dpi import px
from .favorites import FavoriteEditor
from .file_tree import FileSelectPanel
from .selection import suggest

log = logging.getLogger("gui")

POLL_INTERVAL = 3          # сек между опросами списка файлов
POLL_TIMEOUT = 180         # макс. ожидание метаданных magnet


def run_bg(root: tk.Misc, func, on_done=None, on_error=None):
    """Выполняет func() в потоке; результат — в UI-потоке.

    ВАЖНО: виджеты Tk нельзя трогать из рабочего потока — root.after() из
    чужого потока падает с «main thread is not in main loop», когда главный
    поток сидит во вложенном цикле wait_window (модальные диалоги). Поэтому
    поток кладёт результат в queue, а главный поток опрашивает её сам.
    """
    results: queue.Queue = queue.Queue(maxsize=1)

    def worker():
        try:
            results.put(("ok", func()))
        except SynoError as e:
            # ожидаемые ответы NAS (нужен код 2FA, нет папки…) — без трассировки
            log.warning("Фоновая задача: %s (код %s)", e, e.code)
            results.put(("err", e))
        except Exception as e:  # noqa: BLE001
            log.exception("Ошибка фоновой задачи")
            results.put(("err", e))

    def cancel_poll(event):
        if event.widget is root:
            root.after_cancel(timer)

    def poll():
        nonlocal timer
        try:
            kind, payload = results.get_nowait()
        except queue.Empty:
            try:
                timer = root.after(50, poll)
            except tk.TclError:
                pass  # окно уже уничтожено
            return
        root.unbind("<Destroy>", binding)
        if kind == "ok":
            (on_done or (lambda res: None))(payload)
        else:
            (on_error or (lambda err: None))(payload)

    timer = root.after(50, poll)
    binding = root.bind("<Destroy>", cancel_poll, add="+")
    threading.Thread(target=worker, daemon=True).start()


def make_client(cfg: dict, otp: str = "") -> SynoClient:
    host, port, use_https = normalize_host(cfg["host"], int(cfg["port"]), bool(cfg["https"]))
    return SynoClient(
        host=host, port=port, use_https=use_https,
        verify_ssl=bool(cfg.get("verify_ssl", True)),
        username=cfg["username"], password=decrypt_password(cfg.get("password_enc", "")),
        otp_code=otp,
        # при входе по свежему OTP device_id не шлём — NAS выдаст новый токен
        device_id="" if otp else str(cfg.get("device_id", "")),
    )


# коды ошибок авторизации Synology, означающие «нужен/неверен код 2FA»
OTP_CODES = {403, 404, 406}


class LoginCancelled(SynoError):
    """Пользователь закрыл окно ввода кода 2FA."""


def close_session_async(client: SynoClient, cleanup=None) -> None:
    """Сетевые действия при закрытии (удалить список/задачу, выйти из сессии)
    — в отдельном потоке, чтобы окно не замирало при недоступном NAS.
    Поток не daemon: процесс дождётся его завершения уже без окон."""
    def work():
        try:
            if cleanup:
                if cleanup() is False:
                    log.warning("NAS не подтвердил отмену. Проверьте Download Station.")
        except Exception:  # noqa: BLE001
            log.exception("Очистка при закрытии")
        client.logout(timeout=5)
    threading.Thread(target=work, name="close-session").start()


class OtpDialog(tk.Toplevel):
    """Собственное окно ввода 6-значного кода 2FA — всегда поверх других окон."""

    def __init__(self, parent, title="Двухфакторная аутентификация",
                 message="На NAS включена двухфакторная аутентификация.\n"
                         "Введите 6-значный код из приложения Authenticator.\n"
                         "Этот компьютер будет запомнен — код понадобится только один раз."):
        super().__init__(parent)
        self.configure(bg=theme.BG)
        self.result: str | None = None
        self.title(title)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        try:
            self.transient(parent)
        except tk.TclError:
            pass

        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=px(18), pady=px(16))
        ttk.Label(frm, text=message, justify="left").pack(anchor="w")
        self.var = tk.StringVar()
        entry = ttk.Entry(frm, textvariable=self.var, width=14,
                          font=("Segoe UI", 13), justify="center")
        entry.pack(pady=px(10, 12))
        entry.focus_set()
        entry.bind("<Return>", lambda _e: self._ok())
        btns = ttk.Frame(frm)
        btns.pack()
        theme.flat_button(btns, text="Войти", kind="accent",
                          command=self._ok).pack(side="left", padx=px(4))
        theme.flat_button(btns, text="Отмена",
                          command=self._cancel).pack(side="left", padx=px(4))
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        # центрируем над родительским окном
        self.update_idletasks()
        try:
            rx, ry = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x = rx + max(0, (pw - self.winfo_width()) // 2)
            y = ry + max(0, (ph - self.winfo_height()) // 2)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.grab_set()
        self.lift()
        self.focus_force()

    def _ok(self):
        code = self.var.get().strip()
        if code:
            self.result = code
            self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


def ask_otp(parent) -> str | None:
    """Показывает окно ввода кода 2FA; возвращает код или None (отмена)."""
    dlg = OtpDialog(parent)
    parent.wait_window(dlg)
    return dlg.result


def login_flow(parent, cfg: dict, on_ok, on_error, status_label=None, persist=True):
    """Логин с автоматическим запросом кода 2FA, если NAS его требует.

    on_ok(client) и on_error(exception) вызываются в главном потоке.
    """
    def attempt(otp: str = ""):
        def work():
            client = make_client(cfg, otp=otp)
            client.login()
            return client

        def ok(client):
            # NAS выдал device token при входе с OTP — сохраняем, код больше не нужен
            if client.device_id and client.device_id != cfg.get("device_id"):
                cfg["device_id"] = client.device_id
                try:
                    if persist:
                        save_config(cfg)
                except OSError:
                    log.warning("Не удалось сохранить device token")
            on_ok(client)

        def err(e):
            if isinstance(e, SynoError) and e.code in OTP_CODES:
                if cfg.get("device_id") and not otp:
                    # сохранённый device token отклонён (отозван/устарел) — сбрасываем
                    log.info("Device token отклонён (код %s), сбрасываю", e.code)
                    cfg["device_id"] = ""
                    try:
                        if persist:
                            save_config(cfg)
                    except OSError:
                        pass
                    attempt("")
                    return
                log.info("NAS запросил код 2FA (код %s)", e.code)
                if status_label is not None:
                    try:
                        status_label.config(text="Ожидание кода 2FA…", foreground="gray")
                    except tk.TclError:
                        pass
                code = ask_otp(parent)
                if code:
                    attempt(code.strip())
                    return
                on_error(LoginCancelled("Вход отменён: не введён код 2FA"))
                return
            on_error(e)

        run_bg(parent, work, ok, err)

    attempt()


def normalize_host(host: str, port: int, https: bool):
    """Принимает '192.168.1.10', 'https://nas.local:5001/' и т.п. → (host, port, https)."""
    from urllib.parse import urlparse
    host = (host or "").strip().rstrip("/")
    if "://" in host:
        parsed = urlparse(host)
        https = parsed.scheme == "https"
        if parsed.port:
            port = parsed.port
        host = parsed.hostname or host
    # если в поле порта пусто/мусор — подставим разумный дефолт
    if not port:
        port = 5001 if https else 5000
    return host, port, https


# ---------------------------------------------------------------- настройки

class SettingsDialog(tk.Toplevel):
    def __init__(self, master, on_saved=None):
        super().__init__(master)
        self.on_saved = on_saved
        self._tested = None
        self._test_id = 0
        self.title(f"SynoTorrentBridge {__version__} — настройки")
        self.resizable(False, False)
        self.cfg = load_config()
        if self.cfg.get("read_error"):
            messagebox.showwarning("Настройки недоступны",
                "Не удалось прочитать config.json. Файл не будет перезаписан. "
                "Проверьте папку %APPDATA%\\SynoTorrentBridge.", parent=self)
        self._build()
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _build(self):
        self.configure(bg=theme.BG)
        # шапка
        band = ttk.Frame(self, style="Band.TFrame")
        band.pack(fill="x")
        inner = ttk.Frame(band, style="Band.TFrame")
        inner.pack(fill="x", padx=px(16), pady=px(12))
        theme.flat_button(inner, "Избранные папки…", self._favorites, kind="chip").pack(side="right")
        ttk.Label(inner, text="⚙  Настройки", style="Band.TLabel",
                  font=(theme.FONT, 13, "bold")).pack(anchor="w")
        ttk.Label(inner, text=f"SynoTorrentBridge {__version__}",
                  style="BandSub.TLabel").pack(anchor="w")

        # карточка подключения
        card = theme.card_frame(self)
        card.pack(fill="x", padx=px(10), pady=px(10, 5))
        pad = {"padx": px(10), "pady": px(4)}
        card.columnconfigure(1, weight=1)  # лишняя ширина — полям, а не колонке подписей
        ttk.Label(card, text="Подключение к NAS", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", **pad)

        ttk.Label(card, text="Адрес NAS:", style="Card.TLabel").grid(row=1, column=0, sticky="w", **pad)
        self.v_host = tk.StringVar(value=self.cfg.get("host", ""))
        ttk.Entry(card, textvariable=self.v_host, width=28).grid(row=1, column=1, sticky="w", **pad)

        ttk.Label(card, text="Порт:", style="Card.TLabel").grid(row=2, column=0, sticky="w", **pad)
        self.v_port = tk.StringVar(value=str(self.cfg.get("port", 5000)))
        ttk.Entry(card, textvariable=self.v_port, width=8).grid(row=2, column=1, sticky="w", **pad)

        self.v_https = tk.BooleanVar(value=bool(self.cfg.get("https")))
        ttk.Checkbutton(card, text="HTTPS (рекомендуется: пароль не идёт по сети открытым текстом)",
                        style="Card.TCheckbutton", variable=self.v_https,
                        command=self._https_toggled).grid(row=3, column=1, sticky="w", **pad)
        self.v_verify = tk.BooleanVar(value=bool(self.cfg.get("verify_ssl", True)))
        ttk.Checkbutton(card, text="Проверять SSL-сертификат", style="Card.TCheckbutton",
                        variable=self.v_verify).grid(row=4, column=1, sticky="w", **pad)

        ttk.Label(card, text="Логин:", style="Card.TLabel").grid(row=5, column=0, sticky="w", **pad)
        self.v_user = tk.StringVar(value=self.cfg.get("username", ""))
        ttk.Entry(card, textvariable=self.v_user, width=28).grid(row=5, column=1, sticky="w", **pad)

        ttk.Label(card, text="Пароль:", style="Card.TLabel").grid(row=6, column=0, sticky="w", **pad)
        self.v_pass = tk.StringVar()
        if self.cfg.get("password_enc"):
            self.v_pass.set("••••••••")
            self._pass_unchanged = True
        else:
            self._pass_unchanged = False
        e_pass = ttk.Entry(card, textvariable=self.v_pass, width=28, show="*")
        e_pass.grid(row=6, column=1, sticky="w", **pad)
        e_pass.bind("<Key>", lambda _e: setattr(self, "_pass_unchanged", False))

        ttk.Label(card, text="Если на NAS включена 2FA — код будет запрошен автоматически.",
                  style="CardMuted.TLabel").grid(row=7, column=0, columnspan=2, sticky="w", **pad)
        # перенос строк обязателен: длинная ошибка иначе растягивает окно на весь экран
        self.lbl_status = ttk.Label(card, text="", style="CardMuted.TLabel",
                                    wraplength=px(440), justify="left")
        self.lbl_status.grid(row=8, column=0, columnspan=2, sticky="w", **pad)

        # карточка интеграции
        sys_card = theme.card_frame(self)
        sys_card.pack(fill="x", padx=px(10), pady=px(5))
        ttk.Label(sys_card, text="Интеграция с Windows", style="CardTitle.TLabel").pack(
            anchor="w", padx=px(10), pady=px(10, 2))

        reg_row = tk.Frame(sys_card, bg=theme.CARD)
        reg_row.pack(fill="x", padx=px(10), pady=px(4))
        self.lbl_reg = ttk.Label(reg_row, style="CardMuted.TLabel")
        self.lbl_reg.pack(side="left")
        theme.flat_button(reg_row, text="Выключить", kind="chip",
                          command=self._reg_off).pack(side="right", padx=px(2))
        theme.flat_button(reg_row, text="Включить", kind="chip",
                          command=self._reg_on).pack(side="right", padx=px(2))

        self.v_notify = tk.BooleanVar(value=registry_win.is_autostart())
        ttk.Checkbutton(sys_card, style="Card.TCheckbutton",
                        text="Запускать в трее вместе с Windows и уведомлять о загрузках",
                        variable=self.v_notify,
                        command=self._notify_toggle).pack(anchor="w", padx=px(10), pady=px(2, 10))
        self._refresh_reg()

        # карточка обновлений
        upd_card = theme.card_frame(self)
        upd_card.pack(fill="x", padx=px(10), pady=px(5))
        ttk.Label(upd_card, text="Обновления", style="CardTitle.TLabel").pack(
            anchor="w", padx=px(10), pady=px(10, 2))
        upd_row = tk.Frame(upd_card, bg=theme.CARD)
        upd_row.pack(fill="x", padx=px(10), pady=px(2, 10))
        self.lbl_upd = ttk.Label(upd_row, style="CardMuted.TLabel",
                                 text=f"Текущая версия: {__version__}",
                                 wraplength=px(330), justify="left")
        self.lbl_upd.pack(side="left")
        self.btn_upd = theme.flat_button(upd_row, text="Проверить", kind="chip",
                                         command=lambda: self._update_check(manual=True))
        self.btn_upd.pack(side="right", padx=px(2))
        # тихая автопроверка при открытии настроек
        self._pending_check = self.after(400, lambda: self._update_check(manual=False))

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=px(12), pady=px(6, 12))
        theme.flat_button(btns, text="Проверить подключение",
                          command=self._test).pack(side="left")
        theme.flat_button(btns, text="Отмена", command=self.destroy).pack(side="right")
        theme.flat_button(btns, text="Сохранить", kind="accent",
                          command=self._save).pack(side="right", padx=px(8))

    def _favorites(self):
        dlg = FavoriteEditor(self)
        self.wait_window(dlg)
        if dlg.result is not None:
            self.cfg = dlg.result
        if self.winfo_exists():
            self.grab_set()

    def _https_toggled(self):
        """Стандартный порт DSM следует за галочкой HTTPS (5000 ↔ 5001)."""
        port = self.v_port.get().strip()
        if self.v_https.get() and port in ("", "5000"):
            self.v_port.set("5001")
        elif not self.v_https.get() and port in ("", "5001"):
            self.v_port.set("5000")

    def _notify_toggle(self):
        try:
            registry_win.set_autostart(self.v_notify.get())
        except OSError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)

    def _refresh_reg(self):
        self.lbl_reg.config(text="Перехват: " + ("включён ✓" if registry_win.is_registered() else "выключен"))

    def _reg_on(self):
        try:
            registry_win.register()
        except OSError as e:
            messagebox.showerror("Ошибка", f"Не удалось записать в реестр: {e}", parent=self)
        self._refresh_reg()

    def _reg_off(self):
        try:
            registry_win.unregister()
        except OSError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)
        self._refresh_reg()

    # ---- обновления ----

    def _update_check(self, manual: bool):
        from .release_ui import release_ui
        if self._pending_check:
            self.after_cancel(self._pending_check)
            self._pending_check = None
        release_ui(self.master).check(manual=manual, settings=self)

    def _collect(self) -> dict:
        cfg = self.cfg.copy()
        try:
            port = int(self.v_port.get().strip() or 0)
        except ValueError:
            port = 0
        host, port, https = normalize_host(self.v_host.get(), port, self.v_https.get())
        if not port:
            port = 5001 if https else 5000
        cfg.update({
            "host": host,
            "port": port,
            "https": https,
            "verify_ssl": self.v_verify.get(),
            "username": self.v_user.get().strip(),
        })
        if any(cfg[k] != self.cfg[k] for k in ("host", "port", "https", "username")):
            cfg["device_id"] = ""
        if not self._pass_unchanged:
            cfg["password_enc"] = encrypt_password(self.v_pass.get())
        if self._tested and self._tested[0] == self._identity(cfg):
            cfg["device_id"] = self._tested[1]
        return cfg

    def _identity(self, cfg):
        return tuple(cfg[k] for k in ("host", "port", "https", "username", "verify_ssl")) + (self.v_pass.get(),)

    def _test(self):
        cfg = self._collect()
        self._test_id += 1
        request = self._test_id
        identity = self._identity(cfg)
        self.lbl_status.config(text="Подключение…", foreground="gray")

        def ok(client):
            if request != self._test_id or identity != self._identity(self._collect()):
                close_session_async(client)
                return
            self._tested = (identity, cfg.get("device_id", ""))
            if getattr(self, "on_verified", None):
                self.on_verified(cfg)
            feats = []
            feats.append("DSM 7 (Download Station 2)" if client.ds2 else "DSM 6 (Download Station)")
            feats.append("выбор файлов: да" if client.supports_file_selection else "выбор файлов: нет")

            def shares():
                try:
                    return f"общих папок: {len(client.list_shares())}"
                except Exception:  # noqa: BLE001
                    return "FileStation недоступен"

            def show(text):
                close_session_async(client)
                try:
                    self.lbl_status.config(text="OK — " + "; ".join(feats + [text]),
                                           foreground="green")
                except tk.TclError:
                    pass

            run_bg(self, shares, show, lambda _e: show("FileStation недоступен"))

        def err(e):
            self.lbl_status.config(text=f"Ошибка: {e}", foreground="red")

        login_flow(self, cfg, ok, err, status_label=self.lbl_status, persist=False)

    def _save(self):
        cfg = self._collect()
        try:
            save_config(cfg)
        except OSError as exc:
            messagebox.showerror("Не удалось сохранить настройки", str(exc), parent=self)
            return
        try:
            registry_win.register_app(__version__)  # запись в «Установка и удаление программ»
        except OSError:
            pass
        self.cfg = cfg
        messagebox.showinfo("Сохранено", "Настройки сохранены.", parent=self)
        if self.on_saved:
            self.on_saved(cfg)
        self.destroy()


# ------------------------------------------------------- выбор папки на NAS

class FolderPickerDialog(tk.Toplevel):
    """Дерево папок NAS с ленивой подгрузкой."""

    def __init__(self, master, client: SynoClient, initial: str = ""):
        super().__init__(master)
        self.configure(bg=theme.BG)
        self.client = client
        self.result: str | None = None
        self.title("Папка назначения на NAS")
        self.geometry(dpi.size(480, 420))
        self.minsize(*dpi.px(360, 280))

        self.tree = ttk.Treeview(self, columns=("path",), displaycolumns=())
        self.tree.pack(fill="both", expand=True, padx=px(8), pady=px(8))
        self.tree.bind("<<TreeviewOpen>>", self._on_open)

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=px(8), pady=px(0, 8))
        theme.flat_button(btns, text="Новая папка", kind="chip",
                          command=self._mkdir).pack(side="left")
        theme.flat_button(btns, text="Выбрать", kind="accent",
                          command=self._ok).pack(side="right", padx=px(4))
        theme.flat_button(btns, text="Отмена", command=self.destroy).pack(side="right")

        self.tree.insert("", "end", iid="__loading__", text="Загрузка…")
        run_bg(self, self.client.list_shares, self._fill_root,
               lambda e: self._fail(e))
        self.grab_set()

    def _fail(self, e):
        self.tree.delete("__loading__")
        messagebox.showerror("Ошибка", f"Не удалось получить список папок: {e}", parent=self)

    def _fill_root(self, shares):
        if not self.tree.winfo_exists():
            return
        self.tree.delete("__loading__")
        for s in shares:
            node = self.tree.insert("", "end", text=s["name"], values=(s["path"],))
            self.tree.insert(node, "end", text="…")  # заглушка для ленивой загрузки

    def _on_open(self, _event):
        node = self.tree.focus()
        if not node:
            return
        children = self.tree.get_children(node)
        if len(children) == 1 and self.tree.item(children[0], "text") == "…":
            path = self.tree.item(node, "values")[0]
            run_bg(self, lambda: self.client.list_dirs(path),
                   lambda dirs, n=node: self._fill_node(n, dirs),
                   lambda e: messagebox.showerror("Ошибка", str(e), parent=self))

    def _fill_node(self, node, dirs):
        if not self.tree.winfo_exists() or not self.tree.exists(node):
            return
        for c in self.tree.get_children(node):
            self.tree.delete(c)
        for d in dirs:
            child = self.tree.insert(node, "end", text=d["name"], values=(d["path"],))
            self.tree.insert(child, "end", text="…")

    def _mkdir(self):
        node = self.tree.focus()
        if not node:
            messagebox.showinfo("Новая папка", "Сначала выберите родительскую папку.", parent=self)
            return
        parent = self.tree.item(node, "values")[0]
        name = simpledialog.askstring("Новая папка", "Имя папки:", parent=self)
        if not name:
            return
        run_bg(self, lambda: self.client.create_folder(parent, name),
               lambda _r: self._on_open_force(node),
               lambda e: messagebox.showerror("Ошибка", str(e), parent=self))

    def _on_open_force(self, node):
        for c in self.tree.get_children(node):
            self.tree.delete(c)
        self.tree.insert(node, "end", text="…")
        self.tree.item(node, open=True)
        self._on_open(None)

    def _ok(self):
        node = self.tree.focus()
        if node:
            self.result = self.tree.item(node, "values")[0]
        self.destroy()


# --------------------------------------------------------- ожидание magnet

class WaitDialog(tk.Toplevel):
    """Прогресс ожидания метаданных magnet-ссылки."""

    def __init__(self, master, title: str, text: str):
        super().__init__(master)
        self.configure(bg=theme.BG)
        self.cancelled = False
        self.title(title)
        self.resizable(False, False)
        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=px(16), pady=px(16))
        self.lbl = ttk.Label(frm, text=text, wraplength=px(360))
        self.lbl.pack(pady=px(0, 10))
        self.bar = ttk.Progressbar(frm, mode="indeterminate", length=340)
        self.bar.pack()
        self.bar.start(12)
        theme.flat_button(frm, text="Отмена", kind="chip",
                          command=self._cancel).pack(pady=px(10, 0))
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.grab_set()

    def set_text(self, text: str):
        if self.winfo_exists():
            self.lbl.config(text=text)

    def _cancel(self):
        self.cancelled = True
        self.destroy()
        if getattr(self, "on_cancel", None):
            self.on_cancel()


# ------------------------------------------------- главный диалог добавления

class AddTorrentDialog:
    """Диалог: файлы + папка назначения → отправка в Download Station."""

    def __init__(self, root: tk.Tk, client: SynoClient, meta: TorrentMeta,
                 magnet_uri: str = "", torrent_bytes: bytes = b"", torrent_filename: str = ""):
        self.root = root
        self.client = client
        self.meta = meta
        self.magnet_uri = magnet_uri
        self._temporary = None
        self._dialog = None
        self._creating = self._closing = self._closed = False
        self._locked = []
        self._selection = None
        self.torrent_bytes = torrent_bytes
        self.torrent_filename = torrent_filename
        self.cfg = load_config()

        self.win = tk.Toplevel(root)
        self.win.configure(bg=theme.BG)
        self.win.title("Добавить загрузку — SynoTorrentBridge")
        self.win.geometry(dpi.size(700, 620))
        self.win.minsize(*dpi.px(630, 500))
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)

        self._build()
        self.win.grab_set()

    # ---------- построение ----------

    def _build(self):
        # цветная шапка
        band = ttk.Frame(self.win, style="Band.TFrame")
        band.pack(fill="x")
        inner = ttk.Frame(band, style="Band.TFrame")
        inner.pack(fill="x", padx=px(16), pady=px(12))
        ttk.Label(inner, text="⬇  Добавить загрузку", style="Band.TLabel",
                  font=(theme.FONT, 13, "bold")).pack(anchor="w")
        title = self.meta.name or "(без имени)"
        info = title
        parts = []
        if self.meta.files:
            parts.append(f"файлов: {len(self.meta.files)}")
        parts.append(human_size(self.meta.total_size))
        if self.meta.is_magnet:
            parts.append("magnet-ссылка")
        ttk.Label(inner, text=info, style="BandSub.TLabel",
                  wraplength=px(620)).pack(anchor="w", pady=px(2, 0))
        ttk.Label(inner, text="   •   ".join(parts), style="BandSub.TLabel").pack(anchor="w")

        # --- файлы (карточка)
        self.can_select = bool(self.meta.files)
        if self.can_select:
            self.panel = FileSelectPanel(self.win, self.meta.files)
            self.panel.pack(fill="both", expand=True, padx=px(10), pady=px(10, 5))
        else:
            card = theme.card_frame(self.win)
            card.pack(fill="both", expand=True, padx=px(10), pady=px(10, 5))
            note = ("Список файлов magnet-ссылки станет известен, когда NAS получит "
                    "метаданные от пиров.")
            if not self.client.supports_file_selection:
                note += ("\n\nНа вашем NAS недоступен API выбора файлов "
                         "(SYNO.DownloadStation2.Task.BT.File) — торрент будет скачан целиком.")
            ttk.Label(card, text=note, style="Card.TLabel", wraplength=px(580),
                      justify="left").pack(padx=px(14), pady=px(16, 8), anchor="w")
            self.v_pick_later = tk.BooleanVar(value=self.client.supports_file_selection)
            if self.client.supports_file_selection:
                ttk.Checkbutton(
                    card, style="Card.TCheckbutton",
                    text="Выбрать файлы после получения метаданных (NAS сначала получит список)",
                    variable=self.v_pick_later).pack(padx=px(14), pady=px(0, 14), anchor="w")

        # --- папка назначения (карточка)
        dest_card = theme.card_frame(self.win)
        dest_card.pack(fill="x", padx=px(10), pady=px(5))
        heading = tk.Frame(dest_card, bg=theme.CARD)
        heading.pack(fill="x", padx=px(12), pady=px(6, 4))
        ttk.Label(heading, text="Папка назначения на NAS", style="CardTitle.TLabel").pack(side="left")
        theme.flat_button(heading, "Избранное…", self._favorites, kind="chip", pady=3).pack(side="right")
        self.hint = ttk.Label(heading, style="CardMuted.TLabel")
        self.hint.pack(side="left", padx=px(10))
        self.quick = tk.Frame(dest_card, bg=theme.CARD)
        self.destination_row = row = tk.Frame(dest_card, bg=theme.CARD)
        row.pack(fill="x", padx=px(12), pady=px(0, 10))
        recent = self.cfg.get("recent_destinations", [])
        default_dest = self.cfg.get("last_destination") or ""
        self.suggestion = suggest(self.meta, self.cfg)
        self.v_dest = tk.StringVar(self.win, self.suggestion["path"] if self.suggestion else default_dest)
        self.manual_dest = False
        self.v_dest.trace_add("write", self._dest_changed)
        self._quick_buttons()
        self._dest_changed()
        self.cmb_dest = ttk.Combobox(row, textvariable=self.v_dest,
                                     values=recent, width=52)
        self.cmb_dest.pack(side="left", fill="x", expand=True)
        theme.flat_button(row, text="Обзор…", kind="chip",
                          command=self._browse).pack(side="left", padx=px(6, 0))

        # --- кнопки
        btns = ttk.Frame(self.win)
        btns.pack(fill="x", padx=px(12), pady=px(6, 12))
        self.lbl_status = ttk.Label(btns, text="", style="Muted.TLabel",
                                    wraplength=px(360), justify="left")
        self.lbl_status.pack(side="left")
        theme.flat_button(btns, text="Отмена", command=self._cancel).pack(side="right")
        self.btn_ok = theme.flat_button(btns, text="Скачать", kind="accent",
                                        command=self._submit)
        self.btn_ok.pack(side="right", padx=px(8))

    # ---------- папка ----------

    def _dest_changed(self, *_):
        if _:
            self.manual_dest = True
        auto = self.suggestion and not self.manual_dest
        self.hint.config(text="Автовыбор" if auto else "")
        for path, btn in self.quick_buttons:
            active = path == self.v_dest.get()
            btn.config(relief="solid" if active else "flat", bd=1 if active else 0,
                       highlightthickness=0 if active else 1)

    def _quick_buttons(self):
        for child in self.quick.winfo_children():
            child.destroy()
        self.quick_buttons = []
        items = self.cfg.get("favorites", [])
        self.quick.pack_forget()
        if items:
            self.quick.pack(fill="x", padx=px(12), before=self.destination_row)
        available = px(490)
        for i, fav in enumerate(items):
            path = fav["path"]
            btn = theme.flat_button(self.quick, fav["name"], lambda d=path: self.v_dest.set(d),
                                    kind="chip", padx=10, pady=3)
            available -= btn.winfo_reqwidth() + px(6)
            if available < 0:
                btn.destroy()
                more = ttk.Menubutton(self.quick, text="Ещё ▾")
                menu = tk.Menu(more, tearoff=False)
                for extra in items[i:]:
                    menu.add_command(label=extra["name"], command=lambda d=extra["path"]: self.v_dest.set(d))
                more.config(menu=menu)
                more.pack(side="left", pady=px(0, 6))
                break
            btn.pack(side="left", padx=px(0, 6), pady=px(0, 6))
            self.quick_buttons.append((path, btn))

    def _favorites(self):
        dlg = FavoriteEditor(self.win, self.client, self.v_dest.get())
        self.win.wait_window(dlg)
        if not self.win.winfo_exists():
            return
        self.win.grab_set()
        if dlg.result is not None:
            self.cfg = dlg.result
            self.suggestion = suggest(self.meta, self.cfg)
            self._quick_buttons()
            if not self.manual_dest:
                self.v_dest.set(self.suggestion["path"] if self.suggestion else
                                self.cfg.get("last_destination") or "")
                self.manual_dest = False
            self._dest_changed()

    def _browse(self):
        dlg = FolderPickerDialog(self.win, self.client, self.v_dest.get())
        self.win.wait_window(dlg)
        self.win.grab_set()
        if dlg.result:
            self.v_dest.set(dlg.result.lstrip("/"))

    # ---------- отправка ----------

    def _close(self, cleanup=None):
        """Закрыть окно сразу; сеть (cleanup + logout) — в фоне."""
        if self._closed:
            return
        self._closed = True
        self._temporary = None
        if cleanup:
            self.client.timeout = 3
        close_session_async(self.client, cleanup)
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.root.quit()

    def _cancel(self):
        self._closing = True
        if self._creating:
            self.win.withdraw()
            return
        self._close(self._temporary)

    def shutdown(self):
        if self._dialog and self._dialog.applying:
            # A confirmed selection is no longer a temporary task.
            self._closing = True
            return
        if self._temporary or self._creating:
            if self._dialog:
                self._dialog.win.destroy()
            self._cancel()
        else:
            self.root.destroy()

    def _busy(self, text: str):
        if not self._locked:
            def freeze(parent):
                for widget in parent.winfo_children():
                    if isinstance(widget, ttk.Treeview):
                        widget.state(["disabled"])
                        self._locked.append((widget, None))
                    elif "state" in widget.keys() and not isinstance(widget, (tk.Label, ttk.Label)):
                        self._locked.append((widget, widget.cget("state")))
                        widget.configure(state="disabled")
                    freeze(widget)
            freeze(self.win)
        self.btn_ok.config(state="disabled")
        self.lbl_status.config(text=text)

    def _idle(self):
        try:
            for widget, state in self._locked:
                if widget.winfo_exists():
                    if state is None:
                        widget.state(["!disabled"])
                    else:
                        widget.configure(state=state)
            self._locked.clear()
            self.btn_ok.config(state="normal")
            self.lbl_status.config(text="")
        except tk.TclError:
            pass

    def _selected_paths(self) -> set:
        return {f.path for f in self.meta.files if f.selected}

    def _submit(self):
        if self.can_select and not self._selected_paths():
            messagebox.showwarning("Ничего не выбрано",
                                   "Отметьте хотя бы один файл для закачки.", parent=self.win)
            return
        self._selection = frozenset(self._selected_paths())
        self._pick = self.v_pick_later.get() if hasattr(self, "v_pick_later") else False
        dest = self.v_dest.get().strip().strip("/")
        if not dest:
            if not messagebox.askyesno("Папка не выбрана",
                                       "Не указана папка назначения — будет использована "
                                       "папка по умолчанию Download Station. Продолжить?", parent=self.win):
                return
            self._check_duplicate(dest)
            return
        self._check_destination(dest)

    def _check_destination(self, dest: str):
        """Есть ли папка на NAS; если нет — предложить создать."""
        self._busy("Проверка папки назначения…")

        def ok(exists):
            self._idle()
            if exists is False:
                if not messagebox.askyesno(
                        "Папки нет на NAS",
                        f"Папка «/{dest}» не найдена на NAS.\n\nСоздать её?", parent=self.win):
                    return
                self._busy("Создание папки…")
                run_bg(self.win, lambda: self.client.create_path(dest),
                       lambda _r: (self._idle(), self._check_duplicate(dest)),
                       lambda e: (self._idle(), messagebox.showerror(
                           "Ошибка", f"Не удалось создать папку:\n{e}", parent=self.win)))
                return
            self._check_duplicate(dest)  # есть или проверить нельзя — продолжаем

        run_bg(self.win, lambda: self.client.folder_exists(dest), ok,
               lambda _e: (self._idle(), self._check_duplicate(dest)))

    def _check_duplicate(self, dest: str):
        """Если такая задача уже есть в Download Station — предупреждаем.
        Совпадение — по info-hash (magnet-задачи) или точному имени."""
        self._busy("Проверка дубликатов…")

        def work():
            return self.client.find_duplicate(self.meta.info_hash, self.meta.name)

        def ok(found):
            self._idle()
            if found:
                if not messagebox.askyesno(
                        "Такая задача уже есть",
                        f"В Download Station уже есть задача «{found}».\n\n"
                        "Добавить ещё одну копию?", parent=self.win):
                    self._cancel()
                    return
            self._proceed(dest)

        def err(_e):
            self._idle()
            self._proceed(dest)  # не смогли проверить — не мешаем добавлению

        run_bg(self.win, work, ok, err)

    def _proceed(self, dest: str):
        if self.meta.is_magnet:
            pick_later = self._pick
            if pick_later:
                self._magnet_flow(dest)
                return
            self._create_and_finish(self.magnet_uri, dest)
            return

        # .torrent файл — файлы известны заранее
        unselected = [f for f in self.meta.files if f.path not in self._selection]
        if unselected and not self.client.supports_file_selection:
            if not messagebox.askyesno(
                    "Выбор файлов недоступен",
                    "На вашем NAS не найден API выбора файлов (SYNO.DownloadStation2.Task.BT.File).\n"
                    "Торрент будет скачан целиком. Продолжить?", parent=self.win):
                return
            unselected = []
        self._create_torrent_flow(dest, unselected)

    # --- поток для .torrent ---

    def _match_files(self, rows, paths, key):
        """Match the entire list with one consistent root prefix, never by basename.

        Names are compared the way DSM stores them; empty files may be absent
        from the NAS list, any other difference rejects the match."""
        norm = nas_path
        targets = {norm(path) for path in paths}
        sizes = {norm(f.path): f.size for f in self.meta.files}
        if len(sizes) != len(self.meta.files) or len(targets) != len(paths):
            return None
        required = {name for name, size in sizes.items() if size}
        for prefix in ("", norm(self.meta.name) + "/"):
            matches = {}
            for row in rows:
                name = norm(row["name"])
                if not name.startswith(prefix):
                    break
                name = name[len(prefix):]
                if name in matches or name not in sizes:
                    break
                if row.get("size") is not None and row["size"] != sizes[name]:
                    break
                if row.get(key) in (None, ""):
                    break
                matches[name] = row[key]
            else:
                if (required <= matches.keys()
                        and len(set(matches.values())) == len(matches)):
                    return [v for k, v in matches.items() if k in targets]
        return None

    def _pending_indexes(self, pending: list, selected_paths: set) -> list | None:
        return self._match_files(pending, selected_paths, "index")

    def _create_torrent_flow(self, dest: str, unselected: list):
        self._busy("Отправка торрента на NAS…")

        def work():
            if not unselected:
                return self.client.create_task_file(
                    self.torrent_bytes, self.torrent_filename, dest), 0
            list_id, task_id = self.client.create_file_or_list(
                self.torrent_bytes, self.torrent_filename, dest)
            if task_id:
                return task_id, self._apply_skip(task_id, unselected)
            if not list_id:
                raise SynoError("NAS не подтвердил создание. Проверьте Download Station перед повтором.")
            try:
                pending = self.client.get_pending_files(list_id)
                indexes = self._pending_indexes(pending, self._selection)
                if not indexes:
                    raise SynoError("Список NAS отличается от торрента. Выбор не отправлен.")
            except Exception:
                self.client.pending_delete(list_id)
                raise
            self.client.pending_download_selected(list_id, dest, indexes)
            return "", len(pending) - len(indexes)

        def ok(result):
            _task_id, skipped = result
            self._finish_ok(dest, skipped, note="Выбор не подтверждён. Проверьте файлы в Download Station."
                            if skipped < sum(1 for f in unselected if f.size) else "")

        def err(e):
            self._idle()
            messagebox.showerror("Проверьте Download Station перед повтором", f"Не удалось подтвердить задачу:\n{e}", parent=self.win)

        run_bg(self.win, work, ok, err)

    def _apply_skip(self, task_id: str, unselected: list) -> int:
        """Ставит skip на невыбранные файлы. Возвращает число помеченных."""
        return self._skip_by_names(task_id, [f.path for f in unselected])

    def _skip_by_names(self, task_id: str, names: list) -> int:
        """Помечает skip файлы задачи по именам (с корневой папкой раздачи или без)."""
        deadline = time.time() + 30
        ds_files = []
        while time.time() < deadline:
            try:
                ds_files = self.client.list_bt_files(task_id)
            except SynoError:
                ds_files = []
            if ds_files:
                break
            time.sleep(2)
        if not ds_files:
            log.warning("Не удалось получить список файлов задачи %s", task_id)
            return 0
        ids = self._match_files(ds_files, names, "id")
        if ids and self.client.set_files_skip(task_id, ids, skip=True):
            return len(ids)
        if ids:
            log.warning("set_files_skip не сработал (%d файлов)", len(ids))
        return 0

    # --- поток для magnet ---

    def _magnet_flow(self, dest: str):
        self._busy("Добавление magnet-ссылки…")
        wait = WaitDialog(self.win, "Добавление magnet-ссылки", "Отправка ссылки на NAS…")

        # основной путь: пробуем список выбора. ВАЖНО: для magnet NAS игнорирует
        # create_list и сразу создаёт задачу — её task_id надо переиспользовать,
        # иначе повторный create сделает дубль.
        self._creating = True
        wait.on_cancel = self._cancel

        def create():
            list_id, task_id = self.client.create_url_or_list(self.magnet_uri, dest)
            return list_id, task_id

        def after_create(result):
            self._creating = False
            list_id, task_id = result
            if list_id:
                self._temporary = lambda: self.client.pending_delete(list_id)
            elif task_id:
                self._temporary = lambda: self.client.delete_task(task_id)
            if wait.cancelled or self._closing:
                self._cancel()
                return
            if list_id:
                wait.set_text("NAS получает метаданные торрента от пиров…\n"
                              "Это может занять до пары минут.")
                self._poll_pending(wait, list_id, dest, time.time())
                return
            if not task_id:
                wait.destroy()
                messagebox.showwarning("Нет подтверждения",
                    "NAS не вернул номер задачи. Проверьте Download Station перед повтором.", parent=self.win)
                self._close()
                return
            # magnet: задача уже создана — идём в поток «unwant-all → диалог»
            wait.set_text("NAS получает метаданные торрента от пиров…\n"
                          "Это может занять до пары минут.")
            self._poll_files(wait, {"task_id": task_id}, dest, time.time())

        def create_err(e):
            self._creating = False
            if wait.cancelled or self._closing:
                self._cancel()
                return
            wait.destroy()
            self._idle()
            messagebox.showerror("Ошибка", f"Не удалось добавить magnet:\n{e}", parent=self.win)

        run_bg(self.win, create, after_create, create_err)

    def _poll_pending(self, wait: WaitDialog, list_id: str, dest: str, started: float):
        if wait.cancelled:
            self._close(lambda: self.client.pending_delete(list_id))
            return
        if time.time() - started > POLL_TIMEOUT:
            wait.destroy()
            self._temporary = None
            run_bg(self.win, lambda: self.client.pending_delete(list_id))
            messagebox.showwarning(
                "Таймаут",
                "NAS не смог получить метаданные за отведённое время.\n"
                "Задача не создана — попробуйте ещё раз позже.", parent=self.win)
            self._idle()
            return

        def check():
            return self.client.get_pending_files(list_id)

        def got(files):
            if wait.cancelled or self._closing:
                self._cancel()
                return
            if files:
                wait.destroy()
                self._show_pending_dialog(files, list_id, dest)
            else:
                self.win.after(POLL_INTERVAL * 1000,
                               lambda: self._poll_pending(wait, list_id, dest, started))

        def check_err(e):
            log.warning("Опрос списка выбора: %s", e)
            self.win.after(POLL_INTERVAL * 1000,
                           lambda: self._poll_pending(wait, list_id, dest, started))

        run_bg(self.win, check, got, check_err)

    def _show_pending_dialog(self, pending: list, list_id: str, dest: str):
        meta = TorrentMeta(name=self.meta.name,
                           files=[TorrentFile(path=p["name"], size=p["size"]) for p in pending],
                           total_size=sum(p["size"] for p in pending))
        dlg = MagnetFilesDialog(self.root, self.client, meta, "", [], dest, collect_only=True)
        self._dialog = dlg
        self.win.wait_window(dlg.win)
        self._dialog = None
        if self._closed:
            return
        if not dlg.done:
            self._close(lambda: self.client.pending_delete(list_id))
            return
        self._temporary = None
        selected = dlg.selected_paths
        indexes = [p["index"] for p in pending if p["name"] in selected]
        unselected_names = [p["name"] for p in pending if p["name"] not in selected]

        def work():
            self.client.pending_download_selected(list_id, dest, indexes)
            return "", len(pending) - len(indexes)

        def ok(result):
            _task_id, skipped = result
            self._finish_ok(dest, skipped, note="Выбор не подтверждён. Проверьте файлы в Download Station."
                            if skipped != len(unselected_names) else "")

        def err(e):
            self._idle()
            messagebox.showerror("Ошибка", f"Не удалось создать задачу:\n{e}", parent=self.win)

        run_bg(self.win, work, ok, err)

    def _poll_files(self, wait: WaitDialog, state: dict, dest: str, started: float):
        if wait.cancelled:
            self._close(lambda: self.client.delete_task(state["task_id"]))
            return
        if time.time() - started > POLL_TIMEOUT:
            wait.destroy()
            self._temporary = None  # задача остаётся на NAS
            messagebox.showwarning(
                "Таймаут",
                "NAS не смог получить метаданные за отведённое время.\n"
                "Задача оставлена в Download Station — файлы можно выбрать вручную "
                "в веб-интерфейсе.", parent=self.win)
            self._finish_ok(dest, 0, note="Задача добавлена (без выбора файлов).")
            return

        def check():
            return self.client.list_bt_files(state["task_id"])

        def got(files):
            if wait.cancelled or self._closing:
                self._cancel()
                return
            if files:
                wait.destroy()
                self._unwant_then_dialog(files, state["task_id"], dest)
            else:
                self.win.after(POLL_INTERVAL * 1000,
                               lambda: self._poll_files(wait, state, dest, started))

        def check_err(e):
            log.warning("Опрос файлов: %s", e)
            self.win.after(POLL_INTERVAL * 1000,
                           lambda: self._poll_files(wait, state, dest, started))

        run_bg(self.win, check, got, check_err)

    def _unwant_then_dialog(self, ds_files: list, task_id: str, dest: str):
        """Пока пользователь выбирает, закачка почти замирает: wanted снимается
        со всех файлов, КРОМЕ одного самого маленького.

        Снимать wanted со всех нельзя: Download Station переводит такую задачу
        в «Проверку» (статус 6), и после возврата wanted она там и остаётся
        (проверено на DS 4.x / DSM 7). Раздачу из одного файла не трогаем вовсе."""
        if len(ds_files) < 2:
            self._show_magnet_file_dialog(ds_files, task_id, dest)
            return
        keep = min(ds_files, key=lambda f: f["size"])

        def work():
            ids = [f["id"] for f in ds_files if f["id"] != keep["id"]]
            return self.client.set_files_skip(task_id, ids, skip=True)

        def ok(res):
            self._show_magnet_file_dialog(ds_files, task_id, dest,
                                          keep_id=keep["id"] if res else None)

        def err(e):
            log.warning("Не удалось снять wanted: %s — диалог в режиме skip", e)
            self._show_magnet_file_dialog(ds_files, task_id, dest)

        run_bg(self.win, work, ok, err)

    def _show_magnet_file_dialog(self, ds_files: list, task_id: str, dest: str,
                                 keep_id=None):
        meta = TorrentMeta(name=self.meta.name,
                           files=[TorrentFile(path=f["name"], size=f["size"]) for f in ds_files],
                           total_size=sum(f["size"] for f in ds_files))
        dlg = MagnetFilesDialog(self.root, self.client, meta, task_id, ds_files, dest,
                                keep_id=keep_id)
        self._dialog = dlg
        self.win.wait_window(dlg.win)
        self._dialog = None
        if dlg.done:
            self._temporary = None  # выбор подтверждён: выход не должен удалять задачу
        if self._closing and not self._closed:
            self._close()
            return
        if self._closed:
            return
        if dlg.failed:
            self._close()
        elif dlg.done:
            self._finish_ok(dest, dlg.skipped)
        else:
            self._close(lambda: self.client.delete_task(task_id))

    # --- завершение ---

    def _create_and_finish(self, url: str, dest: str):
        self._busy("Отправка на NAS…")

        def work():
            return self.client.create_task_url(url, dest)

        def err(e):
            self._idle()
            messagebox.showerror("Ошибка", f"Не удалось добавить задачу:\n{e}", parent=self.win)

        run_bg(self.win, work, lambda _t: self._finish_ok(dest, 0), err)

    def _finish_ok(self, dest: str, skipped: int, note: str = ""):
        self._temporary = None
        cfg = self.cfg
        if dest:
            remember_destination(cfg, dest)
            try:
                save_config(cfg)
            except OSError as exc:
                note += f"\nНе удалось сохранить папку: {exc}"
        msg = "Задача добавлена в Download Station."
        if dest:
            msg += f"\nПапка: /{dest}"
        if skipped:
            msg += f"\nИсключено файлов: {skipped}"
        if note:
            msg += f"\n{note}"
        if note:
            messagebox.showwarning("Проверьте загрузку", msg, parent=self.win)
        else:
            messagebox.showinfo("Готово", msg, parent=self.win)
        self._close()


class MagnetFilesDialog:
    """Выбор файлов для magnet после получения метаданных.

    collect_only=True — только вернуть выбор (selected_paths), не применять его.
    keep_id — у всех файлов, кроме keep_id, wanted уже снят: при OK сначала
    включаются выбранные, затем выключается keep_id (если он не выбран), так что
    у задачи ни на миг не остаётся ноль нужных файлов.
    """

    def __init__(self, root, client, meta: TorrentMeta, task_id: str, ds_files: list, dest: str,
                 collect_only: bool = False, keep_id=None):
        self.client = client
        self.task_id = task_id
        self.ds_files = ds_files
        self.collect_only = collect_only
        self.keep_id = keep_id
        self.selected_paths: set = set()
        self.done = False
        self.failed = self.applying = False
        self.skipped = 0

        self.win = tk.Toplevel(root)
        self.win.configure(bg=theme.BG)
        self.win.title("Выбор файлов — magnet")
        self.win.geometry(dpi.size(680, 540))
        self.win.minsize(*dpi.px(620, 410))
        self.meta = meta

        band = ttk.Frame(self.win, style="Band.TFrame")
        band.pack(fill="x")
        inner = ttk.Frame(band, style="Band.TFrame")
        inner.pack(fill="x", padx=px(16), pady=px(12))
        ttk.Label(inner, text="⬇  Выбор файлов", style="Band.TLabel",
                  font=(theme.FONT, 13, "bold")).pack(anchor="w")
        ttk.Label(inner, text=meta.name, style="BandSub.TLabel",
                  wraplength=px(620)).pack(anchor="w", pady=px(2, 0))
        ttk.Label(inner, text=f"файлов: {len(meta.files)}   •   {human_size(meta.total_size)}",
                  style="BandSub.TLabel").pack(anchor="w")

        self.panel = FileSelectPanel(self.win, meta.files)
        self.panel.pack(fill="both", expand=True, padx=px(10), pady=px(10, 5))

        btns = ttk.Frame(self.win)
        btns.pack(fill="x", padx=px(12), pady=px(6, 12))
        theme.flat_button(btns, text="Отмена", command=self._cancel).pack(side="right")
        theme.flat_button(btns, text="Скачать выбранные", kind="accent",
                          command=self._ok).pack(side="right", padx=px(8))
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)
        self.win.grab_set()

    def _cancel(self):
        if self.applying:
            return
        self.done = False
        self.win.destroy()

    def _ok(self):
        if self.applying:
            return
        if not any(f.selected for f in self.meta.files):
            messagebox.showwarning("Ничего не выбрано",
                                   "Отметьте хотя бы один файл. Чтобы отказаться от "
                                   "закачки, нажмите «Отмена».", parent=self.win)
            return
        if self.collect_only:
            self.selected_paths = {f.path for f in self.meta.files if f.selected}
            self.done = True
            self.win.destroy()
            return
        # meta.files построены из ds_files в том же порядке
        self.applying = True
        self.win.attributes("-disabled", True)
        pairs = list(zip(self.meta.files, self.ds_files))
        want = [d["id"] for f, d in pairs if f.selected]
        unwant = [d["id"] for f, d in pairs if not f.selected]
        keep_id = self.keep_id

        def work():
            ok = True
            if keep_id is not None:
                to_want = [i for i in want if i != keep_id]
                if to_want:
                    ok = self.client.set_files_skip(self.task_id, to_want, skip=False)
                if ok and keep_id not in want:
                    ok = self.client.set_files_skip(self.task_id, [keep_id], skip=True)
            elif unwant:
                ok = self.client.set_files_skip(self.task_id, unwant, skip=True)
            if ok:
                self.client.unstick_task(self.task_id)
            return ok, len(unwant)

        def done(res):
            ok, n = res
            self.win.attributes("-disabled", False)
            self.failed = not ok
            self.skipped = n if ok else 0
            if not ok:
                messagebox.showwarning(
                    "Выбор файлов не применён",
                    "Download Station не принял выбор файлов. Задача осталась — "
                    "проверьте её файлы в веб-интерфейсе Download Station.", parent=self.win)
            self.done = True
            self.win.destroy()

        def err(e):
            self.failed = True
            self.win.attributes("-disabled", False)
            messagebox.showerror("Ошибка", f"Не удалось применить выбор файлов:\n{e}\n\n"
                                           "Задача останется в Download Station.", parent=self.win)
            self.done = True
            self.win.destroy()

        run_bg(self.win, work, done, err)


# ------------------------------------------------------------------ запуск

def setup_root() -> tk.Tk:
    dpi.enable()  # до tk.Tk(), иначе на 4K всё мелкое
    root = tk.Tk()
    root.withdraw()
    theme.apply_theme(root)
    return root


def ensure_settings(root: tk.Tk) -> dict | None:
    cfg = load_config()
    if not is_configured(cfg):
        messagebox.showinfo("Первый запуск",
                            "Сначала нужно настроить подключение к NAS.", parent=root)
        saved = {}
        dlg = SettingsDialog(root, on_saved=lambda c: saved.update(c))
        root.wait_window(dlg)
        cfg = load_config()
        if not is_configured(cfg):
            return None
    return cfg


def open_settings():
    root = setup_root()
    dlg = SettingsDialog(root)
    root.wait_window(dlg)
    root.destroy()


def run_add(source: str):
    """Точка входа: source — magnet-URI или путь к .torrent."""
    root = setup_root()
    from .winsync import signals
    active = None

    def watch_exit():
        if signals().closing():
            if active:
                active.shutdown()
            else:
                root.destroy()
        else:
            root.after(200, watch_exit)
    watch_exit()
    cfg = ensure_settings(root)
    if not cfg:
        root.destroy()
        return

    splash = WaitDialog(root, "SynoTorrentBridge", f"Подключение к {cfg['host']}…")
    splash.on_cancel = root.quit  # иначе останется невидимый процесс
    state = {}

    def connected(client):
        nonlocal active
        splash.destroy()
        state["client"] = client
        try:
            if source.lower().startswith("magnet:"):
                meta = TorrentMeta(name=magnet_display_name(source), is_magnet=True,
                                   info_hash=magnet_info_hash(source))
                active = AddTorrentDialog(root, client, meta, magnet_uri=source)
            else:
                with open(source, "rb") as fh:
                    data = fh.read()
                from .bencode import parse_torrent
                meta = parse_torrent(data)
                active = AddTorrentDialog(root, client, meta,
                                 torrent_bytes=data,
                                 torrent_filename=os.path.basename(source))
        except Exception as e:  # noqa: BLE001
            log.exception("Не удалось открыть источник")
            close_session_async(client)
            messagebox.showerror("Ошибка", str(e), parent=root)
            root.quit()

    def conn_err(e):
        splash.destroy()
        if isinstance(e, LoginCancelled):
            # пользователь сам отменил ввод кода — просто закрываемся, без лишних окон
            root.quit()
            return
        messagebox.showerror("Ошибка подключения",
                             f"Не удалось подключиться к NAS:\n{e}\n\n"
                             f"Проверьте настройки.", parent=root)
        root.withdraw()
        dlg = SettingsDialog(root)
        root.wait_window(dlg)
        root.quit()

    login_flow(splash, cfg, connected, conn_err)
    root.mainloop()
    try:
        root.destroy()
    except tk.TclError:
        pass
