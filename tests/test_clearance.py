"""
Challenge solving through ClearanceTransport, with a mock site and a mock
FlareSolverr/Byparr service (nothing here contacts fanedit.org).
"""
import json

import httpx
import pytest
import respx

from app import create_app
from app.client.clearance import FanEditClearanceTransport, build_clearance_transport
from app.client.source.movie.fanedit_org import (
    FaneditOrg,
    FaneditOrgConfig,
    FaneditOrgError,
)
from app.helper.config import Config, TestConfig
from app.helper.config_base import ConfigError

from tests.test_fanedit_org import (
    DETAIL_PAGE_HTML,
    DETAIL_URL,
    RATING_KEY,
    SEARCH_RESULTS_HTML,
)

SERVICE_URL = "http://flaresolverr.test:8191/v1"
BROWSER_AGENT = "Mozilla/5.0 Chrome/140.0"
CHALLENGE = httpx.Response(
    403,
    headers={"cf-mitigated": "challenge", "content-type": "text/html"},
    html="<title>Just a moment...</title>",
)


class Site:
    """Challenges any request without the cookie the "browser" is given."""

    def __init__(self, page=DETAIL_PAGE_HTML, accepts_cookie=True):
        self.page = page
        self.accepts_cookie = accepts_cookie
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.accepts_cookie and "clearance=ok" in request.headers.get("cookie", ""):
            return httpx.Response(200, html=self.page)
        return httpx.Response(
            CHALLENGE.status_code, headers=CHALLENGE.headers, content=CHALLENGE.content
        )


class Solver:
    """A mock FlareSolverr /v1 endpoint."""

    def __init__(self, page=DETAIL_PAGE_HTML, error=None):
        self.page = page
        self.error = error
        self.commands = []

    def __call__(self, request):
        command = json.loads(request.content)
        self.commands.append(command)
        if self.error:
            return httpx.Response(500, json={"status": "error", "message": self.error})
        solution = {
            "url": command["url"],
            "userAgent": BROWSER_AGENT,
            "cookies": [{"name": "clearance", "value": "ok", "domain": ".fanedit.org"}],
            "response": self.page,
        }
        return httpx.Response(200, json={"status": "ok", "solution": solution})


def _source(site, solver, kind="flaresolverr"):
    transport = build_clearance_transport(
        ["fanedit.org"],
        SERVICE_URL,
        solver=kind,
        transport=httpx.MockTransport(site),
        solver_transport=httpx.MockTransport(solver),
    )
    return FaneditOrg(
        FaneditOrgConfig(user_agent="FanEditProvider/1.2"),
        client=httpx.Client(transport=transport),
    )


def test_unchallenged_requests_never_use_the_solver():
    solver = Solver()
    source = _source(lambda request: httpx.Response(200, html=DETAIL_PAGE_HTML), solver)

    assert source.get_entry(RATING_KEY) is not None
    assert solver.commands == []


def test_one_solve_is_reused_by_later_requests():
    site, solver = Site(), Solver()
    source = _source(site, solver)

    assert source.get_entry(RATING_KEY).title == "Star Wars: Despecialized Edition"
    assert source.get_entry(RATING_KEY) is not None

    assert [c["cmd"] for c in solver.commands] == ["request.get"]
    # Challenged, retried with the cookie, then sent with it straight away.
    assert len(site.requests) == 3
    assert site.requests[0].headers["user-agent"] == "FanEditProvider/1.2"
    assert site.requests[2].headers["user-agent"] == BROWSER_AGENT


def test_browser_page_is_used_if_the_cookie_is_refused():
    page = DETAIL_PAGE_HTML.replace("A cleaned-up fan restoration.", "Amélie – 完全版")
    source = _source(Site(accepts_cookie=False), Solver(page=page))

    assert source.get_entry(RATING_KEY).summary == "Amélie – 完全版"


def test_empty_browser_search_page_is_not_cached_as_no_results():
    solver = Solver(page="<html><body><p>nothing listed</p></body></html>")
    source = _source(Site(accepts_cookie=False), solver)

    with pytest.raises(FaneditOrgError, match="browser's page"):
        source.search("star wars", ignore_score=50)


def test_browser_search_page_with_results_is_parsed():
    source = _source(Site(accepts_cookie=False), Solver(page=SEARCH_RESULTS_HTML))

    results = source.search("star wars", ignore_score=50)

    assert [r.title for r in results] == ["Star Wars: Despecialized Edition"]


def test_failed_solve_is_a_source_error_and_is_not_retried_at_once():
    solver = Solver(error="Timeout")
    source = _source(Site(), solver)

    with pytest.raises(FaneditOrgError, match="Timeout"):
        source.get_entry(RATING_KEY)
    with pytest.raises(FaneditOrgError, match="Cloudflare challenge"):
        source.get_entry(RATING_KEY)

    assert len(solver.commands) == 1


