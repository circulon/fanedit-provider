"""
HTML scrape of fanedit.org pages for movie metadata.

This module owns both the scraping mechanics and the translation to
SourceMetadata:

  1. ``search()`` - scrapes fanedit.org's search results page for candidate
     entries: url, title, and whatever else is visible right there in the
     listing (poster thumbnail, release year) without needing a second
     request, pre-filtered by ``ignore_score`` before being translated -
     see app/service/search.py, which relies on that pre-filtering to avoid
     resolving every candidate's full metadata eagerly. A search with only
     one match is the exception: its page is read straight away.
  2. ``get_entry()`` - resolves a single candidate's full metadata by
     deriving the fanedit.org URL back out of the ratingKey (see
     ``_rating_key_to_url`` below) and scraping that entry's detail page
     directly.

Scraping is inherently more fragile than a JSON API would be. If
fanedit.org's markup or URL structure changes, only this module should
need updating.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import logging
import re
from typing import Any
from urllib.parse import urljoin

import httpx
from lxml import html as lxml_html

from app.client.base import ImageEntry, PersonEntry, RatingEntry, SourceMetadata, SourceUnavailableError
from app.client.clearance import build_clearance_transport
from app.helper.config_base import ConfigError
from app.schema.plex import MetadataType
from app.util.scoring import title_match_score
from app.util.text_utils import parse_flexible_date
from app.util.ttl_cache import TTLCache

logger = logging.getLogger(__name__)

# An IMDb title id, e.g. "tt0088763". Pulled out of the Additional Links
# field by regex rather than by parsing the href as a URL, since some
# entries' Amazon/IMDb links are malformed (duplicated/nested URLs) - the
# id itself is still intact wherever it appears. Some IMDb links were typed
# with "Tt", or without the "tt" at all: the first pattern takes the number from
# any IMDb title URL, the second finds an id elsewhere.
_IMDB_ID_RES = (
    re.compile(r"imdb\.com/title/(?:tt)?(\d{7,9})", re.IGNORECASE),
    re.compile(r"tt(\d{7,9})"),
)

# A YouTube embed given a whole video link where only the id belongs, e.g.
# ".../embed/https://youtu.be/<id>", which won't play.
_NESTED_YOUTUBE_RE = re.compile(
    r"youtube\.com/embed/https?://(?:www\.)?(?:youtu\.be/|youtube\.com/watch\?v=)([\w-]+)"
)

# A title filed with its article at the end: "Tenant, The" or, with more after
# it, "Tenant, The (Special Edition)".
_TRAILING_ARTICLE_RE = re.compile(r"^(?P<name>.+?), The(?P<rest>$|\s*[(\[:].*|\s+-\s.*)")

# The first run of digits in a runtime string, e.g. "102 minutes" -> 102.
_MINUTES_RE = re.compile(r"\d+")

# How long a detail page fetched during a search is kept for get_entry().
_DETAIL_REUSE_SECONDS = 60

# Services that can solve a challenge (CHALLENGE_SOLVER).
_SOLVERS = ("flaresolverr", "byparr")

# Each field's jReviews classes: an approved listing's first, then the
# different one an Unapproved Fanedit listing uses for the same field.
_FANEDITOR_CLASSES = ("jrFaneditorname", "jrFaneditornameunvetted")
_ORIGINAL_TITLE_CLASSES = ("jrOriginalmovietitle", "jrOriginalmovieshowunvetted")
_GENRE_CLASSES = ("jrGenre", "jrGenreunvetted")
_FANEDIT_TYPE_CLASSES = ("jrFanedittype", "jrFanedittypeunvetted")
_RELEASE_DATE_CLASSES = ("jrFaneditreleasedate", "jrFaneditreleasedateunvetted")
_RUNTIME_CLASSES = ("jrFaneditrunningtimemin", "jrFaneditrunningtimeunvetted")
_LINKS_CLASSES = ("jrAdditionallinks", "jrAdditionallinksunvetted")
_SYNOPSIS_CLASSES = ("jrBriefsynopsis", "jrSynopsisunvetted")

# Unapproved listings spell some fanedit types differently ("Fanfix"). The
# approved spelling is used, so Plex doesn't list one type as two genres.
_FANEDIT_TYPE_SPELLINGS = {"fanfix": "FanFix", "fanmix": "FanMix"}

# Short facts about the edit and its source, in the order they're listed in
# the summary. Not every entry has every field. Fields about the editor's
# release files (HD, 4K, subtitles, ...) are left out: they may not match the
# user's copy, and Plex shows the real file's details.
_DETAIL_FIELDS = (
    _FANEDIT_TYPE_CLASSES,
    ("jrFranchise",),
    ("jrAward",),
    ("jrOriginalreleasedate", "jrOriginalreleasedateunvetted"),
    ("jrOriginalrunningtime", "jrOriginalrunningtimeunvetted"),
    ("jrTimecut",),
    ("jrTimeaddedmin",),
    ("jrReleaseinformation", "jrReleaseinformationunvetted"),
)


def _move_article(title: str) -> tuple[str, str | None]:
    """A title ending ", The" as ``("The <title>", "<title>")``: the name to
    show and the one to sort by. Any other title is returned unchanged, with
    no sort name."""
    match = _TRAILING_ARTICLE_RE.match(title)
    if not match:
        return title, None
    sort_title = match["name"] + match["rest"]
    return f"The {sort_title}", sort_title


class FaneditOrgError(SourceUnavailableError):
    """fanedit.org couldn't be reached, or answered with an error. Not
    cached, so the next request tries again; the route layer returns 503."""


def _raise_if_challenged(resp: httpx.Response, what: str) -> None:
    """Raises FaneditOrgError if Cloudflare answered with a challenge page
    (marked by its ``cf-mitigated`` header) rather than fanedit.org's own
    response, so the log says why instead of showing a bare status code. The
    Ray ID lets the site's operators find the blocked request."""
    if resp.headers.get("cf-mitigated") != "challenge":
        return
    raise FaneditOrgError(
        f"fanedit.org returned a Cloudflare challenge (HTTP {resp.status_code}, "
        f"Ray ID {resp.headers.get('cf-ray', 'unknown')}) for {what} - it asks for a "
        "browser check that wasn't passed"
    )


