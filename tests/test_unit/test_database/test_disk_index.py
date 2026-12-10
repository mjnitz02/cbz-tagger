"""The disk is the index: a chapter is had when its number is on disk, wanted unless skipped.

Folders here use the file-name shapes found in a real library: `NNN`, `NNN.N` and `NNN.NN`, a few `Volume NN` files,
and series where one plugin numbers chapters `1.1, 1.2, 1.3` and another numbers the same chapter `1`.
"""

import json
from unittest import mock

import pytest

from cbz_tagger.common import library
from cbz_tagger.database.chapter_entity_db import ChapterEntityDB
from cbz_tagger.database.entity_db import EntityDB
from cbz_tagger.entities.chapter_entity import ChapterEntity

SERIES_ID = "11bfa371-f53f-42b7-8213-94b1323b02b6"
OTHER_ID = "d5de8776-be99-42bd-92b1-ba568c31407b"


def chapter(number: str, chapter_id: str | None = None) -> ChapterEntity:
    return ChapterEntity(
        {
            "id": chapter_id or f"id-{number}",
            "type": "chapter",
            "attributes": {"chapter": number, "translatedLanguage": "en"},
            "relationships": [],
        }
    )


def make_series(storage, entity_id, files, title="Some Series"):
    folder = storage / library.series_folder_name(title, entity_id)
    folder.mkdir(parents=True)
    for name in files:
        (folder / name).write_bytes(b"")
    return folder


@pytest.fixture
def entity_db(tmp_path):
    db = EntityDB(str(tmp_path / "config"))
    db.save = mock.MagicMock()
    db.entity_map = {"Some Series": SERIES_ID}
    db.entity_names = {SERIES_ID: "Some Series"}
    db.entity_tracked = {SERIES_ID}
    return db


@pytest.fixture
def storage(tmp_path):
    path = tmp_path / "storage"
    path.mkdir()
    return path


# ---- Reading the disk ----


def test_chapter_numbers_on_disk_reads_real_file_name_shapes(storage):
    make_series(
        storage,
        SERIES_ID,
        [
            "Some Series - Chapter 001.cbz",
            "Some Series - Chapter 001.1.cbz",
            "Some Series - Chapter 012.5.cbz",
            "Some Series - Chapter 100.25.cbz",
            "Some Series - Volume 01.cbz",
            "series.json",
            "Some Series - Chapter 002.cbz.part",
            "notes.txt",
        ],
    )
    assert library.chapter_numbers_on_disk(str(storage), SERIES_ID) == {1.0, 1.1, 12.5, 100.25}


def test_chapter_numbers_on_disk_uses_the_tag_not_the_title(storage):
    make_series(storage, SERIES_ID, ["Retitled - Chapter 003.cbz"], title="Retitled")
    assert library.chapter_numbers_on_disk(str(storage), SERIES_ID) == {3.0}


def test_chapter_numbers_on_disk_is_empty_without_a_folder(storage):
    assert library.chapter_numbers_on_disk(str(storage), SERIES_ID) == set()


def test_has_tagged_folders(storage):
    assert not library.has_tagged_folders(str(storage / "unmounted"))
    assert not library.has_tagged_folders(str(storage))
    (storage / "Untagged Folder").mkdir()
    (storage / f"loose file {{mdx-{SERIES_ID}}}").write_bytes(b"")
    assert not library.has_tagged_folders(str(storage))
    make_series(storage, SERIES_ID, [])
    assert library.has_tagged_folders(str(storage))


@pytest.mark.parametrize(
    "number,expected",
    [("1", 1.0), ("1.1", 1.1), ("12.5", 12.5), ("100.25", 100.25), ("7.125", 7.125)],
)
def test_file_chapter_number_matches_what_is_read_back(storage, number, expected):
    item = chapter(number)
    make_series(storage, SERIES_ID, [f"Some Series - Chapter {item.padded_chapter_string}.cbz"])
    assert EntityDB.file_chapter_number(item) == expected
    assert library.chapter_numbers_on_disk(str(storage), SERIES_ID) == {expected}


