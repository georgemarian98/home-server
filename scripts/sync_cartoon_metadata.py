#!/usr/bin/env python3

import argparse
import difflib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


VIDEO_EXTENSIONS = {
    ".3gp",
    ".asf",
    ".avi",
    ".divx",
    ".flv",
    ".m4v",
    ".mkv",
    ".m2ts",
    ".m2v",
    ".mov",
    ".mts",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".ogv",
    ".ts",
    ".vob",
    ".webm",
    ".wmv",
}
FILENAME_PATTERN = re.compile(
    r"^(?P<show>.+?) - S(?P<season>\d+)E(?P<episode>\d+) - "
    r"(?P<title>.+?)(?:\s+\[(?P<quality>[^\]]+)\])?\.[^.]+$",
    re.IGNORECASE,
)
JELLYFIN_PERSON_KINDS = {
    kind.casefold(): kind
    for kind in (
        "Unknown",
        "Actor",
        "Director",
        "Composer",
        "Writer",
        "GuestStar",
        "Producer",
        "Conductor",
        "Lyricist",
        "Arranger",
        "Engineer",
        "Mixer",
        "Remixer",
        "Creator",
        "Artist",
        "AlbumArtist",
        "Author",
        "Illustrator",
        "Penciller",
        "Inker",
        "Colorist",
        "Letterer",
        "CoverArtist",
        "Editor",
        "Translator",
        "Narrator",
    )
}
JELLYFIN_PERSON_KIND_BY_ROLE = {
    "originalmusiccomposer": "Composer",
    "musiccomposer": "Composer",
    "composer": "Composer",
    "director": "Director",
    "producer": "Producer",
    "writer": "Writer",
    "screenplay": "Writer",
}

# TODO: Fill the dict with known ids for the TVDB records that the script could not identify. Structure: "RECORD_NAME": "TVDB_ID"
tvdb_short_ids: dict[str, str] = {
}

# TODO: Fill the dict with known ids for the TMDB records that the script could not identify. Structure: "RECORD_NAME": "TMDB_ID"
tmdb_short_ids: dict[str, str] = {
}

MULTIPLE_MATCHES_REPORT = Path(__file__).resolve().parent / "tvdb_multiple_matches.txt"
NO_MATCHES_REPORT = Path(__file__).resolve().parent / "tvdb_no_matches.txt"


class ApiError(Exception):
    pass


class AmbiguousMovieMatchError(ApiError):
    pass


class NoMovieMatchError(ApiError):
    pass


class AmbiguousTmdbMatchError(ApiError):
    pass


class ApiClient:
    def __init__(self, base_url, token=None, bearer_token=False):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.bearer_token = bearer_token

    def request(self, method, path, query=None, body=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            url = f"{url}?{urlencode(query)}"

        headers = {"Accept": "application/json"}
        if self.token:
            if self.bearer_token:
                headers["Authorization"] = f"Bearer {self.token}"
            else:
                headers["Authorization"] = (
                    'MediaBrowser Client="sync-cartoon-metadata", '
                    'Device="sync-cartoon-metadata", '
                    'DeviceId="sync-cartoon-metadata", Version="1.0", '
                    f'Token="{self.token}"'
                )
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")

        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=30) as response:
                response_body = response.read()
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise ApiError(
                f"{method} {path} returned HTTP {error.code}: {detail}"
            ) from error
        except URLError as error:
            raise ApiError(f"{method} {path} failed: {error.reason}") from error

        if not response_body:
            return {}
        try:
            return json.loads(response_body)
        except json.JSONDecodeError as error:
            raise ApiError(f"{method} {path} returned invalid JSON") from error


def parse_filename(path):
    match = FILENAME_PATTERN.match(path.name)
    if not match:
        return None
    return {
        "show": match.group("show"),
        "season": int(match.group("season")),
        "episode": int(match.group("episode")),
        "title": match.group("title"),
        "quality": match.group("quality"),
    }


