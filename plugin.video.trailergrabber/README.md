# Trailer Grabber

A Kodi add-on that lists popular films from TMDb, filters them by genre and
certification, and downloads the trailers straight into your PreShow Experience
trailer folder. Everything runs on the LibreELEC box — no Docker, no external
host.

## Install

1. Copy `plugin.video.trailergrabber-1.0.0.zip` to the NUC (SMB share, USB stick,
   or `scp` to `/storage/`).
2. Kodi → Add-ons → Install from zip file → pick the zip.
3. Open the add-on settings.

## First-run setup

**API key.** Type it into the *API key* field in the add-on settings. Kodi's web
interface (Settings → Services → Control → Allow remote control via HTTP) is the
least painful route: browse to the NUC from a laptop and paste the key in.

**Trailer folder.** Point this at the same folder PreShow reads its random
trailers from.

**yt-dlp.** Settings → Maintenance → *Install / update yt-dlp*. This pulls the
pure-python wheel from PyPI and unpacks it into the add-on's own profile
directory under `userdata`, which is writable even though LibreELEC's root
filesystem is not. Re-run it every couple of months — YouTube changes things and
yt-dlp needs to keep up.

If you have `script.module.yt-dlp` available in a repo, that gets used instead
and you can skip this step.

**ffmpeg (optional, ~128 MB download).** Settings -> Maintenance -> *Install /
update ffmpeg*. YouTube no longer publishes progressive streams above 360p:
anything higher arrives as separate video-only and audio-only streams that have
to be merged, and merging needs an ffmpeg binary. LibreELEC has none, because
Kodi links ffmpeg as libraries rather than shipping a callable binary, so this
fetches a static build into the same profile directory as yt-dlp.

Without it the add-on still works, but every trailer is capped at 360p and the
maximum resolution setting has no effect. With it you get H.264/AAC at your
chosen height. *Status* reports which of the two you are on.

## Using it

Open the add-on and you get the popular list: poster, title, year, genres,
rating and plot, all from a single TMDb `discover` call. Titles you already have
a trailer for are marked with a green asterisk.

Click one and it finds the best YouTube trailer, downloads it, then prunes the
folder back under your cap by deleting the oldest files. Context menu on any
item gives you certification, runtime and vote count — that's a second API call,
so it only happens for the item you ask about.

## Notes

- With ffmpeg installed, downloads merge separate video and audio streams and
  prefer H.264/AAC over YouTube's AV1/Opus "best", which many set-top boxes
  cannot decode in hardware. Without it, only the 360p progressive stream is
  usable — YouTube publishes nothing higher as a single file any more.
- A few studios restrict their videos to clients that carry nothing above 360p.
  The add-on checks TMDb's other listings for the same film before settling,
  and says so in the notification when it had to.
- Certification filtering uses TMDb's `certification.lte` with
  `certification_country=US`. Unrated films may still appear; if that bothers
  you, the details dialog will show "Not rated".
- A trailer's own rating can differ from the film's. A red-band trailer on a
  PG-13 film is possible.
- `vote_count.gte=50` is applied so the popular list isn't full of noise.

## Layout

```
plugin.video.trailergrabber/
├── addon.py                  router + list building + dialogs
├── addon.xml
└── resources/
    ├── settings.xml
    ├── icon.png / fanart.jpg
    ├── language/resource.language.en_gb/strings.po
    └── lib/
        ├── config.py         settings accessors and paths
        ├── tmdb.py           TMDb client (stdlib only)
        ├── genres.py         genre cache + multi-select dialog
        ├── ytdlp_loader.py   finds or bootstraps yt-dlp
        ├── ffmpeg_loader.py  finds or bootstraps a static ffmpeg
        ├── kodi_compat.py    works around Kodi's broken datetime.strptime
        └── downloader.py     format selection, download, FIFO prune
```
