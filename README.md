# FanEdit Metadata Provider

[![version](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fcirculon%2Ffanedit-provider%2Fmaster%2Fpyproject.toml&query=%24.project.version&label=version&color=blue)](https://github.com/circulon/fanedit-provider)
[![Docker Pulls](https://img.shields.io/docker/pulls/circulon/fanedit-provider)](https://hub.docker.com/r/circulon/fanedit-provider/tags)
[![License: MIT](https://img.shields.io/github/license/circulon/fanedit-provider)](https://github.com/circulon/fanedit-provider/blob/master/LICENSE)
[![docker-hub build status](https://img.shields.io/github/actions/workflow/status/circulon/fanedit-provider/docker_hub.yml?label=docker%20build)](https://github.com/circulon/fanedit-provider/actions/workflows/docker_hub.yml)


A Plex-compatible Custom Metadata Provider for FanEdit movies using the FanEdit.org Database (IFDB).

Based on the template [plex-metadata-provider](https://github.com/circulon/plex-metadata-provider).

**A note about browser checks:** fanedit.org has increased its security against bots and scrapers. If you see
Cloudflare challenge or `403 Forbidden` warnings in the provider logs, the provider will need a FlareSolverr or Byparr service (container) to
get past them. This provider automatically routes challenge requests to the solver service. The FlareSolverr is enabled by default but you will need to make it available for the provider to use it - see [Challenge solver](#challenge-solver) section for setup details.

## Table of Contents

- [Quickstart](#quickstart)
  - [1. Start the provider](#1-start-the-provider)
    - [Docker CLI](#docker-cli)
    - [Docker Compose](#docker-compose)
    - [From source](#from-source)
    - [Check it is running](#check-it-is-running)
  - [2. Add the provider and agent to Plex](#2-add-the-provider-and-agent-to-plex)
  - [3. Add or update a library](#3-add-or-update-a-library)
- [Matching your movies](#matching-your-movies)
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

There are three steps: start the provider, add it to Plex, then select it in a library.

### 1. Start the provider

Use the Docker image (recommended) or run it [from source](#from-source). The image has the defaults already set up and
is built for `linux/amd64` and `linux/arm64` (e.g. Raspberry Pi 4/5 on a 64-bit OS, ARM NAS devices).

The default port is `32900`.

#### Docker CLI

```sh
docker run -d \
    -p 32900:32900 \
    --name fanedit-provider \
    --restart unless-stopped \
    circulon/fanedit-provider
```

Add `-e NAME=value` for each [option](#options) you want to change.

#### Docker Compose

Save this as `docker-compose.yml`:

```yaml
services:
    fanedit-provider:
        image: circulon/fanedit-provider
        ports:
            - "32900:32900"
        restart: unless-stopped
```

then start it:

```sh
docker compose up -d
```

Add an `environment:` section to change any [option](#options). To include a challenge solver, use the compose file in
[Challenge solver](#2-point-the-provider-at-the-solver).

To update to the latest image:

```sh
docker compose pull && docker compose up -d
```

The image carries an `org.opencontainers.image.icon` label for Docker management GUIs that read it (e.g. Unraid,
Portainer, dashboard tools), pointing to
`https://raw.githubusercontent.com/circulon/fanedit-provider/master/provider-logo.png`.

#### From source

Use this to run without Docker, e.g. in a Proxmox VM or LXC container. You need Python 3.11 or newer and git.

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

To build and run your own Docker image from the clone instead, use the included compose file:

```sh
docker compose up -d --build
```

#### Check it is running

```sh
curl http://localhost:32900/health
```

It should answer `{"status":"ok"}`.

### 2. Add the provider and agent to Plex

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

### 3. Add or update a library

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

## Options

All options are environment variables. Set them with:

- Docker CLI: `-e NAME=value`
- Docker Compose: the service's `environment:` section
- From source: your `.env` file, or the shell environment (which takes priority over `.env`)

Restart the provider after a change. For true/false options, `true`, `1`, `yes` or `on` mean true.

### Entry content

| Variable | Default | Description |
| --- | --- | --- |
| `INCLUDE_EXTRA_IN_SUMMARY` | `true` | Add the fanedit's list of changes to the summary |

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

fanedit.org can answer requests with a Cloudflare browser check. To get past it the provider needs a separate solver
service, [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) or
[Byparr](https://github.com/ThePhaseless/Byparr), running in Docker or locally. Without one, challenged requests fail
and no metadata can be gathered for them.

| Variable | Default | Description |
| --- | --- | --- |
| `FLARESOLVERR_URL` | `http://localhost:8191/v1` | The solver's address, for either service. Empty = never use a solver |
| `CHALLENGE_SOLVER` | `flaresolverr` | Which service is at that address: `flaresolverr` or `byparr` |
| `FLARESOLVERR_TIMEOUT` | `90` | Seconds to wait for a page to be solved, for either service |

The solver is only contacted when a request is challenged.

#### 1. Run one solver

If you run the provider with Docker Compose, skip to [step 2](#2-point-the-provider-at-the-solver): its compose file
starts the solver too.

**FlareSolverr**

```sh
docker run -d --name flaresolverr -p 127.0.0.1:8191:8191 --restart unless-stopped ghcr.io/flaresolverr/flaresolverr:latest
```

Check it: `curl http://localhost:8191/health`

**Byparr**

```sh
docker run -d --name byparr -p 127.0.0.1:8191:8191 --shm-size=1g --restart unless-stopped ghcr.io/thephaseless/byparr:latest
```

Check it: `curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8191/openapi.json`

Both use port `8191`. To run both, publish one on another port, e.g. `-p 127.0.0.1:8192:8191`.
Neither has an access token, so don't expose them to the internet.

#### 2. Point the provider at the solver

**Provider running from source**, with the solver on the same machine: the defaults already point at FlareSolverr. For
Byparr, set this in `.env`:

```sh
CHALLENGE_SOLVER=byparr
```

**Provider running in Docker:** `localhost` is the provider's own container, so run both in one compose file and use the
solver's service name:

```yaml
services:
    fanedit-provider:
        image: circulon/fanedit-provider
        ports:
            - "32900:32900"
        environment:
            FLARESOLVERR_URL: http://flaresolverr:8191/v1
            CHALLENGE_SOLVER: flaresolverr
        restart: unless-stopped
    flaresolverr:
        image: ghcr.io/flaresolverr/flaresolverr:latest
        restart: unless-stopped
```

For Byparr, replace the `flaresolverr` service with:

```yaml
    byparr:
        image: ghcr.io/thephaseless/byparr:latest
        shm_size: 1g
        restart: unless-stopped
```

and set `FLARESOLVERR_URL: http://byparr:8191/v1` and `CHALLENGE_SOLVER: byparr`.

The provider talks to the solver with [httpx-clearway](https://github.com/circulon/httpx-clearway), which is installed
with the other requirements.

#### How it behaves

Requests go to fanedit.org as usual. When one is challenged, the solver visits the page once and its cookies and
user agent are reused for later requests.

- Reused cookies are sent with [curl_cffi](https://github.com/lexiforest/curl_cffi), imitating the solver's browser
- Requests that arrive during a solve wait for it
- If a solve doesn't get past the challenge, no other is tried for 5 minutes
- After a `429` with `Retry-After`, requests wait until that time has passed
- Each worker process keeps its own cookies

### Server and logging

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `32900` | Port to listen on. In Docker, change the port mapping to match, e.g. `-e PORT=8080 -p 8080:8080` |
| `WORKERS` | `2` | Worker processes (gunicorn and Docker only) |
| `THREADS` | `4` | Request threads per worker (gunicorn and Docker only) |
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
| Log shows a Cloudflare challenge or `403 Forbidden` | Set up a [challenge solver](#challenge-solver) |
| A solver is running but requests still fail | `FLARESOLVERR_URL` is reachable from the provider and `CHALLENGE_SOLVER` names the right service. After a failed solve, none is tried again for 5 minutes |
| Log says `Cannot connect to FlareSolverr` (or Byparr), `No reply in time` or `Check that service_url` | See [The solver can't be reached](#the-solver-cant-be-reached) |
| `503` responses | fanedit.org is down, erroring or blocking the request. These aren't cached, so try again later |
| A movie isn't matched | See [Matching your movies](#matching-your-movies). The log lists each result's score |
| The provider stops at startup with `ConfigError` | An option has an invalid value; the message names it |

### The solver can't be reached

The solver is a separate service: it isn't installed with the provider, so [run one](#1-run-one-solver) first. When the
provider needs it and can't use it, the log says why, for example:

```
Upstream source unavailable for ...: fanedit.org search request failed for ...: FlareSolverr could not solve fanedit.org: ConnectError: ... Cannot connect to FlareSolverr at http://localhost:8191/v1: check that it is installed and running, ...
```

To fix it:

1. Check the solver is running: `curl http://localhost:8191/health` for FlareSolverr, or
   `curl http://localhost:8191/openapi.json` for Byparr.
2. Set `FLARESOLVERR_URL` to the full address, including `/v1`. From a provider running in Docker, `localhost` is the
   provider's own container: use the solver's service or container name, such as `http://flaresolverr:8191/v1`.
3. Set `CHALLENGE_SOLVER` to match the service at that address.
4. Restart the provider if you changed a setting. If you only started the solver, it is tried again after 5 minutes (or
   at once after a restart); until then the log only reports the Cloudflare challenge.

## Development

```sh
pip install -r requirements-dev.txt
pytest
```

## Changes

### Unreleased
- fanedit.org browser checks can be solved by a FlareSolverr or Byparr service
- New options: `FLARESOLVERR_URL`, `CHALLENGE_SOLVER`, `FLARESOLVERR_TIMEOUT`, `PROVIDER_USER_AGENT_URL`
- A solver that can't be used is logged with the settings to check
- Cloudflare challenges are logged as such, with the HTTP status and Ray ID
- The user agent sent to fanedit.org now includes a contact URL
- Only fanedit.org is ever requested: other ratingKeys and off-site redirects are refused
- Fixed the fallback search finding no results
- A search that redirects to a single entry no longer fetches that page twice
- Added `httpx-clearway` and updated `gunicorn` to 27.0
- Reorganised the README, with fuller setup steps and troubleshooting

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
