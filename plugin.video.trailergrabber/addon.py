"""Trailer Grabber - browse TMDb, pull trailers into the PreShow folder."""

import datetime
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

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else -1
BASE_URL = sys.argv[0] if sys.argv else "plugin://plugin.video.trailergrabber/"


# ---------------------------------------------------------------------- utils

def build_url(**kwargs):
    return "%s?%s" % (BASE_URL, urllib.parse.urlencode(kwargs))


def notify(message, icon=xbmcgui.NOTIFICATION_INFO, time_ms=4000):
    xbmcgui.Dialog().notification(config.ADDON_NAME, message, icon, time_ms)


def client():
    return Tmdb(config.api_key(), region=config.region())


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

    today = datetime.date.today()
    today_str = today.isoformat()
    mode = config.theatrical_mode()
    window = config.theatrical_window()
    cutoff_str = (today - datetime.timedelta(days=window)).isoformat()

    if mode == "theatres":
        date_gte = cutoff_str
        date_lte = today_str
        category_title = "In Theatres"
    elif mode == "upcoming":
        date_gte = today_str
        date_lte = None
        category_title = "Upcoming"
    else:
        date_gte = cutoff_str
        date_lte = None
        category_title = "In Theatres & Upcoming"

    exclude_re = config.exclude_rereleases()
    primary_date_gte = (
        (today - datetime.timedelta(days=365)).isoformat()
        if exclude_re
        else None
    )

    try:
        mapping = genres_mod.genre_map()
        payload = client().discover(
            page=page,
            without_genres=config.excluded_genre_ids(),
            max_certification=config.max_certification(),
            allow_unrated=config.allow_unrated(),
            with_release_type="2|3",
            release_date_gte=date_gte,
            release_date_lte=date_lte,
            region=config.region(),
            primary_release_date_gte=primary_date_gte,
            min_votes=0,
        )
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR, 6000)
        return show_setup_required("TMDb error: %s" % exc)

    results = payload.get("results", [])
    total_pages = min(payload.get("total_pages", 1), 500)

    xbmcplugin.setPluginCategory(
        HANDLE, "%s - page %s/%s" % (category_title, page, total_pages)
    )
    xbmcplugin.setContent(HANDLE, "movies")

    min_year = today.year - 1
    for movie in results:
        if exclude_re:
            yr = year_of(movie.get("release_date"))
            if yr.isdigit() and int(yr) < min_year:
                continue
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

    has_local = downloader.already_have(title, year)
    label = "%s (%s)" % (title, year) if year else title
    if has_local:
        label = "[COLOR lime]* [/COLOR]" + label

    item = xbmcgui.ListItem(label=label)
    poster = Tmdb.image_url(movie.get("poster_path"))
    fanart = Tmdb.image_url(movie.get("backdrop_path"), "w1280")
    item.setArt(
        {"poster": poster, "thumb": poster, "icon": poster, "fanart": fanart}
    )

    overview = movie.get("overview") or ""
    if genre_names:
        genre_label = "Genre" if len(genre_names) == 1 else "Genres"
        genre_prefix = "%s: %s" % (genre_label, ", ".join(genre_names))
        plot = "%s\n\n%s" % (genre_prefix, overview) if overview else genre_prefix
    else:
        plot = overview

    info = item.getVideoInfoTag()
    info.setTitle(title)
    info.setPlot(plot)
    info.setGenres(genre_names)
    info.setRating(float(movie.get("vote_average") or 0.0))
    if year.isdigit():
        info.setYear(int(year))
    if release:
        info.setPremiered(release)
    info.setMediaType("movie")

    url = build_url(
        action="movie_click",
        movie_id=movie.get("id"),
        title=title,
        year=year,
    )

    context_menu = [
        (
            "Play trailer (local)" if has_local else "Play trailer",
            "RunPlugin(%s)"
            % build_url(
                action="play",
                movie_id=movie.get("id"),
                title=title,
                year=year,
            ),
        ),
        (
            "Re-download trailer" if has_local else "Download trailer",
            "RunPlugin(%s)"
            % build_url(
                action="grab",
                movie_id=movie.get("id"),
                title=title,
                year=year,
            ),
        ),
    ]

    context_menu.append(
        (
            "Choose trailer...",
            "RunPlugin(%s)"
            % build_url(
                action="choose_trailer",
                movie_id=movie.get("id"),
                title=title,
                year=year,
            ),
        )
    )

    if has_local:
        if ffmpeg_loader.installed():
            context_menu.append(
                (
                    "Normalize audio",
                    "RunPlugin(%s)"
                    % build_url(
                        action="normalize",
                        title=title,
                        year=year,
                    ),
                )
            )
        context_menu.append(
            (
                "Delete local trailer",
                "RunPlugin(%s)"
                % build_url(
                    action="delete",
                    title=title,
                    year=year,
                ),
            )
        )

    context_menu.append(
        (
            "Details / certification",
            "RunPlugin(%s)"
            % build_url(action="details", movie_id=movie.get("id")),
        )
    )
    context_menu.append(
        (
            "Prune trailer folder now",
            "RunPlugin(%s)" % build_url(action="prune"),
        )
    )

    item.addContextMenuItems(context_menu)
    xbmcplugin.addDirectoryItem(HANDLE, url, item, isFolder=False)


