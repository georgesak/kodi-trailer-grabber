"""Genre list: fetched from TMDb, cached to the profile dir, edited via dialog."""

import json
import os
import time

import xbmcgui

from . import config
from .tmdb import Tmdb, TmdbError

tr = config.tr

CACHE_TTL = 30 * 24 * 60 * 60  # 30 days - TMDb's genre list barely moves


def _read_cache():
    try:
        with open(config.GENRE_CACHE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if time.time() - payload.get("fetched", 0) > CACHE_TTL:
            return None
        return payload.get("genres") or None
    except (OSError, ValueError):
        return None


def _write_cache(genres):
    config.ensure_dirs()
    try:
        with open(config.GENRE_CACHE, "w", encoding="utf-8") as handle:
            json.dump({"fetched": time.time(), "genres": genres}, handle)
    except OSError:
        pass


def get_genres(force_refresh=False):
    """[{'id': int, 'name': str}, ...] - cached, sorted by name."""
    if not force_refresh:
        cached = _read_cache()
        if cached:
            return cached

    client = Tmdb(config.api_key())
    genres = client.genres()
    genres.sort(key=lambda g: g.get("name", ""))
    _write_cache(genres)
    return genres


def genre_map(force_refresh=False):
    """{id: name} for turning genre_ids into labels."""
    try:
        return {g["id"]: g["name"] for g in get_genres(force_refresh)}
    except (TmdbError, KeyError):
        return {}


def names_for(genre_ids, mapping=None):
    mapping = mapping if mapping is not None else genre_map()
    return [mapping[gid] for gid in genre_ids if gid in mapping]


def choose_excluded():
    """Open a multi-select dialog and store the chosen IDs in settings."""
    dialog = xbmcgui.Dialog()

    if not config.api_key():
        dialog.ok(config.ADDON_NAME, tr(32110, "Set your TMDb API key first."))
        return

    try:
        genres = get_genres(force_refresh=True)
    except TmdbError as exc:
        dialog.ok(config.ADDON_NAME, tr(32111, "Could not load genres.\n%s") % exc)
        return

    if not genres:
        dialog.ok(config.ADDON_NAME, tr(32112, "TMDb returned no genres."))
        return

    labels = [g["name"] for g in genres]
    current = set(config.excluded_genre_ids())
    preselect = [i for i, g in enumerate(genres) if g["id"] in current]

    chosen = dialog.multiselect(
        tr(32113, "Exclude these genres"), labels, preselect=preselect
    )
    if chosen is None:  # cancelled
        return

    ids = [genres[i]["id"] for i in chosen]
    config.set_("excluded_genres", ",".join(str(i) for i in ids))
    config.set_(
        "excluded_genres_label",
        ", ".join(genres[i]["name"] for i in chosen) or tr(32114, "None"),
    )


def clear_excluded():
    config.set_("excluded_genres", "")
    config.set_("excluded_genres_label", tr(32114, "None"))
    if os.path.isfile(config.GENRE_CACHE):
        try:
            os.remove(config.GENRE_CACHE)
        except OSError:
            pass
