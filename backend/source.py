"""Read the configured candidate list over HTTPS without writing to the source."""

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

import httpx


class SourceError(Exception):
    """A refresh failed before the candidate data could be published."""


class SourceConfigurationError(SourceError):
    """The local candidate API settings are missing or invalid."""


@dataclass(frozen=True)
class CandidateAPI:
    url: str = field(default="", repr=False)
    token: str = field(default="", repr=False)
    items_path: str = "records"
    total_path: str = ""
    has_next_path: str = ""
    current_page_path: str = ""
    total_pages_path: str = ""
    page_param: str = "page"
    page_size_param: str = "pageSize"
    first_page: int = 1
    page_size: int = 100
    max_pages: int = 1000
    max_records: int = 100_000
    max_page_bytes: int = 16 * 1024 * 1024
    max_snapshot_bytes: int = 64 * 1024 * 1024
    scope: str = "Aroha authorized internal candidate API pool"

    @classmethod
    def from_env(cls) -> "CandidateAPI":
        def value(key: str, default: str = "") -> str:
            return os.environ.get(f"CANDIDATE_API_{key}", default).strip()

        try:
            return cls(
                url=value("URL"),
                token=value("TOKEN"),
                items_path=value("ITEMS_PATH", "records"),
                total_path=value("TOTAL_PATH"),
                has_next_path=value("HAS_NEXT_PATH"),
                current_page_path=value("CURRENT_PAGE_PATH"),
                total_pages_path=value("TOTAL_PAGES_PATH"),
                page_param=value("PAGE_PARAM", "page"),
                page_size_param=value("PAGE_SIZE_PARAM", "pageSize"),
                first_page=int(value("FIRST_PAGE", "1")),
                page_size=int(value("PAGE_SIZE", "100")),
                max_pages=int(value("MAX_PAGES", "1000")),
                max_records=int(value("MAX_RECORDS", "100000")),
                scope=value(
                    "SCOPE", "Aroha authorized internal candidate API pool"
                ),
            )
        except ValueError:
            raise SourceConfigurationError(
                "The candidate API paging settings must be integers."
            ) from None

    def endpoint(self) -> httpx.URL:
        if not self.url or not self.token:
            raise SourceConfigurationError(
                "Configure the candidate API endpoint and bearer token in the backend."
            )
        try:
            url = httpx.URL(self.url)
            token_ok = self.token.isascii() and all(
                char.isprintable() and not char.isspace()
                for char in self.token
            )
        except (httpx.InvalidURL, ValueError):
            raise SourceConfigurationError(
                "The candidate API endpoint is invalid."
            ) from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or url.fragment
            or not token_ok
        ):
            raise SourceConfigurationError(
                "The candidate API requires an HTTPS endpoint and a valid backend bearer token."
            )
        if (
            self.first_page < 0
            or min(
                self.page_size,
                self.max_pages,
                self.max_records,
                self.max_page_bytes,
                self.max_snapshot_bytes,
            )
            <= 0
            or not self.page_param
            or not self.page_size_param
            or self.page_param == self.page_size_param
            or not self.scope
        ):
            raise SourceConfigurationError(
                "The candidate API paging or scope settings are invalid."
            )
        return url


LIVE_WINDOW = timedelta(days=45)


def _created_at(item: dict[str, Any]) -> datetime:
    try:
        value = datetime.fromisoformat(item["createdAt"])
        if value.tzinfo is not None:
            return value.astimezone(UTC)
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    raise SourceError(
        "A candidate record lacks a valid time-zone-aware createdAt timestamp."
    )


def _field_at(payload: Any, path: str) -> Any:
    if not path:
        return payload
    for field_name in path.split("."):
        if not isinstance(payload, dict) or field_name not in payload:
            raise SourceError(
                "A configured candidate API response field is missing."
            )
        payload = payload[field_name]
    return payload


def _read_page(
    client: httpx.Client, url: httpx.URL, byte_limit: int, deadline: float
) -> bytearray:
    try:
        with client.stream("GET", url) as response:
            if response.status_code in (401, 403):
                raise SourceError(
                    "The candidate API rejected the configured authorization."
                )
            if response.status_code == 429:
                raise SourceError(
                    "The candidate API rate limit was reached. Try refreshing later."
                )
            if not 200 <= response.status_code < 300:
                raise SourceError(
                    "The candidate API returned an unsuccessful response."
                )
            if (
                response.headers.get("Content-Encoding", "identity").lower()
                != "identity"
            ):
                raise SourceError(
                    "The candidate API returned an unsupported content encoding."
                )
            body = bytearray()
            for chunk in response.iter_bytes(chunk_size=64 * 1024):
                if monotonic() > deadline:
                    raise SourceError(
                        "The candidate API refresh exceeded its time limit."
                    )
                if len(body) + len(chunk) > byte_limit:
                    raise SourceError(
                        "The candidate API response exceeded its size limit."
                    )
                body.extend(chunk)
            return body
    except httpx.HTTPError:
        raise SourceError(
            "The candidate API could not be reached or timed out."
        ) from None