# -------------------------------------------------------------------- actions

def grab(movie_id, title, year, target_key=None, target_name=None):
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Finding a trailer for %s" % title)

    target = config.max_height()
    trailer = None
    height = 0
    last_error = ""

    if target_key:
        dialog.update(0, "Checking %s" % (target_name or "selected trailer"))
        found, error = downloader.probe(target_key)
        if not found:
            dialog.close()
            xbmcgui.Dialog().ok(
                config.ADDON_NAME,
                "Selected trailer is unavailable.\n%s"
                % (error or "unavailable"),
            )
            return
        trailer = {"key": target_key, "name": target_name or "trailer"}
        height = found
    else:
        try:
            videos = client().videos(movie_id)
        except TmdbError as exc:
            dialog.close()
            notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
            return

        candidates = rank_trailers(videos)
        if not candidates:
            dialog.close()
            notify(
                "No YouTube trailer listed for %s" % title,
                xbmcgui.NOTIFICATION_WARNING,
            )
            return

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
                    % (
                        candidate.get("key"),
                        candidate.get("name", ""),
                        last_error,
                    ),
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
        message += " (%dp - nothing better offered)" % height
    if removed:
        message += " (pruned %d old)" % removed
    notify(message)
    xbmc.executebuiltin("Container.Refresh")


def play_trailer(movie_id, title, year, video_key=None):
    if not video_key:
        local_path = downloader.find_local_trailer(title, year)
        if local_path:
            xbmc.log(
                "[trailergrabber] playing local: %s" % local_path, xbmc.LOGINFO
            )
            item = xbmcgui.ListItem(
                label="%s (%s)" % (title, year) if year else title
            )
            info = item.getVideoInfoTag()
            info.setTitle(title)
            if year.isdigit():
                info.setYear(int(year))
            info.setMediaType("movie")
            notify("Playing local trailer")
            xbmc.Player().play(local_path, item)
            return

    if not video_key:
        try:
            videos = client().videos(movie_id)
        except TmdbError as exc:
            notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
            return
        candidates = rank_trailers(videos)
        if not candidates:
            notify(
                "No YouTube trailer listed for %s" % title,
                xbmcgui.NOTIFICATION_WARNING,
            )
            return
        video_key = candidates[0]["key"]

    engine = config.playback_engine()
    has_yt_addon = xbmc.getCondVisibility(
        "System.HasAddon(plugin.video.youtube)"
    )

    if engine == "youtube" or (
        engine == "auto" and has_yt_addon and not ytdlp_loader.load()
    ):
        yt_url = "plugin://plugin.video.youtube/play/?video_id=%s" % video_key
        item = xbmcgui.ListItem(
            label="%s (%s)" % (title, year) if year else title
        )
        info = item.getVideoInfoTag()
        info.setTitle(title)
        if year.isdigit():
            info.setYear(int(year))
        info.setMediaType("movie")
        xbmc.Player().play(yt_url, item)
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Resolving trailer stream for %s..." % title)
    stream_url, error = downloader.get_stream_url(video_key)
    dialog.close()

    if not stream_url:
        if engine == "auto" and has_yt_addon:
            yt_url = (
                "plugin://plugin.video.youtube/play/?video_id=%s" % video_key
            )
            item = xbmcgui.ListItem(
                label="%s (%s)" % (title, year) if year else title
            )
            info = item.getVideoInfoTag()
            info.setTitle(title)
            if year.isdigit():
                info.setYear(int(year))
            info.setMediaType("movie")
            xbmc.Player().play(yt_url, item)
            return
        xbmcgui.Dialog().ok(
            config.ADDON_NAME, "Could not stream trailer.\n%s" % error
        )
        return

    item = xbmcgui.ListItem(label="%s (%s)" % (title, year) if year else title)
    info = item.getVideoInfoTag()
    info.setTitle(title)
    if year.isdigit():
        info.setYear(int(year))
    info.setMediaType("movie")
    xbmc.Player().play(stream_url, item)


