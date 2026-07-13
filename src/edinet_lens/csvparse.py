"""Parse EDINET's CSV conversion of a filing.

This module exists because of one fact:

    **EDINET's CSV files are UTF-16 LE, tab-separated.**

Not UTF-8. Not comma-separated. `pd.read_csv(path)` on one of them raises
`UnicodeDecodeError` — we checked. It is a five-second fix once you know, and an
afternoon if you do not.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .context import Context, parse_context

# EDINET's CSV header, in order. The column names are Japanese; these are the
# keys you will actually get back if you split on tabs.
COL_ELEMENT_ID = "要素ID"          # e.g. "jppfs_cor:NetSales"
COL_ITEM_NAME = "項目名"           # Japanese label, e.g. "売上高"
COL_CONTEXT_ID = "コンテキストID"   # e.g. "CurrentYearDuration"
COL_RELATIVE_YEAR = "相対年度"
COL_CONSOLIDATED = "連結・個別"     # 連結 (consolidated) / 個別 (non-consolidated)
COL_PERIOD = "期間・時点"           # 期間 (duration) / 時点 (instant)
COL_UNIT = "ユニットID"             # JPY, shares, pure, ...
COL_UNIT_SCALE = "単位"
COL_VALUE = "値"

# Encodings EDINET has actually been observed to use, in the order worth trying.
# utf-16 (with BOM) is the documented one; the others are defence in depth.
_ENCODINGS = ("utf-16", "utf-16-le", "utf-8-sig", "cp932")

# A CSV file inside the zip whose name looks like the main financial statements.
# EDINET puts auditor's reports and cover pages in the same zip.
_MAIN_CSV_PATTERN = re.compile(r"jpcrp.*\.csv$", re.IGNORECASE)


class ParseError(RuntimeError):
    pass


@dataclass(frozen=True)
class Fact:
    """One reported number, exactly as EDINET published it.

    We do not interpret. We do not normalize. We do not compute.
    This is the number that is in the filing.
    """

    element_id: str
    label_ja: str
    context_id: str
    consolidated_column: str    # the 連結・個別 column. **Do not trust it.** See below.
    period_type: str
    unit: str
    value: Decimal | None
    raw_value: str

    @property
    def context(self) -> Context:
        """The parsed context. **This is where the truth is.**"""
        return parse_context(self.context_id)

    @property
    def is_consolidated(self) -> bool:
        """Consolidated, i.e. not the parent-company-only figure.

        **Decided by the context, not by the column named 連結・個別.**

        That column sounds authoritative and is not. In NTT's annual report it
        contains 'その他' ("other") 1,703 times and '連結' ("consolidated")
        exactly zero times — in a document whose purpose is to report
        consolidated results. Filter on the column and you throw away every
        consolidated figure in the filing and conclude the parser is broken.

        The context is honest: EDINET marks non-consolidated facts with a
        `NonConsolidatedMember` dimension and leaves consolidated ones unmarked.
        We checked five filings across both accounting standards: no fact in any
        of them carried a `ConsolidatedMember`.
        """
        return self.context.is_consolidated

    @property
    def is_whole_company(self) -> bool:
        """The company total — not a segment, not an elimination, not a breakdown.

        `OperatingRevenuesIFRS` appears seven times in NTT's filing: the total,
        four business segments, the reconciling entry, and a duplicate. Only one
        of them is "revenue". Sum them and you get exactly three times the real
        figure.
        """
        return self.context.is_whole_company

    @property
    def segment(self) -> str | None:
        """The reportable segment, if this fact belongs to one."""
        return self.context.segment

    @property
    def years_ago(self) -> int | None:
        """0 = current fiscal year, 1 = prior year, and so on.

        An annual report carries several years of comparatives in the same file.
        Mix them and your growth rates are fiction.
        """
        return self.context.years_ago

    @property
    def namespace(self) -> str:
        """'jppfs_cor' in 'jppfs_cor:NetSales'.

        jppfs = Japanese GAAP financial statements
        jpigp = IFRS
        jpcrp = the report's own (non-financial) elements

        The namespace is how you tell, without asking the company, which
        accounting standard the filing uses.
        """
        return self.element_id.split(":", 1)[0] if ":" in self.element_id else ""

    @property
    def local_name(self) -> str:
        """'NetSales' in 'jppfs_cor:NetSales'."""
        return self.element_id.split(":", 1)[1] if ":" in self.element_id else self.element_id


def decode(raw: bytes) -> str:
    """Decode an EDINET CSV.

    Every EDINET CSV we have opened has been UTF-16 with a BOM. But we have not
    opened all of them, and file formats drift, so we try the alternatives
    rather than raise on the first failure.
    """
    for enc in _ENCODINGS:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        # A wrong-but-not-raising decode (cp932 reading UTF-16, say) produces
        # text with no tabs at all. The real thing is tab-separated.
        if "\t" in text:
            return text
    raise ParseError(
        "Could not decode this file as any encoding EDINET is known to use "
        f"(tried {', '.join(_ENCODINGS)}). If you are reading a file EDINET did "
        "not produce, decode it yourself and call parse_text()."
    )


def parse_text(text: str) -> list[Fact]:
    """Parse the decoded text of one EDINET CSV into facts."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []

    header = [h.strip('"') for h in lines[0].split("\t")]
    try:
        idx = {name: header.index(name) for name in (
            COL_ELEMENT_ID, COL_ITEM_NAME, COL_CONTEXT_ID,
            COL_CONSOLIDATED, COL_PERIOD, COL_UNIT, COL_VALUE,
        )}
    except ValueError as exc:
        raise ParseError(
            f"This does not look like an EDINET CSV. Header was: {header[:8]}"
        ) from exc

    facts: list[Fact] = []
    for line in lines[1:]:
        cells = [c.strip('"') for c in line.split("\t")]
        if len(cells) <= max(idx.values()):
            continue  # ragged row; EDINET emits a few
        raw_value = cells[idx[COL_VALUE]]
        facts.append(
            Fact(
                element_id=cells[idx[COL_ELEMENT_ID]],
                label_ja=cells[idx[COL_ITEM_NAME]],
                context_id=cells[idx[COL_CONTEXT_ID]],
                consolidated_column=cells[idx[COL_CONSOLIDATED]],
                period_type=cells[idx[COL_PERIOD]],
                unit=cells[idx[COL_UNIT]],
                value=_to_decimal(raw_value),
                raw_value=raw_value,
            )
        )
    return facts