def fetch_candidates(
    settings: CandidateAPI,
    *,
    transport: httpx.BaseTransport | None = None,
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return the completed population or raise without publishing a partial list."""
    url = settings.endpoint()
    # A full portal refresh can span hundreds of sequential five-record pages.
    deadline = monotonic() + 30 * 60
    cutoff = as_of - LIVE_WINDOW if as_of is not None else None
    previous_created: datetime | None = None
    scanned = 0
    records: list[dict[str, Any]] = []
    seen_pages: set[bytes] = set()
    expected_total: int | None = None
    expected_pages: int | None = None
    seen_ids: set[str] = set()
    received_bytes = 0

    with httpx.Client(
        headers={
            "Authorization": f"Bearer {settings.token}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        },
        timeout=20,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    ) as client:
        for page_number in range(
            settings.first_page, settings.first_page + settings.max_pages
        ):
            if monotonic() > deadline:
                raise SourceError(
                    "The candidate API refresh exceeded its time limit."
                )
            page_url = url.copy_merge_params(
                {
                    settings.page_param: page_number,
                    settings.page_size_param: settings.page_size,
                }
            )
            body = _read_page(
                client,
                page_url,
                min(
                    settings.max_page_bytes,
                    settings.max_snapshot_bytes - received_bytes,
                ),
                deadline,
            )
            received_bytes += len(body)
            try:
                payload = json.loads(body)
            except (ValueError, RecursionError):
                raise SourceError(
                    "The candidate API returned invalid JSON."
                ) from None

            if settings.current_page_path:
                reported = _field_at(payload, settings.current_page_path)
                if type(reported) is not int or reported != page_number:
                    raise SourceError(
                        "The source returned a different page than requested."
                    )

            items = _field_at(payload, settings.items_path)
            if not isinstance(items, list) or any(
                not isinstance(item, dict) or not item for item in items
            ):
                raise SourceError(
                    "The candidate API did not return a list of records."
                )
            if (
                len(items) > settings.page_size
                or scanned + len(items) > settings.max_records
            ):
                raise SourceError(
                    "The candidate API returned more records than allowed."
                )
            if items:
                try:
                    row_hashes = sorted(
                        hashlib.sha256(
                            json.dumps(
                                item, sort_keys=True, allow_nan=False
                            ).encode()
                        ).digest()
                        for item in items
                    )
                except (ValueError, RecursionError):
                    raise SourceError(
                        "A candidate API record contained invalid values."
                    ) from None
                page_digest = hashlib.sha256(b"".join(row_hashes)).digest()
                if page_digest in seen_pages:
                    raise SourceError("The candidate API repeated a page.")
                seen_pages.add(page_digest)
            for item in items:
                document_id = item.get("_id")
                if isinstance(document_id, str) and document_id:
                    if document_id in seen_ids:
                        raise SourceError(
                            "A document ID appeared twice during the refresh."
                        )
                    seen_ids.add(document_id)
            scanned += len(items)
            past_cutoff = False
            if cutoff is None or as_of is None:
                records.extend(items)
            else:
                # Validate the entire boundary page, including rows after the cutoff.
                for item in items:
                    created = _created_at(item)
                    if (
                        previous_created is not None
                        and created > previous_created
                    ):
                        raise SourceError(
                            "The list is not newest-first by createdAt; the 45-day cohort cannot be established."
                        )
                    previous_created = created
                    if created < cutoff:
                        past_cutoff = True
                    elif created <= as_of:
                        records.append(item)

            if settings.total_path:
                total = _field_at(payload, settings.total_path)
                if (
                    type(total) is not int
                    or total < 0
                    or (cutoff is None and total > settings.max_records)
                ):
                    raise SourceError(
                        "The candidate API total is invalid or exceeds the limit."
                    )
                if expected_total is not None and total != expected_total:
                    raise SourceError(
                        "The candidate API total changed during the refresh."
                    )
                expected_total = total
                if scanned > expected_total or (
                    not items and scanned < expected_total
                ):
                    raise SourceError(
                        "The candidate API rows did not match the source total."
                    )

            page_has_more = None
            if settings.total_pages_path:
                pages = _field_at(payload, settings.total_pages_path)
                if (
                    type(pages) is not int
                    or pages < 0
                    or (cutoff is None and pages > settings.max_pages)
                ):
                    raise SourceError(
                        "The candidate API page count is invalid or exceeds the limit."
                    )
                if expected_pages is not None and pages != expected_pages:
                    raise SourceError(
                        "The number of pages changed during the refresh."
                    )
                expected_pages = pages
                ordinal = page_number - settings.first_page + 1
                if (pages == 0 and (ordinal != 1 or scanned)) or (
                    pages and ordinal > pages
                ):
                    raise SourceError(
                        "The source returned an inconsistent page count."
                    )
                page_has_more = ordinal < pages
                if page_has_more and not items:
                    raise SourceError(
                        "An intermediate page contained no records."
                    )
                if expected_total is not None and page_has_more != (
                    scanned < expected_total
                ):
                    raise SourceError(
                        "The page count and record total disagree."
                    )

            if settings.has_next_path:
                has_next = _field_at(payload, settings.has_next_path)
                if type(has_next) is not bool:
                    raise SourceError(
                        "The candidate API next-page flag is invalid."
                    )
                if not items and (
                    has_next or page_number != settings.first_page
                ):
                    raise SourceError(
                        "The candidate API advertised a page without records."
                    )
                if expected_total is not None and has_next != (
                    scanned < expected_total
                ):
                    raise SourceError(
                        "The candidate API next-page flag conflicts with its total."
                    )
                if page_has_more is not None and has_next != page_has_more:
                    raise SourceError(
                        "The page count and next-page flag disagree."
                    )
                if not has_next:
                    return records
            elif page_has_more is not None:
                if not page_has_more:
                    return records
            elif expected_total is not None:
                if scanned == expected_total:
                    return records
            elif len(items) < settings.page_size:
                return records

            if past_cutoff:
                return records

    raise SourceError(
        "The candidate API exceeded the page limit before completing the refresh."
    )
