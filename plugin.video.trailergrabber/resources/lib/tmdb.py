"""Minimal TMDb v3 client. Standard library only - no external deps."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

API_ROOT = "https://api.themoviedb.org/3"
IMAGE_ROOT = "https://image.tmdb.org/t/p"

POSTER_SIZE = "w500"
FANART_SIZE = "w1280"

# US movie certifications, weakest to strongest. Used to build the
# certification.lte query and to order the settings dropdown.
US_CERTIFICATIONS = ["G", "PG", "PG-13", "R", "NC-17"]

TIMEOUT = 15


class TmdbError(Exception):
    pass


class Tmdb:
    def __init__(self, api_key, language="en-US", region="US"):
        if not api_key:
            raise TmdbError("No TMDb API key configured")
        self.api_key = api_key.strip()
        self.language = language
        self.region = region

    # ---------------------------------------------------------------- request

    def _get(self, path, **params):
        params["api_key"] = self.api_key
        params.setdefault("language", self.language)
        # Drop empty values so we never send e.g. without_genres=
        clean = {k: v for k, v in params.items() if v not in (None, "", [])}
        url = "%s%s?%s" % (API_ROOT, path, urllib.parse.urlencode(clean))

        last_error = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    url, headers={"Accept": "application/json"}
                )
                with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429:  # rate limited, back off and retry
                    time.sleep(1 + attempt)
                    last_error = exc
                    continue
                if exc.code == 401:
                    raise TmdbError("TMDb rejected the API key (401)")
                raise TmdbError("TMDb HTTP error %s" % exc.code)
            except urllib.error.URLError as exc:
                last_error = exc
                time.sleep(1 + attempt)
            except (ValueError, OSError) as exc:
                last_error = exc
                break
        raise TmdbError("Could not reach TMDb: %s" % last_error)

    # ------------------------------------------------------------------ calls

    def genres(self):
        """[{'id': 28, 'name': 'Action'}, ...]"""
        return self._get("/genre/movie/list").get("genres", [])

    def discover(self, page=1, without_genres=None, max_certification=None,
                 allow_unrated=True, include_adult=False, min_votes=None,
                 with_release_type="2|3", release_date_gte=None,
                 release_date_lte=None, region=None,
                 primary_release_date_gte=None):
        """Movies filtered server-side.

        Everything the list view needs comes back in this one call: poster,
        title, release_date, genre_ids, vote_average, overview.
        """
        target_region = region or self.region
        params = {
            "sort_by": "popularity.desc",
            "page": page,
            "include_adult": "true" if include_adult else "false",
            "include_video": "false",
        }
        if min_votes is not None:
            params["vote_count.gte"] = min_votes
        if with_release_type:
            params["with_release_type"] = with_release_type
        if target_region:
            params["region"] = target_region
        if release_date_gte:
            params["release_date.gte"] = release_date_gte
        if release_date_lte:
            params["release_date.lte"] = release_date_lte
        if primary_release_date_gte:
            params["primary_release_date.gte"] = primary_release_date_gte
        if without_genres:
            params["without_genres"] = ",".join(str(g) for g in without_genres)
        if max_certification:
            params["certification_country"] = target_region
            if allow_unrated:
                if max_certification in US_CERTIFICATIONS:
                    idx = US_CERTIFICATIONS.index(max_certification)
                    allowed = US_CERTIFICATIONS[:idx + 1] + ["NR"]
                    params["certification"] = "|".join(allowed)
                else:
                    params["certification"] = "%s|NR" % max_certification
            else:
                params["certification.lte"] = max_certification
        return self._get("/discover/movie", **params)

    def videos(self, movie_id):
        return self._get("/movie/%s/videos" % movie_id).get("results", [])

    def details(self, movie_id):
        return self._get(
            "/movie/%s" % movie_id, append_to_response="release_dates"
        )

    # ----------------------------------------------------------------- helpers

    @staticmethod
    def image_url(path, size=POSTER_SIZE):
        if not path:
            return ""
        return "%s/%s%s" % (IMAGE_ROOT, size, path)

    @staticmethod
    def certification_from_details(details, region="US"):
        """Dig the certificate out of an append_to_response=release_dates blob."""
        for entry in details.get("release_dates", {}).get("results", []):
            if entry.get("iso_3166_1") != region:
                continue
            for release in entry.get("release_dates", []):
                cert = (release.get("certification") or "").strip()
                if cert:
                    return cert
        return ""


def rank_trailers(videos, prefer_official=True):
    """Best-first list of YouTube trailers from a /movie/{id}/videos payload.

    Ranking: Trailer beats Teaser, official beats unofficial, bigger beats
    smaller, newer beats older. The caller gets the whole list rather than
    just the winner, because YouTube refuses to serve some videos at all and
    offers others only in low resolution - a film usually has a second or
    third listing that works.
    """
    type_rank = {"Trailer": 3, "Teaser": 2, "Clip": 1}
    candidates = []
    for video in videos:
        if video.get("site") != "YouTube" or not video.get("key"):
            continue
        rank = type_rank.get(video.get("type"), 0)
        if not rank:
            continue
        official = 1 if video.get("official") else 0
        candidates.append(
            (
                rank,
                official if prefer_official else 0,
                video.get("size") or 0,
                video.get("published_at") or "",
                video,
            )
        )
    candidates.sort(key=lambda item: item[:4], reverse=True)
    return [item[4] for item in candidates]


def pick_trailer(videos, prefer_official=True):
    """The single best YouTube trailer, or None."""
    ranked = rank_trailers(videos, prefer_official)
    return ranked[0] if ranked else None