# ---- Missing chapters ----


def test_missing_chapters_compares_numbers_not_ids(entity_db, storage):
    make_series(storage, SERIES_ID, ["Some Series - Chapter 001.cbz", "Some Series - Chapter 002.5.cbz"])
    entity_db.chapters.database[SERIES_ID] = [chapter("1", "new-plugin-1"), chapter("2.5"), chapter("3")]

    missing = entity_db.get_missing_chapters(str(storage))

    assert [(entity_id, item.chapter_string) for entity_id, item in missing] == [(SERIES_ID, "3")]


def test_split_numbering_is_missing_until_skipped(entity_db, storage):
    """`1.1, 1.2, 1.3` on disk do not cover a listed `1`; skipping it is how it stays put."""
    make_series(storage, SERIES_ID, [f"Some Series - Chapter 001.{n}.cbz" for n in (1, 2, 3)])
    entity_db.chapters.database[SERIES_ID] = [chapter("1"), chapter("2")]

    assert [item.chapter_string for _, item in entity_db.get_missing_chapters(str(storage))] == ["1", "2"]

    entity_db.entity_skipped[SERIES_ID] = {1.0}
    assert [item.chapter_string for _, item in entity_db.get_missing_chapters(str(storage))] == ["2"]


def test_chapters_on_disk_only_and_volumes_are_never_missing(entity_db, storage):
    make_series(
        storage,
        SERIES_ID,
        ["Some Series - Volume 01.cbz", "Some Series - Chapter 004.cbz", "Some Series - Chapter 004.5.cbz"],
    )
    entity_db.chapters.database[SERIES_ID] = [chapter("4")]
    assert entity_db.get_missing_chapters(str(storage)) == []


def test_untracked_series_are_never_missing(entity_db, storage):
    make_series(storage, SERIES_ID, [])
    entity_db.entity_tracked = set()
    entity_db.chapters.database[SERIES_ID] = [chapter("1")]
    assert entity_db.get_missing_chapters(str(storage)) == []


def test_a_series_with_two_folders_does_not_stop_the_others(entity_db, storage):
    make_series(storage, SERIES_ID, [], title="One")
    make_series(storage, SERIES_ID, [], title="Two")
    make_series(storage, OTHER_ID, [])
    entity_db.entity_tracked = {SERIES_ID, OTHER_ID}
    entity_db.chapters.database = {SERIES_ID: [chapter("1")], OTHER_ID: [chapter("1")]}

    missing = entity_db.get_missing_chapters(str(storage))

    assert [entity_id for entity_id, _ in missing] == [OTHER_ID]
    assert entity_db.refresh_failures == {"series folder": 1}


def test_deleting_a_file_brings_it_back(entity_db, storage):
    folder = make_series(storage, SERIES_ID, ["Some Series - Chapter 001.cbz"])
    entity_db.chapters.database[SERIES_ID] = [chapter("1")]
    assert entity_db.get_missing_chapters(str(storage)) == []

    (folder / "Some Series - Chapter 001.cbz").unlink()
    assert len(entity_db.get_missing_chapters(str(storage))) == 1


# ---- Storage guard ----


@pytest.mark.parametrize("unmounted", ["missing", "empty"])
def test_download_stage_refuses_storage_without_series_folders(entity_db, storage, unmounted):
    path = storage / "missing" if unmounted == "missing" else storage
    entity_db.chapters.database[SERIES_ID] = [chapter("1")]
    entity_db.download_chapter = mock.MagicMock()

    with pytest.raises(OSError, match="Is it mounted"):
        entity_db.download_missing_chapters(str(path))
    entity_db.download_chapter.assert_not_called()


