"""
Integration tests for movie source fanedit_org, using respx to mock
fanedit.org's HTML responses. IFDB only enables a movie source
(MOVIE_SOURCES=["fanedit_org"] - see TestConfig in app/helper/config.py), so
there's no show/tvmaze source to exercise here.
"""
import httpx
import pytest
import respx

from app import create_app
from app.client.source.movie.fanedit_org import FaneditOrg
from app.helper.config import TestConfig
from app.helper.constants import URL_PREFIX_MATCHES, URL_PREFIX_METADATA

SEARCH_URL = "https://fanedit.org/fanedit-search/search-results/"


def _client():
    app = create_app(TestConfig)
    app.testing = True
    return app.test_client()


SEARCH_RESULTS_HTML = """
<html><body>
<div id="jr-pagenav-ajax">
  <div>
    <div class="jrListingThumbnail"><img data-jr-src="/img/thumb1.jpg"></div>
    <div class="jrListingTitle"><a href="/star-wars-despecialized/">Star Wars: Despecialized Edition</a></div>
    <div class="jrFaneditreleasedate"><div class="jrFieldValue"><a>March 2020</a></div></div>
  </div>
</div>
</body></html>
"""

# No known results container, so only the fallback can find the entry. The
# other link has the same text but isn't a listing title.
FALLBACK_RESULTS_HTML = """
<html><body>
<a href="/forums/star-wars-despecialized/">Star Wars: Despecialized Edition</a>
<div class="renamed-results">
  <section><h3 class="jrListingTitle"><a href="/star-wars-despecialized/">Star Wars: Despecialized Edition</a></h3></section>
</div>
</body></html>
"""

DETAIL_PAGE_HTML = """
<html><body>
<div id="primary"><div>
<h1><span itemprop="headline">Star Wars: Despecialized Edition</span></h1>
<div class="jrOverallRatings">
  <div class="jrOverallEditor" title="Trusted Reviewer rating"><span class="jrRatingValue"><span>9.4</span> <span class="rating_count">(<span class="count">2</span>)</span></span></div>
  <div class="jrOverallUser" title="User rating"><span class="jrRatingValue"><span>8.8</span><span class="jrReviewCount"> (<span class="count">5</span>)</span></span></div>
</div>
<div class="jrListingMainImage"><a href="/img/full.jpg"><img src="data:image/gif;base64,R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==" data-jr-src="/img/thumb.jpg"></a></div>
<div class="jrCustomFields">
  <div class="jrFaneditorname"><div class="jrFieldValue"><ul><li>Harmy</li></ul></div></div>
  <div class="jrOriginalmovietitle"><div class="jrFieldValue"><ul><li>Star Wars</li></ul></div></div>
  <div class="jrGenre"><div class="jrFieldValue"><ul><li>Adventure</li><li>Science Fiction</li></ul></div></div>
  <div class="jrFanedittype jrFieldRow"><div class="jrFieldLabel">Fanedit Type:</div><div class="jrFieldValue"><a>Despecialized</a></div></div>
  <div class="jrFaneditreleasedate"><div class="jrFieldValue"><a>March 2020</a></div></div>
  <div class="jrFaneditrunningtimemin"><div class="jrFieldValue">121 minutes</div></div>
  <div class="jrAdditionallinks"><div class="jrFieldValue"><a href="https://www.imdb.com/title/tt0076759/"><img src="imdb.png"></a></div></div>
</div>
<div id="changes"><div class="jrCustomFields"><div class="jrFieldGroup changes">
  <div class="jrEditingdetails jrFieldRow"><div class="jrFieldLabel">Editing Details:</div><div class="jrFieldValue">Removed CGI Jabba scene<br />
Restored original Han-shoots-first edit</div></div>
  <div class="jrCutlist jrFieldRow"><div class="jrFieldLabel">Cuts and Additions:</div><div class="jrFieldValue">Trimmed the Special Edition inserts.<br />
<br />
Restored the theatrical color grade.</div></div>
</div></div></div>
<div id="photoTab"><div class="jrThumbGallery"><div class="jrMediaThumb">
  <a href="/img/coverart.jpg" class="fancybox" rel="gallery" title="coverart"><img src="/img/coverart-thumb.jpg"></a>
</div></div></div>
</div></div>
<div id="fanedit-info"><div class="jrBriefsynopsis jrFieldRow"><div class="jrFieldLabel">Synopsis:</div><div class="jrFieldValue">A cleaned-up fan restoration.</div></div></div>
</body></html>
"""

