import os
from io import BytesIO

import pytest
from PIL import Image

from cbz_tagger.entities.chapter_entity import ChapterEntity


def check_entity_download_links(entity, entity_link_count):
    check_url = entity.get_chapter_url()
    download_links = entity.parse_chapter_download_links(check_url)
    assert len(download_links) == entity_link_count
    response = entity.request_with_retry(download_links[0], headers=entity.image_headers())
    assert response.status_code == 200
    in_memory_image = Image.open(BytesIO(response.content))
    assert in_memory_image.format in ["JPEG", "PNG", "WEBP"]


# These are random selections of cancelled free web comics for testing the API connections
@pytest.mark.parametrize(
    "test_key,entity_id,plugin_type,plugin_id,entity_count,first_entity_count,second_entity_count",
    [
        ("MDX", "f2def508-4407-471c-bf2c-86bea3e4e592", "mdx", "", 14, 4, 1),
        ("WBC", "example_manga", "wbc", "01J76XY9B20J1KHJ1FWVZ8N1PK", 5, 21, 20),
        # ("MFI", "example_manga", "mfi", "ywy40", 3, 10, 5),  # Currently disabled due to flaky API responses
    ],
)
def test_chapter_plugins_api_connection_test(
    test_key, entity_id, plugin_type, plugin_id, entity_count, first_entity_count, second_entity_count
):
    """This is a smoke test to make sure that chapter plugins can connect to their respective APIs"""
    skip_keys = [key.strip() for key in os.getenv("CBZ_TAGGER_SKIP_INTEGRATION_TESTS", "").split(",")]
    if test_key in skip_keys:
        pytest.skip(f"Skipping integration test for {test_key}")

    # Check that some entities can be retrieved and don't flake
    chapter_entities = ChapterEntity.from_server_url(
        {"ids[]": [entity_id]}, plugin_type=plugin_type, plugin_id=plugin_id
    )
    assert len(chapter_entities) == entity_count

    # Check the first entity has content
    check_entity_download_links(chapter_entities[0], first_entity_count)

    # Check the last entity has content
    check_entity_download_links(chapter_entities[-1], second_entity_count)
