"""Trailer Grabber - browse TMDb, pull trailers into the PreShow folder."""

import os
import sys
import urllib.parse

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib import (config, downloader, ffmpeg_loader,
                           genres as genres_mod, ytdlp_loader)
from resources.lib.tmdb import Tmdb, TmdbError, rank_trailers

# How many of TMDb's listed videos to check before giving up on a film.
# Each check is one extraction round-trip, and the good one is almost always
# in the first few.
TRAILER_CANDIDATES = 4

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE_URL = sys.argv[0] if sys.argv else "plugin://plugin.video.trailergrabber/"


# ---------------------------------------------------------------------- utils

def build_url(**kwargs):
    return "%s?%s" % (BASE_URL, urllib.parse.urlencode(kwargs))


def notify(message, icon=xbmcgui.NOTIFICATION_INFO, time_ms=4000):
    xbmcgui.Dialog().notification(config.ADDON_NAME, message, icon, time_ms)


def client():
    return Tmdb(config.api_key())


def year_of(release_date):
    return (release_date or "")[:4]


# ----------------------------------------------------------------- directories

def show_setup_required(reason):
    xbmcplugin.setPluginCategory(HANDLE, config.ADDON_NAME)
    item = xbmcgui.ListItem(label="[COLOR red]%s[/COLOR]" % reason)
    item.setArt({"icon": "DefaultAddonNone.png"})
    xbmcplugin.addDirectoryItem(
        HANDLE, build_url(action="settings"), item, isFolder=False
    )
    open_item = xbmcgui.ListItem(label="Open add-on settings")
    open_item.setArt({"icon": "DefaultAddonService.png"})
    xbmcplugin.addDirectoryItem(
        HANDLE, build_url(action="settings"), open_item, isFolder=False
    )
    xbmcplugin.endOfDirectory(HANDLE)


def list_movies(page=1):
    if not config.api_key():
        return show_setup_required("No TMDb API key set")
    if not config.trailer_dir():
        return show_setup_required("No trailer folder set")

    try:
        mapping = genres_mod.genre_map()
        payload = client().discover(
            page=page,
            without_genres=config.excluded_genre_ids(),
            max_certification=config.max_certification(),
        )
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR, 6000)
        return show_setup_required("TMDb error: %s" % exc)

    results = payload.get("results", [])
    total_pages = min(payload.get("total_pages", 1), 500)

    xbmcplugin.setPluginCategory(
        HANDLE, "Popular - page %s/%s" % (page, total_pages)
    )
    xbmcplugin.setContent(HANDLE, "movies")

    for movie in results:
        add_movie_item(movie, mapping)

    if page < total_pages:
        nxt = xbmcgui.ListItem(label="Next page >>")
        nxt.setArt({"icon": "DefaultFolder.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="list", page=page + 1), nxt, isFolder=True
        )

    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def add_movie_item(movie, mapping):
    title = movie.get("title") or movie.get("original_title") or "Unknown"
    release = movie.get("release_date") or ""
    year = year_of(release)
    genre_names = genres_mod.names_for(movie.get("genre_ids", []), mapping)

    label = "%s (%s)" % (title, year) if year else title
    if downloader.already_have(title, year):
        label = "[COLOR lime]* [/COLOR]" + label

    item = xbmcgui.ListItem(label=label)
    poster = Tmdb.image_url(movie.get("poster_path"))
    fanart = Tmdb.image_url(movie.get("backdrop_path"), "w1280")
    item.setArt(
        {"poster": poster, "thumb": poster, "icon": poster, "fanart": fanart}
    )

    info = item.getVideoInfoTag()
    info.setTitle(title)
    info.setPlot(movie.get("overview") or "")
    info.setGenres(genre_names)
    info.setRating(float(movie.get("vote_average") or 0.0))
    if year.isdigit():
        info.setYear(int(year))
    if release:
        info.setPremiered(release)
    info.setMediaType("movie")

    url = build_url(
        action="grab",
        movie_id=movie.get("id"),
        title=title,
        year=year,
    )
    item.addContextMenuItems(
        [
            ("Details / certification", "RunPlugin(%s)" % build_url(
                action="details", movie_id=movie.get("id")
            )),
            ("Prune trailer folder now", "RunPlugin(%s)" % build_url(
                action="prune"
            )),
        ]
    )
    xbmcplugin.addDirectoryItem(HANDLE, url, item, isFolder=False)


# -------------------------------------------------------------------- actions

def grab(movie_id, title, year):
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Finding a trailer for %s" % title)

    try:
        videos = client().videos(movie_id)
    except TmdbError as exc:
        dialog.close()
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        return

    candidates = rank_trailers(videos)
    if not candidates:
        dialog.close()
        notify("No YouTube trailer listed for %s" % title,
               xbmcgui.NOTIFICATION_WARNING)
        return

    # TMDb usually lists several videos per film, and YouTube treats them
    # differently: some it refuses outright, others it only offers at 360p.
    # Ask before committing, and stop at the first one that meets the
    # configured height - falling back to the best of the rest.
    target = config.max_height()
    trailer = None
    height = 0
    last_error = ""
    for candidate in candidates[:TRAILER_CANDIDATES]:
        if dialog.iscanceled():
            dialog.close()
            return
        dialog.update(0, "Checking %s" % candidate.get("name", "trailer"))
        found, error = downloader.probe(candidate["key"])
        if not found:
            last_error = error or "unavailable"
            xbmc.log(
                "[trailergrabber] skipping %s (%s): %s"
                % (candidate.get("key"), candidate.get("name", ""), last_error),
                xbmc.LOGINFO,
            )
            continue
        if found > height:
            trailer, height = candidate, found
        if found >= target:
            break

    if trailer is None:
        dialog.close()
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            "No usable trailer for %s.\n%s" % (title, last_error),
        )
        return

    def progress(pct, name):
        if dialog.iscanceled():
            raise downloader.DownloadError("Cancelled")
        dialog.update(pct, "%s\n%s" % (name, trailer.get("name", "")))

    try:
        path = downloader.download(
            trailer["key"], title, year, progress_cb=progress
        )
    except downloader.DownloadError as exc:
        dialog.close()
        if str(exc) != "Cancelled":
            xbmcgui.Dialog().ok(config.ADDON_NAME, "Download failed.\n%s" % exc)
        return
    finally:
        dialog.close()

    removed = downloader.prune()
    message = "Saved %s" % os.path.basename(path)
    if height < target:
        # Say so rather than let a soft trailer turn up in PreShow unexplained.
        message += " (%dp - nothing better offered)" % height
    if removed:
        message += " (pruned %d old)" % removed
    notify(message)
    xbmc.executebuiltin("Container.Refresh")


