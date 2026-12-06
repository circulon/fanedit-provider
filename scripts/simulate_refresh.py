#!/usr/bin/env python
"""
Simulates a Plex full library refresh, to watch the challenge cookies being
cached and requests queueing behind a solve.

Starts a solver container and the provider (under gunicorn), then asks the
provider for the metadata of every listing in the test fixture pages, several
at once. The provider is then restarted and asked again, to show the saved
cookies being reused. Both logs are shown as they happen, with a summary of
each round.

This makes real requests to fanedit.org. It needs Docker and the project's
virtualenv:

    .venv/bin/python scripts/simulate_refresh.py
    .venv/bin/python scripts/simulate_refresh.py --solver flaresolverr
    .venv/bin/python scripts/simulate_refresh.py --solver-url http://localhost:8191/v1

The fixture pages don't hold their own addresses, so each is worked out from
the page's title (the search page's rows do link to theirs). One that has
since moved or been removed answers 404.

The saved cookies go to a temporary file, so your own are left alone.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from zipfile import ZipFile

import httpx
from lxml import html as lxml_html

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.client.source.movie.fanedit_org import FaneditOrg  # noqa: E402
from app.helper.constants import URL_PREFIX_METADATA  # noqa: E402

ARCHIVE = ROOT / "tests" / "fixtures" / "fanedit_org_pages.zip"
IMAGES = {
    "byparr": "ghcr.io/thephaseless/byparr:latest",
    "flaresolverr": "ghcr.io/flaresolverr/flaresolverr:latest",
}
CONTAINER = f"fanedit-refresh-sim-{os.getpid()}"

_started = time.monotonic()
_print_lock = threading.Lock()


def say(source: str, text: str) -> None:
    with _print_lock:
        print(f"{time.monotonic() - _started:7.1f}s {source:<8} | {text}", flush=True)


class Log:
    """Shows a process's output as it arrives and keeps it for the summary."""

    def __init__(self, source: str, command: list[str], env: dict[str, str] | None = None):
        self.lines: list[str] = []
        self.process = subprocess.Popen(
            command, cwd=ROOT, env=env, text=True, errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        self._reader = threading.Thread(target=self._read, args=(source,), daemon=True)
        self._reader.start()

    def _read(self, source: str) -> None:
        for line in self.process.stdout:
            line = line.rstrip()
            self.lines.append(line)
            # The provider's own timestamp repeats the elapsed time shown.
            say(source, re.sub(r"^\d{4}-\d\d-\d\d [\d:,]+ ", "", line))

    def count(self, text: str, since: int = 0) -> int:
        return sum(text in line for line in self.lines[since:])

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self._reader.join(timeout=5)


def fixture_urls() -> list[str]:
    """The fanedit.org address of every listing in the fixture pages."""
    urls: dict[str, None] = {}  # an ordered set
    with ZipFile(ARCHIVE) as archive:
        for name in archive.namelist():
            root = lxml_html.fromstring(archive.read(name))
            if name.startswith("search-"):
                for href in root.xpath('//div[contains(@class,"jrListingTitle")]/a/@href'):
                    urls[str(httpx.URL(FaneditOrg.base_url).join(href))] = None
                continue
            title = " ".join(root.xpath("string(//h1)").split()).lower()
            slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", title)).strip("-")
            if slug:
                urls[f"{FaneditOrg.base_url}/{slug}/"] = None
    return list(urls)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_http(url: str, what: str, log: Log | None, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log is not None and log.process.poll() is not None:
            raise SystemExit(f"{what} stopped while starting - see its output above")
        try:
            httpx.get(url, timeout=2)
            return
        except httpx.HTTPError:
            time.sleep(0.5)
    raise SystemExit(f"{what} didn't answer at {url} within {timeout:.0f}s")


def start_solver(solver: str) -> tuple[str, Log]:
    """Runs a solver container of its own; returns its API URL and log."""
    port = free_port()
    say("sim", f"Starting {solver} ({IMAGES[solver]}) on port {port}")
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", CONTAINER, "-p", f"127.0.0.1:{port}:8191", IMAGES[solver]],
        check=True, stdout=subprocess.DEVNULL,
    )
    log = Log("solver", ["docker", "logs", "-f", CONTAINER])
    wait_for_http(f"http://127.0.0.1:{port}/", solver, log)
    return f"http://127.0.0.1:{port}/v1", log


def start_provider(args: argparse.Namespace, solver_url: str, clearance_file: Path) -> tuple[str, Log]:
    port = free_port()
    env = {
        **os.environ,
        # These override a local .env.
        "PORT": str(port),
        "WORKERS": str(args.workers),
        "THREADS": str(args.threads),
        "LOG_LEVEL": "INFO",
        "FLARESOLVERR_URL": solver_url,
        "CHALLENGE_SOLVER": args.solver,
        "CLEARANCE_FILE": str(clearance_file),
        "PYTHONUNBUFFERED": "1",
    }
    log = Log("provider", [sys.executable, "-m", "gunicorn", "wsgi:app"], env=env)
    base = f"http://127.0.0.1:{port}"
    wait_for_http(f"{base}/health", "The provider", log)
    return base, log


def refresh(base: str, urls: list[str], concurrency: int) -> list[tuple[str, int | str, float]]:
    """Asks for every listing's metadata, ``concurrency`` at a time."""

    def fetch(url: str) -> tuple[str, int | str, float]:
        name = url.rstrip("/").rsplit("/", 1)[-1]
        key = FaneditOrg._url_to_rating_key(url)
        say("plex", f"-> {name}")
        sent = time.monotonic()
        try:
            status: int | str = httpx.get(f"{base}{URL_PREFIX_METADATA}/{key}", timeout=300).status_code
        except httpx.HTTPError as exc:
            status = type(exc).__name__
        took = time.monotonic() - sent
        say("plex", f"<- {status} after {took:.1f}s  {name}")
        return name, status, took

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return list(pool.map(fetch, urls))


def run_round(
    title: str, args: argparse.Namespace, solver_url: str, solver_log: Log | None,
    clearance_file: Path, urls: list[str],
) -> dict:
    say("sim", f"===== {title} =====")
    base, provider = start_provider(args, solver_url, clearance_file)
    mark = len(solver_log.lines) if solver_log else 0
    try:
        began = time.monotonic()
        results = refresh(base, urls, args.concurrency)
        took = time.monotonic() - began
    finally:
        provider.stop()

    statuses: dict[int | str, int] = {}
    for _, status, _ in results:
        statuses[status] = statuses.get(status, 0) + 1
    return {
        "title": title,
        "requests": len(results),
        "statuses": statuses,
        "seconds": took,
        "slowest": max(t for _, _, t in results),
        "restored": provider.count("Reusing the saved clearance"),
        "solves": provider.count("Challenged: asking"),
        "solved": provider.count("] Solved "),
        "failed": provider.count("Solve failed"),
        "browser_pages": provider.count("still challenged"),
        "solver_lines": len(solver_log.lines) - mark if solver_log else None,
        "saved": clearance_file.exists(),
    }


def summarise(rounds: list[dict]) -> bool:
    """Prints each round's counts and what they show; True if all is well."""
    print()
    for r in rounds:
        statuses = ", ".join(f"{count} x {status}" for status, count in r["statuses"].items())
        print(f"{r['title']}")
        print(f"  metadata requests      {r['requests']} in {r['seconds']:.1f}s (slowest {r['slowest']:.1f}s)")
        print(f"  answers                {statuses}")
        print(f"  saved cookies reused   {'yes' if r['restored'] else 'no'}")
        print(f"  solves started         {r['solves']} ({r['solved']} solved, {r['failed']} failed)")
        print(f"  browser's page used    {r['browser_pages']}")

    first, second = rounds[0], rounds[-1]
    print()
    if not first["solves"]:
        print("NOT TESTED: fanedit.org didn't challenge any request, so there was nothing to cache or queue.")
        return False

    checks = [
        ("Concurrent requests shared one solve", first["solves"] == 1),
        ("The solve worked", first["solved"] >= 1 and not first["failed"]),
        ("Cookies were saved", first["saved"]),
        ("Saved cookies were reused after a restart", bool(second["restored"])),
        ("No new solve after the restart", second["solves"] == 0),
        ("The site accepted the cookies on reuse", not (first["browser_pages"] or second["browser_pages"])),
        ("No request was answered with a server error",
         all(s in (200, 404) for r in rounds for s in r["statuses"])),
    ]
    for label, passed in checks:
        print(f"  {'PASS' if passed else 'FAIL'}  {label}")
    return all(passed for _, passed in checks)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--solver", choices=IMAGES, default="byparr", help="default: byparr")
    parser.add_argument("--solver-url", help="use a solver that is already running; its log isn't shown")
    parser.add_argument("--concurrency", type=int, default=8, help="requests sent at once (default: 8)")
    parser.add_argument("--workers", type=int, default=1, help="gunicorn WORKERS (default: 1)")
    parser.add_argument("--threads", type=int, default=8, help="gunicorn THREADS (default: 8)")
    args = parser.parse_args()

    urls = fixture_urls()
    say("sim", f"{len(urls)} listings from the fixture pages, {args.concurrency} requests at a time")

    solver_log = None
    try:
        if args.solver_url:
            solver_url = args.solver_url
        else:
            solver_url, solver_log = start_solver(args.solver)
        with tempfile.TemporaryDirectory() as directory:
            clearance_file = Path(directory) / "clearance.json"
            rounds = [
                run_round(title, args, solver_url, solver_log, clearance_file, urls)
                for title in ("Round 1: no saved cookies", "Round 2: provider restarted")
            ]
        return 0 if summarise(rounds) else 1
    finally:
        if not args.solver_url:
            subprocess.run(["docker", "rm", "-f", CONTAINER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if solver_log:
            solver_log.stop()


if __name__ == "__main__":
    raise SystemExit(main())
