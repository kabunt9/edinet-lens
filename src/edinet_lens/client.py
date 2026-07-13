"""EDINET API client.

EDINET is the Financial Services Agency of Japan's electronic disclosure system.
Every listed Japanese company files its annual securities report (有価証券報告書)
here. The data is public, free, and — for anyone outside Japan — nearly unusable.

This module handles the parts that are genuinely hard, not the parts that look hard.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
"""
from __future__ import annotations

import io
import os
import time
import zipfile
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterator

import requests

BASE_URL = "https://api.edinet-fsa.go.jp/api/v2"

# EDINET document type codes.
DOC_TYPE_ANNUAL_REPORT = "120"      # 有価証券報告書 — the annual securities report
DOC_TYPE_QUARTERLY = "140"          # 四半期報告書
DOC_TYPE_SEMIANNUAL = "160"         # 半期報告書
DOC_TYPE_AMENDMENT = "130"          # 訂正有価証券報告書 — an amendment to a prior filing

# The API's own CSV conversion. type=5 returns a ZIP of tab-separated files.
# We use this rather than raw XBRL (type=1) on purpose — see parse_csv() for why.
RESPONSE_TYPE_CSV = 5

DEFAULT_INTERVAL_SEC = 0.6


class EdinetError(RuntimeError):
    pass


@dataclass(frozen=True)
class Document:
    """One filing's metadata, as returned by the document list endpoint."""

    doc_id: str
    edinet_code: str
    sec_code: str | None          # 5-digit securities code, e.g. "94320" for NTT (9432)
    filer_name: str
    doc_type_code: str
    submit_datetime: str
    period_end: str | None

    @property
    def ticker(self) -> str | None:
        """The 4-digit securities code, as used everywhere outside EDINET.

        EDINET's `secCode` is 5 digits: the 4-digit ticker plus a trailing '0'.
        NTT's ticker is 9432; EDINET reports `94320`. Join on `secCode` and you
        match nothing.
        """
        if not self.sec_code:
            return None
        return self.sec_code[:4] if len(self.sec_code) == 5 else self.sec_code

    @classmethod
    def from_api(cls, raw: dict) -> "Document":
        return cls(
            doc_id=raw["docID"],
            edinet_code=raw.get("edinetCode") or "",
            sec_code=raw.get("secCode"),
            filer_name=raw.get("filerName") or "",
            doc_type_code=raw.get("docTypeCode") or "",
            submit_datetime=raw.get("submitDateTime") or "",
            period_end=raw.get("periodEnd"),
        )


