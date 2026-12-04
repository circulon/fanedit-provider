"""
httpx-clearway's ClearanceTransport, adapted to this provider.

Requests go to the site with plain HTTPX. Only when one is answered with a
challenge does a solver's browser (FlareSolverr's or Byparr's) visit the
page; its cookies and user agent are then reused by later requests. The
transport also makes concurrent requests wait for one solve, honours a 429's
Retry-After, and after a solve that didn't work waits before trying another.
"""
from __future__ import annotations

from collections.abc import Iterable

import httpx
from httpx_clearway import ByparrConfig, FlareSolverrConfig
from httpx_clearway.exceptions import ClearwayError, ResolverError
from httpx_clearway.resolvers.clearance import ClearanceTransport

# Marks the browser's copy of a page as UTF-8 for lxml, which is given bytes
# and so ignores the response's charset.
_UTF8_BOM = b"\xef\xbb\xbf"

# Added to a solver failure, which names httpx-clearway's settings, not these.
_SOLVER_HINT = (
    "Solver settings: FLARESOLVERR_URL, CHALLENGE_SOLVER, FLARESOLVERR_TIMEOUT "
    "(see Troubleshooting in the README)"
)

_SOLVER_CONFIGS = {"flaresolverr": FlareSolverrConfig, "byparr": ByparrConfig}


class ClearanceError(httpx.TransportError):
    """A challenge couldn't be solved in time, or a rate limit couldn't be
    waited out. An httpx.HTTPError, so callers handle it like any other
    failed request."""


class FanEditClearanceTransport(ClearanceTransport):
    """ClearanceTransport that raises httpx errors."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = super().handle_request(request)
        except ResolverError as exc:
            raise ClearanceError(f"{exc}. {_SOLVER_HINT}", request=request) from exc
        except ClearwayError as exc:
            raise ClearanceError(str(exc), request=request) from exc
        if response.extensions.get("clearance") != "browser":
            return response
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            content=_UTF8_BOM + b"".join(response.stream),
            extensions=response.extensions,
        )


def build_clearance_transport(
    hosts: Iterable[str],
    service_url: str,
    *,
    solver: str = "flaresolverr",
    timeout: float = 90.0,
    connect_timeout: float = 5.0,
    transport: httpx.BaseTransport | None = None,
    solver_transport: httpx.BaseTransport | None = None,
) -> FanEditClearanceTransport:
    """``solver``: "flaresolverr" or "byparr", the service at ``service_url``.
    ``timeout``: seconds to wait for it to solve a page.
    ``transport``/``solver_transport`` replace the connections to the site and
    to the solver (for tests)."""
    return FanEditClearanceTransport(
        hosts=hosts,
        solver=_SOLVER_CONFIGS[solver](
            service_url=service_url,
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
        ),
        transport=transport,
        solver_transport=solver_transport,
    )
