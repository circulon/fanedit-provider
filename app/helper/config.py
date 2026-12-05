"""
This provider's settings. Only set what differs from BaseConfig
(app/helper/config_base.py), which also explains how env vars override
these.
"""
from app.helper.config_base import BaseConfig, BaseTestConfig


class Config(BaseConfig):
    # --- Provider identity -------------------------------------------------
    PROVIDER_IDENTIFIER = "tv.plex.agents.custom.circulon.fanedit"
    PROVIDER_TITLE = "FanEdit Movies"
    PROVIDER_USER_AGENT_NAME = "FanEditProvider"  # -> "FanEditProvider/<x.y> (+<url>)"
    PROVIDER_USER_AGENT_URL = "https://github.com/circulon/fanedit-provider"

    # --- Metadata sources (every other category is disabled) ---------------
    ENABLE_MOVIE_SOURCES = True
    MOVIE_SOURCES = ["fanedit_org"]

    # --- Matching/scoring thresholds (0-100) --------------------------------
    MINIMUM_EXACT_SCORE = 90
    MINIMUM_MANUAL_SCORE = 70

    # --- Server -------------------------------------------------------------
    # One process: the solved cookies are shared by its threads, while each
    # extra worker would run its own browser solves.
    WORKERS = 1
    THREADS = 8

    # --- Source client caches ----------------------------------------------
    ENTRY_CACHE_MAX_SIZE = 200
    SEARCH_CACHE_MAX_SIZE = 100


class TestConfig(BaseTestConfig, Config):
    """Config with env overrides disabled."""

    # No solver: its transport would bypass the mocks and reach the real site.
    FLARESOLVERR_URL = ""
