"""edinet-lens — Japanese corporate financial disclosure, in a format you can actually use.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
No part of the EDINET Taxonomy is redistributed, modified, or translated by this software.
"""
from .client import Document, EdinetClient, EdinetError
from .csvparse import Fact, ParseError, decode, detect_accounting_standard, parse, parse_text
from .mapping import interest_bearing_debt, normalize, Normalized

__all__ = [
    "EdinetClient", "Document", "EdinetError",
    "Fact", "ParseError", "parse", "parse_text", "decode", "detect_accounting_standard",
    "normalize", "Normalized", "interest_bearing_debt",
]
__version__ = "0.1.0"