@dataclass
class FaneditOrgConfig:
    match_type: str = "all"  # all | any | exact - fanedit.org's own keyword-match mode
    timeout: float = 25.0  # read/write timeout - fanedit.org can be slow to respond
    connect_timeout: float = 5.0  # fail fast when the site is down
    user_agent: str = "Provider/1.0"
    max_candidates: int = 25
    # The challenge solver's settings are named without the source prefix.
    # URL e.g. http://localhost:8191/v1; empty = never use a solver.
    flaresolverr_url: str = field(default="http://localhost:8191/v1", metadata={"setting": "FLARESOLVERR_URL"})
    # Seconds to wait for the solver to solve a page.
    flaresolverr_timeout: float = field(default=90.0, metadata={"setting": "FLARESOLVERR_TIMEOUT"})
    # Which service is at the URL: flaresolverr | byparr
    solver: str = field(default="flaresolverr", metadata={"setting": "CHALLENGE_SOLVER"})
    # Where the solved cookies are kept across restarts; empty = memory only.
    clearance_file: str = field(
        default="~/.cache/fanedit-provider/clearance.json", metadata={"setting": "CLEARANCE_FILE"}
    )


class FaneditOrg:
    """SourceClient for a best-effort scrape of fanedit.org (see
    app/client/base.py.SourceClient for the interface this implements).
    If fanedit.org can't be reached or returns an error status (other than
    a 404 for a detail page), raises FaneditOrgError so the failure isn't
    cached as "not found". Only fanedit.org (and its subdomains) is ever
    requested - see _is_site_url. Anything else that goes wrong (unexpected
    markup, a malformed ratingKey) degrades to "found nothing" (empty list /
    None), since scraping is inherently more fragile than a JSON API would be
    (see the module docstring)."""

    name = "fanedit_org"
    base_url: str = "https://fanedit.org"
    search_path: str = "/fanedit-search/search-results/"

    def __init__(self, config: FaneditOrgConfig | None = None, client: httpx.Client | None = None):
        self.config = config or FaneditOrgConfig()
        self._timeout = httpx.Timeout(self.config.timeout, connect=self.config.connect_timeout)
        # Held for the life of the source, so connections and any clearance
        # are reused by every request.
        self.client = client or self._build_client()
        self._fetched: TTLCache = TTLCache(maxsize=50, ttl_seconds=_DETAIL_REUSE_SECONDS)

    def _build_client(self) -> httpx.Client:
        """A plain client, or with ``flaresolverr_url`` set, one that has the
        chosen solver solve challenges from the site."""
        solver = self.config.solver.strip().lower()
        if solver not in _SOLVERS:
            raise ConfigError(
                f"CHALLENGE_SOLVER must be one of {', '.join(_SOLVERS)}, got {self.config.solver!r}"
            )
        if not self.config.flaresolverr_url:
            return httpx.Client()
        host = httpx.URL(self.base_url).host
        try:
            transport = build_clearance_transport(
                [host, f"www.{host}"],
                self.config.flaresolverr_url,
                solver=solver,
                timeout=self.config.flaresolverr_timeout,
                connect_timeout=self.config.connect_timeout,
                clearance_file=self.config.clearance_file,
            )
        except ValueError as exc:
            raise ConfigError(f"Invalid solver setting: {exc}") from None
        return httpx.Client(transport=transport)

    # ------------------------------------------------------------------
    # SourceClient interface
    # ------------------------------------------------------------------
    def search(
        self, query: str, ignore_score: int, skip: int = 0, genre: str | None = None
    ) -> list[SourceMetadata]:
        try:
            candidates = self._scrape_search_candidates(query)
        except FaneditOrgError:
            raise
        except Exception as exc:  # noqa: BLE001 - a broken scrape shouldn't break the request
            logger.warning("fanedit.org search failed for %r: %s", query, exc, exc_info=True)
            return []

        matching = [
            c for c in candidates
            if title_match_score(query, _move_article(c.get("title") or "")[0]) >= ignore_score
        ]
        logger.info(
            "fanedit.org search for %r found %d candidate(s), %d passed the title pre-filter",
            query, len(candidates), len(matching),
        )
        if len(matching) == 1:
            matching = [self._with_detail(matching[0])]
        return [e for e in (self._normalize_candidate(c) for c in matching) if e is not None]

    def _with_detail(self, candidate: dict[str, Any]) -> dict[str, Any]:
        """A search's only match, with its whole listing page under
        ``"detail"`` so the result is as full as get_entry()'s. A results row
        shows little, and an unapproved listing's has no director or year.
        Returned as it was if the page can't be read."""
        url = candidate["url"]
        if candidate.get("detail"):
            return candidate
        try:
            detail = self._scrape_entry_detail(url)
        except Exception as exc:  # noqa: BLE001 - the row is still a usable result
            logger.warning("Could not fetch the only search result %r: %s", url, exc)
            return candidate
        if detail is None:
            return candidate
        self._fetched.set(url, detail)
        return {**candidate, "detail": detail}

    def get_entry(self, rating_key: str) -> SourceMetadata | None:
        try:
            url = self._rating_key_to_url(rating_key)
        except Exception as exc:  # noqa: BLE001 - a malformed ratingKey shouldn't break the request
            logger.warning("Could not derive a fanedit.org URL from ratingKey %r: %s", rating_key, exc)
            return None

        # A ratingKey comes from the caller, so it can encode any URL at all.
        if not self._is_site_url(url):
            logger.warning("ratingKey %r points outside fanedit.org, not fetched: %r", rating_key, url)
            return None

        try:
            detail = self._fetched.get(url) or self._scrape_entry_detail(url)
        except FaneditOrgError:
            raise
        except Exception as exc:  # noqa: BLE001 - a broken scrape shouldn't break the request
            logger.warning("fanedit.org detail page scrape failed for %r: %s", url, exc, exc_info=True)
            return None

        if detail is None:
            return None
        return self._normalize_detail(rating_key, detail)

    # ------------------------------------------------------------------
    # Raw HTTP + scraping mechanics
    # ------------------------------------------------------------------
    def _is_site_url(self, url: str | httpx.URL) -> bool:
        """True if ``url`` is on ``base_url``'s host or a subdomain of it,
        with the same scheme and port and no credentials. Parsed by httpx,
        so the check sees the same host the request would be sent to."""
        try:
            target = httpx.URL(url)
            site = httpx.URL(self.base_url)
            return (
                target.scheme == site.scheme
                and target.port == site.port
                and not target.userinfo
                and (target.host == site.host or target.host.endswith(f".{site.host}"))
            )
        except (httpx.InvalidURL, UnicodeError):
            return False

    def _get(self, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        """GETs a fanedit.org URL, following redirects one at a time so each
        target is checked *before* it's requested. Raises FaneditOrgError for
        a redirect that leaves the site."""
        request = self.client.build_request(
            "GET",
            url,
            params=params,
            headers={"User-Agent": self.config.user_agent},
            timeout=self._timeout,
        )
        for _ in range(self.client.max_redirects + 1):
            if not self._is_site_url(request.url):
                raise FaneditOrgError(
                    f"fanedit.org request for {url!r} led outside the site to "
                    f"{str(request.url)!r} - not followed"
                )
            resp = self.client.send(request, follow_redirects=False)
            if resp.next_request is None:
                return resp
            request = resp.next_request
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=request)

    def _scrape_search_candidates(self, query: str) -> list[dict[str, Any]]:
        """Returns candidate dicts: ``{"url", "title"}`` always present;
        ``"thumb"`` and ``"year"`` present when the structured strategy finds
        them (never present from the generic strategy).

        fanedit.org redirects straight to the entry's own detail page
        (302) instead of showing a results listing when a search has exactly
        one exact-title match - handled below by following redirects and
        checking where we actually landed, rather than treating the redirect
        as a request failure."""
        url = f"{self.base_url.rstrip('/')}{self.search_path}"
        params = {"query": self.config.match_type, "scope": "title", "keywords": query, "order": "rdate"}

        try:
            resp = self._get(url, params=params)
            _raise_if_challenged(resp, f"search {query!r}")
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise FaneditOrgError(f"fanedit.org search request failed for {query!r}: {exc}") from exc

        try:
            root = lxml_html.fromstring(resp.content)
        except Exception as exc:  # noqa: BLE001 - malformed HTML shouldn't break the request
            logger.warning("fanedit.org search returned unparseable HTML for %r: %s", query, exc)
            return []

        final_url = str(resp.url)
        if self.search_path in final_url:
            candidates = self._extract_structured(root, final_url)
            if not candidates:
                candidates = self._extract_generic(root, final_url)
        else:
            # A single exact match redirected straight to the entry's own
            # detail page rather than showing a results listing.
            logger.info(
                "fanedit.org search for %r redirected straight to a single result: %r",
                query, final_url,
            )
            candidate = self._candidate_from_detail_redirect(root, final_url)
            candidates = [candidate] if candidate else []

        deduped: dict[str, dict[str, Any]] = {}
        for candidate in candidates:
            # An off-site link would become a ratingKey get_entry() refuses.
            if not self._is_site_url(candidate["url"]):
                continue
            deduped.setdefault(candidate["url"], candidate)
            if len(deduped) >= self.config.max_candidates:
                break

        results = list(deduped.values())
        # The browser's copy of a page doesn't say where it was redirected to,
        # so finding nothing in one mustn't be cached as "no results".
        if not results and resp.extensions.get("clearance") == "browser":
            raise FaneditOrgError(f"fanedit.org search for {query!r} couldn't be read from the browser's page")
        logger.info("fanedit.org search for %r found %d candidate(s)", query, len(results))
        return results

    def _scrape_entry_detail(self, url: str) -> dict[str, Any] | None:
        """Scrapes a single entry's fanedit.org detail page directly.
        Returns a dict of raw scraped fields (see _extract_detail), or None
        if the page doesn't exist (404) or couldn't be parsed. Raises
        FaneditOrgError if fanedit.org couldn't be reached."""
        try:
            resp = self._get(url)
        except httpx.HTTPError as exc:
            raise FaneditOrgError(f"fanedit.org detail page request failed for {url!r}: {exc}") from exc

        _raise_if_challenged(resp, f"detail page {url!r}")
        if resp.status_code == 404:
            logger.info("fanedit.org detail page not found: %r", url)
            return None
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise FaneditOrgError(f"fanedit.org detail page request failed for {url!r}: {exc}") from exc

        try:
            root = lxml_html.fromstring(resp.content)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fanedit.org detail page returned unparseable HTML for %r: %s", url, exc)
            return None

        try:
            return self._extract_detail(root)
        except Exception as exc:  # noqa: BLE001 - a parsing surprise shouldn't break the request
            logger.warning("fanedit.org detail page extraction failed for %r: %s", url, exc, exc_info=True)
            return None

    # ------------------------------------------------------------------
    # search() extraction strategies
    # ------------------------------------------------------------------
    def _extract_structured(self, root, page_url: str) -> list[dict[str, Any]]:
        """Mirrors fanedit.org's known-good listing markup (jrListingTitle
        etc.). Also pulls the thumbnail and release year, which are visible
        right there in the listing without a second request."""
        try:
            entry_nodes = root.xpath(
                '//*[@id="jr-pagenav-ajax"]//div[contains(@class,"jrListingTitle")]/../..'
            )
            results = []
            for entry in entry_nodes:
                href = entry.xpath('string(.//div[contains(@class,"jrListingTitle")]/a/@href)').strip()
                title = entry.xpath('string(.//div[contains(@class,"jrListingTitle")]//a/text())').strip()
                if not href or not title:
                    continue

                candidate: dict[str, Any] = {"url": urljoin(page_url, href), "title": title}

                thumb = entry.xpath(
                    'string(.//div[contains(@class,"jrListingThumbnail")]//img/@data-jr-src)'
                ).strip()
                if thumb:
                    candidate["thumb"] = urljoin(page_url, thumb)

                # The class match also covers the unapproved listing's
                # "jrFaneditreleasedateunvetted", whose value isn't a link.
                release_date_str = entry.xpath(
                    'string(.//div[contains(@class,"jrFaneditreleasedate")]'
                    '//div[contains(@class,"jrFieldValue")])'
                ).strip()
                year = self._safe_parse_year(release_date_str)
                if year:
                    candidate["year"] = year

                results.append(candidate)
            return results
        except Exception as exc:  # noqa: BLE001
            logger.debug("Structured data extraction failed: %s", exc, exc_info=True)
            return []

    @staticmethod
    def _extract_generic(root, page_url: str) -> list[dict[str, Any]]:
        """Falls back to every listing-title link on the page if the
        structured strategy finds nothing - it needs only the jrListingTitle
        class, not the results container or row nesting. Matching on URL
        shape isn't an option: entries live at the site root (/<slug>/), the
        same as any other page. Can only recover url/title, not
        thumbnail/year."""
        try:
            results = []
            for anchor in root.xpath('//*[contains(@class,"jrListingTitle")]//a[@href]'):
                href = (anchor.get("href") or "").strip()
                if not href:
                    continue
                title = anchor.xpath("string(.)").strip()
                if not title:
                    continue
                results.append({"url": urljoin(page_url, href), "title": title})
            return results
        except Exception as exc:  # noqa: BLE001
            logger.debug("Generic data extraction failed: %s", exc, exc_info=True)
            return []

    def _candidate_from_detail_redirect(self, root, page_url: str) -> dict[str, Any] | None:
        """A single exact match on fanedit.org redirects straight from the
        search results page to the entry's own detail page instead of
        showing a listing (see _scrape_search_candidates's docstring).
        Reuses the detail-page extraction (_extract_detail) and reshapes it
        into the candidate shape a normal listing row would produce, so the
        rest of _scrape_search_candidates (dedup, max_candidates) doesn't
        need to care which case it was. The whole scrape is kept under
        ``"detail"``, so the search result is as full as get_entry()'s."""
        try:
            detail = self._extract_detail(root)
        except Exception as exc:  # noqa: BLE001 - a parsing surprise shouldn't break the request
            logger.warning("Detail-redirect extraction failed for %r: %s", page_url, exc, exc_info=True)
            return None

        if detail is None or not detail.get("title"):
            return None

        # This was the entry's own page: don't fetch it again for get_entry().
        self._fetched.set(page_url, detail)

        return {"url": page_url, "title": detail["title"], "detail": detail}

    # ------------------------------------------------------------------
    # get_entry() detail-page extraction
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_detail(root) -> dict[str, Any] | None:
        """Scrapes a fanedit.org detail page into a small dict of raw
        scraped fields, which ``_normalize_detail`` below translates into
        ``SourceMetadata``."""
        banner_nodes = root.xpath('//div[@id="primary"]/div')
        if not banner_nodes:
            return None
        banner_node = banner_nodes[0]

        # Whitespace is collapsed, as a browser shows it.
        title = " ".join(banner_node.xpath('string(//h1/span[@itemprop="headline"]/text())').split())
        if not title:
            return None

        entry: dict[str, Any] = {"title": title}

        poster_url = root.xpath(
            'string(//div[contains(@class,"jrListingMainImage")]//a/@href)'
        ).strip()
        # This image is lazy-loaded: @src is a placeholder GIF and the real
        # URL is in @data-jr-src (see also _extract_structured's thumbnail
        # lookup, which uses data-jr-src for the same reason).
        thumbnail_url = banner_node.xpath(
            'string(//div[contains(@class,"jrListingMainImage")]/a//img/@data-jr-src)'
        ).strip()
        thumb = poster_url or thumbnail_url
        if thumb:
            entry["thumbnailUrl"] = thumb

        # The fields appear twice (at the top and in a tab); the first is used.
        for key, classes in (
            ("faneditorName", _FANEDITOR_CLASSES),
            ("originalMovieTitles", _ORIGINAL_TITLE_CLASSES),
            ("genres", _GENRE_CLASSES),
            ("faneditTypes", _FANEDIT_TYPE_CLASSES),
        ):
            values = FaneditOrg._field_values(banner_node, classes)
            if values:
                entry[key] = values

        release_date = FaneditOrg._safe_parse_date(FaneditOrg._field_text(banner_node, _RELEASE_DATE_CLASSES))
        if release_date:
            entry["releaseDate"] = release_date.isoformat()

        runtime_minutes = FaneditOrg._parse_minutes(FaneditOrg._field_text(banner_node, _RUNTIME_CLASSES))
        if runtime_minutes is not None:
            entry["runtimeMinutes"] = runtime_minutes

        # The IMDb id is pulled by regex from the whole Additional Links
        # field rather than a specific href, since some entries' links are
        # malformed - see _IMDB_ID_RES.
        links_row = FaneditOrg._field_row(banner_node, _LINKS_CLASSES)
        if links_row is not None:
            links = lxml_html.tostring(links_row, encoding="unicode")
            imdb_match = next((m for r in _IMDB_ID_RES if (m := r.search(links))), None)
            if imdb_match:
                entry["imdbId"] = f"tt{imdb_match.group(1)}"

        ratings_nodes = root.xpath('//div[contains(@class,"jrOverallRatings")]')
        if ratings_nodes:
            editor_rating = FaneditOrg._extract_rating(ratings_nodes[0], "jrOverallEditor")
            if editor_rating is not None:
                entry["editorRating"] = editor_rating
            user_rating = FaneditOrg._extract_rating(ratings_nodes[0], "jrOverallUser")
            if user_rating is not None:
                entry["userRating"] = user_rating

        # Additional poster/cover art beyond the main listing image: the
        # Coverart photo gallery (when present) plus a standalone cover-art
        # field some entries have instead. De-duped against each other and
        # against the main poster.
        extra_image_urls: list[str] = []
        # Structural match (an <a> wrapping an <img>) rather than
        # requiring a specific lightbox-plugin class, which is a theme/JS
        # choice rather than part of the underlying field data.
        extra_image_urls.extend(
            str(h).strip()
            for h in root.xpath('//div[@id="photoTab"]//a[.//img]/@href')
            if str(h).strip()
        )
        extra_image_urls.extend(
            str(h).strip()
            for h in root.xpath(
                '//div[contains(@class,"jrCoverart")]//div[contains(@class,"jrFieldValue")]//img/@src'
            )
            if str(h).strip()
        )
        seen_images = {thumb} if thumb else set()
        deduped_extra_images = []
        for url in extra_image_urls:
            if url not in seen_images:
                seen_images.add(url)
                deduped_extra_images.append(url)
        if deduped_extra_images:
            entry["extraImageUrls"] = deduped_extra_images

        # Teasers/trailers embedded as YouTube or Vimeo iframes in the Video tab,
        # each usually preceded by a <b> label ("Teaser", "Trailer 1", ...).
        trailers: list[dict[str, str]] = []
        for i, iframe in enumerate(
            root.xpath(
                '//div[@id="video"]//iframe[contains(@src,"youtube.com/embed")'
                ' or contains(@src,"player.vimeo.com/video/")]'
            ),
            start=1,
        ):
            src = (iframe.get("src") or "").strip()
            if not src:
                continue
            nested = _NESTED_YOUTUBE_RE.search(src)
            if nested:
                src = f"https://www.youtube.com/embed/{nested.group(1)}"
            label_nodes = iframe.xpath("preceding::b[1]")
            label = label_nodes[0].text_content().strip() if label_nodes else ""
            trailers.append({"title": label or f"Trailer {i}", "url": src})
        if trailers:
            entry["trailers"] = trailers

        fanedit_info_nodes = root.xpath('//div[@id="fanedit-info"]')
        if fanedit_info_nodes:
            synopsis_row = FaneditOrg._field_row(fanedit_info_nodes[0], _SYNOPSIS_CLASSES)
            if synopsis_row is not None:
                value_nodes = synopsis_row.xpath('./div[contains(@class,"jrFieldValue")]')
                synopsis = FaneditOrg._field_value_text(value_nodes[0]) if value_nodes else ""
                if synopsis:
                    entry["synopsis"] = synopsis
            # Everything else on that tab ("Intention:", "Additional Notes:",
            # "Other Sources:", ...) - taken as labeled rows, whatever they are.
            notes = FaneditOrg._labeled_rows(fanedit_info_nodes[0], skip_classes=_SYNOPSIS_CLASSES)
            if notes:
                entry["notes"] = notes

        details: list[dict[str, str]] = []
        for classes in _DETAIL_FIELDS:
            row = FaneditOrg._field_row(banner_node, classes)
            if row is None:
                continue
            label = row.xpath('string(./div[contains(@class,"jrFieldLabel")])').strip()
            # Multi-value fields are lists; join them rather than run together.
            value = ", ".join(FaneditOrg._field_values(banner_node, classes))
            if label and value:
                details.append({"label": label, "value": value})
        if details:
            entry["details"] = details

        # Each labeled row inside #changes (e.g. "Editing Details:", "Cuts
        # and Additions:") becomes its own {label, value} item so
        # _normalize_detail can render them as individual sub-entries.
        changes_nodes = root.xpath('//div[@id="changes"]')
        if changes_nodes:
            changes = FaneditOrg._labeled_rows(changes_nodes[0])
            if changes:
                entry["changes"] = changes

        return entry

    @staticmethod
    def _field_row(container, classes: tuple[str, ...]):
        """The first field row inside ``container`` having one of ``classes``,
        or None. Whole classes are compared, so e.g. "jrGenre" can't match a
        longer name."""
        for field_class in classes:
            rows = container.xpath(
                './/div[contains(concat(" ", normalize-space(@class), " "), $token)]',
                token=f" {field_class} ",
            )
            if rows:
                return rows[0]
        return None

    @staticmethod
    def _field_values(container, classes: tuple[str, ...]) -> list[str]:
        """A field's values: one per list item, or else its whole text.
        Approved listings wrap values in links, unapproved ones are plain."""
        row = FaneditOrg._field_row(container, classes)
        if row is None:
            return []
        value_nodes = row.xpath('./div[contains(@class,"jrFieldValue")]')
        if not value_nodes:
            return []
        items = [li.text_content().strip() for li in value_nodes[0].xpath(".//li")]
        items = [i for i in items if i]
        if items:
            return items
        text = FaneditOrg._field_value_text(value_nodes[0])
        return [text] if text else []

    @staticmethod
    def _field_text(container, classes: tuple[str, ...]) -> str:
        """A single-value field's text, or "" if there isn't one."""
        return ", ".join(FaneditOrg._field_values(container, classes))

    @staticmethod
    def _labeled_rows(container, skip_classes: tuple[str, ...] = ()) -> list[dict[str, str]]:
        """Every field row inside ``container`` that has a value, as
        ``{"label", "value"}`` items, optionally leaving some fields out."""
        rows: list[dict[str, str]] = []
        for row in container.xpath('.//div[contains(@class,"jrFieldRow")]'):
            if set(skip_classes) & set((row.get("class") or "").split()):
                continue
            label_nodes = row.xpath('.//div[contains(@class,"jrFieldLabel")]')
            value_nodes = row.xpath('.//div[contains(@class,"jrFieldValue")]')
            if not value_nodes:
                continue
            label = label_nodes[0].text_content().strip() if label_nodes else ""
            value = FaneditOrg._field_value_text(value_nodes[0])
            if value:
                rows.append({"label": label, "value": value})
        return rows

    # Sentinel marking a <br> position, substituted before parsing so it
    # survives as a single non-whitespace character _field_value_text can
    # split on - distinct from any literal whitespace/newlines already
    # present in the field's stored HTML.
    _BR_TOKEN = "\uE000"

    @staticmethod
    def _field_value_text(value_node) -> str:
        """Renders a jrFieldValue node as plain text, treating only literal
        <br> tags as line breaks - other whitespace (including incidental
        newlines already present in the stored HTML) collapses the way a
        browser renders inline text. Consecutive <br>s collapse to a single
        blank line; leading/trailing blank lines are trimmed."""
        html_str = lxml_html.tostring(value_node, encoding="unicode")
        html_str = re.sub(r"<br\s*/?>", FaneditOrg._BR_TOKEN, html_str, flags=re.IGNORECASE)
        text = lxml_html.fromstring(html_str).text_content()
        text = re.sub(r"\s+", " ", text)

        cleaned: list[str] = []
        for seg in text.split(FaneditOrg._BR_TOKEN):
            seg = seg.strip()
            if seg:
                cleaned.append(seg)
            elif cleaned and cleaned[-1] != "":
                cleaned.append("")
        while cleaned and cleaned[-1] == "":
            cleaned.pop()
        while cleaned and cleaned[0] == "":
            cleaned.pop(0)
        return "\n".join(cleaned)

    @staticmethod
    def _parse_minutes(text: str) -> int | None:
        """The leading integer out of a runtime string, e.g. "102 minutes"
        -> 102, or None if there isn't one. Some listings say "0 minutes"
        for an unknown runtime, which is None too."""
        if not text:
            return None
        match = _MINUTES_RE.search(text)
        return (int(match.group(0)) or None) if match else None

    @staticmethod
    def _extract_rating(ratings_node, class_name: str) -> float | None:
        """The numeric rating value inside one of the Trusted
        Reviewer/User rating blocks (``class_name`` is "jrOverallEditor" or
        "jrOverallUser"), or None if that block has no reviews yet. An
        unrated block shows "0.0", with a review count of 0 or none at all.
        The Trusted Reviewer block can have a rating and no count."""
        nodes = ratings_node.xpath(f'.//div[contains(@class,"{class_name}")]')
        if not nodes:
            return None
        count_str = nodes[0].xpath('string(.//span[@class="count"])').strip()
        if count_str == "0":
            return None
        value_str = nodes[0].xpath('string(.//span[contains(@class,"jrRatingValue")]/span[1])').strip()
        try:
            value = float(value_str)
        except ValueError:
            return None
        return value if value > 0 else None

    # ------------------------------------------------------------------
    @staticmethod
    def _safe_parse_date(date_str: str):
        if not date_str:
            return None
        try:
            return parse_flexible_date(date_str)
        except ValueError:
            return None

    @staticmethod
    def _safe_parse_year(date_str: str) -> int | None:
        parsed = FaneditOrg._safe_parse_date(date_str)
        return parsed.year if parsed else None

    # ------------------------------------------------------------------
    # Translation from fanedit.org's own scraped-dict shapes into the
    # shared SourceMetadata shape - see app/client/base.py's module docstring.
    # ------------------------------------------------------------------
    def _normalize_candidate(self, candidate: dict[str, Any]) -> SourceMetadata | None:
        """A fanedit.org search-listing row: url/title always present,
        thumb/year present only when the structured scrape strategy found
        them. A search with a single match has the whole detail page
        instead."""
        url = candidate.get("url")
        title = candidate.get("title")
        if not url or not title:
            return None

        if candidate.get("detail"):
            return self._normalize_detail(self._url_to_rating_key(url), candidate["detail"])

        entry = SourceMetadata(
            upstream_id=self._url_to_rating_key(url),
            title=_move_article(title)[0],
            metadata_type=MetadataType.MOVIE,
        )
        if candidate.get("thumb"):
            entry.thumb = candidate["thumb"]
        if candidate.get("year"):
            entry.year = candidate["year"]
        return entry

    @staticmethod
    def _normalize_detail(rating_key: str, detail: dict[str, Any]) -> SourceMetadata:
        """A fanedit.org detail-page scrape (see _extract_detail), translated
        into ``SourceMetadata``. Fields with no matching SourceMetadata
        field (franchise, the *original* movie's release date, ...) are only
        carried as text in ``summary_extra``."""
        title, title_sort = _move_article(detail.get("title") or "")
        entry = SourceMetadata(
            upstream_id=rating_key,
            title=title,
            title_sort=title_sort,
            metadata_type=MetadataType.MOVIE,
            originally_available_at=detail.get("releaseDate"),
            summary=(detail.get("synopsis") or "").strip() or None,
        )

        original_titles = [_move_article(t)[0] for t in (detail.get("originalMovieTitles") or []) if t]
        if original_titles:
            entry.original_title = ", ".join(original_titles)

        # The fanedit type ("FanFix", ...) is also listed as a genre, so Plex
        # can filter a library on it.
        genres = [g for g in (detail.get("genres") or []) if g]
        types = [_FANEDIT_TYPE_SPELLINGS.get(t.lower(), t) for t in detail.get("faneditTypes") or []]
        genres += [t for t in types if t not in genres]
        if genres:
            entry.genres = genres

        runtime_minutes = detail.get("runtimeMinutes")
        if runtime_minutes is not None:
            entry.duration_ms = runtime_minutes * 60_000

        imdb_id = detail.get("imdbId")
        if imdb_id:
            entry.external_ids = [f"imdb://{imdb_id}"]

        # Trusted Reviewer ratings are fanedit.org's curated/vetted review
        # tier, so they map to Plex's "critic" type; plain User ratings map
        # to "audience". Plex requires an image badge on each Rating entry;
        # fanedit.org has no rating-badge asset of its own, so both use the
        # generic themoviedb badge.
        ratings: list[RatingEntry] = []
        editor_rating = detail.get("editorRating")
        if editor_rating is not None:
            ratings.append(RatingEntry(value=editor_rating, type="critic", image="themoviedb://image.rating"))
        user_rating = detail.get("userRating")
        if user_rating is not None:
            ratings.append(RatingEntry(value=user_rating, type="audience", image="themoviedb://image.rating"))
        if ratings:
            entry.ratings = ratings

        thumb = detail.get("thumbnailUrl")
        if thumb:
            entry.thumb = thumb
            entry.images = [ImageEntry(type="coverPoster", url=thumb, alt=entry.title)]
        for extra_url in detail.get("extraImageUrls") or []:
            entry.images.append(ImageEntry(type="coverPoster", url=extra_url, alt=entry.title))

        trailers = [t for t in (detail.get("trailers") or []) if t.get("url")]
        if trailers:
            entry.extras = [{"url": t["url"], "title": t.get("title") or "Trailer"} for t in trailers]

        fan_editors = [e for e in (detail.get("faneditorName") or []) if e]
        if fan_editors:
            entry.directors = [PersonEntry(tag=editor, role="Fan Editor") for editor in fan_editors]

        # The edit's details, notes and "changes from the original" have no
        # dedicated fields on SourceMetadata - app/client/base.py's
        # ``summary_extra`` exists precisely for source-specific text like
        # this that doesn't fit elsewhere; app/helper/mapper.py appends it to
        # ``summary`` when Config.INCLUDE_EXTRA_IN_SUMMARY is set (see
        # _build_summary).
        #
        # Short facts go first, one per line. Each longer labeled field (e.g.
        # "Cuts and Additions:", "Intention:") is its own sub-item with a
        # blank line before the next one, so a long Plex summary stays
        # readable instead of running every field together.
        blocks: list[str] = []
        details = detail.get("details") or []
        if details:
            lines = "\n".join(f"{d['label']} {d['value']}" for d in details)
            blocks.append(f"Details:\n{lines}")

        changes = FaneditOrg._format_sections(detail.get("changes"))
        if changes:
            blocks.append(f"Changes:\n\n{changes}")

        notes = FaneditOrg._format_sections(detail.get("notes"))
        if notes:
            blocks.append(notes)

        if blocks:
            entry.summary_extra = "\n\n".join(blocks)

        return entry

    @staticmethod
    def _format_sections(rows: list[dict[str, str]] | None) -> str:
        """Labeled rows as "label, then value" sections, blank-line separated."""
        return "\n\n".join(
            f"{r['label']}\n{r['value']}" if r.get("label") else r["value"]
            for r in rows or []
            if r.get("value")
        )

    @staticmethod
    def _url_to_rating_key(url: str) -> str:
        """A fanedit.org URL -> Plex-safe ratingKey, by base64-encoding it.
        Used by search() (see _normalize_candidate), which discovers URLs
        directly from the search-results scrape rather than starting from
        an existing upstream id."""
        return base64.urlsafe_b64encode(url.encode("utf-8")).rstrip(b"=").decode("ascii")

    @staticmethod
    def _rating_key_to_url(rating_key: str) -> str:
        """Plex-safe ratingKey -> the original fanedit.org URL it was derived
        from (inverse of url_to_rating_key). Used by get_entry() above to
        resolve a full metadata fetch back to the detail page it came from -
        see SearchService.get_entry() in app/service/search.py."""
        raw = base64.urlsafe_b64decode(FaneditOrg._pad(rating_key))
        return raw.decode("utf-8")

    @staticmethod
    def _pad(b64_str: str) -> str:
        """Re-adds the ``=`` padding base64 requires but a Plex-safe
        ratingKey has had stripped (see _url_to_rating_key above)."""
        return b64_str + ("=" * (-len(b64_str) % 4))
