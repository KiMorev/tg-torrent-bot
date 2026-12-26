"""Jackett torrent indexer client — Torznab API.

Foreground calls are synchronous. Background searches have their own async HTTP pool.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import aiohttp
import requests

logger = logging.getLogger("tg_torrent_drop")
_STARTUP_ERROR = "Jackett ещё запускается — подождите ~1 мин."
_STARTUP_DIAGNOSTIC_ERROR = "Jackett ещё запускается — подождите ~1 мин и повторите /searchstatus."
_APIKEY_QUERY_RE = re.compile(r"(?i)(apikey=)[^&\s]+")

# Characters forbidden in XML 1.0 (except tab \x09, LF \x0A, CR \x0D).
# Some torrent titles or descriptions contain these, causing ET.ParseError.
# Use a regular (non-raw) string so ￾ / ￿ are proper Unicode escapes.
_INVALID_XML_RE = re.compile(
    "[\x00-\x08\x0B\x0C\x0E-\x1F\x7F￾￿\uD800-\uDFFF]"
)


def _strip_invalid_xml(text: str) -> str:
    """Remove characters that are illegal in XML 1.0."""
    return _INVALID_XML_RE.sub("", text)


def _sanitize_error_text(value: object, api_key: str = "") -> str:
    text = str(value)
    if api_key:
        text = text.replace(api_key, "***")
    return _APIKEY_QUERY_RE.sub(r"\1***", text)


class JackettError(RuntimeError):
    pass


class JackettMagnetRedirect(JackettError):
    """Raised when Jackett's download proxy redirects to a magnet: URI.

    This means the tracker has no downloadable .torrent file for this result
    and only provides a magnet link.  The caller should use ``magnet_url``
    from the search result instead.
    """
    def __init__(self, magnet_url: str) -> None:
        super().__init__(f"Torrent не доступен — трекер редиректит на magnet ({magnet_url[:80]})")
        self.magnet_url = magnet_url


@dataclass
class JackettResult:
    title: str
    size: str           # human-readable ("4.1 GB")
    seeders: int
    tracker: str        # indexer name ("rutracker", "kinozal", …)
    topic_url: str      # URL of the topic on the original tracker
    magnet_url: str | None
    torrent_url: str | None  # Jackett proxy download URL
    published_at: str = ""


@dataclass
class JackettIndexerStatus:
    """Per-indexer status reported by Jackett in the `Indexers` field of the
    /api/v2.0/indexers/all/results response.

    Status: 0 = Unknown, 1 = Error, 2 = OK (Jackett JSON API).
    Results: number of items this indexer contributed.
    Error: human-readable error string for a failed search, empty on success.

    We surface this to the caller so it can distinguish a clean Jackett
    response from a partial-failure response (some indexers timed out /
    blocked / returned empty). Critical for the «cold-start per-indexer
    cache wipes content» bug — without this signal we could only guess
    from raw result counts that something went wrong.
    """
    indexer_id: str
    name: str
    status: int
    results: int
    error: str

    @property
    def is_ok(self) -> bool:
        """Indexer contributed usefully to the search response.

        Jackett's ManualSearchResultIndexerStatus uses 2 for OK, including
        successful searches with zero matches. A zero-result response with
        status 0 (Unknown) or 1 (Error) does not confirm an empty search.
        Actual results remain usable regardless of the reported status.
        """
        if self.status == 2:
            return True
        return self.results > 0


@dataclass
class IndexerReply:
    status: JackettIndexerStatus
    rows: list[JackettResult]
    seconds: float
    failure: str = ""


def _indexer_info(item: dict) -> dict:
    info = {"id": item["id"], "name": item.get("name") or item["id"]}
    # Jackett's caps are Torznab category IDs. Missing metadata is not a veto.
    caps = item.get("caps")
    ids = set()
    if isinstance(caps, list):
        for cap in caps:
            if isinstance(cap, dict):
                value = str(cap.get("ID", cap.get("id", "")))
                if re.fullmatch(r"[1-9][0-9]{3}", value):
                    ids.add(int(value))
    if ids:
        info["movies"] = any(2000 <= c < 3000 for c in ids)
    elif isinstance(item.get("potatoenabled"), bool):
        info["movies"] = item["potatoenabled"]
    return info


def _synchronized(method):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


def _fmt_size(size_bytes: int) -> str:
    val = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} PB"


def _classify_response(resp: requests.Response) -> str:
    """Classify a Jackett response to distinguish healthy JSON/XML from HTML.

    Returns one of three values:
    - ``""``        — response is JSON/XML (healthy, continue processing).
    - ``"login"``   — HTML came from a redirect to a login/auth page; the API
                      key was rejected.
    - ``"loading"`` — HTML without a login redirect; Jackett is still starting
                      up or temporarily returned an error page.

    Detection order (most to least reliable):
    1. Content-Type header.
    2. Redirect history + final URL path (login redirect detection).
    3. Body prefix as a last-resort fallback.
    """
    ct = resp.headers.get("Content-Type", "").lower()

    # Known-good types → healthy response.
    if any(t in ct for t in ("json", "xml", "rss", "atom")):
        return ""

    is_html = "html" in ct
    if not is_html:
        # No useful Content-Type — peek at the body.
        try:
            snippet = resp.text.strip()[:15].lower()
            is_html = snippet.startswith("<!") or snippet.startswith("<html")
        except (AttributeError, TypeError):
            pass

    if not is_html:
        return ""

    # HTML confirmed — distinguish login redirect from startup/loading page.
    if resp.history:
        final_path = resp.url.lower()
        if any(seg in final_path for seg in ("/login", "/auth", "/signin")):
            return "login"

    return "loading"


class JackettClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        max_results: int = 10,
        indexers: str = "all",
        search_timeout: float = 90.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._max_results = max_results
        self._indexers = indexers or "all"
        self._search_timeout = max(30.0, float(search_timeout))
        self._lock = threading.RLock()
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "tg-torrent-bot/1.0"})

    def _reset_session(self) -> None:
        """Close and recreate the connection pool.

        Call when a connection error may have left the session in a bad state,
        e.g. stale keep-alive connections after Docker network re-initialisation.
        A fresh session ensures the next request gets a clean TCP connection.
        """
        try:
            self._session.close()
        except Exception:
            pass
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "tg-torrent-bot/1.0"})

    @_synchronized
    def get_indexers(self, *, include_categories: bool = False) -> list[dict]:
        """Return configured indexers with optional movie capability for discovery.
        Raises JackettError on failure.
        """
        url = f"{self._base_url}/api/v2.0/indexers"
        try:
            for attempt in range(2):
                resp = self._session.get(
                    url,
                    params={"apikey": self._api_key, "configured": "true"},
                    timeout=10,
                )
                resp.raise_for_status()
                html_kind = _classify_response(resp)
                if html_kind == "login":
                    raise JackettError(
                        "Jackett вернул страницу входа — API ключ не принят "
                        "(проверьте JACKETT_API_KEY)"
                    )
                if html_kind == "loading":
                    if attempt == 0:
                        logger.debug("Jackett indexers probe returned startup response; retrying once")
                        continue
                    raise JackettError(_STARTUP_ERROR)
                try:
                    data = resp.json()
                except ValueError:
                    if attempt == 0:
                        logger.debug("Jackett indexers probe returned non-JSON response; retrying once")
                        continue
                    raise JackettError(_STARTUP_ERROR)
                if isinstance(data, list):
                    return [
                        _indexer_info(i) if include_categories else {"id": i["id"], "name": i.get("name") or i["id"]}
                        for i in data
                        if isinstance(i, dict) and i.get("configured") and i.get("id")
                    ]
            return []
        except JackettError:
            raise
        except requests.RequestException as e:
            raise JackettError(f"Ошибка получения индексеров: {_sanitize_error_text(e, self._api_key)}") from e

    def discovery_indexers(self) -> list[dict]:
        """Do not hold the manual search/download lock during background inventory."""
        client = JackettClient(self._base_url, self._api_key)
        try:
            return client.get_indexers(include_categories=True)
        finally:
            client._session.close()

    def _isolated_results(self, body: str, tracker: str) -> tuple[list[JackettResult], JackettIndexerStatus | None]:
        """Accept only the requested tracker, even if a proxy ignores Tracker[]."""
        statuses = self.parse_indexer_statuses(body)
        status = next((s for s in statuses if s.indexer_id == tracker), None)
        aliases = {tracker}
        if status and status.name:
            aliases.add(status.name.lower())
        rows = [row for row in self._parse_json_results(body, None) if row.tracker.lower() in aliases]
        if rows:
            for row in rows:
                row.tracker = tracker
            # Real rows are useful even if Jackett lost the per-indexer report.
            status = JackettIndexerStatus(tracker, status.name if status else tracker, 2, len(rows), "")
        elif status:
            status.error = _sanitize_error_text(status.error, self._api_key)
        return rows, status

    async def search_isolated(
        self, query: str, indexers: list[str], *, categories: str = "2000", timeout: float = 15,
    ) -> list[IndexerReply]:
        """One Tracker[] per request. Never touch the foreground session or its last statuses."""
        ids = list(dict.fromkeys(t.strip().lower() for t in indexers if t.strip() and t.strip().lower() != "all"))
        if not ids:
            return []
        # Wait for a slot *before* starting the HTTP deadline. A queued fast
        # indexer must get its own chance even if the first three time out.
        slots = asyncio.Semaphore(3)
        url = f"{self._base_url}/api/v2.0/indexers/all/results"

        async def fetch(tracker: str) -> IndexerReply:
            async with slots:
                started = time.monotonic()
                params = {"apikey": self._api_key, "Query": query, "Tracker[]": tracker}
                if categories:
                    params["Category[]"] = categories
                try:
                    async with session.get(url, params=params, allow_redirects=False) as response:
                        if response.status != 200:
                            failure = f"HTTP {response.status}"
                        else:
                            rows, status = self._isolated_results(await response.text(), tracker)
                            if status is not None:
                                return IndexerReply(status, rows, time.monotonic() - started)
                            failure = "missing_report"
                except TimeoutError:
                    failure = "timeout"
                except aiohttp.ClientError:
                    failure = "network"
                except (JackettError, ValueError, TypeError, AttributeError, OverflowError):
                    failure = "invalid_response"
                # Exception text may contain a URL with the API key.
                status = JackettIndexerStatus(tracker, tracker, 1, 0, failure)
                return IndexerReply(status, [], time.monotonic() - started, failure)

        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout, connect=min(5, timeout), ceil_threshold=60),
            headers={"User-Agent": "tg-torrent-bot/1.0"}, trust_env=True,
        ) as session:
            return await asyncio.gather(*(fetch(tracker) for tracker in ids))

    def foreground_idle(self) -> bool:
        """Check the foreground lock without holding it during a background request."""
        if not self._lock.acquire(blocking=False):
            return False
        self._lock.release()
        return True

    def get_indexers_if_idle(self) -> list[dict] | None:
        return self.discovery_indexers() if self.foreground_idle() else None

    def warmup(
        self,
        query: str,
        indexers: list[str] | None = None,
        *,
        timeout: tuple[float, float] = (5.0, 10.0),
        categories: str = "2000,5000,5070",
    ) -> dict:
        """Lightweight non-throwing search probe for background warmup.

        The method never waits for the shared Jackett lock. If a user search or
        download is already using the client, warmup is skipped so the probe
        cannot block foreground flows.
        """
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "skipped": True, "reason": "busy"}

        started = time.monotonic()
        try:
            params: list[tuple[str, str]] = [
                ("apikey", self._api_key),
                ("Query", query),
            ]
            if categories:
                params.append(("Category[]", categories))
            for tracker_id in indexers or []:
                tracker_id = str(tracker_id).strip()
                if tracker_id and tracker_id.lower() != "all":
                    params.append(("Tracker[]", tracker_id))

            resp = self._session.get(
                f"{self._base_url}/api/v2.0/indexers/all/results",
                params=params,
                timeout=timeout,
            )
            elapsed = round(time.monotonic() - started, 3)
            if resp.status_code == 401:
                return {
                    "ok": False,
                    "skipped": False,
                    "error_kind": "auth",
                    "error": "Invalid Jackett API key",
                    "http_status": resp.status_code,
                    "elapsed_seconds": elapsed,
                }
            resp.raise_for_status()

            html_kind = _classify_response(resp)
            if html_kind in {"login", "loading"}:
                return {
                    "ok": False,
                    "skipped": False,
                    "error_kind": "auth" if html_kind == "login" else "startup",
                    "error": html_kind,
                    "http_status": resp.status_code,
                    "elapsed_seconds": elapsed,
                }

            try:
                data = __import__("json").loads(resp.text)
            except ValueError as exc:
                return {
                    "ok": False,
                    "skipped": False,
                    "error_kind": "startup",
                    "error": str(exc),
                    "http_status": resp.status_code,
                    "elapsed_seconds": elapsed,
                }

            results = data.get("Results") if isinstance(data, dict) else []
            statuses = self.parse_indexer_statuses(resp.text)
            self._last_indexer_statuses = statuses
            return {
                "ok": True,
                "skipped": False,
                "query": query,
                "indexers": list(indexers or []),
                "results_count": len(results) if isinstance(results, list) else 0,
                "indexer_statuses": statuses,
                "failed_indexers": [st.indexer_id for st in statuses if not st.is_ok],
                "http_status": resp.status_code,
                "elapsed_seconds": elapsed,
            }
        except requests.ConnectionError as exc:
            self._reset_session()
            return {
                "ok": False,
                "skipped": False,
                "error_kind": "network",
                "error": _sanitize_error_text(exc, self._api_key),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        except requests.Timeout as exc:
            return {
                "ok": False,
                "skipped": False,
                "error_kind": "timeout",
                "error": _sanitize_error_text(exc, self._api_key),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        except requests.RequestException as exc:
            return {
                "ok": False,
                "skipped": False,
                "error_kind": "http",
                "error": _sanitize_error_text(exc, self._api_key),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        except Exception as exc:  # noqa: BLE001 - warmup must not break background loops.
            return {
                "ok": False,
                "skipped": False,
                "error_kind": "unexpected",
                "error": _sanitize_error_text(exc, self._api_key),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        finally:
            self._lock.release()

    def search(
        self,
        query: str,
        indexers: list[str] | None = None,
        fetch_limit: int | None = None,
        categories: str = "2000,5000,5070",
    ) -> list[JackettResult]:
        results, _ = self.search_with_statuses(
            query,
            indexers=indexers,
            fetch_limit=fetch_limit,
            categories=categories,
        )
        return results

    @_synchronized
    def search_with_statuses(
        self,
        query: str,
        indexers: list[str] | None = None,
        fetch_limit: int | None = None,
        categories: str = "2000,5000,5070",
        *,
        all_results: bool = False,
    ) -> tuple[list[JackettResult], list[JackettIndexerStatus]]:
        """Search Jackett via the JSON API with Tracker[] filtering.

        Uses /api/v2.0/indexers/all/results (JSON endpoint) which correctly
        respects Tracker[] query parameters for indexer filtering.
        The Torznab (/torznab) endpoint ignores Tracker[] and always searches
        all configured indexers via AggregateSearch.

        Jackett's ResultsController treats the {indexerId} path segment as a single
        atomic string — comma-separated IDs are NOT supported. The correct approach
        is to always use the "all" path and pass specific indexers as repeated
        Tracker[] query parameters.

        If categories yields 0 results the call is retried without the category filter.
        """
        # /new needs the whole local response to count and limit each tracker separately.
        limit = None if all_results else (fetch_limit if fetch_limit is not None else self._max_results)
        # JSON endpoint — supports Tracker[] filtering.
        url = f"{self._base_url}/api/v2.0/indexers/all/results"

        # Determine effective tracker filter.
        # indexers param takes priority; fall back to self._indexers config if set.
        effective: list[str] | None = None
        if indexers is not None:
            effective = [i for i in indexers if i.lower() != "all"]
        elif self._indexers.lower() != "all":
            effective = [s.strip() for s in self._indexers.split(",")
                         if s.strip() and s.strip().lower() != "all"]

        # Build params as list of tuples to support repeated Tracker[] keys.
        base: list[tuple[str, str]] = [
            ("apikey", self._api_key),
            ("Query", query),
        ]
        if categories:
            base.append(("Category[]", categories))
        if effective:
            for tid in effective:
                base.append(("Tracker[]", tid))

        def _do_search(params: list[tuple[str, str]]) -> tuple[list[JackettResult], list[JackettIndexerStatus]]:
            try:
                resp = self._session.get(url, params=params, timeout=(10, self._search_timeout))
                resp.raise_for_status()
            except requests.ConnectionError as e:
                self._reset_session()
                raise JackettError(f"Ошибка подключения к Jackett: {_sanitize_error_text(e, self._api_key)}") from e
            except requests.RequestException as e:
                raise JackettError(f"Ошибка подключения к Jackett: {_sanitize_error_text(e, self._api_key)}") from e
            return self._parse_json_results(resp.text, limit), self.parse_indexer_statuses(resp.text)

        results, statuses = _do_search(base)
        # Fallback: retry without category filter if nothing found
        if not results and categories:
            base_no_cat = [(k, v) for k, v in base if k != "Category[]"]
            results, statuses = _do_search(base_no_cat)

        # Stash the latest per-indexer status on the instance so callers that
        # need it (movie discovery — to detect partial outages and merge prev
        # cache for only the failed indexers) can read it after the call,
        # without changing the public search() signature for the many other
        # callers that don't care.
        self._last_indexer_statuses = statuses

        return results, statuses

    def get_last_indexer_statuses(self) -> list[JackettIndexerStatus]:
        """Return per-indexer statuses from the most recent successful search.
        Empty list if no search has been performed or the response didn't
        carry the Indexers field. See JackettIndexerStatus docstring for
        what this is used for."""
        return list(getattr(self, "_last_indexer_statuses", []))

    @_synchronized
    def download_torrent(self, torrent_url: str) -> bytes:
        """Download a .torrent file via Jackett's proxy URL.

        Raises JackettMagnetRedirect when Jackett's proxy redirects to a
        magnet: URI (tracker has no .torrent file, only a magnet link).
        Raises JackettError for all other failures.
        """
        try:
            # Disable auto-redirect so we can intercept magnet: redirects
            # before requests raises InvalidSchema trying to follow them.
            resp = self._session.get(torrent_url, timeout=30, allow_redirects=False)

            # Follow HTTP/HTTPS redirects manually; stop at magnet:
            visited: set[str] = {torrent_url}
            while resp.is_redirect:
                location = resp.headers.get("Location", "")
                if location.startswith("magnet:"):
                    raise JackettMagnetRedirect(location)
                if not location or location in visited or len(visited) > 5:
                    break  # guard against redirect loops
                visited.add(location)
                resp = self._session.get(location, timeout=30, allow_redirects=False)

            resp.raise_for_status()

        except JackettMagnetRedirect:
            raise
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else 0
            body_hint = ""
            if e.response is not None:
                raw = e.response.text[:300].strip().replace("\n", " ")
                body_hint = f" | body: {raw!r}"
            sanitized = _sanitize_error_text(e, self._api_key)
            logger.debug("download_torrent HTTP %s%s", status, body_hint)
            raise JackettError(
                f"Не удалось скачать torrent через Jackett: HTTP {status} — {sanitized}"
            ) from e
        except requests.RequestException as e:
            raise JackettError(
                f"Не удалось скачать torrent через Jackett: {_sanitize_error_text(e, self._api_key)}"
            ) from e

        content_type = resp.headers.get("Content-Type", "")
        if "text/html" in content_type:
            html_hint = resp.text[:200].strip().replace("\n", " ")
            logger.debug("download_torrent returned HTML (session issue?): %r", html_hint)
            raise JackettError(
                "Jackett вернул HTML вместо torrent-файла — вероятно, сессия трекера устарела."
            )
        if len(resp.content) < 20 or not resp.content.startswith(b"d"):
            logger.debug(
                "download_torrent: unexpected content type=%r, first bytes=%r",
                content_type, resp.content[:40],
            )
            raise JackettError("Полученный файл не является torrent-файлом.")
        return resp.content

    @_synchronized
    def test_connection(self) -> dict:
        """Probe Jackett and return a structured diagnostics dict."""
        result: dict = {
            "reachable": False,
            "http_status": None,
            "api_ok": False,
            "indexers": [],
            "error": "",
        }
        url = f"{self._base_url}/api/v2.0/indexers"
        try:
            for attempt in range(2):
                resp = self._session.get(
                    url,
                    params={"apikey": self._api_key, "configured": "true"},
                    timeout=10,
                )
                result["reachable"] = True
                result["http_status"] = resp.status_code
                if resp.status_code == 401:
                    result["error"] = "Неверный API-ключ Jackett."
                    return result
                if resp.status_code not in (200, 404):
                    result["error"] = f"Jackett вернул HTTP {resp.status_code}."
                    return result
                if resp.status_code == 200:
                    # Classify the response before attempting JSON parse so we can
                    # give an accurate error instead of a misleading one.
                    html_kind = _classify_response(resp)
                    if html_kind == "login":
                        result["error"] = (
                            "Jackett вернул страницу входа — API ключ не принят "
                            "(проверьте JACKETT_API_KEY)"
                        )
                        return result
                    if html_kind == "loading":
                        result["error"] = _STARTUP_DIAGNOSTIC_ERROR
                        if attempt == 0:
                            logger.debug("Jackett diagnostics returned startup response; retrying once")
                            continue
                        return result
                    try:
                        data = resp.json()
                    except ValueError:
                        # Body is not valid JSON and wasn't detected as HTML above —
                        # most likely Jackett is still initialising (empty body).
                        result["error"] = _STARTUP_DIAGNOSTIC_ERROR
                        if attempt == 0:
                            logger.debug("Jackett diagnostics returned non-JSON response; retrying once")
                            continue
                        return result
                    if isinstance(data, list):
                        result["api_ok"] = True
                        result["indexers"] = [
                            {"id": i.get("id", ""), "name": i.get("name") or i.get("id", "")}
                            for i in data
                            if i.get("configured")
                        ]
                return result
        except requests.ConnectionError:
            self._reset_session()
            result["error"] = f"Нет соединения с Jackett ({self._base_url})."
        except requests.Timeout:
            result["error"] = "Таймаут подключения к Jackett (>10 сек)."
        except requests.RequestException as e:
            result["error"] = f"Сетевая ошибка: {_sanitize_error_text(e, self._api_key)}"
        except KeyError as e:
            result["error"] = f"Ошибка разбора ответа: {e}"
        return result

    @staticmethod
    def parse_indexer_statuses(json_text: str) -> list[JackettIndexerStatus]:
        """Extract per-indexer status from a Jackett /results response.

        Returns empty list if the `Indexers` field is absent or malformed —
        callers should treat that as «no per-indexer signal available» and
        fall back to coarser detection (e.g. whole-Jackett error).
        """
        try:
            data = __import__("json").loads(json_text)
        except ValueError:
            return []
        indexers = data.get("Indexers") if isinstance(data, dict) else None
        if not isinstance(indexers, list):
            return []
        statuses: list[JackettIndexerStatus] = []
        for entry in indexers:
            if not isinstance(entry, dict):
                continue
            try:
                statuses.append(JackettIndexerStatus(
                    indexer_id=(entry.get("ID") or "").strip().lower(),
                    name=(entry.get("Name") or "").strip(),
                    status=int(entry.get("Status") or 0),
                    results=int(entry.get("Results") or 0),
                    error=(entry.get("Error") or "").strip(),
                ))
            except (TypeError, ValueError):
                continue
        return statuses

    def _parse_json_results(self, json_text: str, limit: int | None = None) -> list[JackettResult]:
        """Parse Jackett JSON API response (/api/v2.0/indexers/all/results)."""
        try:
            data = __import__("json").loads(json_text)
        except ValueError as e:
            raise JackettError(f"Не удалось разобрать ответ Jackett (JSON): {e}") from e

        items = data.get("Results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise JackettError("Неожиданный формат ответа Jackett (нет поля Results)")

        results: list[JackettResult] = []
        for item in items:
            try:
                title = (item.get("Title") or "").strip()
                if not title:
                    continue

                size_bytes = int(item.get("Size") or 0)
                seeders = int(item.get("Seeders") or 0)
                tracker = (item.get("TrackerId") or item.get("Tracker") or "").strip()
                topic_url = (item.get("Details") or item.get("Guid") or "").strip()
                if not topic_url.startswith("http"):
                    topic_url = ""
                raw_link = (item.get("Link") or "").strip()
                raw_magnet = (item.get("MagnetUri") or "").strip()
                # Guard: some indexers incorrectly put magnet URI in Link.
                # In that case treat it as magnet, not torrent_url.
                if raw_link.startswith("magnet:"):
                    magnet_url: str | None = raw_link or raw_magnet or None
                    torrent_url: str | None = None
                else:
                    torrent_url = raw_link or None
                    magnet_url = raw_magnet or None
                published_at = str(item.get("PublishDate") or item.get("FirstSeen") or "").strip()

                results.append(JackettResult(
                    title=title,
                    size=_fmt_size(size_bytes),
                    seeders=seeders,
                    tracker=tracker,
                    topic_url=topic_url,
                    magnet_url=magnet_url,
                    torrent_url=torrent_url,
                    published_at=published_at,
                ))

                if limit is not None and len(results) >= limit:
                    break
            except (AttributeError, TypeError, ValueError):
                logger.debug("Failed to parse Jackett JSON result item", exc_info=True)
                continue

        return results

    def _parse_results(self, xml_text: str, limit: int | None = None) -> list[JackettResult]:
        xml_text = _strip_invalid_xml(xml_text)
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            # Log the exact position and character to aid diagnosis.
            line_no, col_no = getattr(e, "position", (0, 0))
            xml_lines = xml_text.splitlines()
            bad_char: str | None = None
            context_snippet = ""
            if 0 < line_no <= len(xml_lines):
                bad_line = xml_lines[line_no - 1]
                if 0 < col_no <= len(bad_line):
                    bad_char = bad_line[col_no - 1]
                context_snippet = bad_line[max(0, col_no - 30): col_no + 30]
            logger.error(
                "XML parse error at line=%d col=%d bad_char=%r (U+%04X) context=%r",
                line_no, col_no,
                bad_char, ord(bad_char) if bad_char else 0,
                context_snippet,
            )
            raise JackettError(f"Не удалось разобрать ответ Jackett: {e}") from e

        channel = root.find("channel")
        if channel is None:
            return []

        results: list[JackettResult] = []
        for item in channel.findall("item"):
            try:
                title = (item.findtext("title") or "").strip()
                if not title:
                    continue

                try:
                    size_bytes = int(item.findtext("size") or "0")
                except ValueError:
                    size_bytes = 0

                topic_url = (item.findtext("comments") or "").strip()
                if not topic_url.startswith("http"):
                    topic_url = (item.findtext("guid") or "").strip()
                if not topic_url.startswith("http"):
                    topic_url = ""

                published_at = (item.findtext("pubDate") or "").strip()

                # torznab:attr elements — namespace-agnostic
                attrs: dict[str, str] = {}
                enclosure_url: str = ""
                enclosure_type: str = ""
                for child in item:
                    local = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                    if local == "attr":
                        name = child.get("name", "")
                        value = child.get("value", "")
                        if name and value:
                            attrs[name] = value
                    elif local == "enclosure":
                        enclosure_url = child.get("url", "").strip()
                        enclosure_type = child.get("type", "").strip()

                try:
                    seeders = int(attrs.get("seeders", "0") or "0")
                except ValueError:
                    seeders = 0

                # Determine torrent_url and magnet_url from Torznab enclosure and attrs.
                # Priority: <enclosure type="application/x-bittorrent"> → .torrent URL
                #           <enclosure type="...magnet..."> or magneturl attr → magnet URL
                # <link> in RSS is the tracker page URL, not the download URL.
                attr_magnet = attrs.get("magneturl") or None
                if enclosure_type and "magnet" in enclosure_type:
                    torrent_url = None
                    magnet_url = enclosure_url or attr_magnet
                elif enclosure_url:
                    torrent_url = enclosure_url
                    magnet_url = attr_magnet
                else:
                    # Fallback to <link> if no enclosure present (non-standard response)
                    fallback_link = (item.findtext("link") or "").strip()
                    if fallback_link.startswith("magnet:"):
                        torrent_url = None
                        magnet_url = fallback_link or attr_magnet
                    else:
                        torrent_url = fallback_link or None
                        magnet_url = attr_magnet

                tracker = attrs.get("tracker") or attrs.get("indexer") or attrs.get("trackerId") or ""

                results.append(JackettResult(
                    title=title,
                    size=_fmt_size(size_bytes),
                    seeders=seeders,
                    tracker=tracker,
                    topic_url=topic_url,
                    magnet_url=magnet_url,
                    torrent_url=torrent_url,
                    published_at=published_at,
                ))

                effective_limit = limit if limit is not None else self._max_results
                if len(results) >= effective_limit:
                    break
            except (AttributeError, TypeError, ValueError):
                logger.debug("Failed to parse Jackett result item", exc_info=True)
                continue

        return results
