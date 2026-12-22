"""Tree selection shared by torrent and magnet dialogs."""
import tkinter as tk
from tkinter import ttk

from . import theme
from .bencode import human_size
from .dpi import px
from .selection import VIDEO_EXT, SUBS_EXT, display_paths, extension, natural_key


class FileSelectPanel(tk.Frame):
    def __init__(self, master, files, on_change=None):
        super().__init__(master, bg=theme.CARD, highlightbackground=theme.BORDER,
                         highlightthickness=1, bd=0)
        self.files, self.on_change = files, on_change
        self.paths = list(display_paths(files))
        self.expanded = {}
        self.filtering = False
        self.groups = {}
        self.members = {}
        self.query = ""
        self.marks = {}

        bar = tk.Frame(self, bg=theme.CARD)
        bar.pack(fill="x", padx=px(10), pady=px(8, 2))
        ttk.Label(bar, text="Поиск", style="CardMuted.TLabel").pack(side="left")
        self.v_search = tk.StringVar(self)
        ttk.Entry(bar, textvariable=self.v_search, width=14).pack(side="left", fill="x", expand=True,
                                                                  padx=px(6, 10))
        for text, cmd in (("Все", lambda: self.set_visible(True)),
                          ("Ничего", lambda: self.set_visible(False)),
                          ("Только видео", self.only_video), ("Без субтитров", self.drop_subs)):
            theme.flat_button(bar, text, cmd, kind="chip", padx=8, pady=3).pack(side="left", padx=px(2))
        line = tk.Frame(self, bg=theme.CARD)
        line.pack(fill="x", padx=px(10), pady=px(2, 5))
        self.lbl = ttk.Label(line, style="CardMuted.TLabel")
        self.lbl.pack(side="left")
        self.expand_button = theme.flat_button(line, "Развернуть всё", self.expand_all,
                                                kind="chip", padx=8, pady=2)
        self.expand_button.pack(side="right")
        self.scope = ttk.Label(line, style="CardMuted.TLabel")
        self.scope.pack(side="right", padx=px(6))

        frame = ttk.Frame(self, style="Card.TFrame")
        frame.pack(fill="both", expand=True, padx=px(8), pady=px(0, 8))
        self.tree = tree = ttk.Treeview(frame, columns=("sel", "size"), height=6, selectmode="extended")
        tree.heading("#0", text="Папки и файлы", anchor="w")
        tree.heading("sel", text="✓")
        tree.heading("size", text="Размер", anchor="e")
        tree.column("#0", width=px(360), minwidth=px(220))
        tree.column("sel", width=px(48), anchor="center", stretch=False)
        tree.column("size", width=px(100), anchor="e", stretch=False)
        tree.tag_configure("group", font=(theme.FONT, 9, "bold"), foreground=theme.ACCENT_DARK)
        tree.tag_configure("virtual", background=theme.BG)
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.bind("<Button-1>", self._click)
        tree.bind("<space>", self._toggle_sel)
        for event in ("<<TreeviewOpen>>", "<<TreeviewClose>>"):
            tree.bind(event, lambda _: self.after_idle(self._expand_label))
        self.v_search.trace_add("write", lambda *_: self._rebuild())
        self._rebuild()

    def _rebuild(self):
        tree = self.tree
        if not self.filtering:
            self.expanded = {key: tree.item(iid, "open") for key, iid in self.groups.items()}
        tree.delete(*tree.get_children())
        self.members.clear()
        self.groups.clear()
        self.marks.clear()
        self.query = self.v_search.get().strip().casefold()
        self.filtering = bool(self.query)
        self.scope.config(text="Только найденные" if self.query else "")
        self._visible = []
        rows = []
        for index, (folders, name) in enumerate(self.paths):
            f = self.files[index]
            if self.query and self.query not in f.path.casefold() and not any(
                    self.query in label.casefold() for _, label in folders):
                continue
            key = tuple((0, natural_key(label), kind, label) for kind, label in folders)
            rows.append((key + ((1, natural_key(name)),), index))
        for _, index in sorted(rows):
            folders, name = self.paths[index]
            parent = ""
            for depth, (kind, label) in enumerate(folders, 1):
                key = folders[:depth]
                if key not in self.groups:
                    tags = ("group", "virtual") if kind == "season" else ("group",)
                    group = tree.insert(parent, "end", text=label, tags=tags,
                                        open=self.filtering or self.expanded.get(key, False))
                    self.groups[key] = group
                    self.members[group] = []
                parent = self.groups[key]
                self.members[parent].append(index)
            iid = tree.insert(parent, "end", text=name, iid=f"f{index}")
            self.members[iid] = [index]
            self._visible.append((iid, self.files[index]))
        for iid, indexes in self.members.items():
            tree.set(iid, "size", human_size(sum(self.files[i].size for i in indexes)))
        roots = tree.get_children()
        if len(roots) == 1 and not self.expanded and tree.get_children(roots[0]):
            tree.item(roots[0], open=True)
        self._refresh()
        self._expand_label()

    def _expand_label(self):
        if not self.tree.winfo_exists():
            return
        opened = all(self.tree.item(i, "open") for i in self.groups.values())
        self.expand_button.config(text="Свернуть всё" if self.groups and opened else "Развернуть всё",
                                  state="normal" if self.groups else "disabled")

    def expand_all(self):
        expand = not all(self.tree.item(i, "open") for i in self.groups.values())
        for iid in self.groups.values():
            self.tree.item(iid, open=expand)
        self._expand_label()

    def _refresh(self):
        for iid, indexes in self.members.items():
            n = sum(self.files[i].selected for i in indexes)
            mark = "☑" if n == len(indexes) else ("▣" if n else "☐")
            if self.marks.get(iid) != mark:
                self.tree.set(iid, "sel", mark)
                self.marks[iid] = mark
        selected = [f for f in self.files if f.selected]
        self.lbl.config(text=f"Выбрано {len(selected)} из {len(self.files)}   •   "
                             f"{human_size(sum(f.size for f in selected))}")
        if self.on_change:
            self.on_change()

    def toggle(self, iid):
        indexes = self.members[iid]
        value = not all(self.files[i].selected for i in indexes)
        for i in indexes:
            self.files[i].selected = value
        self._refresh()

    def _click(self, event):
        tree = self.tree
        if tree.instate(["disabled"]):
            return "break"
        iid = tree.identify_row(event.y)
        if not iid or "indicator" in tree.identify_element(event.x, event.y):
            return
        if event.state & 0x5 and tree.identify_column(event.x) != "#1":
            return
        tree.focus_set()
        tree.focus(iid)
        tree.selection_set(iid)
        self.toggle(iid)
        return "break"

    def _toggle_sel(self, _event=None):
        if self.tree.instate(["disabled"]):
            return "break"
        indexes = {i for iid in self.tree.selection() for i in self.members[iid]}
        value = not all(self.files[i].selected for i in indexes)
        for i in indexes:
            self.files[i].selected = value
        self._refresh()
        return "break"

    def set_visible(self, value):
        for _, f in self._visible:
            f.selected = value
        self._refresh()

    def only_video(self):
        # Keep a previously excluded season excluded when filtering a selection.
        narrow = any(f.selected for _, f in self._visible)
        for _, f in self._visible:
            f.selected = (f.selected or not narrow) and extension(f.path) in VIDEO_EXT
        self._refresh()

    def drop_subs(self):
        for _, f in self._visible:
            if extension(f.path) in SUBS_EXT:
                f.selected = False
        self._refresh()
