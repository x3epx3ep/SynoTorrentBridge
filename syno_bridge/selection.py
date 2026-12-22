"""Presentation-only groups and optional NAS destination suggestions."""
from collections import defaultdict
from pathlib import PurePosixPath
import re

VIDEO_EXT = {".mkv", ".avi", ".mp4", ".m4v", ".mov", ".wmv", ".ts", ".m2ts",
             ".mpg", ".mpeg", ".flv", ".webm", ".vob"}
SUBS_EXT = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt"}
AUDIO_EXT = {".mp3", ".flac", ".alac", ".m4a", ".wav", ".ogg", ".aac", ".opus"}
SOFTWARE_EXT = {".iso", ".msi", ".exe"}
CATEGORIES = {"": "Только вручную", "series": "Сериалы", "movies": "Фильмы",
              "music": "Музыка", "software": "Программы"}

# A separator can be a dot, underscore, space, dash or start of a title.
SEASON = re.compile(
    r"(?<![^\W_])(?:s(?:eason)?|сезон)[\s._-]*(\d{1,3})(?=e\d|[\W_]|$)"
    r"|(?<![^\W_])(\d{1,2})[xх]\d{2,3}(?!\d)"
    r"|(?<!\d)(\d{1,2})(?:-й)?[\s._-]+сезон(?![^\W_])", re.I)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
QUALITY = re.compile(r"(?<![a-z0-9])(?:[248]k|(?:480|576|720|1080|1440|2160|4320)[pi]?|uhd)(?![a-z0-9])", re.I)
MEDIA = re.compile(r"(?<![a-z0-9])(?:mp3|flac|alac)(?![a-z0-9])", re.I)


RANGE = re.compile(r"(?<!\d)(\d{1,2})\s*[-–—]\s*\d{1,2}[\s._]*сезон(?:а|ы|ов)?(?![^\W_])"
                   r"|(?<![^\W_])(?:seasons?|сезон(?:ы|а)?)[\s._]*(\d{1,2})\s*[-–—]\s*\d{1,2}(?!\d)", re.I)


def season_number(text):
    match = RANGE.search(text)
    if not match:
        text = re.sub(r"(?<![^\W_])(?:Windows|Win)[\s._-]*\d+(?:\.\d+)?\s*x(?:64|86)\b"
                      r"|\bGalaxy[\s._-]+S\d+\b", " ", text, flags=re.I)
        match = SEASON.search(text)
    return int(next(v for v in match.groups() if v is not None)) if match else None


def extension(path):
    return PurePosixPath(path).suffix.casefold()


def natural_key(text):
    return tuple((1, int(part)) if part.isdecimal() and len(part) < 16 else (0, part.casefold())
                 for part in re.split(r"(\d+)", text))


def display_paths(files):
    """Return (folder keys, leaf label) in the original NAS index order."""
    rows = []
    seasons = defaultdict(set)
    for f in files:
        *parents, name = f.path.replace("\\", "/").strip("/").split("/")
        folders = tuple(parents)
        number = season_number(name)
        if number is not None:
            seasons[folders].add(number)
        rows.append((folders, name, number))
    for folders, name, number in rows:
        keys = tuple(("dir", part) for part in folders)
        if number is not None and len(seasons[folders]) > 1:
            keys += (("season", f"Сезон {number}"),)
        yield keys, name


def infer_category(meta):
    names = [meta.name] + [f.path for f in meta.files]
    if any(season_number(name) is not None for name in names):
        return "series"
    extensions = {extension(name) for name in names}
    title = " ".join(names)
    if YEAR.search(title) and QUALITY.search(title) and (
            not meta.files or extensions & VIDEO_EXT):
        return "movies"
    if extensions & VIDEO_EXT:
        return ""
    music = bool(extensions & AUDIO_EXT or MEDIA.search(meta.name))
    software = bool(extensions & SOFTWARE_EXT)
    if music != software:
        return "music" if music else "software"
    return ""


def suggest(meta, cfg):
    if cfg.get("auto_destination", True):
        category = infer_category(meta)
        for fav in cfg.get("favorites", []):
            if category and fav["category"] == category:
                return fav
    return None


def favorite(name, path, category, others):
    name = name.strip()
    path = path.strip().replace("\\", "/").strip("/")
    if not name or len(name) > 40:
        raise ValueError("Введите название длиной от 1 до 40 символов.")
    if not path or ":" in path or any(p in ("", ".", "..") for p in path.split("/")):
        raise ValueError("Укажите путь от общей папки NAS, например video/Series.")
    if any(f["name"].casefold() == name.casefold() for f in others):
        raise ValueError("Избранная папка с таким названием уже есть.")
    if category and any(f["category"] == category for f in others):
        raise ValueError("Для этого типа уже выбрана папка. Измените её или выберите другой тип.")
    return dict(name=name, path=path, category=category)