def test_refresh_records_the_storage_guard_as_a_failed_stage(entity_db, storage):
    entity_db.update_manga_entity_id_metadata_and_find_updated_ids = mock.MagicMock(return_value=[])
    entity_db.download_missing_covers = mock.MagicMock()
    entity_db.remove_orphaned_covers = mock.MagicMock()
    entity_db.download_chapter = mock.MagicMock()

    entity_db.refresh(str(storage))

    entity_db.download_chapter.assert_not_called()
    assert entity_db.refresh_failures == {"refresh stage": 1}


def test_download_stage_refuses_an_unseeded_catalog(entity_db, storage):
    make_series(storage, SERIES_ID, [])
    entity_db.needs_skip_seed = True
    with pytest.raises(OSError, match="not set up yet"):
        entity_db.download_missing_chapters(str(storage))


# ---- Seeding `entity_skipped` from the old download records ----


def seeded_catalog(entity_db, storage):
    """A catalog saved before `entity_skipped` existed, for a series one plugin numbered 1.1-1.3 and another 1."""
    make_series(
        storage,
        SERIES_ID,
        [f"Some Series - Chapter 001.{n}.cbz" for n in (1, 2, 3)] + ["Some Series - Chapter 002.cbz"],
    )
    entity_db.chapters.database[SERIES_ID] = [chapter("1", "c1"), chapter("2", "c2"), chapter("3", "c3")]
    # c1 was recorded under the old plugin's numbering, c2 is on disk, c3 is new
    entity_db.entity_downloads = {(SERIES_ID, "c1"), (SERIES_ID, "c2"), (SERIES_ID, "gone-upstream")}
    content = json.loads(entity_db.to_json())
    del content["entity_skipped"]
    loaded = EntityDB.from_json(entity_db.root_path, json.dumps(content))
    loaded.save = mock.MagicMock()
    return loaded


def test_seed_skips_recorded_chapters_that_are_not_on_disk(entity_db, storage):
    loaded = seeded_catalog(entity_db, storage)
    assert loaded.needs_skip_seed

    loaded.seed_skipped(str(storage))

    assert loaded.entity_skipped == {SERIES_ID: {1.0}}
    assert not loaded.needs_skip_seed
    loaded.save.assert_called_once()
    # Upgrading downloads what the old version would have: only the chapter it never recorded
    assert [item.entity_id for _, item in loaded.get_missing_chapters(str(storage))] == ["c3"]


def test_seed_runs_once(entity_db, storage):
    loaded = seeded_catalog(entity_db, storage)
    loaded.seed_skipped(str(storage))
    loaded.entity_skipped = {}

    loaded.seed_skipped(str(storage))

    assert loaded.entity_skipped == {}


@pytest.mark.parametrize("unmounted", ["missing", "empty"])
def test_seed_waits_for_storage(entity_db, storage, tmp_path, unmounted):
    loaded = seeded_catalog(entity_db, storage)
    path = tmp_path / "nowhere" if unmounted == "missing" else tmp_path / "empty"
    if unmounted == "empty":
        path.mkdir()

    loaded.seed_skipped(str(path))

    assert loaded.needs_skip_seed
    assert loaded.entity_skipped == {}
    loaded.save.assert_not_called()
    # Saving before the seed leaves the key out, so the seed still runs on the next load
    assert "entity_skipped" not in json.loads(loaded.to_json())


def test_skipped_round_trips_through_json(entity_db):
    entity_db.entity_skipped = {SERIES_ID: {1.0, 12.5}, OTHER_ID: set()}

    content = json.loads(entity_db.to_json())
    loaded = EntityDB.from_json(entity_db.root_path, entity_db.to_json())

    assert content["entity_skipped"] == {SERIES_ID: [1.0, 12.5]}
    assert loaded.entity_skipped == {SERIES_ID: {1.0, 12.5}}
    assert not loaded.needs_skip_seed


def test_a_new_catalog_needs_no_seed(tmp_path):
    assert not EntityDB(str(tmp_path)).needs_skip_seed