def _to_decimal(raw: str) -> Decimal | None:
    """EDINET writes '－' (a full-width dash) for 'not applicable'.

    It is U+FF0D, not U+002D. It is not a minus sign and it is not a hyphen.
    `float('－')` raises. `float('-')` also raises. Neither is what you want,
    because the correct answer is None, not zero — 'this line does not apply to
    this company' is not the same as 'this company reported zero'.
    """
    if raw is None:
        return None
    s = raw.strip()
    if s in ("", "－", "-", "—", "ー", "NA", "N/A"):
        return None
    # EDINET does not use thousands separators, but human-edited exports sometimes do.
    s = s.replace(",", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def pick_main_csv(files: dict[str, bytes]) -> bytes:
    """Choose the financial-statement CSV out of the zip EDINET returns.

    The zip contains the cover page, the auditor's report, and the statements.
    They all end in .csv. Only one has the numbers.
    """
    candidates = [name for name in files if _MAIN_CSV_PATTERN.search(name)]
    if not candidates:
        csvs = [n for n in files if n.lower().endswith(".csv")]
        if not csvs:
            raise ParseError(f"No CSV in this document. Files: {sorted(files)[:5]}")
        # No jpcrp file. Fall back to the largest CSV and hope. This path is a
        # guess, not a rule — we have not seen a filing that needs it, so it is
        # untested against real data. If you land here, check what you got.
        return files[max(csvs, key=lambda n: len(files[n]))]
    return files[max(candidates, key=lambda n: len(files[n]))]


def parse(files: dict[str, bytes]) -> list[Fact]:
    """The one function most callers want: zip contents in, facts out."""
    return parse_text(decode(pick_main_csv(files)))


def detect_accounting_standard(facts: list[Fact]) -> str:
    """'ifrs' | 'jgaap' | 'unknown', decided by the taxonomy namespace.

    You cannot ask a company which standard it uses; there is no field for it.
    But the namespace of its financial elements tells you: IFRS filers tag with
    jpigp, Japanese GAAP filers with jppfs.

    This matters more than it sounds. The same concept — revenue — is
    'jppfs_cor:NetSales' under JGAAP and 'jpigp_cor:RevenueIFRS' under IFRS.
    A pipeline that assumes one will silently return nothing for the other.
    """
    namespaces = {f.namespace for f in facts}
    if any(ns.startswith("jpigp") for ns in namespaces):
        return "ifrs"
    if any(ns.startswith("jppfs") for ns in namespaces):
        return "jgaap"
    return "unknown"
