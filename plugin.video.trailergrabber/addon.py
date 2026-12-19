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

tr = config.tr

# How many of TMDb's listed videos to check before giving up on a film.
# Each check is one extraction round-trip, and the good one is almost always
# in the first few.
TRAILER_CANDIDATES = 4
MAX_AUTOFILL_PAGES = 5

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
    item = xbmcgui.ListItem(
        label="[COLOR red]%s[/COLOR]" % reason, offscreen=True
    )
    item.setArt({"icon": "DefaultAddonNone.png"})
    xbmcplugin.addDirectoryItem(
        HANDLE, build_url(action="settings"), item, isFolder=False
    )
    open_item = xbmcgui.ListItem(
        label=tr(32115, "Open add-on settings"), offscreen=True
    )
    open_item.setArt({"icon": "DefaultAddonService.png"})
    xbmcplugin.addDirectoryItem(
        HANDLE, build_url(action="settings"), open_item, isFolder=False
    )
    xbmcplugin.endOfDirectory(HANDLE)


def _discover_filter_context(today=None):
    """Build TMDb discover parameters and display title from current settings."""
    today = today or datetime.date.today()
    today_str = today.isoformat()
    mode = config.theatrical_mode()
    window = config.theatrical_window()
    cutoff_str = (today - datetime.timedelta(days=window)).isoformat()

    if mode == "theatres":
        date_gte = cutoff_str
        date_lte = today_str
        category_title = tr(32120, "In Theatres")
    elif mode == "upcoming":
        date_gte = today_str
        date_lte = None
        category_title = tr(32121, "Upcoming")
    else:
        date_gte = cutoff_str
        date_lte = None
        category_title = tr(32122, "In Theatres & Upcoming")

    exclude_re = config.exclude_rereleases()
    primary_date_gte = (
        (today - datetime.timedelta(days=730)).isoformat()
        if exclude_re
        else None
    )
    discover_kwargs = {
        "without_genres": config.excluded_genre_ids(),
        "max_certification": config.max_certification(),
        "allow_unrated": config.allow_unrated(),
        "with_release_type": "2|3",
        "release_date_gte": date_gte,
        "release_date_lte": date_lte,
        "region": config.region(),
        "primary_release_date_gte": primary_date_gte,
    }
    return {
        "category_title": category_title,
        "exclude_re": exclude_re,
        "min_year": today.year - 2,
        "discover_kwargs": discover_kwargs,
    }


