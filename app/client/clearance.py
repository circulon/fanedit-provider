"""
httpx-clearway's ClearanceTransport, adapted to this provider.

Requests go to the site with plain HTTPX. Only when one is answered with a
challenge does a solver's browser (FlareSolverr's or Byparr's) visit the
page; its cookies and user agent are then reused by later requests. The
transport also makes concurrent requests wait for one solve, honours a 429's
Retry-After, and after a solve that didn't work waits before trying another.

This module adds saving the cookies to a file, so a restart doesn't need a new
solve, and logging each solve. Both use httpx-clearway internals, so its
version is pinned to the minor release (see pyproject.toml).
"""
from __future__ import annotations

from collections.abc import Iterable
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time

import httpx
from httpx_clearway import ByparrConfig, FlareSolverrConfig
from httpx_clearway.exceptions import ClearwayError, ResolverError
from httpx_clearway.resolvers.clearance import ClearanceTransport, _Clearance

logger = logging.getLogger(__name__)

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
    """ClearanceTransport that raises httpx errors, logs each solve and, with
    ``clearance_file``, keeps each host's cookies across restarts."""

    def __init__(self, *, clearance_file: str | Path | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._file = Path(clearance_file).expanduser() if clearance_file else None
        self._file_lock = threading.Lock()
        self._load()
        self._saved = self._current()
        self._log_solves()

    def _log_solves(self) -> None:
        solve = self.solver.solve

        def logged(url: httpx.URL, **kwargs):
            logger.info("Challenged: asking %s to solve %s", self.solver.name, url)
            started = time.monotonic()
            try:
                solution = solve(url, **kwargs)
            except Exception as exc:
                logger.warning(
                    "Solve failed after %.0fs; none is tried again for %.0fs: %s",
                    time.monotonic() - started, self.cooldown, exc,
                )
                raise
            logger.info("Solved %s in %.0fs", url.host, time.monotonic() - started)
            return solution

        self.solver.solve = logged

    def _current(self) -> dict[str, _Clearance]:
        return {host: c for host, state in self._hosts.items() if (c := state.clearance) is not None}

    def _load(self) -> None:
        """Restore saved clearances. Expired cookies are never sent, and a
        clearance the site no longer accepts is solved again when challenged."""
        if self._file is None:
            return
        try:
            saved = json.loads(self._file.read_text(encoding="utf-8"))
            for host, entry in saved.items():
                if host not in self._hosts:
                    continue
                cookies = tuple(
                    {**c, "name": str(c["name"]), "value": str(c["value"])} for c in entry["cookies"]
                )
                self._hosts[host].save(_Clearance(str(entry["user_agent"]), cookies, time.monotonic()))
                logger.info("Reusing the saved clearance for %s", host)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Ignoring unreadable clearance file %s: %s", self._file, exc)

    def _store(self) -> None:
        """Write the clearances to the file, if they changed."""
        if self._file is None:
            return
        with self._file_lock:
            current = self._current()
            if current == self._saved:
                return
            self._saved = current
            data = {
                host: {"user_agent": c.user_agent, "cookies": list(c.cookies)}
                for host, c in current.items()
            }
            temp = None
            try:
                self._file.parent.mkdir(parents=True, exist_ok=True)
                # Replaced in one step, and readable by this user only.
                handle, temp = tempfile.mkstemp(dir=self._file.parent, suffix=".tmp")
                with os.fdopen(handle, "w", encoding="utf-8") as out:
                    json.dump(data, out)
                os.replace(temp, self._file)
            except (OSError, TypeError, ValueError) as exc:
                logger.warning("Could not save the clearance to %s: %s", self._file, exc)
                if temp is not None:
                    Path(temp).unlink(missing_ok=True)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = super().handle_request(request)
        except ResolverError as exc:
            raise ClearanceError(f"{exc}. {_SOLVER_HINT}", request=request) from exc
        except ClearwayError as exc:
            raise ClearanceError(str(exc), request=request) from exc
        finally:
            self._store()
        if response.extensions.get("clearance") != "browser":
            return response
        logger.warning(
            "%s still challenged %s with the solved cookies; using the browser's page",
            request.url.host, request.url,
        )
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
    clearance_file: str | Path | None = None,
    transport: httpx.BaseTransport | None = None,
    solver_transport: httpx.BaseTransport | None = None,
) -> FanEditClearanceTransport:
    """``solver``: "flaresolverr" or "byparr", the service at ``service_url``.
    ``timeout``: seconds to wait for it to solve a page.
    ``clearance_file``: where cookies are kept across restarts; None or empty
    keeps them in memory only.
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
        clearance_file=clearance_file,
    )