def _named_values(value):
    if isinstance(value, str):
        if value.strip():
            yield value.strip()
    elif isinstance(value, list):
        for item in value:
            yield from _named_values(item)
    elif isinstance(value, dict):
        name = value.get("name") or value.get("Name")
        if isinstance(name, str) and name.strip():
            yield name.strip()
        else:
            for key, nested in value.items():
                if key.lower() not in {"type", "companytype"}:
                    yield from _named_values(nested)


def _unique(values):
    result = []
    seen = set()
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _tvdb_people(records):
    people = []
    for person in records or []:
        if not isinstance(person, dict):
            continue
        name = person.get("personName") or person.get("person")
        if not name:
            continue
        role = person.get("name")
        people_type = person.get("peopleType") or "Actor"
        if isinstance(people_type, str):
            people_type = JELLYFIN_PERSON_KINDS.get(people_type.casefold())
        else:
            people_type = None
        if people_type is None:
            role_key = _normalize_title(role) if isinstance(role, str) else ""
            people_type = JELLYFIN_PERSON_KIND_BY_ROLE.get(role_key, "Unknown")
        entry = {
            "Name": name,
            "Type": people_type,
        }
        if role:
            entry["Role"] = role
        people.append(entry)
    return people


def _imdb_id(*records):
    for record in records:
        for key in ("imdbId", "imdb_id", "imdb"):
            value = record.get(key)
            if isinstance(value, str) and value.startswith("tt"):
                return value
        for remote_id in record.get("remoteIds") or []:
            if not isinstance(remote_id, dict):
                continue
            source = str(
                remote_id.get("sourceName")
                or remote_id.get("type")
                or remote_id.get("source")
                or ""
            ).casefold()
            remote_value = remote_id.get("id")
            if "imdb" in source and isinstance(remote_value, str):
                return remote_value
    return None


def build_metadata_patch(episode, episode_details, series_details, provider_id="Tvdb"):
    details = {**episode, **episode_details}
    patch = {}

    title = details.get("name")
    if title:
        patch["Name"] = title

    overview = details.get("overview")
    if overview:
        patch["Overview"] = overview

    rating = details.get("communityRating")
    if rating is None:
        rating = details.get("averageRating")
    if isinstance(rating, (int, float)) and not isinstance(rating, bool):
        patch["CommunityRating"] = rating

    aired = details.get("aired")
    if not aired:
        first_release = details.get("first_release")
        if isinstance(first_release, dict):
            aired = first_release.get("date")
    if isinstance(aired, str) and re.match(r"^\d{4}-\d{2}-\d{2}", aired):
        date = aired[:10]
        patch["PremiereDate"] = f"{date}T00:00:00Z"
        patch["ProductionYear"] = int(date[:4])
    else:
        year = details.get("year")
        try:
            if year is not None:
                patch["ProductionYear"] = int(str(year)[:4])
        except ValueError:
            pass

    provider_ids = {}
    if details.get("id") is not None:
        provider_ids[provider_id] = str(details["id"])
    imdb_id = _imdb_id(details)
    if imdb_id:
        provider_ids["Imdb"] = imdb_id
    if provider_ids:
        patch["ProviderIds"] = provider_ids

    genres = _unique(list(_named_values(details.get("genres") or series_details.get("genres"))))
    if genres:
        patch["Genres"] = genres

    tags = _unique(
        list(
            _named_values(
                details.get("tagOptions")
                or details.get("tags")
                or series_details.get("tags")
            )
        )
    )
    if tags:
        patch["Tags"] = tags

    people = _tvdb_people(
        details.get("characters") or series_details.get("characters") or []
    )
    if people:
        patch["People"] = people

    companies = (
        details.get("studios")
        or details.get("companies")
        or series_details.get("companies")
    )
    studios = _unique(list(_named_values(companies)))
    if studios:
        patch["Studios"] = [{"Name": studio} for studio in studios]

    return patch


def merge_metadata(item, patch):
    merged = {**item, **patch}
    if "ProviderIds" in patch:
        merged["ProviderIds"] = {
            **(item.get("ProviderIds") or {}),
            **patch["ProviderIds"],
        }
    return merged


