"""Kinopoisk client via kinopoiskapiunofficial.tech API.

All methods are synchronous — call them via asyncio.to_thread() from async code.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from copy import copy
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

import requests

# Minimum gap between consecutive KP API calls (seconds).
# The free tier has a strict burst limit; sequential calls without a pause
# all get 429 after the first 3-5 requests.
_KP_REQUEST_INTERVAL = 1.0

logger = logging.getLogger("tg_torrent_drop")

# Matches kinopoisk.ru and kp.ru film/series URLs.
# Group 1 captures the path segment after /film|series|show/.
KP_URL_RE = re.compile(
    r"https?://(?:[a-z0-9-]+\.)?(?:kinopoisk\.ru|kp\.ru)"
    r"/(?:film|series|show)/([^/?#\s]+)",
    re.IGNORECASE,
)

_API_BASE = "https://kinopoiskapiunofficial.tech/api"


class KinopoiskError(RuntimeError):
    pass


class DiscoveryKPUnavailable(KinopoiskError):
    """No authoritative answer. Never cache this as a negative match."""


class DiscoveryKPBudget:
    """Single bot process. Reserve each outgoing request durably, even on timeout."""

    def __init__(self, path: Path, store, today: Callable[[], str], limit: int, previous: dict | None):
        self.path = path
        self.store = store
        self.today = today
        self.limit = limit
        self.previous = previous if isinstance(previous, dict) else {}
        self.calls = 0
        self._blocked_day = None

    @property
    def blocked(self) -> bool:
        return self._blocked_day == self.today()

    def _read(self, day: str) -> dict:
        try:
            stats = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            stats = self.previous
        else:
            if not isinstance(stats, dict) or "http" not in stats:
                raise ValueError("Invalid daily KP counter")
        if stats and date.fromisoformat(str(stats.get("date"))) > date.fromisoformat(day):
            raise ValueError("KP counter is dated in the future")
        if stats.get("date") != day:
            stats = {}
        # The old cache counted logical searches only. Show its estimate separately.
        legacy = round(int(stats.get("searches", 0)) * 1.5) if "http" not in stats else 0
        result = {k: stats.get(k, 0) for k in ("searches", "fallback", "synopsis", "http")}
        if "http" not in stats:
            result["searches"] = 0  # legacy searches are represented only by the estimate
        result["legacy_estimate"] = stats.get("legacy_estimate", legacy)
        if any(type(n) is not int or n < 0 for n in result.values()):
            raise ValueError("Invalid daily KP counts")
        return {"date": day, **result}

    def snapshot(self) -> dict:
        with self.store.lock:
            day = self.today()
            try:
                stats = self._read(day)
            except (OSError, ValueError, TypeError):
                logger.warning("KP budget unavailable, disabling /new requests", exc_info=True)
                return {"date": day, "remaining": 0, "unavailable": True}
            remaining = max(0, self.limit - stats["http"] - stats["legacy_estimate"])
            return {**stats, "remaining": remaining}

    def reserve(self, kind: str) -> None:
        with self.store.lock:
            day = self.today()
            if self._blocked_day == day:
                raise DiscoveryKPUnavailable("KP budget unavailable")
            stats = self.snapshot()
            remaining = stats.pop("remaining")
            if not remaining:
                self._blocked_day = day
                logger.warning("KP budget: /new paused for %s", day)
                raise DiscoveryKPUnavailable("KP budget exhausted or unavailable")
            stats["http"] += 1
            stats[kind] += 1
            try:
                self.store.save_json_file(self.path, stats, "daily KP usage", strict=True)
            except (OSError, TypeError, ValueError) as exc:
                self._blocked_day = day
                logger.warning("KP budget: could not persist reservation", exc_info=True)
                raise DiscoveryKPUnavailable("KP counter write failed") from exc
            self.calls += 1
            if remaining == 1:
                self._blocked_day = stats["date"]


def extract_kp_id(text: str) -> int | None:
    """Extract a numeric Kinopoisk film ID from a URL string.

    Returns None when no valid ID can be found.
    """
    match = KP_URL_RE.search(text)
    if not match:
        return None

    slug = match.group(1).rstrip("/")
    # The slug may be just digits ("12345") or "title-12345"
    id_match = re.search(r"(\d+)$", slug)
    return int(id_match.group(1)) if id_match else None


@dataclass
class KinopoiskInfo:
    kp_id: int
    title_ru: str
    title_en: str
    year: int | None
    media_type: str   # "FILM", "TV_SERIES", "MINI_SERIES", "TV_SHOW", …
    director: str     # comma-separated, may be empty

    @property
    def search_base(self) -> str:
        """Build a clean Rutracker search query from film metadata."""
        title = self.title_ru or self.title_en
        if self.year and self.media_type == "FILM":
            return f"{title} {self.year}"
        return title

    @property
    def type_label(self) -> str:
        return {
            "FILM": "🎬 Фильм",
            "TV_SERIES": "📺 Сериал",
            "MINI_SERIES": "📺 Мини-сериал",
            "TV_SHOW": "📺 Шоу",
            "VIDEO": "🎥 Видео",
        }.get(self.media_type, "🎬")


@dataclass
class KinopoiskMovieMatch:
    kp_id: int
    title_ru: str
    title_en: str
    year: int | None
    media_type: str
    rating: float | None
    genres: list[str]
    votes: int | None = None
    countries: list[str] = field(default_factory=list)
    poster_url: str = ""
    poster_preview_url: str = ""

    @property
    def title(self) -> str:
        return self.title_ru or self.title_en

    @property
    def url(self) -> str:
        return f"https://www.kinopoisk.ru/film/{self.kp_id}/"


def _synchronized(method):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class KinopoiskClient:
    def __init__(self, api_key: str) -> None:
        self._budget: DiscoveryKPBudget | None = None
        self._lock = threading.RLock()
        self._session = requests.Session()
        self._session.headers.update({
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
        })

    def for_discovery(self, budget: DiscoveryKPBudget) -> KinopoiskClient:
        # Keep the shared session and lock. Other callers never inherit the budget.
        client = copy(self)
        client._budget = budget
        return client

    def _movie_get(self, kind: str, url: str, **kwargs):
        if self._budget is not None and self._budget.blocked:
            raise DiscoveryKPUnavailable("KP budget exhausted or unavailable")
        time.sleep(_KP_REQUEST_INTERVAL)
        if self._budget is not None:
            self._budget.reserve(kind)
            kwargs["allow_redirects"] = False
        return self._session.get(url, **kwargs)

    @_synchronized
    def get_film_synopsis(self, kp_id: int) -> str | None:
        """Fetch the KP `description` field for a film by numeric ID.

        Used to enrich /new cards with GPT-generated 1-line explanations
        («💭 Завершение саги Вильнёва…»). Best-effort: returns None on any
        network/API error — the caller treats absence as «no synopsis,
        generate explanation from title+genres only».

        Lightweight wrapper over /v2.2/films/{id}: same endpoint as
        get_film_info but we only need the `description` field, so no
        director lookup or full KinopoiskInfo construction.
        """
        try:
            resp = self._movie_get(
                "synopsis",
                f"{_API_BASE}/v2.2/films/{kp_id}",
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("description") or "", str):
                raise ValueError("Unexpected KP synopsis")
        except (requests.RequestException, ValueError, TypeError) as e:
            logger.warning("KP get_film_synopsis failed for kp_id=%s: %s", kp_id, e)
            if self._budget is not None:
                raise DiscoveryKPUnavailable("KP synopsis unavailable") from e
            return None
        synopsis = (data.get("description") or "").strip()
        return synopsis or None

    def get_film_info(self, kp_id: int) -> KinopoiskInfo:
        """Fetch film/series details by Kinopoisk numeric ID."""
        try:
            resp = self._session.get(
                f"{_API_BASE}/v2.2/films/{kp_id}",
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            raise KinopoiskError(f"Не удалось получить данные из Кинопоиска: {e}") from e

        title_ru = (data.get("nameRu") or "").strip()
        title_en = (data.get("nameEn") or data.get("nameOriginal") or "").strip()
        year_raw = data.get("year")
        media_type = (data.get("type") or "FILM").upper()

        try:
            year: int | None = int(year_raw) if year_raw else None
        except (ValueError, TypeError):
            year = None

        director = self._get_director(kp_id)

        return KinopoiskInfo(
            kp_id=kp_id,
            title_ru=title_ru,
            title_en=title_en,
            year=year,
            media_type=media_type,
            director=director,
        )

    @_synchronized
    def search_series_seasons(self, title: str) -> int | None:
        """Search KinoPoisk for a TV series by title and return its season count.

        Best-effort: returns None if the title is not found or on any network/API error.
        Callers should wrap this in asyncio.to_thread and asyncio.wait_for.
        """
        try:
            resp = self._session.get(
                f"{_API_BASE}/v2.2/films",
                params={"keyword": title, "type": "TV_SERIES", "page": 1},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException:
            return None

        items = data.get("items") or []
        if not items:
            return None

        kp_id = items[0].get("kinopoiskId")
        if not kp_id:
            return None

        return self._get_season_count(int(kp_id))

    def _get_season_count(self, kp_id: int) -> int | None:
        """Return the total number of seasons for a TV series, or None on error."""
        try:
            resp = self._session.get(
                f"{_API_BASE}/v2.2/films/{kp_id}/seasons",
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException:
            return None

        items = data.get("items") or []
        return len(items) if items else None

    @_synchronized
    def search_movie(
        self,
        title: str,
        year: int | None = None,
        alt_title: str = "",
    ) -> KinopoiskMovieMatch | None:
        """Best-effort movie lookup for discovery cards.

        When *alt_title* is present (non-Russian original title) it is tried
        FIRST: foreign-language titles give more precise KP results and avoid
        false matches on Russian titles that share the same word
        (e.g. "Вершина" → wrong Russian film instead of "Apex").
        Falls back to *title* when the alt_title search yields nothing.
        Without an alt_title the single *title* search is used as before.
        """
        if alt_title:
            logger.debug("KP searching alt_title %r first for %r", alt_title, title)
            match = self._search_movie_keyword(alt_title, year)
            if match is None:
                logger.debug("KP alt_title miss, retrying with title %r", title)
                match = self._search_movie_keyword(title, year, fallback=True)
        else:
            match = self._search_movie_keyword(title, year)
        return match

    def _search_movie_keyword(
        self, keyword: str, year: int | None, *, fallback: bool = False
    ) -> KinopoiskMovieMatch | None:
        """Single keyword search against /v2.1/films/search-by-keyword."""
        # Do not append year to the keyword — the API does a full-text match and
        # adding a year number often returns zero results (e.g. "Буратино 2026").
        # Year filtering is already applied client-side below.
        try:
            resp = self._movie_get(
                "fallback" if fallback else "searches",
                f"{_API_BASE}/v2.1/films/search-by-keyword",
                params={"keyword": keyword, "page": 1},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError, TypeError) as e:
            logger.warning("KP HTTP error for %r: %s", keyword, e)
            if self._budget is not None:
                raise DiscoveryKPUnavailable("KP search unavailable") from e
            return None

        films = data.get("films") if isinstance(data, dict) else None
        if not isinstance(films, list):
            logger.warning("KP unexpected response for %r", keyword)
            if self._budget is not None:
                raise DiscoveryKPUnavailable("Malformed KP search response")
            return None

        logger.debug("KP search %r (year filter=%s) → %d results", keyword, year, len(films))

        exact_match: KinopoiskMovieMatch | None = None
        close_match: KinopoiskMovieMatch | None = None

        for item in films[:10]:
            if not isinstance(item, dict):
                continue

            media_type = str(item.get("type") or "").upper()
            if media_type in {"TV_SERIES", "MINI_SERIES", "TV_SHOW"}:
                logger.debug("  skip %r: type=%s", item.get("nameRu"), media_type)
                continue

            try:
                item_year = int(item.get("year")) if item.get("year") else None
            except (TypeError, ValueError):
                item_year = None
            if year and item_year and abs(item_year - year) > 1:
                logger.debug(
                    "  skip %r: year=%s (wanted %s)", item.get("nameRu"), item_year, year
                )
                continue
            # Skip results with no year when we have a known year — avoids
            # matching "announced / coming soon" entries that share a title
            # with the actual film we're looking for (e.g. Russian "Вершина"
            # with year=None beats the correct Netflix "Apex" year=2026).
            if year and item_year is None:
                logger.debug("  skip %r: no year in KP entry (wanted %s)", item.get("nameRu"), year)
                continue

            try:
                raw_rating = str(item.get("rating") or "").replace(",", ".")
                rating = float(raw_rating) if raw_rating and raw_rating != "null" else None
            except ValueError:
                rating = None

            genres = [
                str(g.get("genre", "")).strip()
                for g in item.get("genres", [])
                if isinstance(g, dict) and g.get("genre")
            ][:3]
            countries = [
                str(c.get("country", "")).strip()
                for c in item.get("countries", [])
                if isinstance(c, dict) and c.get("country")
            ][:2]

            try:
                kp_id = int(item.get("filmId") or item.get("kinopoiskId") or 0)
            except (TypeError, ValueError):
                kp_id = 0

            try:
                votes_raw = item.get("ratingVoteCount")
                votes: int | None = int(votes_raw) if votes_raw is not None else None
            except (TypeError, ValueError):
                votes = None

            candidate = KinopoiskMovieMatch(
                kp_id=kp_id,
                title_ru=str(item.get("nameRu") or "").strip(),
                title_en=str(item.get("nameEn") or "").strip(),
                year=item_year,
                media_type=media_type,
                rating=rating,
                genres=genres,
                votes=votes,
                countries=countries,
                poster_url=str(item.get("posterUrl") or "").strip(),
                poster_preview_url=str(item.get("posterUrlPreview") or "").strip(),
            )
            if not (candidate.kp_id and candidate.title):
                continue

            logger.debug(
                "KP candidate %r → %s (id=%s year=%s rating=%s)",
                keyword, candidate.title, candidate.kp_id, candidate.year, candidate.rating,
            )
            # Prefer exact year match; keep ±1 as fallback for festival-premiere offset.
            if year and item_year == year:
                if exact_match is None:
                    exact_match = candidate
            else:
                if close_match is None:
                    close_match = candidate

            # Stop early once we have an exact match — no need to scan further.
            if exact_match is not None:
                break

        result = exact_match or close_match
        if result:
            logger.debug(
                "KP match %r → %s (id=%s year=%s rating=%s%s)",
                keyword, result.title, result.kp_id, result.year, result.rating,
                " [exact year]" if result is exact_match else " [±1 year]",
            )
            return result

        logger.debug("KP no match for %r (year=%s, %d films checked)", keyword, year, len(films[:10]))
        return None

    def _get_director(self, kp_id: int) -> str:
        """Return up to two director names for display (best-effort, never raises)."""
        try:
            resp = self._session.get(
                f"{_API_BASE}/v1/staff",
                params={"filmId": kp_id},
                timeout=10,
            )
            resp.raise_for_status()
            staff = resp.json()
        except (requests.RequestException, ValueError, TypeError):
            return ""

        if not isinstance(staff, list):
            return ""

        seen: set[str] = set()
        directors: list[str] = []
        for person in staff:
            if not isinstance(person, dict):
                continue
            if person.get("professionKey") != "DIRECTOR":
                continue
            name = (person.get("nameRu") or person.get("nameEn") or "").strip()
            if name and name not in seen:
                seen.add(name)
                directors.append(name)
            if len(directors) == 2:
                break

        return ", ".join(directors)
