import json
import logging
import os
import shutil
import sys
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from xml.dom import minidom
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED
from zipfile import ZipFile

from cbz_tagger.common import library
from cbz_tagger.common.enums import Urls
from cbz_tagger.common.permissions import make_directory_with_ownership
from cbz_tagger.common.permissions import set_file_ownership
from cbz_tagger.common.plugins import Plugins
from cbz_tagger.database.author_entity_db import AuthorEntityDB
from cbz_tagger.database.chapter_entity_db import ChapterEntityDB
from cbz_tagger.database.cover_entity_db import CoverEntityDB
from cbz_tagger.database.metadata_entity_db import MetadataEntityDB
from cbz_tagger.database.volume_entity_db import VolumeEntityDB

logger = logging.getLogger()

CATALOG_FILE = "entity_db.json"
V6_BACKUP_FILE = "entity_db.v6.json"


@dataclass
class MonitoredSeries:
    """A series the app keeps up to date: its chapter plugin, when not the default, and the chapters not to download."""

    plugin_type: str | None = None
    plugin_id: str | None = None
    skipped: set[float] = field(default_factory=set)

    @property
    def chapter_plugin(self) -> dict[str, str]:
        """Keyword arguments for fetching the chapter list. Empty for the default plugin."""
        if self.plugin_type is None:
            return {}
        plugin = {"plugin_type": self.plugin_type}
        if self.plugin_id is not None:
            plugin["plugin_id"] = self.plugin_id
        return plugin

    def to_json(self) -> dict[str, Any]:
        content: dict[str, Any] = {**self.chapter_plugin}
        if self.skipped:
            content["skipped"] = sorted(self.skipped)
        return content

    @classmethod
    def from_json(cls, content: dict[str, Any]) -> "MonitoredSeries":
        return cls(
            plugin_type=content.get("plugin_type"),
            plugin_id=content.get("plugin_id"),
            skipped={float(number) for number in content.get("skipped", [])},
        )


def migrate_v6_catalog(content: dict[str, Any]) -> dict[str, Any]:
    """Reshape a 6.x catalog for 7.0: tracked series become `monitored`, and the name maps and download records go.

    Only a catalog that 6.2 has already run against can be migrated, because 6.2 is what set up skipped chapters from
    the download records. Earlier catalogs are refused rather than migrated.
    """
    if "entity_skipped" not in content:
        raise RuntimeError(
            "This catalog is from before cbz-tagger 6.2, which 7.0 cannot read. Run 6.2 against it once so it sets "
            "up skipped chapters, then upgrade to 7.0."
        )
    plugins = content.get("entity_chapter_plugin", {})
    skipped = content["entity_skipped"]
    monitored = {}
    for entity_id in content.get("entity_tracked", []):
        plugin = plugins.get(entity_id, {})
        monitored[entity_id] = MonitoredSeries(
            plugin_type=plugin.get("plugin_type"),
            plugin_id=plugin.get("plugin_id"),
            skipped=set(skipped.get(entity_id, [])),
        ).to_json()
    retired = {"entity_map", "entity_names", "entity_downloads", "entity_tracked", "entity_chapter_plugin"}
    migrated = {key: value for key, value in content.items() if key not in retired and key != "entity_skipped"}
    migrated["monitored"] = monitored
    return migrated