def _get_jellyfin_episodes(client, user_id):
    items = []
    start_index = 0
    page_size = 1000
    while True:
        query = {
            "Recursive": "true",
            "IncludeItemTypes": "Episode",
            "Fields": "Path",
            "StartIndex": start_index,
            "Limit": page_size,
        }
        if user_id:
            query["UserId"] = user_id
        response = client.request("GET", "/Items", query=query)
        page = response.get("Items", [])
        items.extend(page)
        total = response.get("TotalRecordCount", len(items))
        if not page or len(items) >= total:
            break
        start_index += len(page)
    return items


def _match_jellyfin_episode(path, candidates):
    normalized_path = os.path.normcase(os.path.abspath(path))
    exact = [
        item
        for item in candidates
        if item.get("Path")
        and os.path.normcase(os.path.abspath(item["Path"])) == normalized_path
    ]
    if len(exact) == 1:
        return exact[0]

    same_name = [
        item
        for item in candidates
        if item.get("Path")
        and os.path.basename(item["Path"]).casefold() == path.name.casefold()
    ]
    return same_name[0] if len(same_name) == 1 else None


def _tvdb_token(client, api_key, pin):
    credentials = {"apikey": api_key}
    if pin:
        credentials["pin"] = pin
    response = client.request("POST", "/login", body=credentials)
    token = response.get("data", {}).get("token")
    if not token:
        raise ApiError("TVDB login response did not contain an access token")
    client.token = token


def _tvdb_movie(client, title):
    title_options = [title.replace("_", " ")]
    title_options.extend(
        part.replace("_", " ") for part in title.split("__")
    )
    queries = list(
        dict.fromkeys(value.strip() for value in title_options if value.strip())
    )
    wanted = _filename_title_options(title)
    matches = {}
    search_records = {}
    for query in queries:
        response = client.request(
            "GET",
            "/search",
            query={"query": query, "type": "movie", "limit": 100},
        )
        for result in response.get("data", []):
            movie_id = result.get("tvdb_id") or result.get("id")
            if movie_id is not None:
                search_records[str(movie_id)] = result
            if not any(
                _normalize_title(name) in wanted for name in _record_names(result)
            ):
                continue
            if movie_id is not None:
                matches[str(movie_id)] = result

    movie_id_override = _configured_tvdb_short_id(title)
    if movie_id_override:
        movie_id = movie_id_override
        search_record = search_records.get(movie_id, {})
    elif len(matches) != 1:
        if matches:
            candidates = ", ".join(
                f"{item.get('name', 'untitled')} (TVDB {movie_id})"
                for movie_id, item in sorted(matches.items())
            )
            raise AmbiguousMovieMatchError(
                f"TVDB found multiple exact movie matches for {title!r}: "
                f"{candidates}"
            )
        raise NoMovieMatchError(f"TVDB found no exact movie match for {title!r}")
    else:
        movie_id, search_record = next(iter(matches.items()))

    movie = client.request("GET", f"/movies/{movie_id}/extended").get("data")
    if not isinstance(movie, dict) or str(movie.get("id")) != movie_id:
        raise ApiError(f"TVDB did not return movie {movie_id}")
    return {**search_record, **movie}


