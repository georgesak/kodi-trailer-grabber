<img src="plugin.video.trailergrabber/resources/icon.png" width="96" align="right" alt="">

# Kodi Trailer Grabber

A Kodi 20+ add-on that browses or searches films on TMDb and downloads their trailers straight into a local folder. This is useful in combination with [PreShow Experience](https://github.com/ruuk/script.preshowexperience), so that the trailers shown are from a list of curated ones based on your preference.

Built for a LibreELEC box, where the root filesystem is read-only and nothing can be pip-installed: `yt-dlp` and `ffmpeg` are fetched into the add-on's own profile directory instead, with SHA-256 verification and atomic rollback on failure.

[![Release](https://img.shields.io/github/v/release/georgesak/Kodi-Trailer-Grabber)](https://github.com/georgesak/Kodi-Trailer-Grabber/releases/latest)
[![Kodi](https://img.shields.io/badge/Kodi-20%2B-blue)](https://kodi.tv/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

## What it does

- Lists current in-theatre and upcoming films from TMDb with poster, year, genres, rating, and plot, from a single `discover` call.
- **Search movies...** directly by title on TMDb with paginated results.
- **Local trailers (X/Y)** browser showing downloaded trailers newest-first with file size, modified date, queue position, playback, audio normalization, and deletion.
- **Auto-fill trailer folder** batch action that downloads missing trailers matching your active filters up to your cap (or prompts how many oldest trailers to refresh when already full).
- Filters by theatrical releases (`with_release_type=2|3`), excluded genres, release region, and US MPAA age certification.
- Downloads the best available trailer (reusing extraction metadata in a single pass), normalizes audio to 48 kHz EBU R128, and prunes the folder back under your cap, oldest first.
- Streams HD previews up to your configured maximum height with multi-candidate fallback and movie artwork.
- Marks films you already have a trailer for with a green asterisk.

## Install

### Option A: Repository install (recommended — automatic updates)

1. Kodi → Settings → **File manager** → **Add source** → enter `https://georgesak.github.io/kodi-trailer-grabber/` and name it `Trailer Grabber` (or download `repository.trailergrabber-1.0.0.zip` from [the latest release](https://github.com/georgesak/kodi-trailer-grabber/releases/latest)).
2. Kodi → Add-ons → **Install from zip file** → select `Trailer Grabber` → install `repository.trailergrabber-1.0.0.zip`.
3. Kodi → Add-ons → **Install from repository** → **Kodi Trailer Grabber Repository** → **Video add-ons** → **Trailer Grabber** → **Install**.
4. Open the add-on's settings.

Kodi will now update **Trailer Grabber** automatically whenever a new release is published.

### Option B: Standalone zip install (manual updates)

1. Download `plugin.video.trailergrabber-3.0.0.zip` from [the latest release](https://github.com/georgesak/kodi-trailer-grabber/releases/latest).
2. Kodi → Add-ons → **Install from zip file** → pick the zip.
3. Open the add-on's settings.

## Setup

| Step | Where | Notes |
| --- | --- | --- |
| TMDb API key | General → API key | A free [v3 key](https://www.themoviedb.org/settings/api). Typing on a remote is miserable — Kodi's web interface from a laptop is easier. |
| Trailer folder | General → Folder | A **local or OS-mounted** folder PreShow reads its random trailers from (mount SMB/NFS shares at the OS/LibreELEC level rather than using `smb://` or `nfs://` URLs). |
| yt-dlp | Maintenance → Install / update yt-dlp | Required. Atomic, SHA-256-verified install into the add-on profile directory. Re-run every couple of months; YouTube changes things. |
| ffmpeg | Maintenance → Install / update ffmpeg | Optional, ~128 MB. Static builds supported on Linux x64/ARM64 and Windows x64/ARM64; elsewhere install `ffmpeg` on `PATH`. See below. |

If both a profile `vendor/` copy (from **Install / update yt-dlp**) and `script.module.yt-dlp` are present, the profile `vendor/` copy takes priority so you can stay ahead of lagging Kodi repo packages; `script.module.yt-dlp` is used automatically otherwise.

## Resolution, and why ffmpeg matters

YouTube no longer publishes progressive (video and audio in one file) streams above 360p. Anything higher arrives as separate video-only and audio-only streams that must be merged, and merging needs an `ffmpeg` **binary** — which LibreELEC does not have, because Kodi links ffmpeg as libraries rather than shipping a callable one.

- **With ffmpeg** — trailers at your chosen height, preferring H.264/AAC over YouTube's AV1/Opus "best", which many set-top boxes cannot decode in hardware. Audio loudness is automatically normalized via two-pass EBU R128 (`loudnorm` at -16 LUFS, 48 kHz output, skipping silent or already-normalized clips and preserving file timestamps for FIFO pruning). `.webm` files use Opus audio.
- **Without it** — every trailer is capped at 360p, the maximum resolution setting has no effect, and audio normalization is unavailable.

Maintenance → **Show status** reports which of the two you are on.

Some films are capped at 360p regardless: a few studios restrict their videos to clients that carry nothing better. The add-on checks TMDb's other listings for the same film first, takes the best one available, and says so in the notification when it had to settle.

## Settings

| Setting | Default | |
| --- | --- | --- |
| Keep at most | 20 | Once the folder exceeds this, the oldest trailers are deleted. |
| Maximum resolution | 1080p | Honoured only when `ffmpeg` is installed. |
| Normalize audio | on | Normalizes trailer audio loudness using `ffmpeg` (EBU R128 `loudnorm` at -16 LUFS, 48 kHz). |
| Default click action | Download trailer | Primary click behavior: Download trailer, Play / preview trailer, or Context menu. |
| Playback engine | Auto | Stream engine for preview: Auto (direct with fallback), Direct stream (`yt-dlp`), or YouTube add-on. |
| Show releases | In theatres & upcoming | In theatres & upcoming, In theatres only, or Upcoming only. |
| Theatrical window | 60 | Days after theatrical premiere a film is considered still in theatres. |
| Release region | US | Two-letter country code for theatrical release dates. |
| Exclude re-releases of older films | on | Exclude catalog movies returning to theatres for anniversary screenings (2-year primary release window so festival acquisitions are kept). |
| Excluded genres | none | Multi-select, fetched live from TMDb. |
| Maximum rating | none | Ceiling US MPAA age rating (e.g. PG-13 excludes R and NC-17). |
| Allow unrated & pending | on | Include unrated/pending films when a maximum rating is set. |
| Skip SSL certificate verification | off | **Advanced** troubleshooting setting under Maintenance. Disables HTTPS certificate verification in `yt-dlp` only if needed. |

## Top-of-page & context menu actions

Top of page 1:
- **Search movies...**: Search TMDb by title.
- **Local trailers (X/Y)**: Browse downloaded trailers newest-first with size, date, queue position, playback, normalization, and deletion.
- **Auto-fill trailer folder**: Download missing trailers matching your active filters up to your cap (or prompt how many oldest trailers to refresh when already full). Also available under Settings → Maintenance.

Context menu on movies:
- **Play trailer**: Plays local video file if already grabbed (instant, full resolution); streams online trailer (HD with candidate fallback and movie artwork) otherwise.
- **Choose trailer...**: Opens an interactive list of all listed YouTube trailers/teasers with resolutions and dates, allowing you to pick one to download or preview.
- **Normalize audio**: Available on downloaded trailers when `ffmpeg` is installed to re-process audio loudness.
- **Delete local trailer**: Deletes a downloaded trailer from the folder and clears its downloaded marker.
- **Details / certification**: Displays certification (falling back to US MPAA when the configured region has none), theatrical release date, runtime, ratings, and genres.
- **Prune trailer folder now**: Trims the trailer folder back under the configured cap.

## Notes and limitations

- Requires **Kodi 20 (Nexus)** or newer (`xbmc.python` `3.0.1`).
- Maximum rating (`G`–`NC-17`) is always evaluated against **US MPAA** certifications while **Release region** controls theatrical release dates.
- A trailer's own rating can differ from the film's — a red-band trailer on a PG-13 film is possible.
- Unrated films can still appear when certification filtering is on; the details dialog shows "Not rated".
- Filenames are `Title Year.mp4` (parentheses and unsafe punctuation are stripped by `safe_name()`), so re-grabbing a film replaces its trailer rather than accumulating copies.

## Building & testing from source

```bash
git clone https://github.com/georgesak/Kodi-Trailer-Grabber.git
cd Kodi-Trailer-Grabber
python3 -m unittest discover -s tests -v
python3 build.py --clean --repo
```

On Windows you can also run `./build.bat` (or `pwsh ./build.ps1` on Linux/macOS/Windows) to build the standalone plugin zip. `build.py --repo` validates `addon.xml`, syntax-checks every Python module, packages `README.md` and `LICENSE` alongside the add-on under a single `<addon-id>/` top-level folder with forward slashes, builds `dist/plugin.video.trailergrabber-3.0.0.zip` and `dist/repository.trailergrabber-1.0.0.zip`, and generates the GitHub Pages Kodi repository tree under `dist/gh-pages/`.

## Layout

```text
.
├── build.py                  cross-platform stdlib packager + Kodi repo builder
├── build.ps1 / build.bat     PowerShell packager and Windows wrapper
├── LICENSE                   MIT license
├── README.md
├── .github/workflows/ci.yml  unit tests, zip build, tagged releases, Pages deploy
├── repository/
│   └── repository.trailergrabber/
│       ├── addon.xml         Kodi repository definition (GitHub Pages feed)
│       └── resources/icon.png
├── tests/                    stdlib unittest suite with Kodi stubs
└── plugin.video.trailergrabber/
    ├── addon.py              router, list/search/local views, auto-fill, dialogs
    ├── addon.xml
    └── resources/
        ├── settings.xml
        ├── icon.png / fanart.jpg
        ├── language/resource.language.en_gb/strings.po
        └── lib/
            ├── config.py         settings accessors, cached Addon, tr() helper
            ├── http_util.py      streaming downloads, SHA-256, User-Agent, cancel
            ├── tmdb.py           TMDb client (stdlib only, interruptible backoff)
            ├── genres.py         genre cache and multi-select dialog
            ├── ytdlp_loader.py   atomic SHA-256-verified yt-dlp installer
            ├── ffmpeg_loader.py  atomic SHA-256-verified Linux/Windows ffmpeg installer
            ├── kodi_compat.py    works around Kodi's broken datetime.strptime
            └── downloader.py     probe reuse, format selection, loudnorm, FIFO prune
```

### One oddity worth knowing about

`kodi_compat.py` exists because `datetime.strptime` is unusable inside Kodi's embedded interpreter. CPython caches the `_strptime` module in a C-level static; Kodi builds and finalises a fresh interpreter per add-on invocation, and that static outlives the teardown pointing at a cleared module. Every call then raises `TypeError: 'NoneType' object is not callable` — including the one `yt-dlp` makes while parsing a video's upload date. `time.strptime` is unaffected, so `datetime.datetime` is swapped for a subclass routed through it (preserving `%z` timezone offsets), and only when the broken implementation is detected.

## License

[MIT](LICENSE).
