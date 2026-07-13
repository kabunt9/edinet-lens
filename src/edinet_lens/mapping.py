"""Which XBRL element actually means "revenue"?

This is the part you cannot look up.

EDINET's taxonomy defines `TransactionsWithExternalCustomersIFRS`,
`SalesToExternalCustomersIFRS`, and `RevenueIFRS` as three separate elements.
It does not tell you that companies use them interchangeably for the same line
in the same statement. It cannot tell you that — that is a fact about filing
practice, not about the taxonomy.

The mapping below is the result of reading actual filings. It is our own work,
not an official Financial Services Agency artifact, and it is deliberately
many-to-one: several element names collapse to one field, because in practice
that is what they mean.

**No part of the EDINET Taxonomy is redistributed, modified, or translated by
this software.** We reference element IDs — which are ASCII identifiers that
appear in every instance document — and attach our own field names to them.
We do not ship the taxonomy's schemas, linkbases, labels, hierarchies, or the
Japanese standard labels. We could not: this file cannot be used to file or
validate an XBRL document, which is what a taxonomy is for.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the
EDINET API. This mapping is not an official FSA mapping.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from .csvparse import Fact, detect_accounting_standard

# --------------------------------------------------------------------------
# The mapping.
#
# HARD RULE, enforced by tests and CI (see tests/test_no_japanese_in_mapping.py):
#   **No Japanese characters may appear as a KEY or a VALUE in this file.**
#
# The moment a Japanese standard label appears here, this stops being "our own
# classification of ASCII identifiers" and starts being a translation of the
# EDINET Taxonomy — which its licence explicitly forbids without prior FSA
# permission. The line is invisible to a human reader at 2am. So we let a test
# hold it instead.
# --------------------------------------------------------------------------

IFRS: dict[str, str] = {
    # revenue — three names, one meaning, depending on who filed it
    "TransactionsWithExternalCustomersIFRS": "external_revenue",
    "SalesToExternalCustomersIFRS": "external_revenue",
    "RevenueIFRS": "external_revenue",
    "NetSalesIFRS": "operating_revenue",
    "OperatingRevenuesIFRS": "operating_revenue",
    # profit
    "OperatingProfitLossIFRS": "operating_profit",
    "SegmentProfitLossCoreOperatingProfitIFRS": "operating_profit",
    "ProfitLossIFRS": "net_profit",
    "ProfitLossAttributableToOwnersOfParentIFRS": "net_profit_parent",
    # cash flow / capital
    "DepreciationOperatingExpensesIFRS": "depreciation",
    "DepreciationAndAmortizationOperatingExpensesIFRS": "depreciation",
    "DepreciationExpenseOpeCFIFRS": "depreciation",
    "DepreciationAndAmortizationOpeCFIFRS": "depreciation",
    "CapitalExpendituresIFRS": "capex",
    "CapitalExpendituresOverviewOfCapitalExpendituresEtc": "capex",
    # balance sheet
    "InventoriesCAIFRS": "inventories",
    "IncomeTaxExpenseIFRS": "income_tax",
    "ProfitLossAttributableToNonControllingInterestsIFRS": "minority_profit",
    "NonControllingInterestsIFRS": "minority_interest",
    "InvestmentsAccountedForUsingEquityMethodIFRS": "equity_method_investments",
}

JGAAP: dict[str, str] = {
    "RevenuesFromExternalCustomers": "external_revenue",
    "NetSales": "operating_revenue",
    "OperatingIncome": "operating_profit",
    "ProfitLoss": "net_profit",
    "ProfitLossAttributableToOwnersOfParent": "net_profit_parent",
    "DepreciationSegmentInformation": "depreciation",
    "DepreciationAndAmortizationOpeCF": "depreciation",
    "IncreaseInPropertyPlantAndEquipmentAndIntangibleAssets": "capex",
    "CapitalExpendituresOverviewOfCapitalExpendituresEtc": "capex",
    "MerchandiseAndFinishedGoods": "inventories",
    "IncomeTaxes": "income_tax",
}

# Interest-bearing debt is not one element. It is a sum, and which elements go
# into the sum depends on the accounting standard. Get this wrong and your
# leverage numbers are wrong, silently.
INTEREST_BEARING_DEBT: dict[str, list[str]] = {
    "ifrs": [
        "ShortTermDebtCLIFRS",
        "LongTermDebtIFRSNCLIFRS",
        "BondsAndBorrowingsCLIFRS",
        "BondsAndBorrowingsNCLIFRS",
        "LeaseLiabilitiesCLIFRS",
        "LeaseLiabilitiesNCLIFRS",
    ],
    "jgaap": [
        "ShortTermLoansPayable",
        "CurrentPortionOfLongTermLoansPayable",
        "LongTermLoansPayable",
        "BondsPayable",
        "CurrentPortionOfBonds",
        "CommercialPapersLiabilities",
        "LeaseObligationsCL",
        "LeaseObligationsNCL",
    ],
}

_STANDARD_MAPS = {"ifrs": IFRS, "jgaap": JGAAP}

# Segment members look like "SomeSegmentReportableSegmentsMember" in the context ID.
SEGMENT_PATTERN = re.compile(r"([A-Za-z]+)ReportableSegment[s]?Member")


@dataclass
class Normalized:
    """Facts, grouped by what they mean rather than by what they are called."""

    standard: str
    years_ago: int
    fields: dict[str, Decimal] = field(default_factory=dict)
    segments: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    unmapped: list[Fact] = field(default_factory=list)

    def get(self, name: str) -> Decimal | None:
        return self.fields.get(name)


def normalize(
    facts: list[Fact],
    *,
    years_ago: int = 0,
    include_segments: bool = True,
) -> Normalized:
    """Group facts into our field names.

    **Three filters, and every one of them is load-bearing.**

    1. **Whole company only.** `OperatingRevenuesIFRS` appears seven times in
       NTT's filing — the total, four segments, an eliminations row, and a
       duplicate. Only the one with a bare context is "revenue". Take the first
       match instead and you get whichever row the CSV happened to list first.

    2. **Consolidated only** — decided from the context, never from the column
       named 連結・個別, which in NTT's filing says 'その他' 1,703 times and
       'consolidated' zero times.

    3. **One fiscal year.** An annual report carries several years of
       comparatives in the same file. `years_ago=0` is the current year.

    Anything we have no mapping for lands in `.unmapped` rather than being
    silently dropped. A mapping that quietly loses data is worse than no
    mapping — you would never know what you were missing.

    Args:
        years_ago: 0 = the year this report is about. 1 = the prior year, which
                   the same document also contains.
        include_segments: also break each field down by reportable segment.
                          Segment names come from the filer's own taxonomy
                          extension, which is covered by EDINET's open data
                          licence.
    """
    standard = detect_accounting_standard(facts)
    table = _STANDARD_MAPS.get(standard, {})
    out = Normalized(standard=standard, years_ago=years_ago)

    for fact in facts:
        if fact.value is None:
            continue
        ctx = fact.context
        if ctx.years_ago != years_ago:
            continue
        if not ctx.is_consolidated:
            continue

        # Element names live under the standard taxonomy namespace *or* under
        # the filer's own extension. NTT tags its revenue as
        # `jpcrp030000-asr_E04430-000:OperatingRevenuesIFRS` — its own namespace.
        # Match on the local name; the namespace tells you who defined it, not
        # what it means.
        target = table.get(fact.local_name)

        if target is None:
            if ctx.is_whole_company:
                out.unmapped.append(fact)
            continue

        if ctx.is_whole_company:
            out.fields.setdefault(target, fact.value)
        elif include_segments and ctx.segment and not ctx.is_reconciling:
            out.segments.setdefault(ctx.segment, {}).setdefault(target, fact.value)

    return out


def interest_bearing_debt(facts: list[Fact], *, years_ago: int = 0) -> Decimal | None:
    """Sum the elements that constitute interest-bearing debt for this standard.

    This is not one element. It is a sum, and which elements belong in the sum
    depends on the accounting standard. Debt on the balance sheet is an
    *instant*, not a duration — so we take `...Instant` contexts.

    Returns **None**, not zero, when no component is present. A company with no
    debt reports zero; a filing we failed to parse reports nothing. Conflating
    them is how a screen ends up full of companies it believes are debt-free.
    """
    standard = detect_accounting_standard(facts)
    components = INTEREST_BEARING_DEBT.get(standard)
    if not components:
        return None

    wanted = set(components)
    total = Decimal(0)
    found = False
    seen: set[str] = set()

    for fact in facts:
        if fact.value is None or fact.local_name not in wanted:
            continue
        ctx = fact.context
        if ctx.years_ago != years_ago:
            continue
        if not ctx.is_consolidated or not ctx.is_whole_company:
            continue
        # The same component can be tagged twice (standard namespace and the
        # filer's extension). Counting it twice inflates the company's debt.
        if fact.local_name in seen:
            continue
        seen.add(fact.local_name)
        total += fact.value
        found = True

    return total if found else None