def _tmdb_movie(client, title, api_key):
    title_options = [title.replace("_", " ")]
    title_options.extend(
        part.replace("_", " ") for part in title.split("__")
    )
    queries = list(
        dict.fromkeys(value.strip() for value in title_options if value.strip())
    )
    wanted = _filename_title_options(title)
    matches = {}
    search_records = {}
    for query in queries:
        response = client.request(
            "GET",
            "/search/movie",
            query={"api_key": api_key, "query": query, "include_adult": "false"},
        )
        for result in response.get("results", []):
            movie_id = result.get("id")
            if movie_id is not None:
                search_records[str(movie_id)] = result
            result_names = [
                result.get(key)
                for key in ("title", "original_title")
                if isinstance(result.get(key), str)
            ]
            if not any(_normalize_title(name) in wanted for name in result_names):
                continue
            if movie_id is not None:
                matches[str(movie_id)] = result

    movie_id_override = _configured_short_id(
        title, tmdb_short_ids, "TMDB"
    )
    if movie_id_override:
        movie_id = movie_id_override
        search_result = search_records.get(movie_id, {})
    elif len(matches) != 1:
        if matches:
            candidates = ", ".join(
                f"{item.get('title', 'untitled')} (TMDB {movie_id})"
                for movie_id, item in sorted(matches.items())
            )
            raise AmbiguousTmdbMatchError(
                f"TMDB found multiple exact movie matches for {title!r}: "
                f"{candidates}"
            )
        raise NoMovieMatchError(f"TMDB found no exact movie match for {title!r}")
    else:
        movie_id, search_result = next(iter(matches.items()))
    details = client.request(
        "GET",
        f"/movie/{movie_id}",
        query={"api_key": api_key},
    )
    if not isinstance(details, dict) or str(details.get("id")) != movie_id:
        raise ApiError(f"TMDB did not return movie {movie_id}")

    overview = details.get("overview") or search_result.get("overview")
    release_date = details.get("release_date") or search_result.get("release_date")
    return {
        **search_result,
        **details,
        "id": details["id"],
        "name": details.get("title") or search_result.get("title"),
        "overview": overview,
        "first_release": {"date": release_date},
        "communityRating": details.get("vote_average"),
        "genres": details.get("genres"),
        "studios": details.get("production_companies"),
        "imdb_id": details.get("imdb_id"),
    }


