"""A6 acquisition sources: what was VERIFIED about each third-party tick feed, and how its files are read.

Evaluation of 2026-12-03 (live requests from the development machine plus the providers' own pages):

* **Dukascopy: BLOCKED.** The public datafeed (``datafeed.dukascopy.com``) answered HTTP 429 "Too Many Requests" to
  the first request of the day and points to the data-export wiki, which now describes an AWS S3 bucket with
  *Requester Pays* billing (a paid service: refused by the operator's constraints). The website Terms of Use
  restrict downloads to personal, non-commercial use and forbid robots, data mining and building a database without
  Dukascopy's written consent. No XAUUSD tick was obtained, so coverage and the XAUUSD price divisor are UNVERIFIED.
  The ``.bi5`` decoder below exists for files the operator obtains under a licence; the downloader refuses the source.
* **HistData: AVAILABLE (free, manual-style download).** XAU/USD tick files per month (years listed from 2009), bid
  AND ask in the Generic ASCII tick format, robots.txt allows the pages, no warranty, redistribution terms not
  stated. The FAQ declares "EST without daylight saving" (fixed UTC-5): the 2018-2023 files CONTRADICT that
  declaration (``clock.py``: America/New_York until 2018-11, then UTC-5 with EU summer time; an exact duplicate
  hour every October 2019-2023). Times are converted only by the versioned rule ``techi-histdata-clock/1``. The January 2018 sample (``HISTDATA_COM_ASCII_XAUUSD_T201801.zip``, sha256 efb764aa…) holds
  3,326,569 ticks; its ask-bid difference is CONSTANT (0.35 USD for p10..p90): the ask is a source markup, not an
  observed spread, and volume is always 0.
"""

from __future__ import annotations

import io
import lzma
import re
import struct
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

from . import clock
from .clock import NormTick

EVALUATED_AT: Final = "2026-12-03"
USER_AGENT: Final = "techi-research-acquisition/1"


