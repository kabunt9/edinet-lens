# edinet-lens

**Japanese corporate financial disclosure, in a format you can actually use.**

Every listed Japanese company files an annual securities report (有価証券報告書) with
EDINET, the Financial Services Agency's disclosure system. The filings are public,
free, machine-readable, and go back years.

They are also, if you do not read Japanese, hard to use correctly — and, worse,
easy to use *incorrectly* in ways that return a plausible number.

```python
from edinet_lens import EdinetClient, parse, normalize, interest_bearing_debt

client = EdinetClient(api_key="...")          # free key, register at EDINET
docs = client.find_annual_reports("E04430", fiscal_year_end=(3, 31), years_back=1)
facts = parse(client.fetch_csv(docs[-1].doc_id))

nt = normalize(facts)
nt.standard                      # 'ifrs'
nt.get("operating_revenue")      # Decimal('14409121000000')
nt.get("operating_profit")       # Decimal('1706221000000')
nt.get("net_profit_parent")      # Decimal('1037032000000')
interest_bearing_debt(facts)     # Decimal('16919540000000')

sorted(nt.segments)
# ['GlobalSolutionsBusiness', 'IntegratedICTBusiness',
#  'OthersRealEstateEnergyAndOthers', 'RegionalCommunicationsBusiness']
```

With pandas installed (`pip install 'edinet-lens[pandas]'`):

```python
from edinet_lens.frame import to_dataframe, segments_to_dataframe

to_dataframe(facts, whole_company_only=True)   # (770, 14)
segments_to_dataframe(nt)
#                                 operating_revenue  operating_profit
# segment
# IntegratedICTBusiness               6458073000000      942062000000
# GlobalSolutionsBusiness             5004614000000      488211000000
# RegionalCommunicationsBusiness      3210207000000      307402000000
# OthersRealEstateEnergyAndOthers     1752599000000       -1572000000
```

Those are NTT's figures from its most recent annual report, fetched and parsed by
the library. Nothing is bundled, cached, or hard-coded.

---

## What is actually hard about EDINET

Each of these was found by running the library against real filings. Every number
below is measured, not estimated.

### The CSV files are UTF-16 LE, tab-separated

Not UTF-8. Not commas. `pd.read_csv(path)` on one of them raises
`UnicodeDecodeError` — we ran it.

### `－` means "not applicable", and it is not a hyphen

It is U+FF0D, a full-width dash. NTT's filing contains **245** of them (and zero
ASCII hyphens, and zero empty values — we counted).

Reading it as `0` is a data-corruption bug. *"This line does not apply to this
company"* is not the same as *"this company reported zero"*. `edinet-lens` returns
`None`, and keeps the original string in `raw_value`.

### `secCode` is five digits, not four

EDINET appends a trailing `0`. NTT's ticker is 9432; EDINET says `94320`. Join on
`secCode` and you match nothing.

### You cannot search EDINET by company

There is no such endpoint. You can query **by date**, and that is all — one request
returns every filing made by every company that day. Scanning ten years to find one
company's reports is 3,650 requests.

`edinet-lens` uses a legal deadline instead. An annual report must be filed within
three months of fiscal year end (about 91 days), so the default window is **days
1–100** after year end — the full statutory period, plus margin for the deadline
landing on a weekend. That is 100 days scanned per year rather than 365.
**Five years of filings: 500 requests instead of 1,825.**

You can narrow the window if you know a company's habits:

```python
client.find_annual_reports("E04430", (3, 31), window=(60, 100))   # 205 requests
```

**But not by default.** The deadline permits filing on day 1. A window starting at
day 60 silently returns nothing for a company that filed early — and "nothing" is
indistinguishable from "this company does not file annual reports".

(Fiscal years are not all March. Fast Retailing closes in August, Shiseido and Asics
in December. Assume March and you find nothing.)

### The column named "consolidated / non-consolidated" does not tell you whether a figure is consolidated

The CSV has a column called 連結・個別 — literally *"consolidated / non-consolidated"*.
In NTT's annual report (2,085 facts) that column contains:

| value | count |
|---|---|
| その他 ("other") | **1,703** |
| 個別 ("non-consolidated") | 382 |
| 連結 ("consolidated") | **0** |

Zero — in a document whose purpose is to report consolidated results.

Filter on that column and you discard every consolidated figure in the filing, get
nothing back, and conclude your parser is broken.