# base64url(https://fanedit.org/star-wars-despecialized/), padding stripped -
# what FaneditOrg._url_to_rating_key derives for DETAIL_URL below, and what
# get_entry() must be able to turn back into that same URL.
DETAIL_URL = "https://fanedit.org/star-wars-despecialized/"
RATING_KEY = "aHR0cHM6Ly9mYW5lZGl0Lm9yZy9zdGFyLXdhcnMtZGVzcGVjaWFsaXplZC8"


def test_movie_match_round_trip():
    with respx.mock(assert_all_called=True) as mock:
        mock.get(SEARCH_URL).mock(return_value=httpx.Response(200, html=SEARCH_RESULTS_HTML))

        resp = _client().post(
            URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars: Despecialized Edition"}
        )

    assert resp.status_code == 200
    metadata = resp.get_json()["MediaContainer"]["Metadata"]
    assert len(metadata) == 1
    assert metadata[0]["title"] == "Star Wars: Despecialized Edition"
    assert metadata[0]["type"] == "movie"
    assert metadata[0]["ratingKey"] == RATING_KEY
    assert metadata[0]["guid"] == f"{TestConfig.PROVIDER_IDENTIFIER}://movie/{RATING_KEY}"


def test_match_falls_back_to_listing_title_links():
    with respx.mock(assert_all_called=True) as mock:
        mock.get(SEARCH_URL).mock(return_value=httpx.Response(200, html=FALLBACK_RESULTS_HTML))

        resp = _client().post(
            URL_PREFIX_MATCHES,
            json={"type": 1, "title": "Star Wars: Despecialized Edition", "manual": 1},
        )

    assert resp.status_code == 200
    metadata = resp.get_json()["MediaContainer"]["Metadata"]
    assert [m["ratingKey"] for m in metadata] == [RATING_KEY]


def test_movie_full_metadata_round_trip():
    with respx.mock(assert_all_called=True) as mock:
        mock.get(DETAIL_URL).mock(return_value=httpx.Response(200, html=DETAIL_PAGE_HTML))

        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")

    assert resp.status_code == 200
    metadata = resp.get_json()["MediaContainer"]["Metadata"][0]
    assert metadata["title"] == "Star Wars: Despecialized Edition"
    assert metadata["Director"] == [{"tag": "Harmy", "role": "Fan Editor"}]
    assert metadata["originalTitle"] == "Star Wars"
    assert metadata["Genre"] == [{"tag": "Adventure"}, {"tag": "Science Fiction"}, {"tag": "Despecialized"}]
    assert metadata["duration"] == 121 * 60 * 1000
    assert metadata["Guid"] == [{"id": "imdb://tt0076759"}]
    assert metadata["Rating"] == [
        {"value": 9.4, "type": "critic", "image": "themoviedb://image.rating"},
        {"value": 8.8, "type": "audience", "image": "themoviedb://image.rating"},
    ]
    assert metadata["Image"] == [
        {"type": "coverPoster", "url": "/img/full.jpg", "alt": "Star Wars: Despecialized Edition"},
        {"type": "coverPoster", "url": "/img/coverart.jpg", "alt": "Star Wars: Despecialized Edition"},
    ]
    # "Changes from the original" has no dedicated Plex field - it's
    # carried via SourceMetadata.summary_extra and appended to the plain
    # synopsis by app/helper/mapper.py (see TestConfig.INCLUDE_EXTRA_IN_SUMMARY).
    # Each labeled field from the #changes tab becomes its own sub-item,
    # with a blank line between them for Plex summary readability.
    assert metadata["summary"] == (
        "A cleaned-up fan restoration.\n\n"
        "Details:\n"
        "Fanedit Type: Despecialized\n\n"
        "Changes:\n\n"
        "Editing Details:\n"
        "Removed CGI Jabba scene\n"
        "Restored original Han-shoots-first edit\n\n"
        "Cuts and Additions:\n"
        "Trimmed the Special Edition inserts.\n\n"
        "Restored the theatrical color grade."
    )


def _detail_summary(page: str) -> str:
    with respx.mock(assert_all_called=True) as mock:
        mock.get(DETAIL_URL).mock(return_value=httpx.Response(200, html=page))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 200
    return resp.get_json()["MediaContainer"]["Metadata"][0]["summary"]