# ---- Chapter states and the skip editor ----


def test_chapter_states(entity_db, storage):
    make_series(storage, SERIES_ID, ["Some Series - Chapter 001.cbz"])
    entity_db.chapters.database[SERIES_ID] = [chapter("3"), chapter("1"), chapter("2.5")]
    entity_db.entity_skipped[SERIES_ID] = {2.5}

    assert entity_db.chapter_states(SERIES_ID, str(storage)) == [
        {"number": 1.0, "chapter_number": "1", "state": "on_disk"},
        {"number": 2.5, "chapter_number": "2.5", "state": "skipped"},
        {"number": 3.0, "chapter_number": "3", "state": "missing"},
    ]


def test_chapter_states_on_disk_wins_over_skipped(entity_db, storage):
    make_series(storage, SERIES_ID, ["Some Series - Chapter 001.cbz"])
    entity_db.chapters.database[SERIES_ID] = [chapter("1")]
    entity_db.entity_skipped[SERIES_ID] = {1.0}
    assert entity_db.chapter_states(SERIES_ID, str(storage))[0]["state"] == "on_disk"


def test_set_skipped_chapters_sets_listed_numbers_and_keeps_unlisted_ones(entity_db):
    entity_db.chapters.database[SERIES_ID] = [chapter("1"), chapter("2"), chapter("3")]
    entity_db.entity_skipped[SERIES_ID] = {1.0, 99.0}

    entity_db.set_skipped_chapters(SERIES_ID, [2, 3.0, 42])

    assert entity_db.entity_skipped[SERIES_ID] == {2.0, 3.0, 99.0}
    entity_db.save.assert_called_once()


def test_set_skipped_chapters_to_none_removes_the_series(entity_db):
    entity_db.chapters.database[SERIES_ID] = [chapter("1")]
    entity_db.entity_skipped[SERIES_ID] = {1.0}

    entity_db.set_skipped_chapters(SERIES_ID, [])

    assert SERIES_ID not in entity_db.entity_skipped


def test_set_skipped_chapters_refuses_before_the_seed(entity_db):
    entity_db.needs_skip_seed = True
    with pytest.raises(OSError, match="not set up yet"):
        entity_db.set_skipped_chapters(SERIES_ID, [1.0])
    entity_db.save.assert_not_called()


def test_skip_chapters_not_on_disk(entity_db, storage):
    make_series(storage, SERIES_ID, ["Some Series - Chapter 002.cbz"])
    entity_db.chapters.database[SERIES_ID] = [chapter("1"), chapter("2"), chapter("3")]

    entity_db.skip_chapters_not_on_disk(SERIES_ID, str(storage))

    assert entity_db.entity_skipped == {SERIES_ID: {1.0, 3.0}}


# ---- The chapter list is replaced on fetch ----


def test_fetched_chapter_list_replaces_the_stored_one():
    chapters = ChapterEntityDB()
    chapters.database[SERIES_ID] = [chapter("1", "old-1"), chapter("2", "old-2")]

    with mock.patch.object(ChapterEntity, "from_server_url", return_value=[chapter("2", "new-2"), chapter("3")]):
        chapters.update(SERIES_ID)

    assert [c.entity_id for c in chapters[SERIES_ID]] == ["new-2", "id-3"]


def test_empty_fetch_keeps_the_stored_chapter_list():
    chapters = ChapterEntityDB()
    stored = [chapter("1")]
    chapters.database[SERIES_ID] = stored

    with mock.patch.object(ChapterEntity, "from_server_url", return_value=[]):
        chapters.update(SERIES_ID)

    assert chapters[SERIES_ID] == stored


def test_empty_fetch_for_a_new_series_stores_an_empty_list():
    chapters = ChapterEntityDB()
    with mock.patch.object(ChapterEntity, "from_server_url", return_value=[]):
        chapters.update(SERIES_ID)
    assert chapters[SERIES_ID] == []
