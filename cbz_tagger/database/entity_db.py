import json
import logging
import os
import re
import shutil
import sys
from collections import Counter
from collections import defaultdict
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


class EntityDB:
    def __init__(
        self,
        root_path: str,
        entity_map=None,
        entity_names=None,
        entity_downloads=None,
        entity_tracked=None,
        entity_chapter_plugin=None,
        entity_skipped=None,
        metadata=None,
        covers=None,
        authors=None,
        volumes=None,
        chapters=None,
    ):
        self.root_path = root_path

        self.entity_map: dict[str, str] = {} if entity_map is None else entity_map
        self.entity_names: dict[str, str] = {} if entity_names is None else entity_names
        self.entity_downloads = set() if entity_downloads is None else entity_downloads
        self.entity_tracked = set() if entity_tracked is None else entity_tracked
        self.entity_chapter_plugin: dict[str, Any] = {} if entity_chapter_plugin is None else entity_chapter_plugin
        # Chapter numbers per series that the user does not want downloaded
        self.entity_skipped: dict[str, set[float]] = {} if entity_skipped is None else entity_skipped
        # True for a catalog saved before `entity_skipped` existed, until seed_skipped() has run against storage
        self.needs_skip_seed = False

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

    def __getitem__(self, manga_name) -> str | None:
        return self.entity_map.get(manga_name)

    def __len__(self):
        return len(self.entity_map)

    def keys(self):
        return self.entity_map.keys()

    @property
    def image_db_path(self) -> str:
        return os.path.join(self.root_path, "images")

    @property
    def has_tracked_entities(self) -> bool:
        return len(self.entity_tracked) > 0

    def save(self) -> None:
        entity_db_path = os.path.join(self.root_path, "entity_db.json")
        entity_database_json = self.to_json()

        os.makedirs(self.root_path, exist_ok=True)
        with open(entity_db_path, "w", encoding="UTF-8") as write_file:
            write_file.write(entity_database_json)

    def to_json(self):
        content = {
            "entity_map": self.entity_map,
            "entity_names": self.entity_names,
            "entity_downloads": list(self.entity_downloads),
            "entity_tracked": list(self.entity_tracked),
            "entity_chapter_plugin": self.entity_chapter_plugin,
            "metadata": self.metadata.to_json(),
            "covers": self.covers.to_json(),
            "authors": self.authors.to_json(),
            "volumes": self.volumes.to_json(),
            "chapters": self.chapters.to_json(),
        }
        # Left out until seeded, so the seed still runs on a later load
        if not self.needs_skip_seed:
            content["entity_skipped"] = {
                entity_id: sorted(numbers) for entity_id, numbers in self.entity_skipped.items() if numbers
            }
        return json.dumps(content)

    @classmethod
    def load(cls, root_path) -> "EntityDB":
        entity_db_path = os.path.join(root_path, "entity_db.json")
        if os.path.exists(entity_db_path):
            with open(entity_db_path, encoding="UTF-8") as read_file:
                json_data = read_file.read()
            return EntityDB.from_json(root_path, json_data)
        return EntityDB(root_path)

    @classmethod
    def from_json(cls, root_path, json_data):
        content = json.loads(json_data)
        entity_db = cls(
            root_path=root_path,
            entity_map=content["entity_map"],
            entity_names=content["entity_names"],
            entity_downloads=set(tuple(item) for item in content.get("entity_downloads", [])),
            entity_tracked=set(content.get("entity_tracked", [])),
            entity_chapter_plugin=content.get("entity_chapter_plugin", {}),
            entity_skipped={
                entity_id: set(numbers) for entity_id, numbers in content.get("entity_skipped", {}).items()
            },
            metadata=MetadataEntityDB.from_json(content["metadata"]),
            covers=CoverEntityDB.from_json(content["covers"]),
            authors=AuthorEntityDB.from_json(content["authors"]),
            volumes=VolumeEntityDB.from_json(content["volumes"]),
            chapters=ChapterEntityDB.from_json(content.get("chapters", "{}")),
        )
        entity_db.needs_skip_seed = "entity_skipped" not in content
        return entity_db

    def seed_skipped(self, storage_path) -> None:
        """Fill `entity_skipped` once, for a catalog saved before it existed.

        A chapter is skipped if the old download records list it but its number is not on disk. Those are the chapters
        the old records kept from downloading again (most often the same chapter numbered differently by another
        plugin), so the first refresh afterwards downloads what the old version would have: nothing new.

        Does nothing until storage holds series folders: on an unmounted volume every recorded chapter would look
        missing and be skipped for good.
        """
        if not self.needs_skip_seed:
            return
        if not library.has_tagged_folders(storage_path):
            logger.error(
                "Storage %s is missing or has no series folders. Skipped chapters are not set up yet.", storage_path
            )
            return

        recorded = defaultdict(set)
        for entity_id, chapter_id in self.entity_downloads:
            recorded[entity_id].add(chapter_id)

        for entity_id, chapter_items in self.chapters.database.items():
            on_disk = library.chapter_numbers_on_disk(storage_path, entity_id)
            numbers = {
                number
                for chapter_item in chapter_items
                if chapter_item.entity_id in recorded[entity_id]
                and (number := self.file_chapter_number(chapter_item)) is not None
                and number not in on_disk
            }
            if numbers:
                self.entity_skipped[entity_id] = numbers

        self.needs_skip_seed = False
        self.save()
        logger.info(
            "Set up skipped chapters from download records: %d chapters across %d series.",
            sum(len(numbers) for numbers in self.entity_skipped.values()),
            len(self.entity_skipped),
        )

    @staticmethod
    def file_chapter_number(chapter_item) -> float | None:
        """The chapter number as written into its file name, which is what is read back from disk."""
        if chapter_item.chapter_number is None:
            return None
        return float(chapter_item.padded_chapter_string)

    def to_state(self):
        state = []
        for entity_name, entity_id in self.entity_map.items():
            entity_metadata = self.metadata[entity_id]
            if entity_metadata is None:
                continue  # Skip entities without metadata
            latest_chapter = self.chapters.get_latest_chapter(entity_id)
            plugin_type = self.entity_chapter_plugin.get(entity_id, {}).get("plugin_type", Plugins.DEFAULT)
            plugin_id = self.entity_chapter_plugin.get(entity_id, {}).get("plugin_id", entity_id)
            state.append(
                {
                    "entity_id": entity_id,
                    "name": entity_name,
                    "name_link": f"{Plugins.TITLE_URLS[Plugins.DEFAULT]}{entity_id}",
                    "status": entity_metadata.status,
                    "tracked": entity_id in self.entity_tracked,
                    "latest_chapter": latest_chapter.chapter_string if latest_chapter else None,
                    "latest_chapter_date": latest_chapter.updated_date if latest_chapter else None,
                    "metadata_updated": entity_metadata.updated,
                    "plugin": plugin_type,
                    "plugin_link": f"{Plugins.TITLE_URLS[plugin_type]}{plugin_id}",
                }
            )
        state = sorted(state, key=lambda d: str(d["name"]).lower())
        return state

    def add_entity(
        self,
        entity_name,
        entity_id,
        manga_name=None,
        backend=None,
        update=True,
        track=False,
        only_new_chapters=False,
        storage_path=None,
    ):
        if manga_name is None:
            manga_name = self.clean_entity_name(entity_name)

        if manga_name not in self.entity_map:
            self.entity_map[manga_name] = entity_id
            self.entity_names[entity_id] = self.clean_entity_name(entity_name)
        else:
            logger.warning("Entity %s (%s) already exists in the database.", manga_name, entity_id)
            return

        if track:
            if backend is not None:
                self.entity_chapter_plugin[entity_id] = backend

        if update:
            self.update_manga_entity_id(entity_id)

        if track:
            logger.info("Tracking: %s (%s)", entity_name, entity_id)
            self.entity_tracked.add(entity_id)
            if only_new_chapters:
                logger.info(
                    "Skipping existing chapters, only new chapters will download. %s (%s)", entity_name, entity_id
                )
                self.skip_chapters_not_on_disk(entity_id, storage_path)
            # Create the series folder now: downloads refuse to run against storage with no series folders in it,
            # which would otherwise block the first download into a new, empty library
            if storage_path is not None and os.path.isdir(storage_path):
                folder_name = library.series_folder(storage_path, entity_id, manga_name)
                make_directory_with_ownership(os.path.join(storage_path, folder_name))

        self.save()

    def remove_entity_id_from_tracking(self, entity_id):
        self.entity_tracked.discard(entity_id)
        self.entity_chapter_plugin.pop(entity_id, None)
        self.entity_skipped.pop(entity_id, None)
        logger.warning("Removed %s from tracking.", entity_id)
        self.save()

    def delete_entity_id(self, entity_id_to_remove, entity_name_to_remove):
        self.remove_entity_id_from_tracking(entity_id_to_remove)
        self.entity_map.pop(entity_name_to_remove, None)
        self.entity_names.pop(entity_id_to_remove, None)
        self.metadata.database.pop(entity_id_to_remove, None)
        self.covers.database.pop(entity_id_to_remove, None)
        self.volumes.database.pop(entity_id_to_remove, None)
        self.chapters.database.pop(entity_id_to_remove, None)
        logger.warning("Deleted entity from database %s (%s).", entity_name_to_remove, entity_id_to_remove)
        self.save()

    def listed_chapter_numbers(self, entity_id) -> set[float]:
        numbers = (self.file_chapter_number(c) for c in (self.chapters[entity_id] or []))
        return {number for number in numbers if number is not None}

    def skip_chapters_not_on_disk(self, entity_id, storage_path=None):
        """Skip every listed chapter that is not on disk, so only chapters released later download."""
        on_disk = library.chapter_numbers_on_disk(storage_path, entity_id) if storage_path else set()
        to_skip = self.listed_chapter_numbers(entity_id) - on_disk
        if to_skip:
            self.entity_skipped.setdefault(entity_id, set()).update(to_skip)

    def set_skipped_chapters(self, entity_id, skipped_numbers):
        """Set which listed chapters of a series are skipped, in a single save().

        Skips for numbers no longer in the chapter list are kept: the chapter may be listed again later.
        """
        if self.needs_skip_seed:
            raise OSError("Skipped chapters are not set up yet: the storage folder is missing or empty.")
        listed = self.listed_chapter_numbers(entity_id)
        current = self.entity_skipped.get(entity_id, set())
        updated = (current - listed) | ({float(n) for n in skipped_numbers} & listed)
        if updated:
            self.entity_skipped[entity_id] = updated
        else:
            self.entity_skipped.pop(entity_id, None)
        self.save()

    def chapter_states(self, entity_id, storage_path) -> list[dict[str, Any]]:
        """Each listed chapter of a series and whether it is on disk, skipped or missing."""
        on_disk = library.chapter_numbers_on_disk(storage_path, entity_id)
        skipped = self.entity_skipped.get(entity_id, set())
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
            chapter_plugin = self.entity_chapter_plugin.get(entity_id, {})
            if chapter_plugin or metadata_changed:
                try:
                    self.chapters.update(entity_id, **chapter_plugin)
                except Exception:
                    self.record_failure(
                        "chapter list",
                        "Could not update chapters for %s (%s)",
                        self.entity_names.get(entity_id, "Unknown"),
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
                logger.debug("Updated metadata for %s: %s", self.entity_names.get(entity_id, "Unknown"), entity_id)

        return updated_entity_ids

    def update_manga_entity_id(self, entity_id, update_metadata=True):
        manga_name = self.entity_names.get(entity_id)
        if entity_id is not None:
            try:
                chapter_plugin = self.entity_chapter_plugin.get(entity_id, {})
                logger.debug("Checking for updates %s: %s", manga_name, entity_id)

                if update_metadata:
                    self.metadata.update(entity_id)
                    self.chapters.update(entity_id, **chapter_plugin)

                # Update the collections
                logger.info("Updating %s: %s", manga_name, entity_id)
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
                self.record_failure("series update", "Could not update %s (%s)", manga_name, entity_id)

    def refresh(self, storage_path):
        """Run every refresh stage. Each unit of work inside a stage is isolated, and each
        stage is isolated from the next, so one failure never stops the work after it."""
        logger.info("Refreshing database...")
        self.refresh_failures = Counter()

        entity_ids = sorted(self.metadata.keys())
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
                    self.entity_names.get(entity_id, "Unknown"),
                    entity_id,
                )

    def download_chapter(self, entity_id, chapter_item, storage_path):
        manga_name = next((name for name, id in self.entity_map.items() if id == entity_id), None)
        if manga_name is None:
            raise ValueError(f"Series {entity_id} is not in the database")
        folder_name = library.series_folder(storage_path, entity_id, manga_name)
        chapter_name = f"{library.series_title_from_folder(folder_name)} - Chapter {chapter_item.padded_chapter_string}"

        chapter_filepath = os.path.join(storage_path, folder_name, chapter_name)
        logger.info("Downloading %s...", chapter_name)
        try:
            make_directory_with_ownership(chapter_filepath)
            # Build the chapter metadata files
            self.build_chapter_metadata(manga_name, chapter_item, chapter_filepath)

            # Download the chapter images and write them to the folder
            self.chapters.download(entity_id, chapter_item.entity_id, chapter_filepath)

            # Build the chapter CBZ file
            self.build_chapter_cbz(chapter_filepath)

            # Set the ownership of the file
            set_file_ownership(f"{chapter_filepath}.cbz")

            # Update the mylar series.json file
            mylar_series_json = self.to_mylar_series_json(manga_name)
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

    def build_chapter_metadata(self, manga_name, chapter_item, chapter_filepath):
        # Write the comicinfo.xml file
        entity_xml = self.to_xml_string(manga_name, chapter_item.chapter_string)
        with open(os.path.join(chapter_filepath, "ComicInfo.xml"), "w", encoding="UTF-8") as write_file:
            write_file.write(entity_xml)

        # Write the cover image
        cover_path = self.to_local_image_file(manga_name, chapter_item.chapter_string)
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

    @staticmethod
    def clean_entity_name(entity_name):
        entity_name = entity_name.replace("é", "e")
        entity_name = re.sub(r"[^A-Za-z0-9 ']+", " ", entity_name)
        entity_name = " ".join(entity_name.split())
        return entity_name

    def to_local_image_file(self, manga_name, chapter_number) -> str | None:
        entity_id = self.entity_map.get(manga_name)
        if entity_id is None:
            return None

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

    def to_xml_tree(self, manga_name, chapter_number) -> ElementTree.Element:
        entity_id = self.entity_map.get(manga_name)
        if entity_id is None:
            raise ValueError(f"Could not find an entity for {manga_name}")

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

    def to_xml_string(self, manga_name, chapter_number) -> str:
        root = self.to_xml_tree(manga_name, chapter_number)
        xmlstr = minidom.parseString(ElementTree.tostring(root)).toprettyxml()
        return xmlstr

    def to_mylar_series_json(self, manga_name) -> str:
        """Construct a Komga compatible series.json file"""
        entity_id = self.entity_map.get(manga_name)
        if entity_id is None:
            raise ValueError(f"Could not find an entity for {manga_name}")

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
        """Listed chapters of tracked series that are neither on disk nor skipped."""
        missing_chapters = []
        for entity_id, chapter_items in self.chapters.database.items():
            if entity_id not in self.entity_tracked:
                continue
            try:
                have = library.chapter_numbers_on_disk(storage_path, entity_id)
            except Exception:
                self.record_failure("series folder", "Could not read the folder for %s", entity_id)
                continue
            have |= self.entity_skipped.get(entity_id, set())
            for chapter_item in chapter_items:
                number = self.file_chapter_number(chapter_item)
                if number is not None and number not in have:
                    missing_chapters.append((entity_id, chapter_item))
        return missing_chapters

    def download_missing_chapters(self, storage_path):
        if not library.has_tagged_folders(storage_path):
            raise OSError(f"Storage {storage_path} is missing or has no series folders. Is it mounted?")
        if self.needs_skip_seed:
            raise OSError("Skipped chapters are not set up yet, so nothing is downloaded.")
        missing_chapters = self.get_missing_chapters(storage_path)
        for entity_id, chapter_item in missing_chapters:
            try:
                self.download_chapter(entity_id, chapter_item, storage_path)
            except Exception:
                self.record_failure(
                    "chapter download", "Could not download chapter %s, %s", entity_id, chapter_item.entity_id
                )
        return missing_chapters
