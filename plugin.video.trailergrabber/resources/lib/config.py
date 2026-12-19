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


def tr(string_id, fallback=""):
    """Return localized string for `string_id`, falling back to `fallback`."""
    text = localise(string_id)
    return text if text else fallback


def reload_addon():
    """Refresh the cached Addon handle (e.g. after openSettings())."""
    global ADDON
    ADDON = xbmcaddon.Addon()
    return ADDON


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
    val = get("max_certification", "none").strip()
    if val.lower() in ("", "none", "false"):
        return ""
    return val


def allow_unrated():
    """Whether to include unrated/pending films when max_certification is set."""
    return get_bool("allow_unrated", True)


def trailer_cap():
    return max(1, get_int("trailer_cap", 20))


def max_height():
    return get_int("max_height", 1080)


def normalize_audio():
    """Whether to normalize trailer audio loudness using ffmpeg (EBU R128)."""
    return get_bool("normalize_audio", True)


def theatrical_mode():
    """'both', 'theatres', or 'upcoming'"""
    mode = get("theatrical_mode", "both").lower()
    return mode if mode in ("both", "theatres", "upcoming") else "both"


def theatrical_window():
    """Days after premiere a film is considered still in theatres."""
    return max(14, get_int("theatrical_window", 60))


def region():
    """Two-letter country code for release dates and certifications."""
    return get("region", "US").strip().upper() or "US"


def exclude_rereleases():
    """Whether to exclude catalog re-releases of older movies."""
    return get_bool("exclude_rereleases", True)


def default_click_action():
    """'grab' (download trailer), 'play' (play / preview trailer), or 'menu' (context menu)."""
    action = get("default_click_action", "grab").lower()
    if action in ("menu", "context_menu"):
        return "menu"
    return action if action in ("grab", "play") else "grab"


def playback_engine():
    """'auto', 'direct', or 'youtube'."""
    engine = get("playback_engine", "auto").lower()
    return engine if engine in ("auto", "direct", "youtube") else "auto"


def is_vfs_path(path):
    """True when path is a Kodi virtual filesystem URL (e.g. smb://, nfs://)."""
    return bool(path and "://" in path)


def allow_insecure_ssl():
    """Whether yt-dlp should skip HTTPS certificate verification."""
    return get_bool("allow_insecure_ssl", False)


def open_settings():
    ADDON.openSettings()
    reload_addon()