def list_movies(page=1):
    if not config.api_key():
        return show_setup_required(tr(32116, "No TMDb API key set"))
    tdir = config.trailer_dir()
    if not tdir:
        return show_setup_required(tr(32117, "No trailer folder set"))
    if config.is_vfs_path(tdir):
        scheme = tdir.split("://", 1)[0]
        return show_setup_required(
            tr(
                32118,
                "Trailer folder must be a local/OS-mounted path (not %s://)",
            )
            % scheme
        )

    ctx = _discover_filter_context()
    category_title = ctx["category_title"]
    exclude_re = ctx["exclude_re"]
    min_year = ctx["min_year"]

    try:
        mapping = genres_mod.genre_map()
        payload = client().discover(page=page, **ctx["discover_kwargs"])
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR, 6000)
        return show_setup_required(tr(32119, "TMDb error: %s") % exc)

    results = payload.get("results", [])
    total_pages = min(payload.get("total_pages", 1), 500)

    xbmcplugin.setPluginCategory(
        HANDLE,
        tr(32123, "%s - page %s/%s") % (category_title, page, total_pages),
    )
    xbmcplugin.setContent(HANDLE, "movies")

    local_files = downloader.list_local_trailers(tdir)
    local_count = len(local_files)
    local_index = {}
    for entry in local_files:
        local_index.setdefault(entry["stem"].lower(), entry["path"])
    have_ffmpeg = ffmpeg_loader.installed()

    if page == 1:
        search_item = xbmcgui.ListItem(
            label=tr(32124, "Search movies..."), offscreen=True
        )
        search_item.setArt({"icon": "DefaultAddonsSearch.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="search"), search_item, isFolder=True
        )

        local_item = xbmcgui.ListItem(
            label=tr(32125, "Local trailers (%d/%d)")
            % (local_count, config.trailer_cap()),
            offscreen=True,
        )
        local_item.setArt({"icon": "DefaultVideoPlaylists.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE,
            build_url(action="local_trailers"),
            local_item,
            isFolder=True,
        )

        autofill_item = xbmcgui.ListItem(
            label=tr(32102, "Auto-fill trailer folder"), offscreen=True
        )
        autofill_item.setArt({"icon": "DefaultAddonVideo.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE,
            build_url(action="autofill"),
            autofill_item,
            isFolder=False,
        )

    for movie in results:
        if exclude_re:
            yr = year_of(movie.get("release_date"))
            if yr.isdigit() and int(yr) < min_year:
                continue
        add_movie_item(
            movie, mapping, local_index=local_index, have_ffmpeg=have_ffmpeg
        )

    if page < total_pages:
        nxt = xbmcgui.ListItem(
            label=tr(32126, "Next page >>"), offscreen=True
        )
        nxt.setArt({"icon": "DefaultFolder.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="list", page=page + 1), nxt, isFolder=True
        )

    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def list_local_trailers():
    tdir = config.trailer_dir()
    if not tdir:
        return show_setup_required(tr(32117, "No trailer folder set"))
    if config.is_vfs_path(tdir):
        scheme = tdir.split("://", 1)[0]
        return show_setup_required(
            tr(
                32118,
                "Trailer folder must be a local/OS-mounted path (not %s://)",
            )
            % scheme
        )

    entries = downloader.list_local_trailers(tdir)
    have_ffmpeg = ffmpeg_loader.installed()
    xbmcplugin.setPluginCategory(
        HANDLE,
        tr(32127, "Local Trailers (%d/%d)")
        % (len(entries), config.trailer_cap()),
    )
    xbmcplugin.setContent(HANDLE, "videos")

    if not entries:
        empty = xbmcgui.ListItem(
            label=tr(32128, "[I]No local trailers in folder[/I]"),
            offscreen=True,
        )
        empty.setArt({"icon": "DefaultVideo.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="list"), empty, isFolder=False
        )
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        return

    total = len(entries)
    for idx, entry in enumerate(entries):
        size_mb = entry["size"] / (1024.0 * 1024.0)
        date_str = datetime.date.fromtimestamp(entry["mtime"]).isoformat()
        label = "%s [COLOR grey](%.1f MB • %s)[/COLOR]" % (
            entry["stem"],
            size_mb,
            date_str,
        )
        item = xbmcgui.ListItem(label=label, offscreen=True)
        item.setArt({"icon": "DefaultVideo.png", "thumb": "DefaultVideo.png"})
        info = item.getVideoInfoTag()
        info.setTitle(entry["stem"])
        info.setPlot(
            tr(
                32129,
                "File: %s\nSize: %.1f MB\nModified: %s\nQueue position: %d of %d (oldest pruned first)",
            )
            % (entry["name"], size_mb, date_str, idx + 1, total)
        )
        info.setMediaType("video")

        menu = [
            (
                tr(32130, "Play trailer"),
                "RunPlugin(%s)"
                % build_url(action="play_local", filename=entry["name"]),
            ),
        ]
        if have_ffmpeg:
            menu.append(
                (
                    tr(32095, "Normalize audio"),
                    "RunPlugin(%s)"
                    % build_url(
                        action="normalize_local", filename=entry["name"]
                    ),
                )
            )
        menu.append(
            (
                tr(32131, "Delete local trailer"),
                "RunPlugin(%s)"
                % build_url(action="delete_local", filename=entry["name"]),
            )
        )
        if have_ffmpeg:
            menu.append(
                (
                    tr(32093, "Normalize all local trailers"),
                    "RunPlugin(%s)" % build_url(action="normalize_all"),
                )
            )
        menu.append(
            (
                tr(32055, "Prune trailer folder now"),
                "RunPlugin(%s)" % build_url(action="prune"),
            )
        )
        item.addContextMenuItems(menu)
        xbmcplugin.addDirectoryItem(
            HANDLE,
            build_url(action="play_local", filename=entry["name"]),
            item,
            isFolder=False,
        )

    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def search_movies(query="", page=1):
    if not config.api_key():
        return show_setup_required(tr(32116, "No TMDb API key set"))
    tdir = config.trailer_dir()
    if not tdir:
        return show_setup_required(tr(32117, "No trailer folder set"))
    if config.is_vfs_path(tdir):
        scheme = tdir.split("://", 1)[0]
        return show_setup_required(
            tr(
                32118,
                "Trailer folder must be a local/OS-mounted path (not %s://)",
            )
            % scheme
        )

    query = (query or "").strip()
    if not query:
        query = (
            xbmcgui.Dialog().input(tr(32132, "Search movies")) or ""
        ).strip()
        if not query:
            if HANDLE != -1:
                xbmcplugin.endOfDirectory(
                    HANDLE, succeeded=False, cacheToDisc=False
                )
            return

    try:
        mapping = genres_mod.genre_map()
        payload = client().search(query, page=page, region=config.region())
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR, 6000)
        if HANDLE != -1:
            xbmcplugin.endOfDirectory(
                HANDLE, succeeded=False, cacheToDisc=False
            )
        return

    results = payload.get("results", [])
    total_pages = min(max(payload.get("total_pages", 1), 1), 500)

    xbmcplugin.setPluginCategory(
        HANDLE,
        tr(32133, "Search: %s - page %s/%s") % (query, page, total_pages),
    )
    xbmcplugin.setContent(HANDLE, "movies")

    if not results:
        empty = xbmcgui.ListItem(
            label=tr(32134, "[I]No movies found for '%s'[/I]") % query,
            offscreen=True,
        )
        empty.setArt({"icon": "DefaultAddonsSearch.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="search"), empty, isFolder=False
        )
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        return

    local_index = downloader.local_trailer_index(tdir)
    have_ffmpeg = ffmpeg_loader.installed()
    for movie in results:
        add_movie_item(
            movie, mapping, local_index=local_index, have_ffmpeg=have_ffmpeg
        )

    if page < total_pages:
        nxt = xbmcgui.ListItem(
            label=tr(32126, "Next page >>"), offscreen=True
        )
        nxt.setArt({"icon": "DefaultFolder.png"})
        xbmcplugin.addDirectoryItem(
            HANDLE,
            build_url(action="search", query=query, page=page + 1),
            nxt,
            isFolder=True,
        )

    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def _movie_menu_entries(
    movie_id, title, year, has_local, have_ffmpeg, poster="", fanart=""
):
    """Return [(label, action_name, params_dict), ...] for a movie item."""
    play_params = {
        "action": "play",
        "movie_id": movie_id,
        "title": title,
        "year": year,
    }
    if poster:
        play_params["poster"] = poster
    if fanart:
        play_params["fanart"] = fanart

    entries = [
        (
            tr(32135, "Play trailer (local)")
            if has_local
            else tr(32130, "Play trailer"),
            "play",
            play_params,
        ),
        (
            tr(32136, "Re-download trailer")
            if has_local
            else tr(32083, "Download trailer"),
            "grab",
            {
                "action": "grab",
                "movie_id": movie_id,
                "title": title,
                "year": year,
            },
        ),
        (
            tr(32137, "Choose trailer..."),
            "choose_trailer",
            {
                "action": "choose_trailer",
                "movie_id": movie_id,
                "title": title,
                "year": year,
            },
        ),
    ]
    if has_local:
        if have_ffmpeg:
            entries.append(
                (
                    tr(32095, "Normalize audio"),
                    "normalize",
                    {"action": "normalize", "title": title, "year": year},
                )
            )
        entries.append(
            (
                tr(32131, "Delete local trailer"),
                "delete",
                {"action": "delete", "title": title, "year": year},
            )
        )
    entries.append(
        (
            tr(32138, "Details / certification"),
            "details",
            {"action": "details", "movie_id": movie_id},
        )
    )
    entries.append(
        (
            tr(32055, "Prune trailer folder now"),
            "prune",
            {"action": "prune"},
        )
    )
    return entries


def _build_playback_item(title, year, poster="", fanart="", plot=""):
    item = xbmcgui.ListItem(
        label=downloader.format_movie_label(title, year), offscreen=True
    )
    art = {}
    if poster:
        art["poster"] = poster
        art["thumb"] = poster
        art["icon"] = poster
    if fanart:
        art["fanart"] = fanart
    if art:
        item.setArt(art)
    info = item.getVideoInfoTag()
    info.setTitle(title)
    if plot:
        info.setPlot(plot)
    if year and year.isdigit():
        info.setYear(int(year))
    info.setMediaType("movie")
    return item


def add_movie_item(movie, mapping, local_index=None, have_ffmpeg=None):
    title = (
        movie.get("title")
        or movie.get("original_title")
        or tr(32139, "Unknown")
    )
    release = movie.get("release_date") or ""
    year = year_of(release)
    genre_names = genres_mod.names_for(movie.get("genre_ids", []), mapping)

    if local_index is not None:
        has_local = downloader.trailer_stem(title, year).lower() in local_index
    else:
        has_local = downloader.already_have(title, year)
    if have_ffmpeg is None:
        have_ffmpeg = ffmpeg_loader.installed()

    label = downloader.format_movie_label(title, year)
    if has_local:
        label = "[COLOR lime]* [/COLOR]" + label

    item = xbmcgui.ListItem(label=label, offscreen=True)
    poster = Tmdb.image_url(movie.get("poster_path"))
    fanart = Tmdb.image_url(movie.get("backdrop_path"), "w1280")
    item.setArt(
        {"poster": poster, "thumb": poster, "icon": poster, "fanart": fanart}
    )

    overview = movie.get("overview") or ""
    if genre_names:
        genre_label = (
            tr(32140, "Genre")
            if len(genre_names) == 1
            else tr(32141, "Genres")
        )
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

    click_params = {
        "action": "movie_click",
        "movie_id": movie.get("id"),
        "title": title,
        "year": year,
    }
    if poster:
        click_params["poster"] = poster
    if fanart:
        click_params["fanart"] = fanart
    url = build_url(**click_params)

    entries = _movie_menu_entries(
        movie.get("id"),
        title,
        year,
        has_local=has_local,
        have_ffmpeg=have_ffmpeg,
        poster=poster,
        fanart=fanart,
    )
    item.addContextMenuItems(
        [
            (menu_label, "RunPlugin(%s)" % build_url(**menu_params))
            for menu_label, _act, menu_params in entries
        ]
    )
    xbmcplugin.addDirectoryItem(HANDLE, url, item, isFolder=False)


# -------------------------------------------------------------------- actions

def grab(movie_id, title, year, target_key=None, target_name=None):
    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME, tr(32142, "Finding a trailer for %s") % title
    )

    target = config.max_height()
    trailer = None
    height = 0
    probed_info = None
    last_error = ""

    if target_key:
        dialog.update(
            0,
            tr(32143, "Checking %s")
            % (target_name or tr(32144, "selected trailer")),
        )
        found, info, error = downloader.probe_info(target_key)
        if not found:
            dialog.close()
            xbmcgui.Dialog().ok(
                config.ADDON_NAME,
                tr(32145, "Selected trailer is unavailable.\n%s")
                % (error or tr(32146, "unavailable")),
            )
            return
        trailer = {
            "key": target_key,
            "name": target_name or tr(32147, "trailer"),
        }
        height = found
        probed_info = info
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
                tr(32148, "No YouTube trailer listed for %s") % title,
                xbmcgui.NOTIFICATION_WARNING,
            )
            return

        for candidate in candidates[:TRAILER_CANDIDATES]:
            if dialog.iscanceled():
                dialog.close()
                return
            dialog.update(
                0,
                tr(32143, "Checking %s")
                % candidate.get("name", tr(32147, "trailer")),
            )
            found, info, error = downloader.probe_info(candidate["key"])
            if not found:
                last_error = error or tr(32146, "unavailable")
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
                trailer, height, probed_info = candidate, found, info
            if found >= target:
                break

    if trailer is None:
        dialog.close()
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32149, "No usable trailer for %s.\n%s") % (title, last_error),
        )
        return

    def progress(pct, name):
        if dialog.iscanceled():
            raise downloader.DownloadError("Cancelled")
        dialog.update(pct, "%s\n%s" % (name, trailer.get("name", "")))

    try:
        path = downloader.download(
            trailer["key"],
            title,
            year,
            progress_cb=progress,
            cancel_cb=dialog.iscanceled,
            pre_extracted_info=probed_info,
        )
    except downloader.DownloadError as exc:
        dialog.close()
        if str(exc) != "Cancelled":
            xbmcgui.Dialog().ok(
                config.ADDON_NAME,
                tr(32150, "Download failed.\n%s") % exc,
            )
        return
    finally:
        dialog.close()

    removed = downloader.prune()
    message = tr(32151, "Saved %s") % os.path.basename(path)
    if height < target:
        message += tr(32152, " (%dp - nothing better offered)") % height
    if removed:
        message += tr(32153, " (pruned %d old)") % removed
    notify(message)
    xbmc.executebuiltin("Container.Refresh")


def play_trailer(movie_id, title, year, video_key=None, poster="", fanart=""):
    if not video_key:
        local_path = downloader.find_local_trailer(title, year)
        if local_path:
            xbmc.log(
                "[trailergrabber] playing local: %s" % local_path, xbmc.LOGINFO
            )
            notify(tr(32154, "Playing local trailer"))
            xbmc.Player().play(
                local_path,
                _build_playback_item(title, year, poster=poster, fanart=fanart),
            )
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
                tr(32148, "No YouTube trailer listed for %s") % title,
                xbmcgui.NOTIFICATION_WARNING,
            )
            return
        keys_to_try = [c["key"] for c in candidates[:TRAILER_CANDIDATES]]
    else:
        keys_to_try = [video_key]

    engine = config.playback_engine()
    has_yt_addon = xbmc.getCondVisibility(
        "System.HasAddon(plugin.video.youtube)"
    )

    if engine == "youtube" or (
        engine == "auto" and has_yt_addon and not ytdlp_loader.load()
    ):
        yt_url = "plugin://plugin.video.youtube/play/?video_id=%s" % keys_to_try[0]
        xbmc.Player().play(
            yt_url,
            _build_playback_item(title, year, poster=poster, fanart=fanart),
        )
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME,
        tr(32155, "Resolving trailer stream for %s...") % title,
    )
    stream_url = None
    last_error = ""
    try:
        for idx, candidate_key in enumerate(keys_to_try):
            if dialog.iscanceled():
                return
            if idx > 0:
                dialog.update(
                    0,
                    tr(32156, "Trying alternate trailer for %s...") % title,
                )
            stream_url, error = downloader.get_stream_url(candidate_key)
            if stream_url:
                break
            last_error = error or tr(32146, "unavailable")
            xbmc.log(
                "[trailergrabber] preview skipping %s: %s"
                % (candidate_key, last_error),
                xbmc.LOGINFO,
            )
    finally:
        dialog.close()

    if not stream_url:
        if engine == "auto" and has_yt_addon:
            yt_url = (
                "plugin://plugin.video.youtube/play/?video_id=%s"
                % keys_to_try[0]
            )
            xbmc.Player().play(
                yt_url,
                _build_playback_item(title, year, poster=poster, fanart=fanart),
            )
            return
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32157, "Could not stream trailer.\n%s") % last_error,
        )
        return

    xbmc.Player().play(
        stream_url,
        _build_playback_item(title, year, poster=poster, fanart=fanart),
    )