class EdinetClient:
    """A thin, polite client for the EDINET API.

    You bring your own API key. Registration is free at
    https://api.edinet-fsa.go.jp/ (account + MFA required).

    The EDINET terms of service prohibit web scraping; everything here goes
    through the official API (terms of service §2.2).
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        interval_sec: float = DEFAULT_INTERVAL_SEC,
        max_retries: int = 3,
        session: requests.Session | None = None,
    ) -> None:
        key = api_key or os.environ.get("EDINET_API_KEY")
        if not key:
            raise EdinetError(
                "No EDINET API key. Pass api_key= or set EDINET_API_KEY. "
                "Register for free at https://api.edinet-fsa.go.jp/"
            )
        self._key = key
        self._interval = interval_sec
        self._max_retries = max_retries
        self._session = session or requests.Session()
        self._last_request_at = 0.0

    # -- HTTP ---------------------------------------------------------------

    def _throttle(self) -> None:
        """EDINET's terms prohibit 'large volumes of access in a short time' but
        never say what that means numerically. There is no published rate limit.

        So we are conservative by default. Being rate-limited by a government
        API is not a problem you want to debug.
        """
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._interval:
            time.sleep(self._interval - elapsed)
        self._last_request_at = time.monotonic()

    def _get(self, url: str, params: dict, *, stream_binary: bool = False):
        params = {**params, "Subscription-Key": self._key}
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            self._throttle()
            try:
                resp = self._session.get(url, params=params, timeout=60)
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(2 ** attempt)
                continue

            if resp.status_code == 404:
                raise EdinetError(f"Not found: {url}")
            if resp.status_code in (401, 403):
                raise EdinetError(
                    "EDINET rejected the API key (HTTP "
                    f"{resp.status_code}). Check EDINET_API_KEY."
                )
            if resp.status_code >= 500 or resp.status_code == 429:
                last_exc = EdinetError(f"HTTP {resp.status_code}")
                time.sleep(2 ** attempt)
                continue

            resp.raise_for_status()
            return resp.content if stream_binary else resp.json()

        raise EdinetError(f"EDINET request failed after {self._max_retries} attempts") from last_exc

    # -- Document discovery -------------------------------------------------

    def list_documents(self, day: date) -> list[Document]:
        """Every document filed on one calendar day.

        **This is the only way to search EDINET.** There is no "give me all
        filings by company X" endpoint. You can query by date, and that is it.

        See find_annual_reports() for how to work around that without scanning
        ten years of calendar days.
        """
        payload = self._get(f"{BASE_URL}/documents.json", {"date": day.isoformat(), "type": 2})
        return [Document.from_api(r) for r in payload.get("results", [])]

    def find_annual_reports(
        self,
        edinet_code: str,
        fiscal_year_end: tuple[int, int],
        *,
        years_back: int = 5,
        window: tuple[int, int] = (1, 100),
    ) -> list[Document]:
        """Find a company's annual reports without scanning every day of the year.

        The shortcut is a legal deadline, not an API feature.

        Under Japan's Financial Instruments and Exchange Act, an annual securities
        report must be filed **within three months of the fiscal year end** — about
        91 days. The default window is 1–100 days after year end: the full legal
        period, plus a margin for the filing date landing on a weekend or holiday.

        That is 100 days scanned per fiscal year instead of 365. **Five years of
        filings: 500 requests instead of 1,825.**

        **On narrowing the window.** You may be tempted to scan only the late part
        of the period — most of the filings we have looked at land there. Do not do
        it by default. The deadline permits filing on day 1, and a window that
        starts at day 60 will silently return nothing for a company that filed
        early. "Nothing" and "this company does not file annual reports" look
        identical from the outside, and that is exactly how a screen ends up
        missing a company without anyone noticing.

        If you know a specific company's habits, narrow it deliberately:

            client.find_annual_reports("E04430", (3, 31), window=(60, 100))

        Args:
            edinet_code: The company's EDINET code, e.g. "E04430" (NTT).
                         This is NOT the ticker. See Document.ticker.
            fiscal_year_end: (month, day), e.g. (3, 31) for a March year-end.
                             Japanese fiscal years are not all March: Fast
                             Retailing closes in August, Shiseido and Asics in
                             December. Get this wrong and you find nothing — and
                             conclude the company does not file.
            years_back: How many fiscal years to look back.
            window: (start_day, end_day) after fiscal year end. The default covers
                    the entire statutory filing period. Narrow it only on purpose.
        """
        month, day = fiscal_year_end
        today = date.today()
        found: list[Document] = []
        seen: set[str] = set()

        for years_ago in range(years_back):
            year = today.year - years_ago
            try:
                fye = date(year, month, day)
            except ValueError:
                # Feb 29 on a non-leap year, etc.
                continue
            if fye > today:
                fye = date(year - 1, month, day)

            for offset in range(window[0], window[1] + 1):
                target = fye + timedelta(days=offset)
                if target > today:
                    continue
                for doc in self.list_documents(target):
                    if doc.edinet_code != edinet_code:
                        continue
                    if doc.doc_type_code != DOC_TYPE_ANNUAL_REPORT:
                        continue
                    if doc.doc_id in seen:
                        continue
                    seen.add(doc.doc_id)
                    found.append(doc)

        return sorted(found, key=lambda d: d.submit_datetime)

    def iter_documents(
        self,
        start: date,
        end: date,
        *,
        doc_types: set[str] | None = None,
    ) -> Iterator[Document]:
        """Every filing between two dates, optionally filtered by type.

        Use this to build a full index. It is slow by nature — one request per
        calendar day — but it is the only complete way, and it resumes cleanly
        because each day is independent.
        """
        day = start
        while day <= end:
            for doc in self.list_documents(day):
                if doc_types and doc.doc_type_code not in doc_types:
                    continue
                yield doc
            day += timedelta(days=1)

    # -- Document retrieval -------------------------------------------------

    def fetch_csv(self, doc_id: str) -> dict[str, bytes]:
        """Download one filing as EDINET's own CSV conversion (type=5).

        Returns {filename_inside_zip: raw_bytes}.

        **Why CSV and not raw XBRL?**

        EDINET will hand you the raw XBRL (type=1). It is a zip of XSD schemas,
        linkbases, and an instance document, and parsing it correctly means
        resolving the taxonomy, walking the presentation linkbase, and handling
        contexts. That is a week of work and a permanent maintenance burden.

        EDINET already did that work. type=5 returns the same facts, already
        resolved, with element IDs, Japanese labels, contexts, units and values
        laid out in a table. Use it.

        (The taxonomy itself is *not* covered by EDINET's open data licence —
        it may not be modified or translated without prior FSA permission. Using
        the pre-converted CSV avoids touching it at all.)
        """
        blob = self._get(
            f"{BASE_URL}/documents/{doc_id}",
            {"type": RESPONSE_TYPE_CSV},
            stream_binary=True,
        )
        try:
            zf = zipfile.ZipFile(io.BytesIO(blob))
        except zipfile.BadZipFile as exc:
            raise EdinetError(
                f"EDINET returned something that is not a zip for docID={doc_id}. "
                "This usually means the document has no CSV conversion available."
            ) from exc
        return {name: zf.read(name) for name in zf.namelist() if not name.endswith("/")}
