"""What a context ID actually means.

This module exists because of a trap that will silently give you wrong numbers,
and give them to you confidently.

In an EDINET filing, the same element appears many times. NTT's FY2026 annual
report reports `OperatingRevenuesIFRS` **seven times**:

    CurrentYearDuration                                          14,409,121  <- the answer
    CurrentYearDuration_...IntegratedICTBusinessReportableSegmentMember  6,458,073
    CurrentYearDuration_...GlobalSolutionsBusinessReportableSegmentMember 5,004,614
    CurrentYearDuration_...RegionalCommunicationsBusiness...Member        3,210,207
    CurrentYearDuration_...OthersRealEstateEnergyAndOthers...Member       1,752,599
    CurrentYearDuration_ReconcilingItemsMember                    -2,016,372
    CurrentYearDuration                                          14,409,121  <- again
    ... (millions of yen)

Filter on the element name alone and you get seven rows. Sum them and you get
43,227,363 — **exactly three times** the company's actual revenue. Take the first
and you get whichever row the CSV happened to list first.

**The consolidated, whole-company figure is the one whose context has no
dimension members at all.** A bare `CurrentYearDuration`. Nothing else.

There is a second trap. The CSV has a column literally named 連結・個別
("consolidated / non-consolidated"). It is not what it sounds like. In NTT's
filing that column contains 'その他' ("other") 1,703 times and never once
contains '連結' ("consolidated"). Filter on it and you will discard every
consolidated number in the document.

**Trust the context. Never trust the column.**

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

# A context ID is: <period><type>[_<Member>]*
#   CurrentYearDuration
#   Prior1YearInstant_NonConsolidatedMember
#   CurrentYearDuration_jpcrp030000-asr_E04430-000IntegratedICTBusinessReportableSegmentMember
_PERIOD_RE = re.compile(
    r"^(?P<period>CurrentYear|Prior(?P<n>\d+)Year|CurrentQuarter|Interim|FilingDate|CurrentMember|PriorMember)"
    r"(?P<kind>Duration|Instant)?"
    r"(?P<rest>.*)$"
)

_NON_CONSOLIDATED = "NonConsolidatedMember"
_RECONCILING = "ReconcilingItemsMember"
_SEGMENT_RE = re.compile(r"([A-Za-z0-9]+?)ReportableSegment[s]?Member$")

# A filer's own taxonomy prefix, glued onto the front of its member names:
#   CurrentYearDuration_jpcrp030000-asr_E04430-000IntegratedICTBusinessReportableSegmentMember
# The `_` split leaves us with `E04430-000IntegratedICTBusinessReportableSegmentMember`.
# Strip the EDINET-code prefix or the segment comes out named "000IntegratedICTBusiness".
_FILER_PREFIX_RE = re.compile(r"^E\d{5}-\d{3}")


class PeriodKind(Enum):
    DURATION = "duration"   # a flow: revenue, profit, cash flow
    INSTANT = "instant"     # a stock: assets, debt, equity
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Context:
    """A parsed context ID.

    `years_ago` is 0 for the current fiscal year, 1 for the prior year, and so on.
    An annual report carries several years of comparatives; if you do not pin the
    year down you will silently mix them.
    """

    raw: str
    years_ago: int | None          # 0 = current, 1 = prior, None = not a fiscal period
    kind: PeriodKind
    members: tuple[str, ...]       # dimension members, e.g. ('NonConsolidatedMember',)

    # -- the three questions that actually matter --------------------------

    @property
    def is_consolidated(self) -> bool:
        """True unless this fact is explicitly the parent-company-only figure.

        Note the asymmetry: EDINET marks non-consolidated facts, and leaves
        consolidated ones unmarked. There is no `ConsolidatedMember`.
        """
        return _NON_CONSOLIDATED not in self.members

    @property
    def is_whole_company(self) -> bool:
        """True only for the total — no segment, no elimination, no breakdown.

        **This is the property you want.** It is what makes "revenue" mean
        revenue rather than "revenue of one of six things, or the eliminations
        entry, depending on which row you happened to read".
        """
        return not self.members

    @property
    def segment(self) -> str | None:
        """The reportable segment this fact belongs to, if any.

        The name comes from the filer's own taxonomy extension, which — unlike
        the EDINET standard taxonomy — *is* covered by EDINET's open data
        licence. It is safe to read, reformat and translate.
        """
        for m in self.members:
            # Strip the filer prefix *before* matching. The member arrives as
            #   E04430-000IntegratedICTBusinessReportableSegmentMember
            # and the `-` stops the segment regex from swallowing the prefix, so
            # the segment would come back named "000IntegratedICTBusiness".
            cleaned = _FILER_PREFIX_RE.sub("", m)
            hit = _SEGMENT_RE.search(cleaned)
            if hit:
                return hit.group(1) or None
        return None

    @property
    def is_reconciling(self) -> bool:
        """The eliminations / adjustments row. Never sum this with the segments."""
        return _RECONCILING in self.members


def parse_context(context_id: str) -> Context:
    m = _PERIOD_RE.match(context_id)
    if not m:
        return Context(raw=context_id, years_ago=None, kind=PeriodKind.UNKNOWN, members=())

    period = m.group("period")
    if period == "CurrentYear":
        years_ago: int | None = 0
    elif period and period.startswith("Prior") and m.group("n"):
        years_ago = int(m.group("n"))
    else:
        years_ago = None

    kind_raw = m.group("kind")
    kind = (
        PeriodKind.DURATION if kind_raw == "Duration"
        else PeriodKind.INSTANT if kind_raw == "Instant"
        else PeriodKind.UNKNOWN
    )

    rest = m.group("rest") or ""
    members = tuple(part for part in rest.split("_") if part)

    return Context(raw=context_id, years_ago=years_ago, kind=kind, members=members)