class SourceError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class Transport(Protocol):
    def __call__(
        self, method: str, url: str, *, data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse: ...  # fmt: skip


@dataclass(frozen=True)
class Downloaded:
    filename: str
    body: bytes
    url: str  # never carries a token
    http: dict[str, Any] = field(default_factory=dict)


Tick = tuple[datetime, float, float]  # (UTC, bid, ask)

#: the evaluation shown by the API and the dashboard (facts only; "unverified" where nothing was observed)
SOURCES: Final[dict[str, dict[str, Any]]] = {
    "dukascopy": {
        "name": "Dukascopy historical datafeed", "status": "blocked", "evaluated_at": EVALUATED_AT,
        "coverage": "unverified: no XAUUSD file was obtained (HTTP 429 on the free endpoint)",
        "bid_ask": "both per tick (documented .bi5 layout); not observed for XAUUSD",
        "timestamps": "UTC (documented: milliseconds since the start of the file's day; older files per hour)",
        "price_scale": "unverified for XAUUSD (the provider says to confirm the point value per instrument)",
        "licence": "website terms: personal, non-commercial use; no robots, data mining or database building "
                   "without written consent",
        "access": "free endpoint rate-limited (429); documented bulk route is AWS S3 Requester Pays (paid)",
        "blocked_reason": "paid access route and automated-download restriction: needs a written licence or an "
                          "operator-supplied export; never downloaded automatically",
    },
    "histdata": {
        "name": "HistData.com free forex data", "status": "available", "evaluated_at": EVALUATED_AT,
        "coverage": "XAUUSD tick files per month; years listed 2009-2026; January 2018 downloaded and verified",
        "bid_ask": "bid and ask per tick; the 2018-01 sample has a CONSTANT 0.35 USD ask-bid difference (source "
                   "markup, not an observed spread); volume always 0",
        "timestamps": "source-local; the declared fixed UTC-5 is CONTRADICTED by the data. Rule techi-histdata-clock/1 "
                      "(evidence-derived): America/New_York to 2018-11, then UTC-5 / UTC-4 in EU summer time; exact "
                      "duplicate hour each October 2019-2023 (marked, excluded from bars); 2023-02..07 incomplete",
        "price_scale": "decimal prices (6 decimals in the file)",
        "licence": "free download, no warranty; redistribution and commercial terms not stated",
        "access": "one form POST per month (token from the month page); robots.txt allows the pages",
        "blocked_reason": None,
    },
}  # fmt: skip


# ---------------------------------------------------------------------------- HistData
class HistData:
    key: Final = "histdata"
    clock: Final = clock.RULE
    base: Final = "https://www.histdata.com"
    max_bytes: Final = 300 * 1024 * 1024
    _input = re.compile(
        r'<input[^>]*name="(tk|date|datemonth|platform|timeframe|fxpair)"[^>]*value="([^"]*)"'
    )
    _filename = re.compile(r'filename="?([A-Za-z0-9_.-]+)"?')

    def window(self, year: int, month: int) -> tuple[datetime, datetime]:
        """The UTC interval of one source file: the source's own calendar month, converted by the clock rule."""
        bounds = []
        for local in (datetime(year, month, 1), datetime(year + (month == 12), month % 12 + 1, 1)):
            utc, status, _ = clock.to_utc(local)
            if utc is None:
                raise SourceError(
                    "ambiguous_boundary", f"{local:%Y-%m} boundary is {status} under {clock.RULE}"
                )
            bounds.append(utc)
        return bounds[0], bounds[1]

    def page_url(self, symbol: str, year: int, month: int) -> str:
        return f"{self.base}/download-free-forex-historical-data/?/ascii/tick-data-quotes/{symbol.lower()}/{year}/{month}"

    def fetch(self, transport: Transport, symbol: str, year: int, month: int) -> Downloaded:
        page_url = self.page_url(symbol, year, month)
        page = transport("GET", page_url, headers={"User-Agent": USER_AGENT})
        if page.status != 200:
            raise SourceError(f"http_{page.status}", f"month page answered {page.status}")
        form: dict[str, str] = {}
        for name, value in self._input.findall(page.body.decode("utf-8", "replace")):
            form.setdefault(name, value)
        expected = {
            "datemonth": f"{year}{month:02d}",
            "fxpair": symbol.upper(),
            "timeframe": "T",
            "platform": "ASCII",
        }
        if not form.get("tk") or any(form.get(k) != v for k, v in expected.items()):
            raise SourceError(
                "source_changed", "the month page no longer offers this tick file (form mismatch)"
            )
        got = transport("POST", f"{self.base}/get.php", data=form,
                        headers={"User-Agent": USER_AGENT, "Referer": page_url})  # fmt: skip
        if got.status != 200:
            raise SourceError(f"http_{got.status}", f"download answered {got.status}")
        if len(got.body) > self.max_bytes:
            raise SourceError("too_large", "file larger than the per-file limit")
        if got.body[:2] != b"PK":
            raise SourceError("not_a_zip", "the download is not a zip archive")
        match = self._filename.search(got.headers.get("content-disposition", ""))
        filename = (
            match.group(1)
            if match
            else f"HISTDATA_COM_ASCII_{symbol.upper()}_T{year}{month:02d}.zip"
        )
        return Downloaded(filename=filename, body=got.body, url=f"{self.base}/get.php",
                          http={"status": got.status, "content_type": got.headers.get("content-type"),
                                "content_disposition": got.headers.get("content-disposition"),
                                "page": page_url})  # fmt: skip

    def status_report(self, original: bytes) -> str | None:
        with zipfile.ZipFile(io.BytesIO(original)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".txt")]
            return z.read(names[0]).decode("utf-8", "replace")[:20000] if names else None

    def csv_info(self, original: bytes) -> dict[str, Any]:
        with zipfile.ZipFile(io.BytesIO(original)) as z:
            members = [i for i in z.infolist() if i.filename.lower().endswith(".csv")]
            if len(members) != 1:
                raise SourceError("unexpected_archive", "the archive must hold exactly one csv")
            return {"member": members[0].filename, "uncompressed_bytes": members[0].file_size}

    def ticks(self, original: bytes) -> Iterator[NormTick]:
        """Stream the ticks (never extracted to disk) in ORIGINAL row order, each with its raw source timestamp, its
        normalized UTC time under ``techi-histdata-clock/1`` and its status (``clock.normalize``)."""
        info = self.csv_info(original)

        def rows(raw: Any) -> Iterator[tuple[int, str, str, str]]:
            for number, line in enumerate(io.TextIOWrapper(raw, encoding="ascii"), start=1):
                parts = line.strip().split(",")
                if len(parts) != 4:
                    raise SourceError("bad_row", f"row {number}: {len(parts)} fields")
                yield number, parts[0], parts[1], parts[2]

        with zipfile.ZipFile(io.BytesIO(original)) as z, z.open(info["member"]) as raw:
            try:
                yield from clock.normalize(rows(raw))
            except SourceError:
                raise
            except ValueError as error:
                raise SourceError("bad_row", str(error)) from None