def choose_trailer(movie_id, title, year):
    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME, tr(32158, "Fetching trailers for %s...") % title
    )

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
            tr(32159, "No YouTube trailers listed for %s") % title,
            xbmcgui.NOTIFICATION_WARNING,
        )
        return

    labels = []
    for v in candidates:
        name = v.get("name") or tr(32160, "Trailer")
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

    chosen_idx = xbmcgui.Dialog().select(
        tr(32161, "Choose trailer - %s") % title, labels
    )
    if chosen_idx < 0:
        return

    chosen_video = candidates[chosen_idx]
    chosen_name = chosen_video.get("name", tr(32160, "Trailer"))

    action_idx = xbmcgui.Dialog().select(
        chosen_name,
        [tr(32083, "Download trailer"), tr(32084, "Play / preview trailer")],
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


def play_local_file(filename):
    path = downloader.resolve_local_trailer_name(filename)
    if not path:
        notify(
            tr(32162, "Trailer not found locally"),
            xbmcgui.NOTIFICATION_WARNING,
        )
        return
    stem = os.path.splitext(filename)[0]
    xbmc.log("[trailergrabber] playing local: %s" % path, xbmc.LOGINFO)
    notify(tr(32154, "Playing local trailer"))
    xbmc.Player().play(path, _build_playback_item(stem, ""))


def normalize_local_file(filename):
    if not ffmpeg_loader.installed():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(
                32163,
                "ffmpeg is not installed. Install ffmpeg from Settings -> Maintenance.",
            ),
        )
        return
    path = downloader.resolve_local_trailer_name(filename)
    if not path:
        notify(
            tr(32162, "Trailer not found locally"),
            xbmcgui.NOTIFICATION_WARNING,
        )
        return
    stem = os.path.splitext(filename)[0]
    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME, tr(32164, "Normalizing audio for %s") % stem
    )
    dialog.update(50, tr(32165, "Processing audio with ffmpeg..."))
    ok, err = downloader.normalize_audio(path, cancel_cb=dialog.iscanceled)
    dialog.close()

    if ok:
        notify(tr(32097, "Normalized audio for %s") % stem)
        xbmc.executebuiltin("Container.Refresh")
    elif err == "Cancelled":
        notify(tr(32166, "Audio normalization cancelled"))
    else:
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32167, "Audio normalization failed.\n%s") % err,
        )


