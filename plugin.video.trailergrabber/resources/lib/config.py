"""Thin wrapper around the add-on settings plus path helpers."""

import os

import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_NAME = ADDON.getAddonInfo("name")
ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
PROFILE_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))

VENDOR_PATH = os.path.join(PROFILE_PATH, "vendor")
GENRE_CACHE = os.path.join(PROFILE_PATH, "genres.json")


def ensure_dirs():
    for path in (PROFILE_PATH, VENDOR_PATH):
        if not os.path.isdir(path):
            os.makedirs(path)


def localise(string_id):
    return ADDON.getLocalizedString(string_id)


# ----------------------------------------------------------------- accessors

def get(key, default=""):
    try:
        value = ADDON.getSetting(key)
    except Exception:
        return default
    return value if value != "" else default


def set_(key, value):
    ADDON.setSetting(key, str(value))


def get_bool(key, default=False):
    value = get(key, "")
    if value == "":
        return default
    return value.lower() == "true"


def get_int(key, default=0):
    try:
        return int(float(get(key, default)))
    except (TypeError, ValueError):
        return default


def api_key():
    return get("api_key", "").strip()


def trailer_dir():
    path = get("trailer_dir", "")
    return xbmcvfs.translatePath(path) if path else ""


def excluded_genre_ids():
    raw = get("excluded_genres", "")
    ids = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            ids.append(int(chunk))
    return ids


def max_certification():
    """Empty string means no certification filter at all."""
    if not get_bool("filter_certification", False):
        return ""
    return get("max_certification", "PG-13")


def trailer_cap():
    return max(1, get_int("trailer_cap", 20))


def max_height():
    return get_int("max_height", 1080)


def open_settings():
    ADDON.openSettings()
