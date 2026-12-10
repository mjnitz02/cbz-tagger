import pytest

from cbz_tagger.common import library

SERIES_ID = "9478665e-412b-4e08-9844-5c07a732a71b"
OTHER_ID = "f8f3f045-01b5-4216-8f41-d947d8b448b0"


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Chi's Sweet Home", "Chis Sweet Home"),
        ("Frieren: Beyond Journey’s End", "Frieren Beyond Journeys End"),
        (
            "The Villainess' Butler Death Flag Destroyer at Your Service",
            "The Villainess Butler Death Flag Destroyer at Your Service",
        ),
        ("Assassin & Cinderella", "Assassin Cinderella"),
        ("Pokémon Adventures", "Pokemon Adventures"),
        ("Re:Zero - Starting Life in Another World", "Re Zero - Starting Life in Another World"),
        ("Hello, World", "Hello, World"),
        ("  ~Zekkou kara Hajimaru!~  ", "Zekkou kara Hajimaru"),
        ("SPY×FAMILY", "SPY FAMILY"),
        ("- Leading and trailing -", "Leading and trailing"),
    ],
)
def test_clean_title_keeps_only_safe_characters(title, expected):
    assert library.clean_title(title) == expected


def test_clean_title_cuts_long_titles_at_a_word():
    title = (
        "The Villainess Who Came to Marry Into the Frontier Noble's Household "
        "is an Exceptionally Capable Wife Isn't She"
    )
    actual = library.clean_title(title)
    assert actual == "The Villainess Who Came to Marry Into the Frontier Nobles Household is an"
    assert len(actual) <= library.MAX_TITLE_LENGTH


def test_clean_title_keeps_a_title_exactly_at_the_limit():
    title = "a" * 70 + " bcde"
    assert library.clean_title(title, max_length=75) == title


def test_clean_title_strips_separators_left_by_the_cut():
    assert library.clean_title("Series Title - Subtitle", max_length=14) == "Series Title"
    assert library.clean_title("One, Two, Three", max_length=9) == "One, Two"


def test_clean_title_hard_cuts_a_single_long_word():
    assert library.clean_title("x" * 100, max_length=75) == "x" * 75


def test_clean_title_falls_back_when_nothing_is_left():
    assert library.clean_title("呪術廻戦") == library.UNTITLED


def test_series_folder_name_round_trips():
    folder = library.series_folder_name("Chi's Sweet Home", SERIES_ID)
    assert folder == f"Chis Sweet Home {{mdx-{SERIES_ID}}}"
    assert library.series_id_from_folder(folder) == SERIES_ID
    assert library.series_title_from_folder(folder) == "Chis Sweet Home"


@pytest.mark.parametrize(
    "folder",
    [
        "Chis Sweet Home",
        f"Chis Sweet Home {{mdx-{SERIES_ID}}} copy",
        f"Chis Sweet Home {{tmdb-{SERIES_ID}}}",
        "Chis Sweet Home {mdx-not-a-uuid}",
    ],
)
def test_series_id_from_folder_needs_a_trailing_tag(folder):
    assert library.series_id_from_folder(folder) is None


def test_find_series_folder_matches_by_tag_not_title(tmp_path):
    (tmp_path / f"Retitled By Hand {{mdx-{SERIES_ID}}}").mkdir()
    (tmp_path / f"Other Series {{mdx-{OTHER_ID}}}").mkdir()
    (tmp_path / "Chis Sweet Home").mkdir()
    assert library.find_series_folder(str(tmp_path), SERIES_ID) == f"Retitled By Hand {{mdx-{SERIES_ID}}}"


def test_find_series_folder_ignores_files(tmp_path):
    (tmp_path / f"Not A Folder {{mdx-{SERIES_ID}}}").write_text("")
    assert library.find_series_folder(str(tmp_path), SERIES_ID) is None


def test_find_series_folder_returns_none_without_storage(tmp_path):
    assert library.find_series_folder(str(tmp_path / "missing"), SERIES_ID) is None


def test_find_series_folder_refuses_two_folders_for_one_series(tmp_path):
    (tmp_path / f"First {{mdx-{SERIES_ID}}}").mkdir()
    (tmp_path / f"Second {{mdx-{SERIES_ID}}}").mkdir()
    with pytest.raises(ValueError, match="more than one folder"):
        library.find_series_folder(str(tmp_path), SERIES_ID)


def test_series_folder_keeps_an_existing_folder(tmp_path):
    (tmp_path / f"Retitled By Hand {{mdx-{SERIES_ID}}}").mkdir()
    assert (
        library.series_folder(str(tmp_path), SERIES_ID, "Chi's Sweet Home") == f"Retitled By Hand {{mdx-{SERIES_ID}}}"
    )


def test_series_folder_names_a_new_folder_from_the_title(tmp_path):
    assert library.series_folder(str(tmp_path), SERIES_ID, "Chi's Sweet Home") == f"Chis Sweet Home {{mdx-{SERIES_ID}}}"