def show_details(movie_id):
    try:
        details = client().details(movie_id)
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        return

    cert = Tmdb.certification_from_details(details) or "Not rated"
    runtime = details.get("runtime")
    lines = [
        "Certification (US): %s" % cert,
        "Runtime: %s min" % runtime if runtime else "Runtime: unknown",
        "Rating: %.1f from %s votes"
        % (details.get("vote_average") or 0, details.get("vote_count") or 0),
        "Genres: %s"
        % ", ".join(g["name"] for g in details.get("genres", [])),
    ]
    xbmcgui.Dialog().textviewer(
        details.get("title", "Details"),
        "\n".join(lines) + "\n\n" + (details.get("overview") or ""),
    )


def install_ytdlp():
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Installing yt-dlp")

    def progress(pct, msg):
        dialog.update(pct, msg)

    ok, message = ytdlp_loader.bootstrap(progress_cb=progress)
    dialog.close()
    xbmcgui.Dialog().ok(config.ADDON_NAME, message)
    if ok:
        config.set_("ytdlp_status", ytdlp_loader.installed_version() or "")


def install_ffmpeg():
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Installing ffmpeg")

    def progress(pct, msg):
        dialog.update(pct, msg)

    ok, message = ffmpeg_loader.bootstrap(progress_cb=progress)
    dialog.close()
    xbmcgui.Dialog().ok(config.ADDON_NAME, message)


def folder_status():
    count = downloader.count_trailers()
    cap = config.trailer_cap()
    xbmcgui.Dialog().ok(
        config.ADDON_NAME,
        "Trailer folder: %s\nTrailers: %d of %d\nyt-dlp: %s\nffmpeg: %s"
        % (
            config.trailer_dir() or "not set",
            count,
            cap,
            ytdlp_loader.installed_version() or "not installed",
            "installed (up to %dp)" % config.max_height()
            if ffmpeg_loader.installed()
            else "not installed (360p only)",
        ),
    )


# --------------------------------------------------------------------- router

def router(query_string):
    params = dict(urllib.parse.parse_qsl(query_string.lstrip("?")))
    action = params.get("action", "list")
    config.ensure_dirs()

    if action == "list":
        list_movies(page=int(params.get("page", 1)))
    elif action == "grab":
        grab(params["movie_id"], params.get("title", ""), params.get("year", ""))
    elif action == "details":
        show_details(params["movie_id"])
    elif action == "prune":
        removed = downloader.prune()
        notify("Pruned %d trailer(s)" % removed)
    elif action == "choose_genres":
        genres_mod.choose_excluded()
    elif action == "clear_genres":
        genres_mod.clear_excluded()
        notify("Genre exclusions cleared")
    elif action == "install_ytdlp":
        install_ytdlp()
    elif action == "install_ffmpeg":
        install_ffmpeg()
    elif action == "status":
        folder_status()
    elif action == "settings":
        config.open_settings()
    else:
        list_movies()


if __name__ == "__main__":
    router(sys.argv[2] if len(sys.argv) > 2 else "")