def delete_local_file_action(filename):
    path = downloader.resolve_local_trailer_name(filename)
    if not path:
        notify(
            tr(32162, "Trailer not found locally"),
            xbmcgui.NOTIFICATION_WARNING,
        )
        return
    stem = os.path.splitext(filename)[0]
    if not xbmcgui.Dialog().yesno(
        config.ADDON_NAME,
        tr(32168, "Delete local trailer:\n%s?") % stem,
    ):
        return
    if downloader.delete_local_file(filename):
        notify(tr(32169, "Deleted %s") % stem)
        xbmc.executebuiltin("Container.Refresh")
    else:
        notify(
            tr(32170, "Could not delete trailer"),
            xbmcgui.NOTIFICATION_WARNING,
        )


def autofill_trailers():
    if not config.api_key():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32171, "Set your TMDb API key in add-on settings first."),
        )
        return
    tdir = config.trailer_dir()
    if not tdir:
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32172, "Set your trailer folder in add-on settings first."),
        )
        return
    if config.is_vfs_path(tdir):
        scheme = tdir.split("://", 1)[0]
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(
                32173,
                "Trailer folder must be a local/OS-mounted path (not %s://).",
            )
            % scheme,
        )
        return
    if ytdlp_loader.load() is None:
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(
                32174,
                "yt-dlp is not installed. Run 'Install / update yt-dlp' from Settings -> Maintenance.",
            ),
        )
        return

    local_files = downloader.list_local_trailers(tdir)
    current_count = len(local_files)
    local_index = {}
    for entry in local_files:
        local_index.setdefault(entry["stem"].lower(), entry["path"])
    cap = config.trailer_cap()

    if current_count < cap:
        missing = cap - current_count
        if not xbmcgui.Dialog().yesno(
            config.ADDON_NAME,
            tr(
                32175,
                "Download up to %d missing trailer(s) to fill folder (%d of %d)?",
            )
            % (missing, current_count, cap),
        ):
            return
        wanted = missing
    else:
        default_num = str(min(5, cap))
        raw = xbmcgui.Dialog().numeric(
            0,
            tr(32176, "Folder full (%d/%d) - how many new trailers?")
            % (current_count, cap),
            default_num,
        )
        raw_str = str(raw or "").strip()
        if not raw_str.isdigit() or int(raw_str) <= 0:
            return
        wanted = min(int(raw_str), cap)

    ctx = _discover_filter_context()
    target_height = config.max_height()
    tmdb_client = client()
    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME, tr(32177, "Finding trailers to download...")
    )

    downloaded = 0
    failed = 0
    cancelled = False
    seen_ids = set()

    try:
        for page in range(1, MAX_AUTOFILL_PAGES + 1):
            if cancelled or downloaded >= wanted:
                break
            try:
                payload = tmdb_client.discover(
                    page=page, **ctx["discover_kwargs"]
                )
            except TmdbError as exc:
                notify(str(exc), xbmcgui.NOTIFICATION_ERROR, 6000)
                break

            for movie in payload.get("results", []):
                if dialog.iscanceled():
                    cancelled = True
                    break
                if ctx["exclude_re"]:
                    yr = year_of(movie.get("release_date"))
                    if yr.isdigit() and int(yr) < ctx["min_year"]:
                        continue

                movie_id = movie.get("id")
                title = (
                    movie.get("title")
                    or movie.get("original_title")
                    or tr(32139, "Unknown")
                )
                year = year_of(movie.get("release_date"))
                if not movie_id or movie_id in seen_ids:
                    continue
                seen_ids.add(movie_id)

                stem_lower = downloader.trailer_stem(title, year).lower()
                if stem_lower in local_index:
                    continue

                try:
                    videos = tmdb_client.videos(movie_id)
                except TmdbError:
                    failed += 1
                    continue

                candidates = rank_trailers(videos)
                if not candidates:
                    continue

                best = None
                best_info = None
                best_height = 0
                for candidate in candidates[:TRAILER_CANDIDATES]:
                    if dialog.iscanceled():
                        cancelled = True
                        break
                    dialog.update(
                        int((downloaded / wanted) * 100),
                        tr(32178, "[%d/%d] Checking %s")
                        % (downloaded + 1, wanted, title),
                    )
                    found, info, _err = downloader.probe_info(candidate["key"])
                    if not found:
                        continue
                    if found > best_height:
                        best, best_height, best_info = candidate, found, info
                    if found >= target_height:
                        break

                if cancelled:
                    break
                if best is None:
                    continue

                def progress(pct, msg, _done=downloaded):
                    if dialog.iscanceled():
                        raise downloader.CancelledError("Cancelled")
                    overall = min(
                        99, int(((_done + (pct / 100.0)) / wanted) * 100)
                    )
                    dialog.update(
                        overall, "[%d/%d] %s" % (_done + 1, wanted, msg)
                    )

                try:
                    path = downloader.download(
                        best["key"],
                        title,
                        year,
                        progress_cb=progress,
                        cancel_cb=dialog.iscanceled,
                        pre_extracted_info=best_info,
                    )
                except downloader.DownloadError as exc:
                    if (
                        isinstance(exc, downloader.CancelledError)
                        or str(exc) == "Cancelled"
                        or dialog.iscanceled()
                    ):
                        cancelled = True
                        break
                    failed += 1
                    continue

                downloaded += 1
                local_index[stem_lower] = path
                if downloaded >= wanted:
                    break

            total_pages = min(payload.get("total_pages", 1), 500)
            if page >= total_pages:
                break
    finally:
        dialog.close()

    removed = downloader.prune() if downloaded > 0 else 0
    if downloaded > 0:
        xbmc.executebuiltin("Container.Refresh")

    if cancelled:
        msg = tr(32179, "Auto-fill cancelled (%d downloaded)") % downloaded
        if removed:
            msg += tr(32153, " (pruned %d old)") % removed
        notify(msg)
    elif downloaded == 0:
        notify(
            tr(32180, "No new trailers available to download"),
            xbmcgui.NOTIFICATION_INFO,
        )
    else:
        msg = tr(32181, "Auto-fill saved %d trailer(s)") % downloaded
        if removed:
            msg += tr(32153, " (pruned %d old)") % removed
        if failed:
            msg += tr(32182, " (%d failed)") % failed
        notify(msg)