class EntityDB:
    def __init__(
        self,
        root_path: str,
        monitored: dict[str, MonitoredSeries] | None = None,
        metadata=None,
        covers=None,
        authors=None,
        volumes=None,
        chapters=None,
    ):
        self.root_path = root_path

        # Series kept up to date, by ID. A tagged folder in storage whose series is not here is archived: nothing
        # about it is stored, and the folder is its only record.
        self.monitored: dict[str, MonitoredSeries] = {} if monitored is None else monitored

        # Cached from the metadata site, for monitored series only
        self.metadata: MetadataEntityDB = MetadataEntityDB() if metadata is None else metadata
        self.covers: CoverEntityDB = CoverEntityDB() if covers is None else covers
        self.authors: AuthorEntityDB = AuthorEntityDB() if authors is None else authors
        self.volumes: VolumeEntityDB = VolumeEntityDB() if volumes is None else volumes
        self.chapters: ChapterEntityDB = ChapterEntityDB() if chapters is None else chapters

        # Failed units of work since the last refresh() began, by kind; summarised at its end
        self.refresh_failures: Counter[str] = Counter()

    def record_failure(self, kind: str, message: str, *args) -> None:
        """Log a failed unit of work from inside an `except` block, and count it for the refresh summary.

        OSError is the expected failure (a site down, a bad file) and gets one line. Anything
        else is unexpected, likely a bug or a changed response shape, so it gets a traceback.
        """
        self.refresh_failures[kind] += 1
        err = sys.exc_info()[1]
        if isinstance(err, OSError):
            logger.error(f"{message}: %s", *args, err)
        else:
            logger.exception(message, *args)

    @property
    def image_db_path(self) -> str:
        return os.path.join(self.root_path, "images")

    def series_title(self, entity_id) -> str:
        """The metadata title of a series, for logging."""
        metadata = self.metadata[entity_id]
        return (metadata.title if metadata else None) or "Unknown"

    def chapter_plugin(self, entity_id) -> dict[str, str]:
        series = self.monitored.get(entity_id)
        return series.chapter_plugin if series else {}

    def save(self) -> None:
        entity_db_path = os.path.join(self.root_path, CATALOG_FILE)
        entity_database_json = self.to_json()

        os.makedirs(self.root_path, exist_ok=True)
        with open(entity_db_path, "w", encoding="UTF-8") as write_file:
            write_file.write(entity_database_json)

    def to_json(self):
        content = {
            "monitored": {entity_id: series.to_json() for entity_id, series in self.monitored.items()},
            "metadata": self.metadata.to_json(),
            "covers": self.covers.to_json(),
            "authors": self.authors.to_json(),
            "volumes": self.volumes.to_json(),
            "chapters": self.chapters.to_json(),
        }
        return json.dumps(content)

    @classmethod
    def load(cls, root_path) -> "EntityDB":
        """Load the catalog. A 6.x catalog is migrated once, after a copy of it is saved beside it."""
        entity_db_path = os.path.join(root_path, CATALOG_FILE)
        if not os.path.exists(entity_db_path):
            return cls(root_path)
        with open(entity_db_path, encoding="UTF-8") as read_file:
            content = json.load(read_file)
        if "monitored" in content:
            return cls.from_content(root_path, content)

        migrated = migrate_v6_catalog(content)
        shutil.copyfile(entity_db_path, os.path.join(root_path, V6_BACKUP_FILE))
        entity_db = cls.from_content(root_path, migrated)
        # Series that were in the catalog without being tracked are now archived, and archived series are not cached
        for entity_id in set(entity_db.metadata.keys()) - set(entity_db.monitored):
            entity_db.drop_cached_series(entity_id)
        entity_db.save()
        logger.warning(
            "Upgraded the catalog to the 7.0 format: %d monitored series. The previous catalog is saved as %s.",
            len(entity_db.monitored),
            V6_BACKUP_FILE,
        )
        return entity_db

    @classmethod
    def from_json(cls, root_path, json_data) -> "EntityDB":
        return cls.from_content(root_path, json.loads(json_data))

    @classmethod
    def from_content(cls, root_path, content: dict[str, Any]) -> "EntityDB":
        return cls(
            root_path=root_path,
            monitored={
                entity_id: MonitoredSeries.from_json(series) for entity_id, series in content["monitored"].items()
            },
            metadata=MetadataEntityDB.from_json(content["metadata"]),
            covers=CoverEntityDB.from_json(content["covers"]),
            authors=AuthorEntityDB.from_json(content["authors"]),
            volumes=VolumeEntityDB.from_json(content["volumes"]),
            chapters=ChapterEntityDB.from_json(content.get("chapters", "{}")),
        )

    @staticmethod
    def file_chapter_number(chapter_item) -> float | None:
        """The chapter number as written into its file name, which is what is read back from disk."""
        if chapter_item.chapter_number is None:
            return None
        return float(chapter_item.padded_chapter_string)

    def to_state(self, storage_path):
        """A row per monitored series. The name is its folder's title, or the metadata title before it has a folder."""
        folders = library.series_folders(storage_path)
        state = []
        for entity_id, series in self.monitored.items():
            entity_metadata = self.metadata[entity_id]
            if entity_metadata is None:
                continue  # Skip entities without metadata
            folder = folders.get(entity_id)
            name = library.series_title_from_folder(folder) if folder else self.series_title(entity_id)
            latest_chapter = self.chapters.get_latest_chapter(entity_id)
            plugin_type = series.plugin_type or Plugins.DEFAULT
            plugin_id = series.plugin_id or entity_id
            state.append(
                {
                    "entity_id": entity_id,
                    "name": name,
                    "name_link": f"{Plugins.TITLE_URLS[Plugins.DEFAULT]}{entity_id}",
                    "status": entity_metadata.status,
                    "latest_chapter": latest_chapter.chapter_string if latest_chapter else None,
                    "latest_chapter_date": latest_chapter.updated_date if latest_chapter else None,
                    "metadata_updated": entity_metadata.updated,
                    "plugin": plugin_type,
                    "plugin_link": f"{Plugins.TITLE_URLS[plugin_type]}{plugin_id}",
                }
            )
        state = sorted(state, key=lambda d: str(d["name"]).lower())
        return state

    def monitor_series(self, entity_id, title, backend=None, update=True, only_new_chapters=False, storage_path=None):
        """Start keeping a series up to date. A series archived on disk keeps its folder, found by its ID.

        `title` names the folder when the series has none yet. The folder is created now: downloads refuse to run
        against storage with no series folders in it, which would otherwise block the first download into a new,
        empty library.
        """
        if entity_id in self.monitored:
            logger.warning("Series %s (%s) is already monitored.", title, entity_id)
            return

        backend = backend or {}
        self.monitored[entity_id] = MonitoredSeries(
            plugin_type=backend.get("plugin_type"), plugin_id=backend.get("plugin_id")
        )
        if update:
            self.update_manga_entity_id(entity_id)

        logger.info("Monitoring: %s (%s)", title, entity_id)
        if only_new_chapters:
            logger.info("Skipping existing chapters, only new chapters will download. %s (%s)", title, entity_id)
            self.skip_chapters_not_on_disk(entity_id, storage_path)
        if storage_path is not None and os.path.isdir(storage_path):
            folder_name = library.series_folder(storage_path, entity_id, title)
            make_directory_with_ownership(os.path.join(storage_path, folder_name))

        self.save()

    def archive_series(self, entity_id):
        """Stop keeping a series up to date. Its files stay on disk; its plugin, skips and cached data are dropped."""
        self.monitored.pop(entity_id, None)
        self.drop_cached_series(entity_id)
        logger.warning("Archived %s.", entity_id)
        self.save()

    def drop_cached_series(self, entity_id):
        """Forget what was fetched for a series. Its cover images go at the next orphaned-cover cleanup."""
        self.metadata.database.pop(entity_id, None)
        self.covers.database.pop(entity_id, None)
        self.volumes.database.pop(entity_id, None)
        self.chapters.database.pop(entity_id, None)

    def listed_chapter_numbers(self, entity_id) -> set[float]:
        numbers = (self.file_chapter_number(c) for c in (self.chapters[entity_id] or []))
        return {number for number in numbers if number is not None}

    def skip_chapters_not_on_disk(self, entity_id, storage_path=None):
        """Skip every listed chapter that is not on disk, so only chapters released later download."""
        on_disk = library.chapter_numbers_on_disk(storage_path, entity_id) if storage_path else set()
        self.monitored[entity_id].skipped |= self.listed_chapter_numbers(entity_id) - on_disk

    def set_skipped_chapters(self, entity_id, skipped_numbers):
        """Set which listed chapters of a monitored series are skipped, in a single save().

        Skips for numbers no longer in the chapter list are kept: the chapter may be listed again later.
        """
        series = self.monitored.get(entity_id)
        if series is None:
            raise ValueError(f"Series {entity_id} is not monitored")
        listed = self.listed_chapter_numbers(entity_id)
        series.skipped = (series.skipped - listed) | ({float(n) for n in skipped_numbers} & listed)
        self.save()

    def chapter_states(self, entity_id, storage_path) -> list[dict[str, Any]]:
        """Each listed chapter of a series and whether it is on disk, skipped or missing."""
        on_disk = library.chapter_numbers_on_disk(storage_path, entity_id)
        series = self.monitored.get(entity_id)
        skipped = series.skipped if series else set()
        states = []
        for chapter_item in self.chapters[entity_id] or []:
            number = self.file_chapter_number(chapter_item)
            if number is None:
                continue
            if number in on_disk:
                state = "on_disk"
            elif number in skipped:
                state = "skipped"
            else:
                state = "missing"
            states.append({"number": number, "chapter_number": chapter_item.chapter_string, "state": state})
        return sorted(states, key=lambda item: item["number"])

    def update_manga_entity_id_metadata_and_find_updated_ids(
        self, entity_ids: list[str], batch_size: int = 50
    ) -> list[str]:
        """Find the first entity ID that has metadata and chapters."""
        previous_metadata = {}
        previous_chapters = {}
        for entity_id in entity_ids:
            previous_metadata[entity_id] = self.metadata.to_hash(entity_id)
            previous_chapters[entity_id] = self.chapters.to_hash(entity_id)

        logger.info("Checking for metadata updates...")
        for i in range(0, len(entity_ids), batch_size):
            batch = entity_ids[i : i + batch_size]
            try:
                self.metadata.update(batch, batch_response=True)
            except Exception:
                self.record_failure("metadata batch", "Could not update metadata for %d series", len(batch))

        for idx, entity_id in enumerate(entity_ids):
            if idx % 10 == 0:
                logger.info("Checking for chapter updates... [Remaining: %d]", len(entity_ids) - (idx + 1))
            # Check if non-plugin chapter updates are available, update if metadata changed
            updated_metadata = self.metadata.to_hash(entity_id)
            metadata_changed = updated_metadata != previous_metadata.get(entity_id, "0")
            # Check if chapter uses plugin, always update when plugin present
            chapter_plugin = self.chapter_plugin(entity_id)
            if chapter_plugin or metadata_changed:
                try:
                    self.chapters.update(entity_id, **chapter_plugin)
                except Exception:
                    self.record_failure(
                        "chapter list",
                        "Could not update chapters for %s (%s)",
                        self.series_title(entity_id),
                        entity_id,
                    )

        # There are extra verbose checks here, but this makes debugging easier if breakpoints are set
        updated_entity_ids = []
        for entity_id in entity_ids:
            updated_metadata = self.metadata.to_hash(entity_id)
            updated_chapters = self.chapters.to_hash(entity_id)
            if (updated_metadata != previous_metadata.get(entity_id, "0")) or (
                updated_chapters != previous_chapters.get(entity_id, "0")
            ):
                updated_entity_ids.append(entity_id)
                logger.debug("Updated metadata for %s: %s", self.series_title(entity_id), entity_id)

        return updated_entity_ids

    def update_manga_entity_id(self, entity_id, update_metadata=True):
        if entity_id is not None:
            try:
                logger.debug("Checking for updates %s: %s", self.series_title(entity_id), entity_id)

                if update_metadata:
                    self.metadata.update(entity_id)
                    self.chapters.update(entity_id, **self.chapter_plugin(entity_id))

                # Update the collections
                logger.info("Updating %s: %s", self.series_title(entity_id), entity_id)
                self.volumes.update(entity_id)
                self.covers.update(entity_id)

                metadata = self.metadata[entity_id]
                if metadata is not None:
                    self.authors.update(metadata.author_entities)

                # Update missing covers
                self.covers.download(entity_id, self.image_db_path)

                # Save database on successful update, this makes each call slightly slower, but more reliable
                # since the APIs are prone to crashing
                self.save()

            except Exception:
                self.record_failure(
                    "series update", "Could not update %s (%s)", self.series_title(entity_id), entity_id
                )

    def refresh(self, storage_path):
        """Run every refresh stage. Each unit of work inside a stage is isolated, and each
        stage is isolated from the next, so one failure never stops the work after it."""
        logger.info("Refreshing database...")
        self.refresh_failures = Counter()

        entity_ids = sorted(self.monitored)
        updated_entity_ids = self._run_stage(
            "checking for updates", self.update_manga_entity_id_metadata_and_find_updated_ids, entity_ids
        )
        for entity_id in updated_entity_ids or []:
            self.update_manga_entity_id(entity_id, update_metadata=False)
        self._run_stage("downloading missing covers", self.download_missing_covers)
        self._run_stage("removing orphaned covers", self.remove_orphaned_covers)
        logger.debug("Downloading missing chapters...")
        self._run_stage("downloading missing chapters", self.download_missing_chapters, storage_path)

        if self.refresh_failures:
            summary = ", ".join(f"{count} {kind}" for kind, count in sorted(self.refresh_failures.items()))
            logger.warning("Refresh complete with failures: %s. See the errors above.", summary)
        else:
            logger.info("Refresh complete.")

    def _run_stage(self, stage, func, *args):
        try:
            return func(*args)
        except Exception:
            self.record_failure("refresh stage", "Refresh stage failed: %s", stage)
            return None

    def remove_orphaned_covers(self):
        logger.debug("Cleaning orphaned covers...")
        self.covers.remove_orphaned_covers(self.image_db_path)

    def download_missing_covers(self):
        logger.debug("Downloading missing covers...")
        for entity_id in self.covers.get_missing_covers(self.image_db_path):
            try:
                self.covers.download(entity_id, self.image_db_path)
            except Exception:
                self.record_failure(
                    "cover download",
                    "Could not download covers for %s (%s)",
                    self.series_title(entity_id),
                    entity_id,
                )

    def download_chapter(self, entity_id, chapter_item, storage_path):
        metadata = self.metadata[entity_id]
        if metadata is None:
            raise ValueError(f"Series {entity_id} has no metadata")
        # A monitored series' folder is created when it is added. This names a new one if it was removed since.
        folder_name = library.series_folder(storage_path, entity_id, metadata.title or "")
        chapter_name = f"{library.series_title_from_folder(folder_name)} - Chapter {chapter_item.padded_chapter_string}"

        chapter_filepath = os.path.join(storage_path, folder_name, chapter_name)
        logger.info("Downloading %s...", chapter_name)
        try:
            make_directory_with_ownership(chapter_filepath)
            # Build the chapter metadata files
            self.build_chapter_metadata(entity_id, chapter_item, chapter_filepath)

            # Download the chapter images and write them to the folder
            self.chapters.download(entity_id, chapter_item.entity_id, chapter_filepath)

            # Build the chapter CBZ file
            self.build_chapter_cbz(chapter_filepath)

            # Set the ownership of the file
            set_file_ownership(f"{chapter_filepath}.cbz")

            # Update the mylar series.json file
            mylar_series_json = self.to_mylar_series_json(entity_id)
            mylar_series_json_path = os.path.join(storage_path, folder_name, "series.json")
            with open(mylar_series_json_path, "w", encoding="utf-8") as json_file:
                json_file.write(mylar_series_json)
            set_file_ownership(mylar_series_json_path)

        except Exception:
            self.record_failure(
                "chapter download",
                "Could not download %s (%s, %s)",
                chapter_name,
                entity_id,
                chapter_item.entity_id,
            )
            if os.path.exists(f"{chapter_filepath}.cbz"):
                logger.error("Removing CBZ: %s, %s", entity_id, chapter_item.entity_id)
                os.remove(f"{chapter_filepath}.cbz")
        finally:
            # Cleanup excess. ignore_errors so a folder that was never created cannot mask the real error
            shutil.rmtree(chapter_filepath, ignore_errors=True)

    def build_chapter_metadata(self, entity_id, chapter_item, chapter_filepath):
        # Write the comicinfo.xml file
        entity_xml = self.to_xml_string(entity_id, chapter_item.chapter_string)
        with open(os.path.join(chapter_filepath, "ComicInfo.xml"), "w", encoding="UTF-8") as write_file:
            write_file.write(entity_xml)

        # Write the cover image
        cover_path = self.to_local_image_file(entity_id, chapter_item.chapter_string)
        entity_image_path = os.path.join(str(self.image_db_path), str(cover_path))
        with open(os.path.join(chapter_filepath, "000_cover.jpg"), "wb") as write_file:
            with open(entity_image_path, "rb") as read_file:
                write_file.write(read_file.read())

    def build_chapter_cbz(self, chapter_filepath):
        cbz_files = sorted(f for f in os.listdir(chapter_filepath) if os.path.splitext(f)[-1] in (".jpg", ".xml"))
        with ZipFile(f"{chapter_filepath}.cbz", "w", ZIP_DEFLATED) as zip_write:
            for cbz_file in cbz_files:
                if not os.path.exists(os.path.join(chapter_filepath, cbz_file)):
                    raise OSError(f"Could not find file to add to CBZ: {cbz_file}")
                zip_write.write(os.path.join(chapter_filepath, cbz_file), cbz_file)

    def to_local_image_file(self, entity_id, chapter_number) -> str | None:
        metadata = self.metadata[entity_id]
        if metadata is None:
            return None

        max_chapter_number = self.chapters.get_max_chapter_number(entity_id)
        cover_volumes = self.covers.get_sorted_cover_volumes(entity_id)

        volume_entity = self.volumes[entity_id]
        if volume_entity is None:
            return None
        volume = volume_entity.get_volume(chapter_number, max_chapter_number, cover_volumes)

        cover_entity = self.covers.get_cover_for_volume(entity_id, volume, metadata.cover_art_id)
        return cover_entity.local_filename if cover_entity else None

    def to_xml_tree(self, entity_id, chapter_number) -> ElementTree.Element:
        metadata = self.metadata[entity_id]
        if metadata is None:
            raise ValueError(f"Could not find metadata for entity {entity_id}")

        # build a tree structure
        root = ElementTree.Element("ComicInfo")
        root.attrib["xmlns:xsi"] = "http://www.w3.org/2001/XMLSchema-instance"
        root.attrib["xmlns:xsd"] = "http://www.w3.org/2001/XMLSchema"

        # Lookup the authors
        author = self.authors[metadata.author_id]
        artist = self.authors[metadata.artist_id]

        author_name = author.name if author else None
        artist_name = artist.name if artist else author_name

        # Lookup volumes
        volume_entity = self.volumes[entity_id]
        if volume_entity is None:
            raise ValueError(f"Could not find volume data for entity {entity_id}")

        def assign(cix_entry, md_entry):
            if md_entry is not None:
                ElementTree.SubElement(root, cix_entry).text = f"{md_entry}"

        volume = volume_entity.get_volume(chapter_number)
        count = -1
        if metadata.completed:
            count = metadata.last_chapter

        assign("Series", metadata.title)
        assign("LocalizedSeries", metadata.alt_title)
        assign("Number", chapter_number)
        assign("Count", count)
        assign("Volume", volume)
        assign("Summary", metadata.description)
        assign("Year", metadata.year)
        assign("Writer", author_name)
        assign("Penciller", artist_name)
        assign("Inker", artist_name)
        assign("Colorist", artist_name)
        assign("Letterer", artist_name)
        assign("CoverArtist", artist_name)
        assign("LanguageISO", metadata.language)
        assign("Manga", "Yes")
        assign("Genre", ",".join(metadata.genres))
        assign("AgeRating", metadata.age_rating)
        assign("Web", f"https://{Urls.MDX}/title/{entity_id}")
        return root

    def to_xml_string(self, entity_id, chapter_number) -> str:
        root = self.to_xml_tree(entity_id, chapter_number)
        xmlstr = minidom.parseString(ElementTree.tostring(root)).toprettyxml()
        return xmlstr

    def to_mylar_series_json(self, entity_id) -> str:
        """Construct a Komga compatible series.json file"""
        metadata = self.metadata[entity_id]
        if metadata is None:
            raise ValueError(f"Could not find metadata for entity {entity_id}")

        total_issues = "-1"
        if metadata.completed and metadata.last_chapter is not None:
            total_issues = str(metadata.last_chapter)

        mylar_metadata = {
            "version": "1.0.2",
            "metadata": {
                "type": "comicSeries",
                "publisher": "",
                "imprint": None,
                "name": metadata.title,
                "comicid": 0,
                "year": metadata.year,
                "description_text": metadata.description,
                "description_formatted": None,
                "volume": None,
                "booktype": "Print",
                "collects": None,
                "comic_image": "",
                "total_issues": int(total_issues),
                "publication_run": "",
                "status": metadata.mylar_status,
            },
        }

        mylar_json = json.dumps(mylar_metadata, indent=4)
        return mylar_json

    def get_missing_chapters(self, storage_path):
        """Listed chapters of monitored series that are neither on disk nor skipped."""
        missing_chapters = []
        for entity_id, series in self.monitored.items():
            try:
                have = library.chapter_numbers_on_disk(storage_path, entity_id)
            except Exception:
                self.record_failure("series folder", "Could not read the folder for %s", entity_id)
                continue
            have |= series.skipped
            for chapter_item in self.chapters[entity_id] or []:
                number = self.file_chapter_number(chapter_item)
                if number is not None and number not in have:
                    missing_chapters.append((entity_id, chapter_item))
        return missing_chapters

    def download_missing_chapters(self, storage_path):
        if not library.has_tagged_folders(storage_path):
            raise OSError(f"Storage {storage_path} is missing or has no series folders. Is it mounted?")
        missing_chapters = self.get_missing_chapters(storage_path)
        for entity_id, chapter_item in missing_chapters:
            try:
                self.download_chapter(entity_id, chapter_item, storage_path)
            except Exception:
                self.record_failure(
                    "chapter download", "Could not download chapter %s, %s", entity_id, chapter_item.entity_id
                )
        return missing_chapters
