<img src="plugin.video.trailergrabber/resources/icon.png" width="96" align="right" alt="">

# Kodi Trailer Grabber

A Kodi add-on that browses popular films on TMDb and downloads their trailers straight into a folder. This is useful in combination with [PreShow Experience](https://github.com/ruuk/script.preshowexperience), so that the trailers shown are from a list of curated ones based on your preference.

Built for a LibreELEC box, where the root filesystem is read-only and nothing can be pip-installed: yt-dlp and ffmpeg are fetched into the add-on's own profile directory instead.

[![Release](https://img.shields.io/github/v/release/georgesak/Kodi-Trailer-Grabber)](https://github.com/georgesak/Kodi-Trailer-Grabber/releases/latest)
[![Kodi](https://img.shields.io/badge/Kodi-19%2B-blue)](https://kodi.tv/)
[![License](https://img.shields.io/badge/license-MIT-green)](#license)

## What it does

- Lists current in-theatre and upcoming films from TMDb with poster, year, genres, rating and plot, from a single `discover` call.
- Filters by theatrical releases (`with_release_type=2|3`) to avoid movies already released to disk or streaming.
- Filters by excluded genres, release region, and age certification, server-side.
- Downloads the best available trailer and prunes the folder back under your cap, oldest first.
- Marks films you already have a trailer for with a green asterisk.

## Install

1. Download the zip from [the latest release](https://github.com/georgesak/Kodi-Trailer-Grabber/releases/latest).
2. Kodi → Add-ons → **Install from zip file** → pick the zip.
3. Open the add-on's settings.

## Setup

| Step | Where | Notes |
| --- | --- | --- |
| TMDb API key | General → API key | A free [v3 key](https://www.themoviedb.org/settings/api). Typing on a remote is miserable — Kodi's web interface from a laptop is easier. |
| Trailer folder | General → Folder | The folder PreShow reads its random trailers from. |
| yt-dlp | Maintenance → Install / update yt-dlp | Required. Re-run every couple of months; YouTube changes things. |
| ffmpeg | Maintenance → Install / update ffmpeg | Optional, ~128 MB. See below. |

`script.module.yt-dlp` is used instead if you already have it in a repo.

## Resolution, and why ffmpeg matters

YouTube no longer publishes progressive (video and audio in one file) streams above 360p. Anything higher arrives as separate video-only and audio-only streams that must be merged, and merging needs an ffmpeg **binary** — which LibreELEC does not have, because Kodi links ffmpeg as libraries rather than shipping a callable one.

- **With ffmpeg** — trailers at your chosen height, preferring H.264/AAC over YouTube's AV1/Opus "best", which many set-top boxes cannot decode in hardware. Audio loudness is automatically normalized via EBU R128 (`loudnorm` at -16 LUFS) so volume across trailers is consistent in PreShow sequences.
- **Without it** — every trailer is capped at 360p, the maximum resolution setting has no effect, and audio normalization is unavailable.

Maintenance → **Status** reports which of the two you are on.

Some films are capped at 360p regardless: a few studios restrict their videos to clients that carry nothing better. The add-on checks TMDb's other listings for the same film first, takes the best one available, and says so in the notification when it had to settle.

## Settings

| Setting | Default | |
| --- | --- | --- |
| Keep at most | 20 | Once the folder exceeds this, the oldest trailers are deleted. |
| Maximum resolution | 1080p | Honoured only when ffmpeg is installed. |
| Normalize audio | on | Normalizes trailer audio loudness using ffmpeg (EBU R128 loudnorm at -16 LUFS). |
| Default click action | Download trailer | Primary click behavior: Download trailer, Play / preview trailer, or Context menu. |
| Playback engine | Auto | Stream engine for preview: Auto (direct with fallback), Direct stream (yt-dlp), or YouTube add-on. |
| Show releases | In theatres & upcoming | In theatres & upcoming, In theatres only, or Upcoming only. |
| Theatrical window | 60 | Days after theatrical premiere a film is considered still in theatres. |
| Release region | US | Two-letter country code for release dates and age certifications. |
| Exclude re-releases of older films | on | Exclude catalog movies (such as Practical Magic or Star Wars) returning to theatres for anniversary screenings. |
| Excluded genres | none | Multi-select, fetched live from TMDb. |
| Maximum rating | none | Ceiling age rating (e.g. PG-13 excludes R and NC-17). |
| Allow unrated & pending | on | Include unrated/pending films when a maximum rating is set. |

## Context menu actions

- **Play trailer**: Plays local video file if already grabbed (instant, full resolution); streams online trailer otherwise.
- **Choose trailer...**: Opens an interactive list of all listed YouTube trailers/teasers with resolutions and dates, allowing you to pick one to download or preview.
- **Normalize audio**: Available on downloaded trailers to re-process audio loudness using ffmpeg.
- **Delete local trailer**: Deletes a downloaded trailer from the folder and clears its downloaded marker.
- **Details / certification**: Displays certification, theatrical release date, runtime, ratings, and genres.
- **Prune trailer folder now**: Trims the trailer folder back under the configured cap.

## Notes and limitations

- A trailer's own rating can differ from the film's — a red-band trailer on a PG-13 film is possible.
- Unrated films can still appear when certification filtering is on; the details dialog shows "Not rated".
- `with_release_type=2|3` ensures only films with theatrical releases are shown.
- Filenames are `Title Year.mp4`, so re-grabbing a film replaces its trailer rather than accumulating copies.

## Building from source

```
git clone https://github.com/georgesak/Kodi-Trailer-Grabber.git
cd Kodi-Trailer-Grabber
./build.bat
```

`build.ps1` reads the id and version straight out of `addon.xml`, syntax-checks every Python file, and writes an installable zip to `dist/` with a single top-level folder named after the add-on id — which is what Kodi's "Install from zip file" expects. `build.bat -Clean` empties `dist/` first.

## Layout

```
plugin.video.trailergrabber/
├── addon.py                  router, list building, dialogs
├── addon.xml
└── resources/
    ├── settings.xml
    ├── icon.png / fanart.jpg
    ├── language/resource.language.en_gb/strings.po
    └── lib/
        ├── config.py         settings accessors and paths
        ├── tmdb.py           TMDb client (stdlib only)
        ├── genres.py         genre cache and multi-select dialog
        ├── ytdlp_loader.py   finds or bootstraps yt-dlp
        ├── ffmpeg_loader.py  finds or bootstraps a static ffmpeg
        ├── kodi_compat.py    works around Kodi's broken datetime.strptime
        └── downloader.py     format selection, download, FIFO prune
```

### One oddity worth knowing about

`kodi_compat.py` exists because `datetime.strptime` is unusable inside Kodi's embedded interpreter. CPython caches the `_strptime` module in a C-level static; Kodi builds and finalises a fresh interpreter per add-on invocation, and that static outlives the teardown pointing at a cleared module. Every call then raises `TypeError: 'NoneType' object is not callable` — including the one yt-dlp makes while parsing a video's upload date. `time.strptime` is unaffected, so `datetime.datetime` is swapped for a subclass routed through it, and only when the broken implementation is detected.

## License

MIT.