def _row(field_class: str, label: str, value: str) -> str:
    return (
        f'<div class="{field_class} jrFieldRow"><div class="jrFieldLabel">{label}</div>'
        f'<div class="jrFieldValue">{value}</div></div>'
    )


def test_detail_fields_and_notes_are_added_to_summary():
    facts = (
        _row("jrFranchise", "Franchise:", "<ul><li><a>Star Wars</a></li></ul>")
        + _row("jrAward", "Awards:", "<ul><li>First</li><li>Second</li></ul>")
        + _row("jrSubtitles", "Subtitles:", "English")
        + _row("jrOriginalreleasedate", "Original Release Date:", "<a>1977</a>")
    )
    notes = (
        _row("jrBriefsynopsis", "Synopsis:", "First line.<br />Second <em>line</em>.")
        + _row("jrIntention", "Intention:", "Keep it theatrical.")
        + _row("jrOthersources", "Other Sources:", "Laserdisc<br />Blu-ray")
    )
    page = f"""<html><body><div id="primary"><div>
    <h1><span itemprop="headline">Star Wars: Despecialized Edition</span></h1>
    <div class="jrCustomFields">{facts}</div>
    <div id="fanedit-info">{notes}</div>
    </div></div></body></html>"""

    # Facts come out in a fixed order, not page order.
    assert _detail_summary(page) == (
        "First line.\nSecond line.\n\n"
        "Details:\n"
        "Franchise: Star Wars\n"
        "Awards: First, Second\n"
        "Original Release Date: 1977\n\n"
        "Intention:\nKeep it theatrical.\n\n"
        "Other Sources:\nLaserdisc\nBlu-ray"
    )


def test_show_type_request_is_400():
    """FanEdit.org has no show source enabled - a show-typed match request should
    be rejected rather than silently returning nothing."""
    resp = _client().post(URL_PREFIX_MATCHES, json={"type": 2, "title": "archer"})
    assert resp.status_code == 400


def test_no_results_returns_empty_metadata():
    with respx.mock(assert_all_called=True) as mock:
        mock.get(SEARCH_URL).mock(return_value=httpx.Response(200, html="<html><body></body></html>"))

        resp = _client().post(URL_PREFIX_MATCHES, json={"type": 1, "title": "Nonexistent Fanedit"})

    assert resp.status_code == 200
    assert resp.get_json()["MediaContainer"]["Metadata"] == []


# ----------------------------------------------------------------------
# Upstream failures
# ----------------------------------------------------------------------
def test_detail_page_outage_is_503_and_not_cached():
    client = _client()
    with respx.mock:
        respx.get(DETAIL_URL).mock(side_effect=httpx.ConnectError("down"))
        resp = client.get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 503

    # Site back up: the outage wasn't cached as "not found".
    with respx.mock:
        respx.get(DETAIL_URL).mock(return_value=httpx.Response(200, html=DETAIL_PAGE_HTML))
        resp = client.get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 200


def test_detail_page_server_error_is_503():
    with respx.mock:
        respx.get(DETAIL_URL).mock(return_value=httpx.Response(502))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 503


def test_detail_page_404_is_404():
    with respx.mock:
        respx.get(DETAIL_URL).mock(return_value=httpx.Response(404))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 404