def choose_trailer(movie_id, title, year):
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Fetching trailers for %s..." % title)

    try:
        videos = client().videos(movie_id)
    except TmdbError as exc:
        dialog.close()
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        return
    finally:
        dialog.close()

    candidates = rank_trailers(videos)
    if not candidates:
        notify(
            "No YouTube trailers listed for %s" % title,
            xbmcgui.NOTIFICATION_WARNING,
        )
        return

    labels = []
    for v in candidates:
        name = v.get("name") or "Trailer"
        vtype = v.get("type") or ""
        size = v.get("size")
        published = (v.get("published_at") or "")[:10]
        meta = []
        if vtype and vtype.lower() not in name.lower():
            meta.append(vtype)
        if size:
            meta.append("%sp" % size)
        if published:
            meta.append(published)
        label = "%s [%s]" % (name, " • ".join(meta)) if meta else name
        if v.get("official"):
            label = "★ " + label
        labels.append(label)

    chosen_idx = xbmcgui.Dialog().select("Choose trailer - %s" % title, labels)
    if chosen_idx < 0:
        return

    chosen_video = candidates[chosen_idx]
    chosen_name = chosen_video.get("name", "Trailer")

    action_idx = xbmcgui.Dialog().select(
        chosen_name, ["Download trailer", "Play / preview trailer"]
    )
    if action_idx == 0:
        grab(
            movie_id,
            title,
            year,
            target_key=chosen_video["key"],
            target_name=chosen_name,
        )
    elif action_idx == 1:
        play_trailer(movie_id, title, year, video_key=chosen_video["key"])


def delete_trailer(title, year):
    if not xbmcgui.Dialog().yesno(
        config.ADDON_NAME,
        "Delete local trailer for:\n%s (%s)?" % (title, year),
    ):
        return
    if downloader.delete_local_trailer(title, year):
        notify("Deleted trailer for %s" % title)
        xbmc.executebuiltin("Container.Refresh")
    else:
        notify("Could not delete trailer", xbmcgui.NOTIFICATION_WARNING)


def show_movie_context_menu(movie_id, title, year):
    if not movie_id and not title:
        xbmc.executebuiltin("Action(ContextMenu)")
        return

    has_local = downloader.already_have(title, year)
    options = []
    actions = []

    # 1. Play
    options.append("Play trailer (local)" if has_local else "Play trailer")
    actions.append("play")

    # 2. Download / Re-download
    options.append("Re-download trailer" if has_local else "Download trailer")
    actions.append("grab")

    # 3. Choose
    options.append("Choose trailer...")
    actions.append("choose_trailer")

    # 4. Normalize
    if has_local and ffmpeg_loader.installed():
        options.append("Normalize audio")
        actions.append("normalize")

    # 5. Delete
    if has_local:
        options.append("Delete local trailer")
        actions.append("delete")

    # 6. Details
    options.append("Details / certification")
    actions.append("details")

    # 7. Prune
    options.append("Prune trailer folder now")
    actions.append("prune")

    idx = xbmcgui.Dialog().contextmenu(options)
    if idx < 0:
        return

    chosen = actions[idx]
    if chosen == "play":
        play_trailer(movie_id, title, year)
    elif chosen == "grab":
        grab(movie_id, title, year)
    elif chosen == "choose_trailer":
        choose_trailer(movie_id, title, year)
    elif chosen == "normalize":
        normalize_single(title, year)
    elif chosen == "delete":
        delete_trailer(title, year)
    elif chosen == "details":
        show_details(movie_id)
    elif chosen == "prune":
        removed = downloader.prune()
        notify("Pruned %d trailer(s)" % removed)


def show_details(movie_id):
    try:
        details = client().details(movie_id)
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        return

    reg = config.region()
    cert = Tmdb.certification_from_details(details, region=reg) or "Not rated"
    runtime = details.get("runtime")
    release = details.get("release_date") or "Unknown"
    lines = [
        "Certification (%s): %s" % (reg, cert),
        "Theatrical release: %s" % release,
        "Runtime: %s min" % runtime if runtime else "Runtime: unknown",
        "Rating: %.1f from %s votes"
        % (details.get("vote_average") or 0, details.get("vote_count") or 0),
    ]
    genres = [g["name"] for g in details.get("genres", []) if g.get("name")]
    if genres:
        label = "Genre" if len(genres) == 1 else "Genres"
        lines.append("%s: %s" % (label, ", ".join(genres)))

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