**The truth is in the context ID.** EDINET marks *non*-consolidated facts with a
`NonConsolidatedMember` dimension and leaves consolidated ones unmarked. There is no
`ConsolidatedMember`. `Fact.is_consolidated` reads the context, not the column.

### The same element appears seven times, and six of them are not the answer

`OperatingRevenuesIFRS` in NTT's filing:

```
CurrentYearDuration                                    14,409,121   <- revenue
CurrentYearDuration_...IntegratedICTBusiness...Member   6,458,073   <- a segment
CurrentYearDuration_...GlobalSolutionsBusiness...Member 5,004,614   <- a segment
CurrentYearDuration_...RegionalCommunications...Member  3,210,207   <- a segment
CurrentYearDuration_...OthersRealEstateEnergy...Member  1,752,599   <- a segment
CurrentYearDuration_ReconcilingItemsMember             -2,016,372   <- eliminations
CurrentYearDuration                                    14,409,121   <- again
```
*(millions of yen)*

Match on the element name and you get seven rows. **Sum them and you get 43,227,363
— exactly three times the company's actual revenue.**

**The company total is the row whose context carries no dimension members at all.**
`Fact.is_whole_company` is that check; `normalize()` applies it. The segments are
still available, in `.segments`.

### Companies extend the taxonomy with their own namespaces

NTT tags its revenue as `jpcrp030000-asr_E04430-000:OperatingRevenuesIFRS` — its own
namespace, not the standard one. Match on the namespace and you get nothing. The
namespace tells you *who defined* an element, not *what it means*. Match on the
local name.

### The same number has a different name depending on the accounting standard

Revenue is `NetSales` under Japanese GAAP, `RevenueIFRS` under IFRS — and for some
companies `OperatingRevenuesIFRS`, and for others
`TransactionsWithExternalCustomersIFRS`. No field tells you which standard a company
uses. You infer it from the taxonomy namespace (`jppfs` = Japanese GAAP,
`jpigp` = IFRS). `detect_accounting_standard()` does.

---

## Verified against real filings

Both accounting standards, four fiscal year ends:

| company | standard | year end | revenue | interest-bearing debt |
|---|---|---|---|---|
| NTT | IFRS | Mar | 14,409,121,000,000 | 16,919,540,000,000 |
| Fast Retailing | IFRS | Aug | 3,400,539,000,000 | 513,500,000,000 |
| Shiseido | IFRS | Dec | 969,992,000,000 | 323,159,000,000 |
| Asics | **JGAAP** | Dec | 810,916,000,000 | 98,529,000,000 |
| Oriental Land | **JGAAP** | Mar | 704,539,000,000 | 326,706,000,000 |

Reproduce it yourself: `python tests/verify_live.py` (needs an EDINET key).

---

## What this is not

**This software does not provide investment advice. 本ソフトウェアは投資助言を行いません。売買推奨・目標株価・銘柄選定を出力しません。**

It does not generate signals, scores, rankings, valuations, price targets, or recommendations of any kind.

It reads public filings and returns the numbers that are in them. What you conclude
from those numbers is entirely your own business.

**No data is bundled.** You bring your own EDINET API key — free, register at
[api.edinet-fsa.go.jp](https://api.edinet-fsa.go.jp/). Nothing is scraped: EDINET's
terms of service prohibit it, and everything here goes through the official API.

---

## Install

Not on PyPI yet. Install from source:

```bash
pip install git+https://github.com/kabunt9/edinet-lens
pip install 'edinet-lens[pandas] @ git+https://github.com/kabunt9/edinet-lens'   # + DataFrame output
```

Python 3.10+. One dependency (`requests`); pandas is optional.

---

## Attribution

**Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET
API.** <https://disclosure2.edinet-fsa.go.jp/>

EDINET's public content is provided under the Public Data License 1.0 (PDL1.0),
which permits commercial use, reproduction and adaptation.

**This software processes and reformats that content. The processing is the work of
Kanta Todaka, not of the Financial Services Agency.** The FSA does not endorse,
verify, or take responsibility for the output of this software. The element-to-field
mapping in `mapping.py` is our own classification, **not an official FSA mapping**;
any errors in it are ours.

**No part of the EDINET Taxonomy is redistributed, modified, or translated by this
software.** The taxonomy is not covered by PDL1.0 and carries its own, more
restrictive licence. `edinet-lens` reads EDINET's own server-side CSV conversion,
which resolves the taxonomy before we ever see it.

## Licence

MIT. See [LICENCE](LICENCE).