def test_search_outage_is_503():
    with respx.mock:
        respx.get(SEARCH_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
        resp = _client().post(URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars Despecialized"})
    assert resp.status_code == 503


@pytest.mark.parametrize(
    "url, request_args",
    [
        (SEARCH_URL, ("post", URL_PREFIX_MATCHES, {"type": 1, "title": "Star Wars Despecialized"})),
        (DETAIL_URL, ("get", f"{URL_PREFIX_METADATA}/{RATING_KEY}", None)),
    ],
    ids=["search", "detail"],
)
def test_cloudflare_challenge_is_503_and_logged(caplog, url, request_args):
    method, path, body = request_args
    client = _client()
    challenge = httpx.Response(403, headers={"cf-mitigated": "challenge", "cf-ray": "abc123-PER"})
    with respx.mock:
        respx.get(url).mock(return_value=challenge)
        resp = client.open(path, method=method.upper(), json=body)
    assert resp.status_code == 503
    assert "Cloudflare challenge (HTTP 403, Ray ID abc123-PER)" in caplog.text


def test_plain_403_is_not_reported_as_a_challenge(caplog):
    with respx.mock:
        respx.get(SEARCH_URL).mock(return_value=httpx.Response(403))
        resp = _client().post(URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars Despecialized"})
    assert resp.status_code == 503
    assert "403 Forbidden" in caplog.text
    assert "Cloudflare" not in caplog.text


# ----------------------------------------------------------------------
# Only fanedit.org is ever requested
# ----------------------------------------------------------------------
OFF_SITE_URLS = [
    "https://example.com/star-wars-despecialized/",
    "https://fanedit.org.example.com/",
    "https://notfanedit.org/",
    "https://fanedit.org@example.com/",
    "https://user:pass@fanedit.org/",
    "https://example.com\\@fanedit.org/",
    "http://fanedit.org/star-wars-despecialized/",
    "https://fanedit.org:8443/",
    "http://127.0.0.1:32400/",
    "file:///etc/passwd",
    "//fanedit.org/",
    "/relative/path/",
    "https://[broken/",
]


@pytest.mark.parametrize("url", OFF_SITE_URLS)
def test_off_site_rating_key_is_404_and_not_requested(url):
    rating_key = FaneditOrg._url_to_rating_key(url)
    with respx.mock(assert_all_called=False) as mock:
        any_request = mock.route().mock(return_value=httpx.Response(200, html=DETAIL_PAGE_HTML))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{rating_key}")
    assert resp.status_code == 404
    assert any_request.call_count == 0


@pytest.mark.parametrize(
    "url, request_args",
    [
        (SEARCH_URL, ("post", URL_PREFIX_MATCHES, {"type": 1, "title": "Star Wars Despecialized"})),
        (DETAIL_URL, ("get", f"{URL_PREFIX_METADATA}/{RATING_KEY}", None)),
    ],
    ids=["search", "detail"],
)
def test_off_site_redirect_is_503_and_not_followed(caplog, url, request_args):
    method, path, body = request_args
    client = _client()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url).mock(return_value=httpx.Response(302, headers={"Location": "https://example.com/x/"}))
        elsewhere = mock.route(host="example.com").mock(return_value=httpx.Response(200, html=DETAIL_PAGE_HTML))
        resp = client.open(path, method=method.upper(), json=body)
    assert resp.status_code == 503
    assert elsewhere.call_count == 0
    assert "led outside the site" in caplog.text


@pytest.mark.parametrize(
    "location, target",
    [
        ("/moved/", "https://fanedit.org/moved/"),
        ("https://www.fanedit.org/moved/", "https://www.fanedit.org/moved/"),
    ],
    ids=["relative", "subdomain"],
)
def test_on_site_redirect_is_followed(location, target):
    with respx.mock(assert_all_called=True) as mock:
        mock.get(DETAIL_URL).mock(return_value=httpx.Response(301, headers={"Location": location}))
        moved = mock.get(target).mock(return_value=httpx.Response(200, html=DETAIL_PAGE_HTML))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 200
    assert moved.calls.last.request.headers["User-Agent"].startswith(f"{TestConfig.PROVIDER_USER_AGENT_NAME}/")


def test_redirect_loop_is_503():
    with respx.mock:
        respx.get(DETAIL_URL).mock(return_value=httpx.Response(302, headers={"Location": DETAIL_URL}))
        resp = _client().get(f"{URL_PREFIX_METADATA}/{RATING_KEY}")
    assert resp.status_code == 503


def test_off_site_search_results_are_dropped():
    html = SEARCH_RESULTS_HTML.replace(
        'href="/star-wars-despecialized/"', 'href="https://example.com/star-wars-despecialized/"'
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.get(SEARCH_URL).mock(return_value=httpx.Response(200, html=html))
        resp = _client().post(
            URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars: Despecialized Edition", "manual": 1}
        )
    assert resp.status_code == 200
    assert resp.get_json()["MediaContainer"]["Metadata"] == []


def test_auto_and_manual_match_share_one_upstream_search():
    client = _client()
    with respx.mock:
        route = respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, html=SEARCH_RESULTS_HTML))
        auto = client.post(URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars: Despecialized Edition"})
        manual = client.post(
            URL_PREFIX_MATCHES, json={"type": 1, "title": "Star Wars: Despecialized Edition", "manual": 1}
        )
    assert auto.status_code == manual.status_code == 200
    assert auto.get_json()["MediaContainer"]["size"] == 1
    assert manual.get_json()["MediaContainer"]["size"] == 1
    assert route.call_count == 1


def test_provider_advertises_movies_only():
    types = {t["type"] for t in _client().get("/").get_json()["MediaProvider"]["Types"]}
    assert types == {1}
