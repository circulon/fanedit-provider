# FanEdit Metadata Provider

[![version](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fcirculon%2Ffanedit-provider%2Fmaster%2Fpyproject.toml&query=%24.project.version&label=version&color=blue)](https://github.com/circulon/fanedit-provider)
[![Docker Pulls](https://img.shields.io/docker/pulls/circulon/fanedit-provider)](https://hub.docker.com/r/circulon/fanedit-provider/tags)
[![License: MIT](https://img.shields.io/github/license/circulon/fanedit-provider)](https://github.com/circulon/fanedit-provider/blob/master/LICENSE)
[![docker-hub build status](https://img.shields.io/github/actions/workflow/status/circulon/fanedit-provider/docker_hub.yml?label=docker%20build)](https://github.com/circulon/fanedit-provider/actions/workflows/docker_hub.yml)


A Plex-compatible Custom Metadata Provider for FanEdit movies using the FanEdit.org Database (IFDB).

Based on the template [plex-metadata-provider](https://github.com/circulon/plex-metadata-provider).

**You also need a challenge solver:** fanedit.org uses Cloudflare browser checks to block bots and scrapers, so the
provider needs a [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) (or
[Byparr](https://github.com/ThePhaseless/Byparr)) service to get past them. The [Quickstart](#quickstart) sets both up;
with Docker Compose it is one file and one command.

## Table of Contents

- [Quickstart](#quickstart)
  - [1. Start the challenge solver](#1-start-the-challenge-solver)
  - [2. Start the provider](#2-start-the-provider)
    - [Docker Compose](#docker-compose)
    - [Docker CLI](#docker-cli)
    - [From source](#from-source)
    - [Check it is running](#check-it-is-running)
  - [3. Add the provider and agent to Plex](#3-add-the-provider-and-agent-to-plex)
  - [4. Add or update a library](#4-add-or-update-a-library)
- [Matching your movies](#matching-your-movies)
- [What Plex shows](#what-plex-shows)
- [Options](#options)
  - [Entry content](#entry-content)
  - [Search](#search)
  - [FanEdit.org](#faneditorg)
  - [Challenge solver](#challenge-solver)
  - [Server and logging](#server-and-logging)
  - [Caching (search and entry)](#caching-search-and-entry)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Changes](#changes)

## Quickstart

Start the challenge solver, start the provider, add it to Plex, then select it in a library.

**Easiest:** with [Docker Compose](#docker-compose), steps 1 and 2 are one file and one command.

### 1. Start the challenge solver

**Using Docker Compose?** Skip to [Docker Compose](#docker-compose): its file starts the solver too.

For the Docker CLI or running from source, start FlareSolverr with Docker:

> **Already run a solver for other containers?** Don't start another, and skip the `fanedit` network: it is optional.
> See [Docker CLI](#docker-cli) for pointing the provider at your solver.

```sh
docker network create fanedit
docker run -d --name flaresolverr --network fanedit -p 127.0.0.1:8191:8191 --restart unless-stopped ghcr.io/flaresolverr/flaresolverr:latest
```

Check it (it can take a few seconds to start):

```sh
curl http://localhost:8191/health
```

It has no access token, so don't expose it to the internet. To use Byparr instead, or a solver you already run, see
[Challenge solver](#challenge-solver). To run FlareSolverr without Docker, follow
[its install instructions](https://github.com/FlareSolverr/FlareSolverr#installation).

### 2. Start the provider

Use the Docker image (recommended) or run it [from source](#from-source). The image is built for `linux/amd64` and
`linux/arm64` (e.g. Raspberry Pi 4/5 on a 64-bit OS, ARM NAS devices).

The default port is `32900`.

#### Docker Compose

This starts the solver and the provider together. Save it as `docker-compose.yml`:

> **Already run a solver for other containers?** The `fanedit` network isn't needed, and neither is the `flaresolverr`
> service below: remove it, set `FLARESOLVERR_URL` to your solver's address, and make sure the provider can reach it
> (e.g. by joining the solver's network).

```yaml
services:
    fanedit-provider:
        image: circulon/fanedit-provider
        ports:
            - "32900:32900"
        environment:
            FLARESOLVERR_URL: http://flaresolverr:8191/v1
        volumes:
            - clearance:/home/appuser/.cache/fanedit-provider
        restart: unless-stopped
    flaresolverr:
        image: ghcr.io/flaresolverr/flaresolverr:latest
        restart: unless-stopped
volumes:
    clearance:
```

then start it:

```sh
docker compose up -d
```

Add any [option](#options) you want to change under `environment:`.

To update to the latest images:

```sh
docker compose pull && docker compose up -d
```

#### Docker CLI

[Start the solver](#1-start-the-challenge-solver) first, then:

> **Already run a solver for other containers?** The `fanedit` network is optional. In the command below, set
> `FLARESOLVERR_URL` to your solver's address, and either replace `fanedit` with the solver's network or, if its port
> is published on the host's LAN address, leave out `--network` and use `http://<host_ip>:8191/v1`.

```sh
docker run -d \
    -p 32900:32900 \
    --name fanedit-provider \
    --network fanedit \
    -e FLARESOLVERR_URL=http://flaresolverr:8191/v1 \
    -v fanedit-clearance:/home/appuser/.cache/fanedit-provider \
    --restart unless-stopped \
    circulon/fanedit-provider
```

Add `-e NAME=value` for each [option](#options) you want to change.

The image carries an `org.opencontainers.image.icon` label for Docker management GUIs that read it (e.g. Unraid,
Portainer, dashboard tools), pointing to
`https://raw.githubusercontent.com/circulon/fanedit-provider/master/provider-logo.png`.

#### From source

Use this to run the provider without Docker, e.g. in a Proxmox VM or LXC container. You need Python 3.11 or newer, git
and a [running solver](#1-start-the-challenge-solver). With the solver on the same machine, the default settings find it.

1. Clone the repository

   ```sh
   git clone https://github.com/circulon/fanedit-provider.git
   cd fanedit-provider
   ```

2. Create and activate a virtual environment (recommended)

   ```sh
   python3 -m venv .venv
   source .venv/bin/activate
   ```

   On Windows, activate it with `.venv\Scripts\activate`.

3. Install the requirements

   ```sh
   pip install -r requirements.txt
   ```

4. Create your `.env` file and edit it as needed (see [Options](#options))

   ```sh
   cp .env.example .env
   ```

5. Start the provider

   ```sh
   python run.py
   ```

`python run.py` uses Flask's development server. For an always-on install on Linux or macOS, start it with gunicorn
instead (installed with the requirements, and what the Docker image uses):

```sh
gunicorn wsgi:app
```

Neither command restarts the provider after a crash or reboot, so run it under a process manager such as systemd if you
need that.

To build and run your own Docker image from the clone instead, use the included compose file, which starts FlareSolverr
too (no need for step 1):

```sh
docker compose up -d --build
```

#### Check it is running

```sh
curl http://localhost:32900/health
```

It should answer `{"status":"ok"}`.

### 3. Add the provider and agent to Plex

Each Plex Media Server (PMS) manages its own Metadata Providers and Agents. One running provider can serve several PMS
instances.

In Plex, open **Settings**, then `<server name>` -> **Metadata Agents**.

**Add the provider**

1. In the **Metadata Providers** section, click **Add Provider**
2. Enter `http://<host_ip>:32900` and click **Save**
   - `<host_ip>` is the address of the machine running the provider, as seen from PMS
   - `127.0.0.1` only works when both run directly on the same machine. If PMS runs in Docker, use the host's LAN
     address
3. `FanEdit Movies` should now be listed under Metadata Providers

**Add the agent**

1. On the same page, in the **Metadata Agents** section, click **Add Agent**
2. Name your agent, e.g. `Fanedit Movies`
3. Select `FanEdit Movies` as the primary provider
4. Optional but recommended additional providers:
   - `Plex NFO Movie` - a fallback for extra details from `.nfo` files
   - `Plex Local Media` - use local files for posters etc.
5. Click **Save**

### 4. Add or update a library

1. Add a new movie library, or edit an existing one
2. In the **Advanced** section, select your new agent (e.g. `Fanedit Movies`)
3. Click **Add Library** or **Save**
4. For an existing library, run **Refresh All Metadata** (or rescan) to pick up the new data

Enjoy your content!

## Matching your movies

The provider searches fanedit.org by title, so name each movie as it is titled on
[fanedit.org](https://fanedit.org).

- A movie is matched automatically only when exactly one result is a close enough match
- If it isn't matched, or is matched wrongly, use **Fix Match** (or **Match**) on the movie in Plex and pick from the
  list
- The matching thresholds can be changed - see [Search](#search)
- Titles fanedit.org files as `Name, The` are shown as `The Name` and sorted under `Name`

## What Plex shows

Taken from the movie's fanedit.org listing, approved or unapproved, where the listing has it:

| In Plex | From the listing |
| --- | --- |
| Title, original title | Title, original movie or show |
| Release date, duration | Fanedit release date and running time |
| Director | Faneditor, with the role "Fan Editor" |
| Genres | Genres and the fanedit type |
| Ratings | Trusted Reviewer rating (critic) and user rating (audience) |
| Posters | Listing poster, photos and cover art |
| IMDb ID | IMDb link |
| Summary | Synopsis, then the details, changes and notes (see [Entry content](#entry-content)) |

Details of the editor's own release files (subtitles, HD, surround sound, special features) are left out, as they may
not match your copy.

## Options

All options are environment variables. Set them with:

- Docker CLI: `-e NAME=value`
- Docker Compose: the service's `environment:` section
- From source: your `.env` file, or the shell environment (which takes priority over `.env`)

Restart the provider after a change. For true/false options, `true`, `1`, `yes` or `on` mean true.

### Entry content

| Variable | Default | Description |
| --- | --- | --- |
| `INCLUDE_EXTRA_IN_SUMMARY` | `true` | Add the edit's details (type, franchise, awards, original release etc), list of changes and notes to the summary. The fanedit type is always added as a genre |

### Search

Thresholds are title match scores from 0 to 100.

| Variable | Default | Description |
| --- | --- | --- |
| `MINIMUM_EXACT_SCORE` | `90` | Score needed for an automatic match. Nothing is matched if no result, or more than one, reaches it |
| `MINIMUM_MANUAL_SCORE` | `70` | Score needed to be listed in the **Fix Match** / **Match** dialog |

### FanEdit.org

| Variable | Default | Description |
| --- | --- | --- |
| `FANEDIT_ORG_TIMEOUT` | `25` | Seconds to wait for fanedit.org to respond |
| `FANEDIT_ORG_CONNECT_TIMEOUT` | `5` | Seconds to wait for a connection (fails fast when the site is down) |
| `FANEDIT_ORG_MAX_CANDIDATES` | `25` | Maximum results considered per search |
| `FANEDIT_ORG_MATCH_TYPE` | `all` | fanedit.org keyword match mode: `all`, `any` or `exact` |
| `PROVIDER_USER_AGENT_URL` | this repository's URL | Contact URL in the user agent sent to fanedit.org (empty to leave it out) |

### Challenge solver

fanedit.org can answer requests with a Cloudflare browser check. To get past it the provider uses a separate solver
service, FlareSolverr (set up in the [Quickstart](#1-start-the-challenge-solver)) or Byparr. Without one, challenged
requests fail and no metadata can be gathered for them.

| Variable | Default | Description |
| --- | --- | --- |
| `FLARESOLVERR_URL` | `http://localhost:8191/v1` | The solver's address, for either service. Empty = never use a solver |
| `CHALLENGE_SOLVER` | `flaresolverr` | Which service is at that address: `flaresolverr` or `byparr` |
| `FLARESOLVERR_TIMEOUT` | `90` | Seconds to wait for a page to be solved, for either service |
| `CLEARANCE_FILE` | `~/.cache/fanedit-provider/clearance.json` | Where solved cookies are kept across restarts. Empty = memory only |

From a provider running in Docker, `localhost` is the provider's own container: set `FLARESOLVERR_URL` to the solver's
service or container name, as in the Quickstart.

#### Using Byparr instead

**Docker Compose:** replace the `flaresolverr` service (keeping the `volumes:` section at the end) with:

```yaml
    byparr:
        image: ghcr.io/thephaseless/byparr:latest
        shm_size: 1g
        restart: unless-stopped
```

and set these in the provider's `environment:`:

```yaml
            FLARESOLVERR_URL: http://byparr:8191/v1
            CHALLENGE_SOLVER: byparr
```

**Docker CLI or from source:** start Byparr instead of FlareSolverr (if you already started FlareSolverr, remove it with
`docker rm -f flaresolverr` and skip the first command):

```sh
docker network create fanedit
docker run -d --name byparr --network fanedit -p 127.0.0.1:8191:8191 --shm-size=1g --restart unless-stopped ghcr.io/thephaseless/byparr:latest
```

Check it: `curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8191/openapi.json`

Then set `CHALLENGE_SOLVER=byparr`, and for the provider in Docker also `FLARESOLVERR_URL=http://byparr:8191/v1`.

Both solvers use port `8191`. To run both, publish one on another port, e.g. `-p 127.0.0.1:8192:8191`.

#### How it behaves

The solver is only contacted when a request is challenged. It visits the page once and its cookies and user agent are
reused for later requests, including after a restart, until they expire or fanedit.org challenges them.

- Reused cookies are sent with [curl_cffi](https://github.com/lexiforest/curl_cffi), imitating the solver's browser
- Requests that arrive during a solve wait for it
- If a solve doesn't get past the challenge, no other is tried for 5 minutes
- After a `429` with `Retry-After`, requests wait until that time has passed
- Each worker process keeps its own cookies and solves for itself, so leave `WORKERS` at `1`
- In Docker, keep the volume on `/home/appuser/.cache/fanedit-provider` so a new container reuses the cookies
- Each solve is logged, as is its result

The provider talks to the solver with [httpx-clearway](https://github.com/circulon/httpx-clearway), which is installed
with the other requirements.

### Server and logging

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `32900` | Port to listen on. In Docker, change the port mapping to match, e.g. `-e PORT=8080 -p 8080:8080` |
| `WORKERS` | `1` | Worker processes (gunicorn and Docker only). Each runs its own challenge solves |
| `THREADS` | `8` | Request threads per worker (gunicorn and Docker only) |
| `LOG_LEVEL` | `INFO` | e.g. `DEBUG`, `INFO`, `WARNING` |
| `DEBUG` | `false` | Flask debug mode, `python run.py` only. Leave off: the debugger lets anyone who can reach it run code |

### Caching (search and entry)

Results are cached to reduce requests to fanedit.org. The caches are per worker process.

| Variable | Default | Description |
| --- | --- | --- |
| `ENTRY_CACHE_TTL_SECONDS` | `60` | Seconds entries are cached for |
| `ENTRY_CACHE_MAX_SIZE` | `200` | Number of entries held |
| `SEARCH_CACHE_TTL_SECONDS` | `60` | Seconds search results are cached for |
| `SEARCH_CACHE_MAX_SIZE` | `100` | Number of searches held |

## Troubleshooting

Check the provider's log first: `docker logs fanedit-provider` (with Compose, `docker compose logs fanedit-provider`),
or the terminal when running from source. Set `LOG_LEVEL=DEBUG` for more detail.

| Problem | What to check |
| --- | --- |
| Plex can't add the provider | The provider is [running](#check-it-is-running), and the address and port are reachable from PMS |
| Log shows a Cloudflare challenge or `403 Forbidden` | [Start a challenge solver](#1-start-the-challenge-solver) and check the [solver settings](#challenge-solver) |
| A solver is running but requests still fail | `FLARESOLVERR_URL` is reachable from the provider and `CHALLENGE_SOLVER` names the right service. After a failed solve, none is tried again for 5 minutes |
| Log says `Cannot connect to FlareSolverr` (or Byparr), `No reply in time` or `Check that service_url` | See [The solver can't be reached](#the-solver-cant-be-reached) |
| Log often says `still challenged ... with the solved cookies` | fanedit.org is refusing the solver's cookies when they're reused. Try the other [solver](#challenge-solver) |
| `503` responses | fanedit.org is down, erroring or blocking the request. These aren't cached, so try again later |
| A movie isn't matched | See [Matching your movies](#matching-your-movies). The log lists each result's score |
| The provider stops at startup with `ConfigError` | An option has an invalid value; the message names it |

### The solver can't be reached

The solver is a separate service: it isn't installed with the provider, so [start one](#1-start-the-challenge-solver) first. When the
provider needs it and can't use it, the log says why, for example:

```
Upstream source unavailable for ...: fanedit.org search request failed for ...: FlareSolverr could not solve fanedit.org: ConnectError: ... Cannot connect to FlareSolverr at http://localhost:8191/v1: check that it is installed and running, ...
```

To fix it:

1. Check the solver is running: `curl http://localhost:8191/health` for FlareSolverr, or
   `curl http://localhost:8191/openapi.json` for Byparr.
2. Set `FLARESOLVERR_URL` to the full address, including `/v1`. From a provider running in Docker, `localhost` is the
   provider's own container: use the solver's service or container name, such as `http://flaresolverr:8191/v1`. With the
   Docker CLI, both containers must be on the same network: `docker network connect fanedit flaresolverr` adds an
   existing solver to it.
3. Set `CHALLENGE_SOLVER` to match the service at that address.
4. Restart the provider if you changed a setting. If you only started the solver, it is tried again after 5 minutes (or
   at once after a restart); until then the log only reports the Cloudflare challenge.

## Development

```sh
pip install -r requirements-dev.txt
pytest
```

`tests/test_fanedit_org_pages.py` checks what is extracted from saved fanedit.org pages. They are in
`tests/fixtures/fanedit_org_pages.zip`, each named for what it tests. To change one, unzip the archive, edit, and zip
the files again without folders.

`scripts/simulate_refresh.py` simulates a full library refresh, to check that concurrent requests share one solve and
that the saved cookies are reused after a restart:

```sh
python scripts/simulate_refresh.py
```

It needs Docker, and makes real requests to fanedit.org. It starts its own Byparr container and provider, requests the
listings in the fixture pages 8 at a time, then restarts the provider and requests them again. Both logs are shown,
followed by a summary of each round. Run it with `--help` for the options, such as `--solver flaresolverr` or
`--concurrency 1`.

## Changes

### 1.4.0
- Solved cookies are saved and reused after a restart, until they expire or fanedit.org challenges them
- New option: `CLEARANCE_FILE`, where the cookies are saved (empty = memory only)
- `WORKERS` now defaults to `1` and `THREADS` to `8`, so requests share one solve instead of each worker running its own
- Each solve is logged with how long it took, as is a page still challenged after one
- The included `docker-compose.yml` keeps the cookies in a `clearance` volume
- Added `scripts/simulate_refresh.py` to check cookie reuse and request queueing
- When upgrading: if you set `WORKERS` or `THREADS` yourself, change them to `1` and `8`. With Docker, add the volume
  shown in the [Quickstart](#2-start-the-provider) to keep the cookies when the container is replaced

### 1.3.2
- Fixed Unapproved Fanedit listings having no director, original title, fanedit type genre, release date, duration or synopsis
- Fixed a search with a single match returning only its title, poster and year
- Titles filed as `Name, The` are now shown as `The Name` and sorted under `Name`
- Fixed missing Trusted Reviewer ratings, gallery posters, some IMDb IDs and Vimeo trailers
- Fixed trailers whose YouTube embed holds a whole link
- Fixed search results with no year for dates such as `10-29-2024`
- Fanedit types are spelled one way (`FanFix`, `FanMix`), so each is a single genre
- A "0 minutes" running time is no longer used as the duration
- Refresh metadata in Plex to update movies already in your library

### 1.3.1
- The summary now includes the edit's details (type, franchise, awards, original release etc) and notes, when `INCLUDE_EXTRA_IN_SUMMARY` is on
- The fanedit type is also listed as a genre, so a library can be filtered on it
- Fixed synopses being cut off at the first line break or formatting
- Refresh metadata in Plex to update movies already in your library

### 1.3.0
- fanedit.org browser checks can be solved by a FlareSolverr or Byparr service
- New options: `FLARESOLVERR_URL`, `CHALLENGE_SOLVER`, `FLARESOLVERR_TIMEOUT`, `PROVIDER_USER_AGENT_URL`
- A solver that can't be used is logged with the settings to check
- Cloudflare challenges are logged as such, with the HTTP status and Ray ID
- The user agent sent to fanedit.org now includes a contact URL
- Only fanedit.org is ever requested: other ratingKeys and off-site redirects are refused
- Fixed the fallback search finding no results
- A search that redirects to a single entry no longer fetches that page twice
- Added `httpx-clearway` and updated `gunicorn` to 27.0
- Reorganised the README: the Quickstart now sets up the solver too, with fuller troubleshooting
- The included `docker-compose.yml` now starts FlareSolverr with the provider

### 1.2.0
- Docker images now built for `linux/arm64` as well as `linux/amd64`
- Smaller, faster image build (lxml's wheels already include libxml2/libxslt)
- Sources, caches and services are now built once at startup, so config errors fail fast
- Removed a startup race condition when several requests arrived at once
- fanedit.org outages now return `503` (so Plex retries) instead of a cached "not found"
- Fail fast (5s connect timeout) when fanedit.org is down
- Automatic and manual matches for the same title share one cached search
- Simultaneous identical requests share one fanedit.org request
- Error responses keep their proper status (e.g. `405`, `400`) and no longer include internal error text
- Any option can be set by env var; tests no longer pick up a local `.env`
- The provider only advertises the types enabled in its config
- New options: `FANEDIT_ORG_TIMEOUT`, `FANEDIT_ORG_CONNECT_TIMEOUT`, `FANEDIT_ORG_MAX_CANDIDATES`, `FANEDIT_ORG_MATCH_TYPE`, `WORKERS`, `THREADS`
- A misconfigured source list now stops the app at startup with a clear error
- The user agent sent to fanedit.org now carries the full `major.minor` version (e.g. `FanEditProvider/1.1`)

### 1.1.0
- Fixed `changes` not always being included in the summary
- Use actual genres name instead of fanedit type
- Extract linked id when available (imdb)
- Get extra art/posters when available
- Extract critic (Trusted Reviewers) and user (Users) ratings
- Removed unnecessary env (config) var DEFAULT_PAGE_SIZE
- Increased FanEdit.org timeout
- Updated README

### 1.0.1
- Updated README

### 1.0.0
- Initial release