def test_unreachable_solver_error_names_the_settings():
    def solver(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(FaneditOrgError, match="refused.*FLARESOLVERR_URL, CHALLENGE_SOLVER"):
        _source(Site(), solver).get_entry(RATING_KEY)


def test_long_rate_limit_is_a_source_error():
    def site(request):
        return httpx.Response(429, headers={"retry-after": "3600"})

    source = _source(site, Solver())

    for _ in range(2):
        with pytest.raises(FaneditOrgError):
            source.get_entry(RATING_KEY)


def test_url_setting_builds_the_clearance_transport():
    source = FaneditOrg(FaneditOrgConfig(flaresolverr_url=SERVICE_URL))

    assert isinstance(source.client._transport, FanEditClearanceTransport)


def test_byparr_solve_is_reused():
    site = Site()

    def byparr(request):
        command = json.loads(request.content)
        solution = {
            "url": command["url"],
            "userAgent": "Mozilla/5.0 Firefox/140.0",
            # Byparr names a cookie's expiry differently.
            "cookies": [{"name": "clearance", "value": "ok", "domain": ".fanedit.org", "expires": -1}],
            "response": DETAIL_PAGE_HTML,
        }
        return httpx.Response(200, json={"status": "ok", "solution": solution})

    source = _source(site, byparr, kind="byparr")

    assert source.get_entry(RATING_KEY) is not None
    assert source.get_entry(RATING_KEY) is not None
    assert len(site.requests) == 3


@pytest.mark.parametrize(
    ("setting", "solver_class"),
    [("flaresolverr", "_FlareSolverrSolver"), (" ByParr ", "_ByparrSolver")],
)
def test_solver_setting_picks_the_service(setting, solver_class):
    source = FaneditOrg(FaneditOrgConfig(flaresolverr_url=SERVICE_URL, solver=setting))

    assert type(source.client._transport.solver).__name__ == solver_class


def test_unknown_solver_stops_startup():
    with pytest.raises(ConfigError, match="CHALLENGE_SOLVER"):
        FaneditOrg(FaneditOrgConfig(solver="nope"))


def test_solver_env_vars_reach_the_source(monkeypatch):
    monkeypatch.setenv("FLARESOLVERR_URL", SERVICE_URL)
    monkeypatch.setenv("CHALLENGE_SOLVER", "byparr")
    monkeypatch.setenv("FLARESOLVERR_TIMEOUT", "120")

    class EnvConfig(Config):
        TESTING = False

    app = create_app(EnvConfig)
    [client] = app.extensions["metadata_provider"].clients_by_category["movie"]
    config = client._client.config

    assert (config.flaresolverr_url, config.solver, config.flaresolverr_timeout) == (
        SERVICE_URL,
        "byparr",
        120.0,
    )
    assert "FANEDIT_ORG_FLARESOLVERR_URL" not in create_app(TestConfig).config


def test_empty_url_means_a_plain_client():
    source = FaneditOrg(FaneditOrgConfig(flaresolverr_url=""))
    assert not isinstance(source.client._transport, FanEditClearanceTransport)


def test_a_local_solver_is_the_default():
    assert FaneditOrgConfig().flaresolverr_url == "http://localhost:8191/v1"
    assert isinstance(FaneditOrg().client._transport, FanEditClearanceTransport)


def test_invalid_service_url_stops_startup():
    with pytest.raises(ConfigError):
        FaneditOrg(FaneditOrgConfig(flaresolverr_url="not a url"))


def test_single_result_redirect_is_not_fetched_twice():
    source = FaneditOrg(FaneditOrgConfig(flaresolverr_url=""))
    with respx.mock as mock:
        mock.get(url__startswith="https://fanedit.org/fanedit-search/").mock(
            return_value=httpx.Response(302, headers={"location": DETAIL_URL})
        )
        detail = mock.get(DETAIL_URL).mock(
            return_value=httpx.Response(200, html=DETAIL_PAGE_HTML)
        )

        [candidate] = source.search("star wars despecialized", ignore_score=50)
        assert source.get_entry(candidate.upstream_id) is not None

    assert detail.call_count == 1


def _persisting_source(site, solver, path):
    transport = build_clearance_transport(
        ["fanedit.org"],
        SERVICE_URL,
        clearance_file=path,
        transport=httpx.MockTransport(site),
        solver_transport=httpx.MockTransport(solver),
    )
    return FaneditOrg(FaneditOrgConfig(), client=httpx.Client(transport=transport))


def test_saved_clearance_is_reused_after_a_restart(tmp_path):
    path = tmp_path / "cache" / "clearance.json"
    site, solver = Site(), Solver()
    assert _persisting_source(site, solver, path).get_entry(RATING_KEY) is not None
    assert path.stat().st_mode & 0o077 == 0

    assert _persisting_source(site, solver, path).get_entry(RATING_KEY) is not None
    assert len(solver.commands) == 1


def test_expired_saved_cookie_is_solved_again(tmp_path):
    path = tmp_path / "clearance.json"
    cookie = {"name": "clearance", "value": "ok", "domain": ".fanedit.org", "expiry": 1}
    path.write_text(json.dumps({"fanedit.org": {"user_agent": "UA", "cookies": [cookie]}}))
    solver = Solver()

    assert _persisting_source(Site(), solver, path).get_entry(RATING_KEY) is not None
    assert len(solver.commands) == 1


def test_refused_clearance_is_removed_from_the_file(tmp_path, caplog):
    path = tmp_path / "clearance.json"
    source = _persisting_source(Site(accepts_cookie=False), Solver(), path)
    source.get_entry(RATING_KEY)
    assert not path.exists() or json.loads(path.read_text()) == {}
    assert "still challenged" in caplog.text


@pytest.mark.parametrize("content", ["not json", "[]", '{"fanedit.org": {}}'])
def test_unreadable_clearance_file_is_ignored(tmp_path, content):
    path = tmp_path / "clearance.json"
    path.write_text(content)
    solver = Solver()

    assert _persisting_source(Site(), solver, path).get_entry(RATING_KEY) is not None
    assert len(solver.commands) == 1


def test_unwritable_clearance_file_does_not_fail_requests(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    source = _persisting_source(Site(), Solver(), blocker / "clearance.json")

    assert source.get_entry(RATING_KEY) is not None
    assert "Could not save the clearance" in caplog.text
