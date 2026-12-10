import json
import os
from unittest import mock

SERIES_FOLDER = "Yo Kai Sangokushi Bag of Wisdom {mdx-f2def508-4407-471c-bf2c-86bea3e4e592}"


@mock.patch("cbz_tagger.entities.chapter_entity.ChapterEntity.download_file")
def test_download_cbz_files_with_only_new_chapters(mock_download_file, integration_scanner, manga_name, manga_id):
    """This test will add a new entry that skips every chapter listed today. It will then attempt a refresh
    to verify that no files are downloaded or attempted to be downloaded during the refresh."""

    def capture_download_file(url, path):
        _ = url, path
        assert True

    mock_download_file.side_effect = capture_download_file

    # Assert we can add a "tracked" entity to the database that only downloads new chapters
    integration_scanner.entity_database.add_entity(
        manga_name, manga_id, track=True, only_new_chapters=True, storage_path=integration_scanner.storage_path
    )
    assert len(integration_scanner.entity_database.entity_skipped[manga_id]) == 3
    assert integration_scanner.entity_database.entity_map == {
        "Yo Kai Sangokushi Bag of Wisdom": "f2def508-4407-471c-bf2c-86bea3e4e592"
    }
    assert integration_scanner.entity_database.entity_tracked == {"f2def508-4407-471c-bf2c-86bea3e4e592"}
    assert integration_scanner.entity_database.get_missing_chapters(integration_scanner.storage_path) == []

    # Mock download chapter to check it isn't doing anything
    integration_scanner.entity_database.download_chapter = mock.MagicMock()

    # Refresh the database to run all downloads, nothing should be downloaded
    integration_scanner.entity_database.refresh(integration_scanner.storage_path)
    integration_scanner.entity_database.download_chapter.assert_not_called()
    assert len(os.listdir(os.path.join(integration_scanner.config_path, "images"))) == 1


@mock.patch("cbz_tagger.entities.chapter_entity.ChapterEntity.download_file")
def test_download_cbz_files_with_all_chapters(mock_download_file, integration_scanner, manga_name, manga_id):
    """This test will add a new entry that downloads every chapter. It will then attempt a refresh
    to verify that each chapter is acquired, cleaned, and processed into the correct filename. The
    actual retrieval of any real files is mocked, so no files are actually downloaded."""

    def capture_download_file(url, path):
        _ = url, path
        assert True

    mock_download_file.side_effect = capture_download_file

    # Assert we can add a "tracked" entity to the database, which creates its series folder
    integration_scanner.entity_database.add_entity(
        manga_name, manga_id, track=True, storage_path=integration_scanner.storage_path
    )
    assert integration_scanner.entity_database.entity_skipped == {}
    assert os.listdir(integration_scanner.storage_path) == [SERIES_FOLDER]
    assert integration_scanner.entity_database.entity_map == {
        "Yo Kai Sangokushi Bag of Wisdom": "f2def508-4407-471c-bf2c-86bea3e4e592"
    }
    assert integration_scanner.entity_database.entity_tracked == {"f2def508-4407-471c-bf2c-86bea3e4e592"}
    missing_chapters = len(integration_scanner.entity_database.get_missing_chapters(integration_scanner.storage_path))
    assert missing_chapters == 3

    # Mock download chapter so we don't actually download files
    integration_scanner.entity_database.chapters.download = mock.MagicMock()

    # Refresh the database to run all downloads, nothing should be downloaded since the actual request
    # to the server is mocked above. We will run everything else though against real APIs.
    integration_scanner.entity_database.refresh(integration_scanner.storage_path)
    assert len(os.listdir(os.path.join(integration_scanner.config_path, "images"))) == 1
    assert len(integration_scanner.entity_database.get_missing_chapters(integration_scanner.storage_path)) == 0
    storage_results = [
        os.path.relpath(str(os.path.join(root, name)), integration_scanner.storage_path)
        for root, dirs, files in os.walk(integration_scanner.storage_path)
        for name in files
    ]
    assert len(storage_results) == missing_chapters + 1  # +1 for the series.json file
    # Verify the series.json file is correct
    with open(
        os.path.join(integration_scanner.storage_path, SERIES_FOLDER, "series.json"),
        encoding="utf-8",
    ) as json_file:
        result = json.load(json_file)
    assert result["version"] == "1.0.2"
    assert result["metadata"]["type"] == "comicSeries"
    assert result["metadata"]["status"] == "Continuing"

    # Test tracking removal
    integration_scanner.entity_database.remove_entity_id_from_tracking(manga_id)
    assert integration_scanner.entity_database.entity_tracked == set()

    # Test full deletion
    assert len(integration_scanner.entity_database.authors) >= 1
    assert len(integration_scanner.entity_database.chapters) >= 1
    assert len(integration_scanner.entity_database.covers) >= 1
    assert len(integration_scanner.entity_database.metadata) >= 1
    assert len(integration_scanner.entity_database.volumes) >= 1
    integration_scanner.entity_database.delete_entity_id(manga_id, "Yo Kai Sangokushi Bag of Wisdom")
    assert len(integration_scanner.entity_database.authors) >= 1
    assert len(integration_scanner.entity_database.chapters) == 0
    assert len(integration_scanner.entity_database.covers) == 0
    assert len(integration_scanner.entity_database.metadata) == 0
    assert len(integration_scanner.entity_database.volumes) == 0