def normalize_single(title, year):
    if not ffmpeg_loader.installed():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            "ffmpeg is not installed. Install ffmpeg from Settings -> Maintenance.",
        )
        return
    path = downloader.find_local_trailer(title, year)
    if not path:
        notify("Trailer not found locally", xbmcgui.NOTIFICATION_WARNING)
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Normalizing audio for %s" % title)
    dialog.update(50, "Processing audio with ffmpeg...")
    ok, err = downloader.normalize_audio(path)
    dialog.close()

    if ok:
        notify("Normalized audio for %s" % title)
    else:
        xbmcgui.Dialog().ok(
            config.ADDON_NAME, "Audio normalization failed.\n%s" % err
        )


def normalize_all_trailers():
    if not ffmpeg_loader.installed():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            "ffmpeg is not installed. Install ffmpeg from Settings -> Maintenance.",
        )
        return

    count = downloader.count_trailers()
    if count == 0:
        notify("No trailers in folder", xbmcgui.NOTIFICATION_INFO)
        return

    if not xbmcgui.Dialog().yesno(
        config.ADDON_NAME,
        "Normalize audio (EBU R128 loudnorm) across %d trailer(s)?" % count,
    ):
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, "Normalizing audio...")

    def progress(pct, msg):
        dialog.update(pct, msg)

    success, failed = downloader.normalize_all(progress_cb=progress)
    dialog.close()

    msg = "Normalized %d trailer(s)" % success
    if failed:
        msg += " (%d failed)" % failed
    notify(msg)


def folder_status():
    count = downloader.count_trailers()
    cap = config.trailer_cap()
    norm_status = "enabled" if config.normalize_audio() else "disabled"
    ffmpeg_status = (
        "installed (up to %dp, audio normalization %s)"
        % (config.max_height(), norm_status)
        if ffmpeg_loader.installed()
        else "not installed (360p only)"
    )
    xbmcgui.Dialog().ok(
        config.ADDON_NAME,
        "Trailer folder: %s\nTrailers: %d of %d\nyt-dlp: %s\nffmpeg: %s"
        % (
            config.trailer_dir() or "not set",
            count,
            cap,
            ytdlp_loader.installed_version() or "not installed",
            ffmpeg_status,
        ),
    )


# --------------------------------------------------------------------- router

def router(query_string):
    params = dict(urllib.parse.parse_qsl(query_string.lstrip("?")))
    action = params.get("action", "list")
    config.ensure_dirs()

    xbmc.log(
        "[trailergrabber] router query: '%s' (action=%s)"
        % (query_string, action),
        xbmc.LOGINFO,
    )

    if action == "list":
        list_movies(page=int(params.get("page", 1)))
        return

    if HANDLE != -1 and action in (
        "movie_click",
        "context_menu",
        "menu",
        "choose_trailer",
        "details",
    ):
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)
    elif action == "movie_click":
        click_action = config.default_click_action()
        xbmc.log(
            "[trailergrabber] movie_click action: %s for %s (%s)"
            % (click_action, params.get("title", ""), params.get("year", "")),
            xbmc.LOGINFO,
        )
        if click_action == "play":
            play_trailer(
                params.get("movie_id", ""),
                params.get("title", ""),
                params.get("year", ""),
                video_key=params.get("video_key"),
            )
        elif click_action in ("menu", "context_menu"):
            show_movie_context_menu(
                params.get("movie_id", ""),
                params.get("title", ""),
                params.get("year", ""),
            )
        else:
            grab(
                params.get("movie_id", ""),
                params.get("title", ""),
                params.get("year", ""),
                target_key=params.get("video_key"),
                target_name=params.get("video_name"),
            )
    elif action == "grab":
        grab(
            params["movie_id"],
            params.get("title", ""),
            params.get("year", ""),
            target_key=params.get("video_key"),
            target_name=params.get("video_name"),
        )
    elif action == "play":
        play_trailer(
            params.get("movie_id", ""),
            params.get("title", ""),
            params.get("year", ""),
            video_key=params.get("video_key"),
        )
    elif action in ("context_menu", "menu"):
        show_movie_context_menu(
            params.get("movie_id", ""),
            params.get("title", ""),
            params.get("year", ""),
        )
    elif action == "choose_trailer":
        choose_trailer(
            params["movie_id"],
            params.get("title", ""),
            params.get("year", ""),
        )
    elif action == "delete":
        delete_trailer(
            params.get("title", ""),
            params.get("year", ""),
        )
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
    elif action == "normalize":
        normalize_single(params.get("title", ""), params.get("year", ""))
    elif action == "normalize_all":
        normalize_all_trailers()
    elif action == "settings":
        config.open_settings()
        xbmc.executebuiltin("Container.Refresh")
    else:
        list_movies()


if __name__ == "__main__":
    if len(sys.argv) > 2:
        q = sys.argv[2]
    elif len(sys.argv) > 1 and sys.argv[1].startswith("?"):
        q = sys.argv[1]
    else:
        q = ""
    router(q)
