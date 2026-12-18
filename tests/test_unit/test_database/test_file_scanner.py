from unittest import mock
from unittest.mock import patch

import pytest

from cbz_tagger.database.entity_db import MonitoredSeries
from cbz_tagger.database.file_scanner import FileScanner


@pytest.fixture
def scanner(mock_entity_db):
    obj = FileScanner("/config_path/", "/storage_path")
    obj.entity_database = mock_entity_db
    return obj


def test_run_without_monitored_entities(scanner):
    scanner.entity_database.refresh = mock.MagicMock()
    scanner.entity_database.monitored = {}
    with patch("cbz_tagger.database.entity_db.EntityDB.load", return_value=scanner.entity_database) as mock_load:
        scanner.run()

    mock_load.assert_called_once()
    scanner.entity_database.refresh.assert_not_called()


def test_run_with_monitored_entities(scanner):
    scanner.entity_database.refresh = mock.MagicMock()
    scanner.entity_database.monitored = {"series-id": MonitoredSeries()}
    with patch("cbz_tagger.database.entity_db.EntityDB.load", return_value=scanner.entity_database) as mock_load:
        scanner.run()

    mock_load.assert_called_once()
    scanner.entity_database.refresh.assert_called_once_with(scanner.storage_path)


def test_to_state_reads_folder_titles_from_storage(scanner):
    scanner.entity_database.to_state = mock.MagicMock(return_value=[])
    assert scanner.to_state() == []
    scanner.entity_database.to_state.assert_called_once_with("/storage_path")