def _normalize_title(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _configured_tvdb_short_id(title):
    return _configured_short_id(title, tvdb_short_ids, "TVDB")


def _configured_short_id(title, mappings, provider):
    title_key = _normalize_title(title)
    movie_ids = set()
    for mapped_title, movie_id in mappings.items():
        if not isinstance(mapped_title, str):
            raise ApiError(f"{provider.lower()}_short_ids keys must be movie titles")
        if _normalize_title(mapped_title) != title_key:
            continue
        if movie_id is None or not str(movie_id).strip():
            raise ApiError(
                f"{provider.lower()}_short_ids has no movie ID for {mapped_title!r}"
            )
        movie_ids.add(str(movie_id).strip())

    if len(movie_ids) > 1:
        raise ApiError(
            f"{provider.lower()}_short_ids has conflicting movie IDs for {title!r}"
        )
    return next(iter(movie_ids), None)


def _filename_title_options(title):
    options = [title.replace("_", " ")]
    options.extend(part.replace("_", " ") for part in title.split("__"))
    return {_normalize_title(option) for option in options if option.strip()}


def _record_names(record):
    names = []
    for key in ("name", "title"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            names.append(value)
    aliases = record.get("aliases", [])
    for alias in aliases:
        value = alias.get("name") if isinstance(alias, dict) else alias
        if isinstance(value, str) and value.strip():
            names.append(value)
    translations = record.get("translations", {})
    if isinstance(translations, dict):
        names.extend(
            translation["name"]
            for translation in translations.get("nameTranslations", [])
            if isinstance(translation, dict)
            and isinstance(translation.get("name"), str)
        )
    return names


def _write_title_report(path, titles):
    content = "".join(f"{title}\n" for title in sorted(titles))
    try:
        path.write_text(content, encoding="utf-8")
    except OSError as error:
        raise ApiError(
            f"Could not write TVDB title report {path}: {error}"
        ) from error


def sync_folder(
    folder,
    jellyfin,
    tvdb,
    dry_run,
    user_id,
    tmdb=None,
    tmdb_api_key=None,
):
    episodes = _get_jellyfin_episodes(jellyfin, user_id)
    by_name = {}
    for item in episodes:
        item_path = item.get("Path")
        if item_path:
            by_name.setdefault(os.path.basename(item_path).casefold(), []).append(item)

    updated = 0
    failed = 0
    ambiguous_titles = set()
    unmatched_titles = set()
    files = sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and path.suffix.casefold() in VIDEO_EXTENSIONS
    )

    for path in files:
        parsed = parse_filename(path)

        if not parsed:
            print(f"SKIP filename does not match expected format: {path}")
            continue

        item = _match_jellyfin_episode(
            path, by_name.get(path.name.casefold(), [])
        )
        if not item:
            print(f"SKIP no unique Jellyfin episode match: {path}")
            continue

        item_id = item.get("Id")
        if not item_id:
            print(f"SKIP Jellyfin episode is missing its item ID: {path}")
            failed += 1
            continue

        try:
            try:
                movie = _tvdb_movie(tvdb, parsed["title"])
                provider_id = "Tvdb"
            except (NoMovieMatchError, AmbiguousMovieMatchError):
                if tmdb is None or not tmdb_api_key:
                    raise NoMovieMatchError(
                        f"TVDB found no exact match for {parsed['title']!r}; "
                        "set TMDB_API_KEY to enable TMDB fallback"
                    )
                movie = _tmdb_movie(tmdb, parsed["title"], tmdb_api_key)
                provider_id = "Tmdb"
            patch = build_metadata_patch(movie, {}, {}, provider_id)
            if not patch:
                raise ApiError(f"{provider_id} returned no supported movie metadata")

            if dry_run:
                print(f"DRY RUN {path.stem}: {provider_id}, {', '.join(sorted(patch))}")
            else:
                current = jellyfin.request(
                    "GET",
                    f"/Items/{item_id}",
                    query={"UserId": user_id} if user_id else None,
                )
                current = merge_metadata(current, patch)
                jellyfin.request("POST", f"/Items/{item_id}", body=current)
                print(f"UPDATED {path.stem}: {provider_id}, {', '.join(sorted(patch))}")
            updated += 1
        except AmbiguousMovieMatchError as error:
            print(f"AMBIGUOUS {path.stem}: {error}", file=sys.stderr)
            ambiguous_titles.add(parsed["title"])
            failed += 1
        except AmbiguousTmdbMatchError as error:
            print(f"AMBIGUOUS {path.stem}: {error}", file=sys.stderr)
            ambiguous_titles.add(parsed["title"])
            failed += 1
        except NoMovieMatchError as error:
            print(f"NOMATCH {path.stem}: {error}", file=sys.stderr)
            unmatched_titles.add(parsed["title"])
            failed += 1
        except ApiError as error:
            print(f"ERROR {path.stem}: {error}", file=sys.stderr)
            failed += 1

    _write_title_report(MULTIPLE_MATCHES_REPORT, ambiguous_titles)
    _write_title_report(NO_MATCHES_REPORT, unmatched_titles)
    print(f"Finished: {updated} {'previewed' if dry_run else 'updated'}, {failed} failed.")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(
        description="Update cartoon short-film metadata in Jellyfin using TVDB and TMDB."
    )
    parser.add_argument("folder", type=Path, help="Folder containing short-film videos")
    parser.add_argument(
        "--jellyfin-url",
        default=os.getenv("JELLYFIN_URL", "http://localhost:8096"),
        help="Jellyfin base URL (default: JELLYFIN_URL or http://localhost:8096)",
    )
    parser.add_argument(
        "--jellyfin-user-id",
        default=os.getenv("JELLYFIN_USER_ID"),
        help="Jellyfin user ID (needed with API keys for item lookups)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the metadata fields that would be updated without changing Jellyfin",
    )
    args = parser.parse_args()

    if not args.folder.is_dir():
        parser.error(f"{args.folder} is not a directory")

    jellyfin_api_key = os.getenv("JELLYFIN_API_KEY")
    tvdb_api_key = os.getenv("TVDB_API_KEY")
    if not jellyfin_api_key or not tvdb_api_key:
        parser.error("Set both JELLYFIN_API_KEY and TVDB_API_KEY environment variables")

    jellyfin = ApiClient(args.jellyfin_url, jellyfin_api_key)
    tvdb = ApiClient("https://api4.thetvdb.com/v4", bearer_token=True)
    tmdb_api_key = os.getenv("TMDB_API_KEY")
    tmdb = ApiClient("https://api.themoviedb.org/3")

    try:
        _tvdb_token(tvdb, tvdb_api_key, os.getenv("TVDB_PIN"))
        return sync_folder(
            args.folder,
            jellyfin,
            tvdb,
            args.dry_run,
            args.jellyfin_user_id,
            tmdb,
            tmdb_api_key,
        )
    except ApiError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
