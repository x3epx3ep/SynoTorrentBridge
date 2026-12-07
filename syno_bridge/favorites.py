"""Edit favorite NAS paths without changing the NAS or the active task."""
import tkinter as tk
from tkinter import ttk, messagebox

from . import theme
from .config import load_config, save_config, is_configured
from .dpi import px
from .selection import CATEGORIES, favorite


class FavoriteEditor(tk.Toplevel):
    def __init__(self, master, client=None, initial=""):
        super().__init__(master)
        self.title("Избранные папки")
        self.transient(master)
        self.resizable(False, False)
        self.client, self.initial = client, initial
        self.cfg = load_config()
        self.items = list(self.cfg.get("favorites", []))
        self.result = None
        self.auto = tk.BooleanVar(self, self.cfg.get("auto_destination", True))
        card = theme.card_frame(self, fill="both", padx=px(12), pady=px(12, 6))
        ttk.Label(card, text="Быстрый выбор папки на NAS", style="CardTitle.TLabel").pack(
            anchor="w", padx=px(12), pady=px(10, 6))
        frame = ttk.Frame(card, style="Card.TFrame")
        frame.pack(fill="both", padx=px(10))
        self.listing = tree = ttk.Treeview(frame, columns=("name", "path", "type"), show="headings",
                                           height=7, selectmode="browse")
        for key, title, width in (("name", "Название", 145), ("path", "Путь на NAS", 250),
                                  ("type", "Автовыбор", 130)):
            tree.column(key, width=px(width))
            tree.heading(key, text=title, anchor="w")
        sb = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left")
        sb.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda e: self.edit(self.index()) if tree.identify_row(e.y) else None)
        row = tk.Frame(card, bg=theme.CARD)
        row.pack(fill="x", padx=px(10), pady=px(10))
        for title, action in [("Добавить", lambda: self.edit(None)),
                              ("Изменить", self.modify), ("Удалить", self.remove)]:
            theme.flat_button(row, title, command=action, kind="chip").pack(side="left", padx=px(2))
        for title, delta in [("↓", 1), ("↑", -1)]:
            theme.flat_button(row, title, command=lambda d=delta: self.move(d),
                              kind="chip").pack(side="right", padx=px(2))
        self.empty = ttk.Label(frame, text="Добавьте первую папку для быстрого выбора",
                               style="CardMuted.TLabel")
        self.refresh(0)
        ttk.Checkbutton(self, text="Автоматически предлагать папку по типу раздачи",
                        variable=self.auto).pack(anchor="w", padx=px(16), pady=px(4))
        ttk.Label(self, text="Если тип не определён, останется последняя папка. Выбор можно изменить.",
                  style="Muted.TLabel", wraplength=px(525)).pack(anchor="w", padx=px(18))
        row = ttk.Frame(self)
        row.pack(fill="x", padx=px(12), pady=px(12))
        theme.flat_button(row, "Сохранить", self.save, kind="accent").pack(side="right")
        theme.flat_button(row, "Отмена", self.destroy).pack(side="right", padx=px(8))
        self.bind("<Escape>", lambda _: self.destroy())
        self.grab_set()

    def index(self):
        sel = self.listing.selection()
        return int(sel[0]) if sel else None

    def refresh(self, index):
        tree = self.listing
        tree.delete(*tree.get_children())
        for i, f in enumerate(self.items):
            tree.insert("", "end", iid=str(i), values=(f["name"], f["path"], CATEGORIES[f["category"]]))
        if self.items:
            self.empty.place_forget()
            iid = str(min(index, len(self.items) - 1))
            tree.selection_set(iid)
            tree.see(iid)
        else:
            self.empty.place(relx=.5, rely=.55, anchor="center")

    def move(self, delta):
        i = self.index()
        if i is not None and 0 <= i + delta < len(self.items):
            self.items.insert(i + delta, self.items.pop(i))
            self.refresh(i + delta)

    def remove(self):
        i = self.index()
        if i is not None:
            self.items.pop(i)
            self.refresh(i)

    def modify(self):
        if self.index() is not None:
            self.edit(self.index())

    def edit(self, i):
        from .gui import FolderPickerDialog, close_session_async, login_flow
        item = self.items[i] if i is not None else dict(name="", path=self.initial, category="")
        win = tk.Toplevel(self)
        win.title("Новая папка в избранном" if i is None else "Изменить избранное")
        win.transient(self)
        win.resizable(False, False)
        card = theme.card_frame(win, fill="both", padx=px(12), pady=px(12))
        name = tk.StringVar(win, item["name"])
        path = tk.StringVar(win, item["path"])
        pad = dict(padx=px(10), pady=px(8), sticky="w")
        for n, text in enumerate(("Название", "Путь на NAS", "Автовыбор")):
            ttk.Label(card, text=text, style="Card.TLabel").grid(row=n, column=0, **pad)
        entry = ttk.Entry(card, textvariable=name, width=32)
        entry.grid(row=0, column=1, **pad)
        ttk.Combobox(card, textvariable=path, width=30,
                     values=self.cfg.get("recent_destinations", [])).grid(row=1, column=1, **pad)
        kinds = ttk.Combobox(card, state="readonly", width=30, values=list(CATEGORIES.values()))
        kinds.current(list(CATEGORIES).index(item["category"]))
        kinds.grid(row=2, column=1, **pad)

        def failed(exc):
            browse_btn.config(state="normal")
            messagebox.showerror("Подключение к NAS", str(exc), parent=win)

        def pick(client):
            browse_btn.config(state="normal")
            try:
                dlg = FolderPickerDialog(win, client, path.get())
                win.wait_window(dlg)
                if dlg.result:
                    path.set(dlg.result.strip("/"))
                    if not name.get().strip():
                        name.set(path.get().split("/")[-1])
                win.grab_set()
            finally:
                if self.client is None:
                    close_session_async(client)

        def browse():
            if self.client:
                pick(self.client)
            elif is_configured(self.cfg):
                browse_btn.config(state="disabled")
                login_flow(win, self.cfg, pick, failed)
            else:
                messagebox.showinfo("Папка на NAS", "Для обзора сначала сохраните подключение к NAS. "
                                    "Путь можно ввести вручную.", parent=win)

        browse_btn = theme.flat_button(card, "Обзор…", browse, kind="chip")
        browse_btn.grid(row=1, column=2, **pad)
        ttk.Label(card, text="Пример пути: video/Series. Для каждой категории доступна одна папка.",
                  wraplength=px(420), style="CardMuted.TLabel").grid(row=3, column=0, columnspan=3, **pad)

        def apply():
            try:
                value = favorite(name.get(), path.get(), list(CATEGORIES)[kinds.current()],
                                 [f for j, f in enumerate(self.items) if j != i])
            except ValueError as exc:
                messagebox.showwarning("Избранные папки", str(exc), parent=win)
                return
            if i is None:
                self.items.append(value)
            else:
                self.items[i] = value
            self.refresh(len(self.items) - 1 if i is None else i)
            win.destroy()

        row = ttk.Frame(win)
        row.pack(fill="x", padx=px(12), pady=px(0, 12))
        theme.flat_button(row, "Добавить" if i is None else "Применить", apply,
                          kind="accent").pack(side="right")
        theme.flat_button(row, "Отмена", win.destroy).pack(side="right", padx=px(8))
        win.bind("<Escape>", lambda _: win.destroy())
        win.grab_set()
        entry.focus_set()
        self.wait_window(win)
        if self.winfo_exists():
            self.grab_set()

    def save(self):
        cfg = load_config()
        cfg.update(favorites=self.items, auto_destination=self.auto.get())
        try:
            save_config(cfg)
        except OSError as exc:
            messagebox.showerror("Избранные папки", str(exc), parent=self)
            return
        self.result = cfg
        self.destroy()