def delete_trailer(title, year):
    if not xbmcgui.Dialog().yesno(
        config.ADDON_NAME,
        tr(32183, "Delete local trailer for:\n%s?")
        % downloader.format_movie_label(title, year),
    ):
        return
    if downloader.delete_local_trailer(title, year):
        notify(tr(32184, "Deleted trailer for %s") % title)
        xbmc.executebuiltin("Container.Refresh")
    else:
        notify(
            tr(32170, "Could not delete trailer"),
            xbmcgui.NOTIFICATION_WARNING,
        )


def show_movie_context_menu(movie_id, title, year, poster="", fanart=""):
    if not movie_id and not title:
        xbmc.executebuiltin("Action(ContextMenu)")
        return

    has_local = downloader.already_have(title, year)
    have_ffmpeg = ffmpeg_loader.installed()
    entries = _movie_menu_entries(
        movie_id,
        title,
        year,
        has_local=has_local,
        have_ffmpeg=have_ffmpeg,
        poster=poster,
        fanart=fanart,
    )

    idx = xbmcgui.Dialog().contextmenu([entry[0] for entry in entries])
    if idx < 0:
        return

    chosen = entries[idx][1]
    if chosen == "play":
        play_trailer(movie_id, title, year, poster=poster, fanart=fanart)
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
        notify(tr(32185, "Pruned %d trailer(s)") % removed)
        if removed:
            xbmc.executebuiltin("Container.Refresh")