# ---------------------------------------------------------------------------- Dukascopy (decoder only)
class Dukascopy:
    key: Final = "dukascopy"
    record: Final = struct.Struct(
        ">IIIff"
    )  # ms, ask, bid, ask volume, bid volume (big-endian, 20 bytes)

    def fetch(self, *_: Any, **__: Any) -> Downloaded:
        raise SourceError("source_blocked", str(SOURCES["dukascopy"]["blocked_reason"]))

    def window(self, year: int, month: int) -> tuple[datetime, datetime]:
        start = datetime(year, month, 1, tzinfo=UTC)
        return start, datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC)

    def decode_bi5(self, raw: bytes, *, start_utc: datetime, divisor: float) -> list[Tick]:
        """Decode an LZMA ``.bi5`` file the operator obtained under a licence. ``start_utc``: the file's day (or hour,
        for older files) start; ``divisor``: the instrument's price divisor, which must be VERIFIED per instrument."""
        if divisor <= 0:
            raise SourceError("bad_divisor", "a positive, verified price divisor is required")
        data = lzma.decompress(raw) if raw else b""
        if len(data) % self.record.size:
            raise SourceError("bad_bi5", "the decompressed size is not a multiple of 20 bytes")
        out: list[Tick] = []
        for ms, ask, bid, _av, _bv in self.record.iter_unpack(data):
            out.append((start_utc + timedelta(milliseconds=ms), bid / divisor, ask / divisor))
        return out


READERS: Final[dict[str, Callable[[], Any]]] = {"histdata": HistData, "dukascopy": Dukascopy}


def reader(key: str) -> Any:
    if key not in READERS:
        raise SourceError("unknown_source", key)
    if SOURCES[key]["status"] != "available":
        raise SourceError("source_blocked", str(SOURCES[key]["blocked_reason"]))
    return READERS[key]()


def urllib_transport(timeout: float = 60.0) -> Transport:
    """The real transport (standard library). No cookies beyond the request pair, no credentials, no proxy secrets."""
    import http.cookiejar
    import urllib.error
    import urllib.parse
    import urllib.request

    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )

    def call(method: str, url: str, *, data: dict[str, str] | None = None,
             headers: dict[str, str] | None = None) -> HttpResponse:  # fmt: skip
        if not url.startswith("https://"):
            raise SourceError("insecure_url", "https only")
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(url, data=body, method=method, headers=headers or {})  # noqa: S310 (https checked above)
        try:
            with opener.open(request, timeout=timeout) as response:
                payload = response.read(HistData.max_bytes + 1)
                return HttpResponse(
                    response.status, {k.lower(): v for k, v in response.headers.items()}, payload
                )
        except urllib.error.HTTPError as error:
            return HttpResponse(
                error.code, {k.lower(): v for k, v in error.headers.items()}, error.read(4096)
            )

    return call
