"""
What the provider returns to Plex for saved fanedit.org pages, one expected
result per listing page. The pages are in tests/fixtures/fanedit_org_pages.zip,
each named for what it tests, and are extracted to a temporary directory for
the run. To change one, unzip the archive, edit, and zip the files again (flat,
without folders).
"""
from pathlib import Path
from urllib.parse import urljoin
from zipfile import ZipFile

import httpx
import pytest
import respx
from lxml import html as lxml_html

from app import create_app
from app.client.source.movie.fanedit_org import FaneditOrg
from app.helper.config import TestConfig
from app.helper.constants import URL_PREFIX_MATCHES, URL_PREFIX_METADATA

ARCHIVE = Path(__file__).parent / "fixtures" / "fanedit_org_pages.zip"
IMAGES = "https://ifdbphoto.tor1.cdn.digitaloceanspaces.com/original/"


def _rating(value: float, rating_type: str) -> dict:
    return {"value": value, "type": rating_type, "image": "themoviedb://image.rating"}


@pytest.fixture(scope="module")
def pages_dir(tmp_path_factory) -> Path:
    target = tmp_path_factory.mktemp("fanedit_org_pages")
    with ZipFile(ARCHIVE) as archive:
        archive.extractall(target)
    return target


# Every field expected in the response, apart from the ids and the summary.
# A field left out here must be absent from the response.
PAGES = {
    "approved-gallery-and-both-ratings": {
        "metadata": {
            "title": "In A Kingdom by the Sea",
            "originalTitle": "Play Misty for Me",
            "originallyAvailableAt": "2024-09-01",
            "year": 2024,
            "duration": 64 * 60_000,
            "Director": [{"tag": "INIGHTMARES", "role": "Fan Editor"}],
            "Genre": [{"tag": "Horror"}, {"tag": "Thriller"}, {"tag": "FanFix"}],
            "Guid": [{"id": "imdb://tt0067588"}],
            "Rating": [_rating(10.0, "critic"), _rating(9.4, "audience")],
        },
        "images": [
            "8d/9d/cb/ifdb-cover-96-1725935740.png",
            "f8/30/f7/ifdb-cover-31-1729305642.png",
        ],
        "details": [
            "Fanedit Type: FanFix",
            "Original Release Date: 1971",
            "Original Running Time: 102 minutes",
            "Time Cut: 42 minutes",
            "Time Added: 4 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "Dave, a local DJ",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Other Sources:", "Special Thanks:"],
    },
    "approved-trusted-rating-without-count": {
        "metadata": {
            "title": "Jackie Brown - The Exploitation Cut",
            "originalTitle": "Jackie Brown",
            "originallyAvailableAt": "2025-02-01",
            "year": 2025,
            "duration": 107 * 60_000,
            "Director": [{"tag": "Daedal", "role": "Fan Editor"}],
            "Genre": [{"tag": "Drama"}, {"tag": "Thriller"}, {"tag": "FanFix"}],
            "Guid": [{"id": "imdb://tt0119396"}],
            "Rating": [_rating(10.0, "critic"), _rating(10.0, "audience")],
        },
        "images": ["df/3f/26/Jackie-Brown-TEC-Poster-44-1739687014.png"],
        "details": [
            "Fanedit Type: FanFix",
            "Original Release Date: 1997",
            "Original Running Time: 154 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "In this edit inspired by exploitation movies",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Other Sources:", "Special Thanks:"],
    },
    # An Unapproved Fanedit listing: different field classes, plain-text
    # values, no IMDb link and no reviews.
    "unapproved-gallery-plain-text-fields": {
        "metadata": {
            "title": "The Evil Dead: HD Theatrical Reconstruction",
            "originalTitle": "The Evil Dead",
            "originallyAvailableAt": "2026-07-01",
            "year": 2026,
            "duration": 85 * 60_000,
            "Director": [{"tag": "MovieMason", "role": "Fan Editor"}],
            "Genre": [{"tag": "Horror"}, {"tag": "Special Project"}],
        },
        "images": [
            "22/0b/49/The-Evil-Dead-HD-Theatrical-Reconstruction-V2-Poster-TWEAKED-58-1793422872.png",
            "af/97/ac/The-Evil-Dead-HD-Reconstruction-Poster-7-1783793465.jpg",
            "a5/0e/a4/The-Evil-Dead-HD-Theatrical-Reconstruction-V2-Poster-TWEAKED-2-96-1793422842.png",
            "a5/0c/79/The-Evil-Dead-HD-Theatrical-Reconstruction-V2-Poster-TWEAKED-3-49-1793423040.jpg",
        ],
        "details": [
            "Fanedit Type: Special Project",
            "Original Release Date: 1981",
            "Original Running Time: 85 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "Funnily enough, this edit",
        "sections": ["Editing Details:", "Cuts & Additions:", "Other Sources:", "Special Thanks:"],
    },
    "approved-no-ratings": {
        "metadata": {
            "title": "The Hateful Eight: The Eyepainter Fanedit",
            "originalTitle": "The Hateful Eight",
            "originallyAvailableAt": "2025-03-01",
            "year": 2025,
            "duration": 179 * 60_000,
            "Director": [{"tag": "Eyepainter", "role": "Fan Editor"}],
            "Genre": [
                {"tag": "Action"},
                {"tag": "Comedy"},
                {"tag": "Thriller"},
                {"tag": "Western"},
                {"tag": "FanFix"},
            ],
            "Guid": [{"id": "imdb://tt3460252"}],
        },
        "images": ["47/7f/a9/Hateful-Eight-Coverart-25-1742633521.png"],
        "details": [
            "Fanedit Type: FanFix",
            "Original Release Date: 2015",
            "Original Running Time: 168 minutes",
            "Time Cut: 10 minutes",
            "Time Added: 21 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "A bounty hunter named John Ruth",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Other Sources:"],
    },
    # Gallery images wrapped in extra links, and the separate Coverart field.
    "approved-coverart-field": {
        "metadata": {
            "title": "Heavy Star Wars: Episode IX",
            "originalTitle": "Star Wars: Episode IX - The Rise of Skywalker",
            "originallyAvailableAt": "2023-01-01",
            "year": 2023,
            "duration": 114 * 60_000,
            "Director": [{"tag": "mredthefed", "role": "Fan Editor"}],
            "Genre": [{"tag": "Action"}, {"tag": "Adventure"}, {"tag": "Fantasy"}, {"tag": "Science Fiction"}, {"tag": "FanMix"}],
            "Guid": [{"id": "imdb://tt2527338"}],
            "Rating": [_rating(9.3, "audience")],
        },
        "images": [
            "c6/d7/7b/heavysw9-front-30-1673777511.jpg",
            "9d/56/1c/heavysw9-disc-51-1717538568.jpg",
            "c6/bf/19/heavysw9-coverart-54-1717538568.jpg",
            "https://images.fanedit.org/fanedits_coverart/mredthefed/heavySW9/heavysw9_3dview.jpg",
        ],
        "details": [
            "Fanedit Type: FanMix",
            "Franchise: Star Wars",
            "Original Release Date: 2019",
            "Original Running Time: 141 minutes",
            "Time Cut: 27 minutes",
            "Time Added: 0 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "Star Wars with a rocking soundtrack!",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Other Sources:", "Special Thanks:"],
    },
    # The title has a double space in the page source.
    "approved-vimeo-trailer-spaced-title": {
        "metadata": {
            "title": "The Flash: GRODD LIVES!",
            "originalTitle": "The Flash (TV Show)",
            "originallyAvailableAt": "2026-11-01",
            "year": 2026,
            "duration": 67 * 60_000,
            "Director": [{"tag": "BionicBob", "role": "Fan Editor"}],
            "Genre": [{"tag": "Superhero"}, {"tag": "TV-to-Movie"}],
            "Guid": [{"id": "imdb://tt3107288"}],
            "Rating": [_rating(10.0, "audience")],
        },
        "images": [
            "cb/04/14/GRODD-LIVES-71-1793879512.jpg",
        ],
        "details": [
            "Fanedit Type: TV-to-Movie",
            "Franchise: DC Cinematic Universe",
            "Original Release Date: 2016",
            "Original Running Time: 126 minutes",
            "Time Cut: 61 minutes",
            "Time Added: 2 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "When Apes Attack!",
        "sections": ["Cuts and Additions:", "Intention:", "Special Thanks:"],
    },
    # The IMDb link is typed "Tt9208876".
    "approved-imdb-capitalised-tt": {
        "metadata": {
            "title": "Captain America: False Flag (The Falcon & The Winter Soldier: The Darz Edit)",
            "originalTitle": "The Falcon and the Winter Soldier",
            "originallyAvailableAt": "2026-06-01",
            "year": 2026,
            "duration": 151 * 60_000,
            "Director": [{"tag": "Darz", "role": "Fan Editor"}],
            "Genre": [{"tag": "Action"}, {"tag": "Adventure"}, {"tag": "Superhero"}, {"tag": "TV-to-Movie"}],
            "Guid": [{"id": "imdb://tt9208876"}],
            "Rating": [_rating(9.2, "audience")],
        },
        "images": [
            "79/8b/6f/Captain-America-False-Flag-Poster-V5-68-1795687325.jpg",
        ],
        "details": [
            "Fanedit Type: TV-to-Movie",
            "Franchise: Marvel Cinematic Universe",
            "Original Release Date: 2021",
            "Original Running Time: 330 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "Captain America: False Flag is a 2.5 hour",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Other Sources:", "Special Thanks:"],
    },
    # A Preservation listing with the banner-style header and no reviews.
    "preservation-banner-header": {
        "metadata": {
            "title": "Mothra: 1974 Festival Cut Remastered",
            "originalTitle": "Mothra",
            "originallyAvailableAt": "2026-09-01",
            "year": 2026,
            "duration": 62 * 60_000,
            "Director": [{"tag": "ParanoidAndroid", "role": "Fan Editor"}],
            "Genre": [{"tag": "Action"}, {"tag": "Adventure"}, {"tag": "Comedy"}, {"tag": "Science Fiction"}, {"tag": "Movie and Television Preservations"}],
            "Guid": [{"id": "imdb://tt0055198"}],
        },
        "images": [
            "c8/0d/d1/M-1974FCR-23-1789896718.jpg",
        ],
        "details": [
            "Fanedit Type: Movie and Television Preservations",
            "Original Release Date: 1974",
            "Original Running Time: 62 minutes",
            "Time Cut: 0 minutes",
            "Time Added: 0 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "A proper HQ presentation",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Additional Notes:", "Other Sources:", "Special Thanks:"],
    },
    # The IMDb link has no "tt".
    "approved-imdb-without-tt": {
        "metadata": {
            "title": "Something Wicked This Way Comes - Rescored",
            "originalTitle": "Something Wicked This Way Comes",
            "originallyAvailableAt": "2026-10-01",
            "year": 2026,
            "duration": 95 * 60_000,
            "Director": [{"tag": "TriggeredPuppy", "role": "Fan Editor"}],
            "Genre": [{"tag": "Horror"}, {"tag": "Movie and Television Preservations"}],
            "Guid": [{"id": "imdb://tt0086336"}],
            "Rating": [_rating(9.8, "audience")],
        },
        "images": [
            "21/a2/b0/Something-Wicked-This-Way-Comes-Rescored-poster-81-1792778644.png",
        ],
        "details": [
            "Fanedit Type: Movie and Television Preservations",
            "Original Release Date: 1983",
            "Original Running Time: 95 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "This is a really great movie",
        "sections": ["Editing Details:", "Cuts and Additions:", "Intention:", "Additional Notes:", "Other Sources:"],
    },
    # Unapproved listings that spell the type "Fanfix".
    "unapproved-fanfix-spelling-and-trailer": {
        "metadata": {
            "title": "Halloween 666: The Curse of Thorn",
            "originalTitle": "Halloween: The Curse of Michael Myers",
            "originallyAvailableAt": "2026-11-01",
            "year": 2026,
            "duration": 97 * 60_000,
            "Director": [{"tag": "LeviEdits", "role": "Fan Editor"}],
            "Genre": [{"tag": "Horror"}, {"tag": "FanFix"}],
        },
        "images": ["bc/97/ae/Halloween-666-The-Curse-of-Thorn-27-1794061253.png"],
        "details": [
            "Fanedit Type: Fanfix",
            "Original Release Date: 1995",
            "Original Running Time: 87 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "For this edit i wanted",
        "sections": ["Editing Details:", "Cuts & Additions:", "Other Sources:"],
    },
    # Two original titles typed as one, and a release date that is only a year.
    "unapproved-year-only-release-date": {
        "metadata": {
            "title": "The Matrix REdeZIONized",
            "originalTitle": "The Matrix Reloaded / The Matrix Revolutions",
            "originallyAvailableAt": "2022-01-01",
            "year": 2022,
            "duration": 167 * 60_000,
            "Director": [{"tag": "noEmbryo", "role": "Fan Editor"}],
            "Genre": [{"tag": "Action"}, {"tag": "Science Fiction"}, {"tag": "FanFix"}],
        },
        "images": ["19/eb/1a/TheMatrixREdeZIONizedOriginal1080pposter3000-39-1795422031.jpg"],
        "details": [
            "Fanedit Type: Fanfix",
            "Original Release Date: 2003",
            "Original Running Time: 267 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "[CBB] This combines",
        "sections": ["Editing Details:", "Cuts & Additions:", "Special Thanks:"],
    },
    # Both kinds of rating, and a malformed Amazon link beside the IMDb one.
    "preservation-pasted-youtube-link": {
        "metadata": {
            "title": "Ransom - Laserdisc Extended Edition - Fanedit Preservation and Restoration",
            "originalTitle": "Ransom",
            "originallyAvailableAt": "2024-12-01",
            "year": 2024,
            "duration": 140 * 60_000,
            "Director": [{"tag": "Fran Garcia", "role": "Fan Editor"}],
            "Genre": [{"tag": "Action"}, {"tag": "Drama"}, {"tag": "Thriller"}, {"tag": "Extended Edition"}],
            "Guid": [{"id": "imdb://tt0117438"}],
            "Rating": [_rating(9.8, "critic"), _rating(9.8, "audience")],
        },
        "images": ["09/6f/ed/Ransom-LD-Extended-Cut-88-1735160248.jpg"],
        "details": [
            "Fanedit Type: Extended Edition",
            "Original Release Date: 1996",
            "Original Running Time: 121 minutes",
            "Time Cut: 0 minutes",
            "Time Added: 19 minutes",
            "Release Information: Digital",
        ],
        "synopsis": "This a 28th Anniversary restoration",
        "sections": [
            "Editing Details:",
            "Cuts and Additions:",
            "Intention:",
            "Additional Notes:",
            "Other Sources:",
            "Special Thanks:",
        ],
    },
}


@pytest.mark.parametrize("case", PAGES)
def test_page_metadata(case, pages_dir):
    expected = PAGES[case]
    # The URL only has to be on the site; the page is mocked.
    url = f"https://fanedit.org/{case}/"
    rating_key = FaneditOrg._url_to_rating_key(url)
    page = (pages_dir / f"{case}.html").read_bytes()
    app = create_app(TestConfig)

    with respx.mock(assert_all_called=True) as mock:
        mock.get(url).mock(
            return_value=httpx.Response(200, content=page, headers={"Content-Type": "text/html; charset=UTF-8"})
        )
        resp = app.test_client().get(f"{URL_PREFIX_METADATA}/{rating_key}")

    assert resp.status_code == 200
    metadata = resp.get_json()["MediaContainer"]["Metadata"][0]

    assert metadata.pop("ratingKey") == rating_key
    assert metadata.pop("key") == f"{URL_PREFIX_METADATA}/{rating_key}"
    assert metadata.pop("guid") == f"{TestConfig.PROVIDER_IDENTIFIER}://movie/{rating_key}"
    assert metadata.pop("type") == "movie"

    # Image paths are under IMAGES unless given as a full URL.
    images = [urljoin(IMAGES, path) for path in expected["images"]]
    assert metadata.pop("thumb") == images[0]
    title = expected["metadata"]["title"]
    assert metadata.pop("Image") == [{"type": "coverPoster", "url": u, "alt": title} for u in images]

    summary = metadata.pop("summary")
    synopsis, rest = summary.split("\n\nDetails:\n")
    assert synopsis.startswith(expected["synopsis"])
    assert rest.split("\n\n")[0].split("\n") == expected["details"]
    lines = summary.split("\n")
    # Each longer field is its own section, once, and the synopsis isn't
    # repeated among them.
    assert [lines.count(label) for label in expected["sections"]] == [1] * len(expected["sections"])
    assert "Synopsis:" not in lines

    assert metadata == expected["metadata"]


@pytest.mark.parametrize(
    "case, trailer, label",
    [
        (
            "approved-vimeo-trailer-spaced-title",
            "https://player.vimeo.com/video/1242996737?title=0&byline=0&portrait=0",
            "Trailer",
        ),
        # The page's embed is ".../embed/https://youtu.be/<id>".
        ("preservation-pasted-youtube-link", "https://www.youtube.com/embed/MAuPFRu0k2g", "Trailer 1"),
    ],
)
def test_trailer_is_listed_in_extras(pages_dir, case, trailer, label):
    url = f"https://fanedit.org/{case}/"
    page = (pages_dir / f"{case}.html").read_bytes()
    app = create_app(TestConfig)

    with respx.mock(assert_all_called=True) as mock:
        mock.get(url).mock(return_value=httpx.Response(200, content=page))
        resp = app.test_client().get(f"{URL_PREFIX_METADATA}/{FaneditOrg._url_to_rating_key(url)}/extras")

    assert resp.get_json()["MediaContainer"]["Extras"] == [{"type": "extra", "url": trailer, "alt": label}]


def test_search_row_year_from_a_plain_text_unapproved_date():
    results = b"""<html><body><div id="jr-pagenav-ajax"><div>
    <div class="jrListingTitle"><a href="/an-edit/">An Edit</a></div>
    <div class="jrFaneditreleasedateunvetted"><div class="jrFieldValue">July 2026</div></div>
    </div></div></body></html>"""
    search_url = "https://fanedit.org/fanedit-search/search-results/"
    app = create_app(TestConfig)

    with respx.mock(assert_all_called=True) as mock:
        mock.get(search_url).mock(return_value=httpx.Response(200, content=results))
        resp = app.test_client().post(URL_PREFIX_MATCHES, json={"type": 1, "title": "An Edit"})

    assert resp.get_json()["MediaContainer"]["Metadata"][0]["year"] == 2026


def test_search_results_page_rows(pages_dir):
    root = lxml_html.fromstring((pages_dir / "search-rows-release-date-formats.html").read_bytes())
    rows = FaneditOrg(client=httpx.Client())._extract_structured(
        root, "https://fanedit.org/fanedit-search/search-results/"
    )

    # Release dates are "10-29-2024" or "October 2023".
    assert [(r["title"], r["year"]) for r in rows] == [
        ("Halloween: The '81 Broadcast", 2024),
        ("Dark Knight: IMAX 1.43:1 Restoration, The", 2023),
        ("Clue: Theatrical Edition(s)", 2023),
    ]
    assert rows[0]["url"] == "https://fanedit.org/halloween-the-81-broadcast/"
    assert rows[0]["thumb"] == (
        "https://ifdbphoto.tor1.cdn.digitaloceanspaces.com/thumbnail/200x283s/"
        "ef/47/5f/Halloween-Broadcast-Poster-small1-41-1730304031.jpg"
    )


@pytest.mark.parametrize(
    "text, minutes",
    [("0 minutes", None), ("94 minutes minutes", 94), ("118 and 103 minutes", 118)],
)
def test_runtime_text(text, minutes):
    assert FaneditOrg._parse_minutes(text) == minutes


@pytest.mark.parametrize(
    "filed, title, sort_title",
    [
        ("Gamechangers, The", "The Gamechangers", "Gamechangers"),
        (
            "Dark Knight: IMAX 1.43:1 Restoration, The",
            "The Dark Knight: IMAX 1.43:1 Restoration",
            "Dark Knight: IMAX 1.43:1 Restoration",
        ),
        (
            "Tenant, The (Special Edition Blu-ray)",
            "The Tenant (Special Edition Blu-ray)",
            "Tenant (Special Edition Blu-ray)",
        ),
        # Left alone, with no sort title.
        ("The Evil Dead", "The Evil Dead", None),
        ("The Good, The Bad and The Ugly", "The Good, The Bad and The Ugly", None),
    ],
)
def test_title_with_a_trailing_article(filed, title, sort_title):
    url = "https://fanedit.org/an-edit/"
    page = f"""<html><body><div id="primary"><div>
    <h1><span itemprop="headline">{filed}</span></h1>
    <div class="jrOriginalmovietitle jrFieldRow"><div class="jrFieldValue">{filed}</div></div>
    </div></div></body></html>""".encode()
    app = create_app(TestConfig)

    with respx.mock(assert_all_called=True) as mock:
        mock.get(url).mock(return_value=httpx.Response(200, content=page))
        resp = app.test_client().get(f"{URL_PREFIX_METADATA}/{FaneditOrg._url_to_rating_key(url)}")

    metadata = resp.get_json()["MediaContainer"]["Metadata"][0]
    assert metadata["title"] == title
    assert metadata["originalTitle"] == title
    assert metadata.get("titleSort") == sort_title


def test_search_result_title_has_its_article_first(pages_dir):
    page = (pages_dir / "search-rows-release-date-formats.html").read_bytes()
    app = create_app(TestConfig)

    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://fanedit.org/fanedit-search/search-results/").mock(
            return_value=httpx.Response(200, content=page)
        )
        resp = app.test_client().post(
            URL_PREFIX_MATCHES, json={"type": 1, "title": "The Dark Knight: IMAX 1.43:1 Restoration"}
        )

    [result] = resp.get_json()["MediaContainer"]["Metadata"]
    assert result["title"] == "The Dark Knight: IMAX 1.43:1 Restoration"


def test_single_match_redirect_returns_the_whole_listing(pages_dir):
    """fanedit.org answers a search with one match by redirecting to its page,
    so the match result already has everything the metadata request gives."""
    url = "https://fanedit.org/unapproved-gallery-plain-text-fields/"
    page = (pages_dir / "unapproved-gallery-plain-text-fields.html").read_bytes()
    search_url = "https://fanedit.org/fanedit-search/search-results/"
    client = create_app(TestConfig).test_client()

    with respx.mock(assert_all_called=True) as mock:
        mock.get(search_url).mock(return_value=httpx.Response(302, headers={"Location": url}))
        detail = mock.get(url).mock(return_value=httpx.Response(200, content=page))
        match = client.post(URL_PREFIX_MATCHES, json={"type": 1, "title": "evil dead reconstruction", "manual": 1})
        metadata = client.get(f"{URL_PREFIX_METADATA}/{FaneditOrg._url_to_rating_key(url)}")

    [result] = match.get_json()["MediaContainer"]["Metadata"]
    assert result["Director"] == [{"tag": "MovieMason", "role": "Fan Editor"}]
    assert result.pop("score") > 0
    assert result == metadata.get_json()["MediaContainer"]["Metadata"][0]
    assert detail.call_count == 1


# A results list showing one unapproved listing: only a thumbnail and title.
_ONE_ROW = """<div class="jrRow"><div>
<div class="jrListingThumbnail"><img data-jr-src="https://images.example/thumbnail/200x283s/poster.png"></div>
<div class="jrListingTitle"><a href="/{case}/">{title}</a></div>
</div></div>"""
_SEARCH_URL = "https://fanedit.org/fanedit-search/search-results/"
_EVIL_DEAD = "unapproved-gallery-plain-text-fields"


def _results(*rows: tuple[str, str]) -> httpx.Response:
    body = "".join(_ONE_ROW.format(case=case, title=title) for case, title in rows)
    return httpx.Response(200, html=f'<html><body><div id="jr-pagenav-ajax">{body}</div></body></html>')


def _manual_match(client) -> list[dict]:
    resp = client.post(URL_PREFIX_MATCHES, json={"type": 1, "title": "evil dead reconstruction", "manual": 1})
    return resp.get_json()["MediaContainer"]["Metadata"]


def test_single_row_search_result_returns_the_whole_listing(pages_dir):
    url = f"https://fanedit.org/{_EVIL_DEAD}/"
    page = (pages_dir / f"{_EVIL_DEAD}.html").read_bytes()
    client = create_app(TestConfig).test_client()

    with respx.mock(assert_all_called=True) as mock:
        mock.get(_SEARCH_URL).mock(return_value=_results((_EVIL_DEAD, "The Evil Dead: HD Theatrical Reconstruction")))
        detail = mock.get(url).mock(return_value=httpx.Response(200, content=page))
        [result] = _manual_match(client)
        metadata = client.get(f"{URL_PREFIX_METADATA}/{FaneditOrg._url_to_rating_key(url)}")

    assert result["Director"] == [{"tag": "MovieMason", "role": "Fan Editor"}]
    assert result["year"] == 2026
    assert result.pop("score") > 0
    assert result == metadata.get_json()["MediaContainer"]["Metadata"][0]
    assert detail.call_count == 1


def test_single_row_result_is_kept_when_its_page_cannot_be_read():
    client = create_app(TestConfig).test_client()

    with respx.mock(assert_all_called=True) as mock:
        mock.get(_SEARCH_URL).mock(return_value=_results((_EVIL_DEAD, "The Evil Dead: HD Theatrical Reconstruction")))
        mock.get(f"https://fanedit.org/{_EVIL_DEAD}/").mock(return_value=httpx.Response(500))
        [result] = _manual_match(client)

    assert result["title"] == "The Evil Dead: HD Theatrical Reconstruction"
    assert "Director" not in result


def test_several_search_results_do_not_fetch_their_pages():
    client = create_app(TestConfig).test_client()

    with respx.mock(assert_all_called=False) as mock:
        search = mock.get(_SEARCH_URL).mock(
            return_value=_results(
                ("one", "Evil Dead Reconstruction"), ("two", "Evil Dead Reconstruction Redux")
            )
        )
        pages = mock.get(url__regex=r"https://fanedit\.org/(one|two)/").mock(return_value=httpx.Response(500))
        results = _manual_match(client)

    assert len(results) == 2
    assert search.call_count == 1
    assert pages.call_count == 0
