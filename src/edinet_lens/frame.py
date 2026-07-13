"""Optional pandas output.

`pandas` is not a hard dependency. The core library returns plain dataclasses and
`Decimal`s, because a parser that drags in a 60MB numerical stack to read a text
file is a parser you cannot use inside a Lambda.

If you have pandas, this gives you a DataFrame.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .csvparse import Fact

if TYPE_CHECKING:  # pragma: no cover
    import pandas as pd


def _require_pandas():
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover
        raise ImportError(
            "pandas is not installed. It is an optional dependency:\n"
            "    pip install 'edinet-lens[pandas]'\n"
            "The rest of edinet-lens works without it."
        ) from exc
    return pd


def to_dataframe(facts: list[Fact], *, whole_company_only: bool = False) -> "pd.DataFrame":
    """Every fact, one row each, with the context already decoded.

    The columns you will actually use are `is_consolidated`, `is_whole_company`,
    `segment` and `years_ago` — the four things the raw CSV does not tell you and
    that decide whether a number means what you think it means.

    `value` is `Decimal`, not `float`. Financial statement figures are exact
    integers in yen; converting them to float loses precision at NTT's scale
    (14,409,121,000,000 is fine, but sums are not). Cast yourself if you want to.
    """
    pd = _require_pandas()

    rows = []
    for f in facts:
        ctx = f.context
        if whole_company_only and not ctx.is_whole_company:
            continue
        rows.append({
            "element_id": f.element_id,
            "local_name": f.local_name,
            "namespace": f.namespace,
            "label_ja": f.label_ja,
            "value": f.value,
            "unit": f.unit,
            "years_ago": ctx.years_ago,
            "period": ctx.kind.value,
            "is_consolidated": ctx.is_consolidated,
            "is_whole_company": ctx.is_whole_company,
            "segment": ctx.segment,
            "is_reconciling": ctx.is_reconciling,
            "context_id": f.context_id,
            "raw_value": f.raw_value,
        })
    return pd.DataFrame(rows)


def segments_to_dataframe(normalized) -> "pd.DataFrame":
    """One row per reportable segment, one column per normalized field.

    Segment names come from the filer's own taxonomy extension, which — unlike
    the EDINET standard taxonomy — is covered by EDINET's open data licence.
    """
    pd = _require_pandas()
    if not normalized.segments:
        return pd.DataFrame()
    return pd.DataFrame.from_dict(normalized.segments, orient="index").rename_axis("segment")
