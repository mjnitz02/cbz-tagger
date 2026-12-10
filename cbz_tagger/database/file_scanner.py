import logging
from datetime import datetime

from cbz_tagger.database.entity_db import EntityDB

logger = logging.getLogger()


class FileScanner:
    def __init__(self, config_path, storage_path) -> None:
        self.config_path = config_path
        self.storage_path = storage_path
        self.entity_database = self.load()

    def load(self) -> EntityDB:
        entity_database = EntityDB.load(root_path=self.config_path)
        entity_database.seed_skipped(self.storage_path)
        return entity_database

    def reload_scanner(self):
        self.entity_database = self.load()

    def to_state(self):
        return self.entity_database.to_state()

    def run(self):
        logger.info("Refresh started. %s", datetime.now())
        # Reload the entity database at the start of a run to make sure it is up to date
        self.entity_database = self.load()

        # Refresh the database to check for manga updates and download new chapters
        if self.entity_database.has_tracked_entities:
            self.entity_database.refresh(self.storage_path)