def show_details(movie_id):
    try:
        details = client().details(movie_id)
    except TmdbError as exc:
        notify(str(exc), xbmcgui.NOTIFICATION_ERROR)
        return

    reg = config.region()
    cert = Tmdb.certification_from_details(details, region=reg)
    if cert:
        cert_line = tr(32186, "Certification (%s): %s") % (reg, cert)
    elif reg != "US":
        us_cert = Tmdb.certification_from_details(details, region="US")
        if us_cert:
            cert_line = tr(32187, "Certification (US): %s") % us_cert
        else:
            cert_line = tr(32188, "Certification (%s): Not rated") % reg
    else:
        cert_line = tr(32188, "Certification (%s): Not rated") % reg
    runtime = details.get("runtime")
    release = details.get("release_date") or tr(32139, "Unknown")
    lines = [
        cert_line,
        tr(32189, "Theatrical release: %s") % release,
        tr(32190, "Runtime: %s min") % runtime
        if runtime
        else tr(32191, "Runtime: unknown"),
        tr(32192, "Rating: %.1f from %s votes")
        % (details.get("vote_average") or 0, details.get("vote_count") or 0),
    ]
    genres = [g["name"] for g in details.get("genres", []) if g.get("name")]
    if genres:
        label = tr(32140, "Genre") if len(genres) == 1 else tr(32141, "Genres")
        lines.append("%s: %s" % (label, ", ".join(genres)))

    xbmcgui.Dialog().textviewer(
        details.get("title", tr(32193, "Details")),
        "\n".join(lines) + "\n\n" + (details.get("overview") or ""),
    )


