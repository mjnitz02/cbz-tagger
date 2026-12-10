from unittest import mock
from unittest.mock import patch

import pytest

from cbz_tagger.database.file_scanner import FileScanner


@pytest.fixture
def scanner(mock_entity_db):
    obj = FileScanner("/config_path/", "/storage_path")
    obj.entity_database = mock_entity_db
    return obj


def test_run_without_tracked_entities(scanner):
    scanner.entity_database.refresh = mock.MagicMock()
    with patch("cbz_tagger.database.entity_db.EntityDB.load", return_value=scanner.entity_database) as mock_load:
        scanner.run()

    mock_load.assert_called_once()
    scanner.entity_database.refresh.assert_not_called()


def test_run_with_tracked_entities(scanner):
    scanner.entity_database.refresh = mock.MagicMock()
    scanner.entity_database.entity_tracked.add("series name")
    with patch("cbz_tagger.database.entity_db.EntityDB.load", return_value=scanner.entity_database) as mock_load:
        scanner.run()

    mock_load.assert_called_once()
    scanner.entity_database.refresh.assert_called_once_with(scanner.storage_path)


def test_every_load_seeds_skipped_chapters_against_storage(scanner):
    with patch("cbz_tagger.database.entity_db.EntityDB.load", return_value=scanner.entity_database):
        scanner.entity_database.seed_skipped = mock.MagicMock()
        scanner.reload_scanner()

    scanner.entity_database.seed_skipped.assert_called_once_with("/storage_path")
