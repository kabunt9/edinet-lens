"""Tests for the EDINET CSV parser.

These use synthetic bytes constructed to match EDINET's real format. No EDINET
data is bundled — that would violate the terms of service and is unnecessary:
the format is what we are testing, not any particular company's numbers.
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from edinet_lens.csvparse import (  # noqa: E402
    ParseError, decode, detect_accounting_standard, parse, parse_text, pick_main_csv,
)

HEADER = "\t".join([
    "要素ID", "項目名", "コンテキストID", "相対年度", "連結・個別",
    "期間・時点", "ユニットID", "単位", "値",
])


def row(element_id, label, context, consolidated, period, unit, value):
    return "\t".join([element_id, label, context, "当期", consolidated, period, unit, "円", value])


def make_csv(rows: list[str]) -> bytes:
    """EDINET emits UTF-16 with a BOM, tab-separated, CRLF."""
    text = "\r\n".join([HEADER, *rows])
    return text.encode("utf-16")


# -- encoding ---------------------------------------------------------------

def test_decodes_utf16_which_is_the_whole_point():
    raw = make_csv([row("jppfs_cor:NetSales", "売上高", "CurrentYearDuration",
                        "連結", "期間", "JPY", "1234567")])
    text = decode(raw)
    assert "売上高" in text
    assert "\t" in text


def test_rejects_bytes_that_are_not_edinet_csv():
    with pytest.raises(ParseError):
        decode(b"this is not a csv, there are no tabs here")


def test_utf8_csv_still_parses():
    """Defence in depth: if EDINET ever changes encoding, do not die."""
    text = "\r\n".join([HEADER, row("jppfs_cor:NetSales", "売上高", "C", "連結", "期間", "JPY", "1")])
    assert "売上高" in decode(text.encode("utf-8-sig"))


# -- the full-width dash ----------------------------------------------------

def test_fullwidth_dash_is_none_not_zero():
    """'－' (U+FF0D) means 'not applicable'.

    Returning 0 here would be a data-corruption bug: 'this line does not apply
    to this company' is not the same as 'this company reported zero'.
    """
    facts = parse_text(decode(make_csv([
        row("jppfs_cor:NetSales", "売上高", "C1", "連結", "期間", "JPY", "－"),
        row("jppfs_cor:OperatingIncome", "営業利益", "C1", "連結", "期間", "JPY", "0"),
    ])))
    net_sales, operating_income = facts
    assert net_sales.value is None, "－ must be None, not 0"
    assert operating_income.value == Decimal(0), "an actual reported 0 must stay 0"


@pytest.mark.parametrize("dash", ["－", "-", "—", "ー", "", "NA"])
def test_all_the_dashes_edinet_uses(dash):
    facts = parse_text(decode(make_csv([
        row("jppfs_cor:NetSales", "売上高", "C1", "連結", "期間", "JPY", dash),
    ])))
    assert facts[0].value is None
    assert facts[0].raw_value == dash  # the original is preserved


def test_negative_numbers_survive():
    facts = parse_text(decode(make_csv([
        row("jppfs_cor:ProfitLoss", "当期純利益", "C1", "連結", "期間", "JPY", "-98765"),
    ])))
    assert facts[0].value == Decimal("-98765")


# -- element ids ------------------------------------------------------------

def test_namespace_and_local_name_split():
    facts = parse_text(decode(make_csv([
        row("jpigp_cor:RevenueIFRS", "売上収益", "C1", "連結", "期間", "JPY", "5"),
    ])))
    assert facts[0].namespace == "jpigp_cor"
    assert facts[0].local_name == "RevenueIFRS"


def test_consolidated_is_decided_by_context_not_by_the_column():
    """**The column named 連結・個別 is not what it sounds like.**

    In NTT's real FY2026 filing that column contains 'その他' ("other") 1,703
    times and '連結' ("consolidated") exactly zero times — in a document full of
    consolidated figures. An earlier version of this parser trusted the column
    and silently discarded every consolidated number in the file.

    The context is honest: non-consolidated facts carry a NonConsolidatedMember
    dimension; consolidated ones carry nothing.
    """
    facts = parse_text(decode(make_csv([
        # Note the column says 'その他' — exactly as the real data does.
        row("jppfs_cor:NetSales", "売上高", "CurrentYearDuration",
            "その他", "期間", "JPY", "1"),
        row("jppfs_cor:NetSales", "売上高", "CurrentYearDuration_NonConsolidatedMember",
            "個別", "期間", "JPY", "2"),
    ])))
    consolidated, parent_only = facts

    assert consolidated.is_consolidated is True, \
        "a bare context is consolidated, whatever the column says"
    assert parent_only.is_consolidated is False

    # And the column really is useless — we keep it, but we do not believe it.
    assert consolidated.consolidated_column == "その他"


def test_whole_company_versus_segment():
    """The same element appears once for the total and once per segment.

    In NTT's real filing `OperatingRevenuesIFRS` appears seven times: the total,
    four segments, an eliminations row, and a duplicate. Summing them gives
    43,227,363 — exactly three times the company's actual revenue. Taking the
    first gives whichever row the CSV happened to list first.

    The three rows below are a cut-down version of that, using NTT's real
    figures for the total, one segment, and the eliminations row.
    """
    facts = parse_text(decode(make_csv([
        row("jpigp_cor:RevenueIFRS", "売上収益", "CurrentYearDuration",
            "その他", "期間", "JPY", "14409121"),
        row("jpigp_cor:RevenueIFRS", "売上収益",
            "CurrentYearDuration_IntegratedICTBusinessReportableSegmentMember",
            "その他", "期間", "JPY", "6458073"),
        row("jpigp_cor:RevenueIFRS", "売上収益",
            "CurrentYearDuration_ReconcilingItemsMember",
            "その他", "期間", "JPY", "-2016372"),
    ])))
    total, segment, reconciling = facts

    assert total.is_whole_company is True
    assert total.segment is None

    assert segment.is_whole_company is False
    assert segment.segment == "IntegratedICTBusiness"

    assert reconciling.is_whole_company is False
    assert reconciling.context.is_reconciling is True


def test_fiscal_year_is_not_mixed():
    """One document contains several years. Mixing them makes growth rates fiction."""
    facts = parse_text(decode(make_csv([
        row("jpigp_cor:RevenueIFRS", "売上収益", "CurrentYearDuration", "その他", "期間", "JPY", "100"),
        row("jpigp_cor:RevenueIFRS", "売上収益", "Prior1YearDuration", "その他", "期間", "JPY", "90"),
        row("jpigp_cor:RevenueIFRS", "売上収益", "Prior4YearDuration", "その他", "期間", "JPY", "70"),
    ])))
    assert [f.years_ago for f in facts] == [0, 1, 4]


# -- accounting standard detection -----------------------------------------

def test_ifrs_detected_from_namespace():
    facts = parse_text(decode(make_csv([
        row("jpigp_cor:RevenueIFRS", "売上収益", "C1", "連結", "期間", "JPY", "1"),
    ])))
    assert detect_accounting_standard(facts) == "ifrs"


def test_jgaap_detected_from_namespace():
    facts = parse_text(decode(make_csv([
        row("jppfs_cor:NetSales", "売上高", "C1", "連結", "期間", "JPY", "1"),
    ])))
    assert detect_accounting_standard(facts) == "jgaap"


def test_unknown_standard_is_not_a_guess():
    """A cover page has jpcrp elements and no financial ones.

    Guessing 'jgaap' here would be worse than saying we do not know.
    """
    facts = parse_text(decode(make_csv([
        row("jpcrp_cor:CompanyNameCoverPage", "会社名", "C1", "－", "時点", "－", "x"),
    ])))
    assert detect_accounting_standard(facts) == "unknown"


# -- zip handling -----------------------------------------------------------

def test_picks_the_statements_not_the_cover_page():
    statements = make_csv([row("jppfs_cor:NetSales", "売上高", "C1", "連結", "期間", "JPY", "999")])
    files = {
        "XBRL_TO_CSV/jpaud-aai-cc-001_E00000-000.csv": make_csv([]),   # auditor's report
        "XBRL_TO_CSV/jpcrp030000-asr-001_E00000-000.csv": statements,  # the real one
    }
    assert pick_main_csv(files) == statements


def test_ragged_rows_are_skipped_not_fatal():
    text = "\r\n".join([
        HEADER,
        row("jppfs_cor:NetSales", "売上高", "C1", "連結", "期間", "JPY", "1"),
        "broken\trow",
    ])
    facts = parse_text(text)
    assert len(facts) == 1


def test_end_to_end():
    files = {
        "XBRL_TO_CSV/jpcrp030000-asr-001_E00000-000.csv": make_csv([
            row("jpigp_cor:RevenueIFRS", "売上収益", "CurrentYearDuration", "連結", "期間", "JPY", "13374000000000"),
            row("jpigp_cor:OperatingProfitLossIFRS", "営業利益", "CurrentYearDuration", "連結", "期間", "JPY", "－"),
        ]),
    }
    facts = parse(files)
    assert len(facts) == 2
    assert facts[0].value == Decimal("13374000000000")
    assert facts[1].value is None
    assert detect_accounting_standard(facts) == "ifrs"