def install_ytdlp():
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, tr(32194, "Installing yt-dlp"))

    def progress(pct, msg):
        dialog.update(pct, msg)

    ok, message = ytdlp_loader.bootstrap(
        progress_cb=progress, cancel_cb=dialog.iscanceled
    )
    dialog.close()
    if not ok and message == "Cancelled":
        notify(tr(32195, "Installation cancelled"))
    else:
        xbmcgui.Dialog().ok(config.ADDON_NAME, message)


def install_ffmpeg():
    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, tr(32196, "Installing ffmpeg"))

    def progress(pct, msg):
        dialog.update(pct, msg)

    ok, message = ffmpeg_loader.bootstrap(
        progress_cb=progress, cancel_cb=dialog.iscanceled
    )
    dialog.close()
    if not ok and message == "Cancelled":
        notify(tr(32195, "Installation cancelled"))
    else:
        xbmcgui.Dialog().ok(config.ADDON_NAME, message)


def normalize_single(title, year):
    if not ffmpeg_loader.installed():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(
                32163,
                "ffmpeg is not installed. Install ffmpeg from Settings -> Maintenance.",
            ),
        )
        return
    path = downloader.find_local_trailer(title, year)
    if not path:
        notify(
            tr(32162, "Trailer not found locally"),
            xbmcgui.NOTIFICATION_WARNING,
        )
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(
        config.ADDON_NAME, tr(32164, "Normalizing audio for %s") % title
    )
    dialog.update(50, tr(32165, "Processing audio with ffmpeg..."))
    ok, err = downloader.normalize_audio(path, cancel_cb=dialog.iscanceled)
    dialog.close()

    if ok:
        notify(tr(32097, "Normalized audio for %s") % title)
    elif err == "Cancelled":
        notify(tr(32166, "Audio normalization cancelled"))
    else:
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(32167, "Audio normalization failed.\n%s") % err,
        )


def normalize_all_trailers():
    if not ffmpeg_loader.installed():
        xbmcgui.Dialog().ok(
            config.ADDON_NAME,
            tr(
                32163,
                "ffmpeg is not installed. Install ffmpeg from Settings -> Maintenance.",
            ),
        )
        return

    count = downloader.count_trailers()
    if count == 0:
        notify(tr(32197, "No trailers in folder"), xbmcgui.NOTIFICATION_INFO)
        return

    if not xbmcgui.Dialog().yesno(
        config.ADDON_NAME,
        tr(
            32198,
            "Normalize audio (EBU R128 loudnorm) across %d trailer(s)?",
        )
        % count,
    ):
        return

    dialog = xbmcgui.DialogProgress()
    dialog.create(config.ADDON_NAME, tr(32199, "Normalizing audio..."))

    def progress(pct, msg):
        dialog.update(pct, msg)

    success, failed = downloader.normalize_all(
        progress_cb=progress, cancel_cb=dialog.iscanceled
    )
    was_cancelled = dialog.iscanceled()
    dialog.close()

    if was_cancelled:
        msg = tr(32200, "Cancelled (%d trailer(s) normalized)") % success
    else:
        msg = tr(32201, "Normalized %d trailer(s)") % success
    if failed:
        msg += tr(32182, " (%d failed)") % failed
    notify(msg)


