"""Where a series lives in storage.

Each series has one folder, named `<title> {mdx-<metadata id>}`. The tag is the series' identity: a folder is
found by its tag and never by its title, so it can be retitled by hand without losing track of it. The title is
cleaned once, when the folder is created, and is never rewritten afterwards. Files inside a folder take their
title from the folder, so they always match it.

ComicInfo.xml carries the real metadata. Readers take titles and numbering from it, not from paths.
"""

import os
import re
import unicodedata

SERIES_ID_TAG = "mdx"
MAX_TITLE_LENGTH = 75
UNTITLED = "Untitled"

_APOSTROPHES = re.compile("['‘’`]")
_DISALLOWED = re.compile(r"[^A-Za-z0-9 ,-]+")
_FOLDER_TAG = re.compile(
    r"\s*\{" + SERIES_ID_TAG + r"-(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\}$"
)


def clean_title(title: str, max_length: int = MAX_TITLE_LENGTH) -> str:
    """A title safe and short enough for a path.

    Keeps letters, digits, space, comma and hyphen. Accents are stripped, apostrophes are deleted ("Chi's" becomes
    "Chis"), and anything else becomes a space. Titles over `max_length` are cut at the last whole word.
    """
    text = unicodedata.normalize("NFKD", title)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _APOSTROPHES.sub("", text)
    text = _DISALLOWED.sub(" ", text)
    text = " ".join(text.split()).strip(" ,-")
    if len(text) > max_length:
        cut = text[: max_length + 1]
        text = cut[: cut.rfind(" ")] if " " in cut else text[:max_length]
        text = text.rstrip(" ,-")
    return text or UNTITLED


def series_folder_name(title: str, entity_id: str) -> str:
    return f"{clean_title(title)} {{{SERIES_ID_TAG}-{entity_id}}}"


def series_id_from_folder(folder_name: str) -> str | None:
    match = _FOLDER_TAG.search(folder_name)
    return match.group("id") if match else None


def series_title_from_folder(folder_name: str) -> str:
    return _FOLDER_TAG.sub("", folder_name)


def find_series_folder(storage_path: str, entity_id: str) -> str | None:
    """The name of the folder in storage tagged with this series' ID, or None if there isn't one yet."""
    if not os.path.isdir(storage_path):
        return None
    matches = [
        name
        for name in os.listdir(storage_path)
        if series_id_from_folder(name) == entity_id and os.path.isdir(os.path.join(storage_path, name))
    ]
    if len(matches) > 1:
        raise ValueError(f"Series {entity_id} has more than one folder in storage: {sorted(matches)}")
    return matches[0] if matches else None


def series_folders(storage_path: str) -> dict[str, str]:
    """Every tagged series folder in storage, by series ID. Read in one pass, for listing many series at once."""
    if not os.path.isdir(storage_path):
        return {}
    folders = {}
    for name in sorted(os.listdir(storage_path)):
        entity_id = series_id_from_folder(name)
        if entity_id and os.path.isdir(os.path.join(storage_path, name)):
            folders.setdefault(entity_id, name)
    return folders


def series_folder(storage_path: str, entity_id: str, title: str) -> str:
    """The folder name for a series: the existing one if it has a folder, otherwise a new one built from `title`."""
    return find_series_folder(storage_path, entity_id) or series_folder_name(title, entity_id)


_CHAPTER_FILE = re.compile(r" - Chapter (?P<number>\d+(?:\.\d+)?)\.cbz$")


def has_tagged_folders(storage_path: str) -> bool:
    """Whether storage looks like a library: it exists and holds at least one tagged series folder.

    An unmounted volume shows up as a missing or empty folder, which would make every chapter look missing.
    """
    if not os.path.isdir(storage_path):
        return False
    return any(
        series_id_from_folder(name) and os.path.isdir(os.path.join(storage_path, name))
        for name in os.listdir(storage_path)
    )


def chapter_numbers_on_disk(storage_path: str, entity_id: str) -> set[float]:
    """The chapter numbers of the `- Chapter N.cbz` files in a series' folder.

    `012.5` reads as 12.5, so `001.1` and `1.1` are the same chapter. Volume files and names that do not parse are
    ignored. A series with no folder has no chapters on disk.
    """
    folder = find_series_folder(storage_path, entity_id)
    if folder is None:
        return set()
    numbers = set()
    for name in os.listdir(os.path.join(storage_path, folder)):
        match = _CHAPTER_FILE.search(name)
        if match:
            numbers.add(float(match.group("number")))
    return numbers
