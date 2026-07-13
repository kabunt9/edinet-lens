"""The one test that keeps this library legal.

EDINET's public content is open data (PDL1.0) and may be reused commercially.
**The EDINET Taxonomy is not.** It carries a separate, stricter licence, which
says in as many words that it may not be modified or **translated** without prior
permission from the Financial Services Agency.

    https://www.fsa.go.jp/search/EDINET_Taxonomy_Legal_Statement.html

`mapping.py` is legal precisely because it never touches the taxonomy's Japanese
standard labels. It maps **ASCII element identifiers** to field names we invented.
That is a classification, not a translation — and it is a many-to-one
classification asserting something the taxonomy does not say (that
`RevenueIFRS`, `NetSalesIFRS` and `TransactionsWithExternalCustomersIFRS` all
mean revenue in practice).

The moment someone — a contributor, a tired maintainer at 2am — adds

    "NetSales": "売上高",

...it stops being a classification and becomes a Japanese→English label table:
a translation of the taxonomy. The line is invisible while you are typing it.
It looks helpful.

So a human does not guard it. This test does.

**If this test fails, do not add an exception.** Use an English field name of
your own. The Japanese label belongs to the FSA; the classification is yours.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from edinet_lens import mapping  # noqa: E402

MAPPING_FILE = SRC / "edinet_lens" / "mapping.py"

# CJK ideographs, hiragana, katakana, and full-width forms.
JAPANESE_RANGES = [
    (0x3040, 0x309F),   # hiragana
    (0x30A0, 0x30FF),   # katakana
    (0x3400, 0x4DBF),   # CJK ext A
    (0x4E00, 0x9FFF),   # CJK unified
    (0xFF00, 0xFFEF),   # full-width forms
]


def has_japanese(text: str) -> bool:
    return any(
        any(lo <= ord(ch) <= hi for lo, hi in JAPANESE_RANGES)
        for ch in text
    )


ALL_MAPS = {
    "IFRS": mapping.IFRS,
    "JGAAP": mapping.JGAAP,
}


@pytest.mark.parametrize("name,table", ALL_MAPS.items())
def test_no_japanese_in_mapping_keys(name, table):
    """Keys are XBRL element IDs. They are ASCII by construction."""
    offenders = [k for k in table if has_japanese(k)]
    assert not offenders, (
        f"{name} has Japanese characters in its keys: {offenders}. "
        "Element IDs are ASCII. If you are pasting a Japanese label here, stop: "
        "the Japanese label belongs to the FSA; the classification is yours."
    )


@pytest.mark.parametrize("name,table", ALL_MAPS.items())
def test_no_japanese_in_mapping_values(name, table):
    """**This is the one that matters.**

    Values are OUR field names. The moment a value is a Japanese taxonomy label,
    the mapping becomes a translation table, and translating the EDINET Taxonomy
    without FSA permission is prohibited by its licence.
    """
    offenders = {k: v for k, v in table.items() if has_japanese(v)}
    assert not offenders, (
        f"{name} maps element IDs to Japanese text: {offenders}\n\n"
        "This turns the mapping into a Japanese-to-English label table, i.e. a "
        "TRANSLATION of the EDINET Taxonomy. Its licence prohibits translation "
        "without prior FSA permission.\n\n"
        "Do not add an exception. Use an English field name of your own — the "
        "Japanese label belongs to the FSA; the classification is yours."
    )


def test_no_japanese_anywhere_in_the_mapping_module_except_prose():
    """Belt and braces: scan the file itself, not just the imported objects.

    Someone could add a dict we do not import here. Docstrings and comments may
    contain Japanese — explaining the rule requires naming it — so we only scan
    lines that look like mapping entries.
    """
    text = MAPPING_FILE.read_text(encoding="utf-8")
    offenders = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        # A mapping entry looks like:  "Something": "something",
        if not (stripped.startswith('"') and '":' in stripped):
            continue
        if has_japanese(stripped):
            offenders.append(f"{MAPPING_FILE.name}:{lineno}: {stripped}")

    assert not offenders, (
        "Japanese text found in what looks like a mapping entry:\n  "
        + "\n  ".join(offenders)
        + "\n\nUse an English field name of your own; do not translate the taxonomy."
    )


def test_interest_bearing_debt_components_are_ascii():
    for standard, components in mapping.INTEREST_BEARING_DEBT.items():
        offenders = [c for c in components if has_japanese(c)]
        assert not offenders, f"{standard}: {offenders}"


def test_the_guard_actually_detects_japanese():
    """A test that never fails is not a test.

    Prove the detector works before trusting it to hold a legal line.
    """
    assert has_japanese("売上高")
    assert has_japanese("ウリアゲ")
    assert has_japanese("うりあげ")
    assert has_japanese("－")           # the full-width dash
    assert not has_japanese("NetSales")
    assert not has_japanese("external_revenue")