def folder_status():
    tdir = config.trailer_dir()
    if config.is_vfs_path(tdir):
        folder_line = (
            tr(32202, "%s (unsupported network URL - use local/OS mount)")
            % tdir
        )
    else:
        folder_line = tdir or tr(32203, "not set")
    count = downloader.count_trailers()
    cap = config.trailer_cap()
    norm_status = (
        tr(32204, "enabled")
        if config.normalize_audio()
        else tr(32205, "disabled")
    )
    ffmpeg_status = (
        tr(32206, "installed (up to %dp, audio normalization %s)")
        % (config.max_height(), norm_status)
        if ffmpeg_loader.installed()
        else tr(32207, "not installed (360p only)")
    )
    xbmcgui.Dialog().ok(
        config.ADDON_NAME,
        tr(
            32209,
            "Trailer folder: %s\nTrailers: %d of %d\nyt-dlp: %s\nffmpeg: %s",
        )
        % (
            folder_line,
            count,
            cap,
            ytdlp_loader.installed_version() or tr(32208, "not installed"),
            ffmpeg_status,
        ),
    )


# --------------------------------------------------------------------- router

def _parse_page(raw):
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 1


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
        list_movies(page=_parse_page(params.get("page", 1)))
        return
    if action == "local_trailers":
        list_local_trailers()
        return
    if action == "search":
        search_movies(
            query=params.get("query", ""),
            page=_parse_page(params.get("page", 1)),
        )
        return

    if HANDLE != -1:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)

    movie_id = params.get("movie_id", "").strip()
    title = params.get("title", "")
    year = params.get("year", "")
    video_key = params.get("video_key")
    video_name = params.get("video_name")
    poster = params.get("poster", "")
    fanart = params.get("fanart", "")

    if action == "movie_click":
        click_action = config.default_click_action()
        xbmc.log(
            "[trailergrabber] movie_click action: %s for %s (%s)"
            % (click_action, title, year),
            xbmc.LOGINFO,
        )
        if click_action == "play":
            if not movie_id and not title and not video_key:
                notify(
                    tr(32210, "Missing movie details"),
                    xbmcgui.NOTIFICATION_ERROR,
                )
                return
            play_trailer(
                movie_id,
                title,
                year,
                video_key=video_key,
                poster=poster,
                fanart=fanart,
            )
        elif click_action in ("menu", "context_menu"):
            show_movie_context_menu(
                movie_id, title, year, poster=poster, fanart=fanart
            )
        else:
            if not movie_id and not video_key:
                notify(
                    tr(32211, "Missing movie ID"), xbmcgui.NOTIFICATION_ERROR
                )
                return
            grab(
                movie_id,
                title,
                year,
                target_key=video_key,
                target_name=video_name,
            )
    elif action == "grab":
        if not movie_id and not video_key:
            notify(tr(32211, "Missing movie ID"), xbmcgui.NOTIFICATION_ERROR)
            return
        grab(
            movie_id,
            title,
            year,
            target_key=video_key,
            target_name=video_name,
        )
    elif action == "play":
        if not movie_id and not title and not video_key:
            notify(
                tr(32210, "Missing movie details"), xbmcgui.NOTIFICATION_ERROR
            )
            return
        play_trailer(
            movie_id,
            title,
            year,
            video_key=video_key,
            poster=poster,
            fanart=fanart,
        )
    elif action in ("context_menu", "menu"):
        show_movie_context_menu(
            movie_id, title, year, poster=poster, fanart=fanart
        )
    elif action == "choose_trailer":
        if not movie_id:
            notify(tr(32211, "Missing movie ID"), xbmcgui.NOTIFICATION_ERROR)
            return
        choose_trailer(movie_id, title, year)
    elif action == "delete":
        delete_trailer(title, year)
    elif action == "details":
        if not movie_id:
            notify(tr(32211, "Missing movie ID"), xbmcgui.NOTIFICATION_ERROR)
            return
        show_details(movie_id)
    elif action == "prune":
        removed = downloader.prune()
        notify(tr(32185, "Pruned %d trailer(s)") % removed)
        if removed:
            xbmc.executebuiltin("Container.Refresh")
    elif action == "autofill":
        autofill_trailers()
    elif action == "play_local":
        play_local_file(params.get("filename", ""))
    elif action == "normalize_local":
        normalize_local_file(params.get("filename", ""))
    elif action == "delete_local":
        delete_local_file_action(params.get("filename", ""))
    elif action == "choose_genres":
        genres_mod.choose_excluded()
    elif action == "clear_genres":
        genres_mod.clear_excluded()
        notify(tr(32212, "Genre exclusions cleared"))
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
