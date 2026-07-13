"""Live verification against the real EDINET API.

The unit tests use synthetic bytes. They prove the parser handles the format we
*believe* EDINET emits. They do not prove EDINET emits it.

This script hits the real API and checks the things that would silently break:
the encoding, the full-width dash, the 5-digit secCode, the namespace-based
standard detection, and whether our mapping actually finds revenue in a real
filing.

Run:  python tests/verify_live.py

Requires EDINET_API_KEY. No data is written to the repo — this reads only.

Source: EDINET (Financial Services Agency of Japan). Data retrieved via the EDINET API.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.stdout.reconfigure(encoding="utf-8")

from edinet_lens import (  # noqa: E402
    EdinetClient, EdinetError, detect_accounting_standard,
    interest_bearing_debt, normalize, parse,
)

# Both accounting standards, four different fiscal year ends.
#
# Testing only IFRS companies would leave the entire Japanese GAAP path — a
# different element table, a different debt component list, a different namespace
# — unexercised while the README claimed it worked. Two of these are JGAAP.
TARGETS = [
    # (EDINET code, name, fiscal year end (month, day), expected standard)
    ("E04430", "NTT",             (3, 31),  "ifrs"),
    ("E03217", "Fast Retailing",  (8, 31),  "ifrs"),
    ("E00990", "Shiseido",        (12, 31), "ifrs"),
    ("E02378", "Asics",           (12, 31), "jgaap"),
    ("E04707", "Oriental Land",   (3, 31),  "jgaap"),
]

PASS, FAIL = "  OK  ", "  NG  "
failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{PASS if ok else FAIL} {label}" + (f"  — {detail}" if detail else ""))
    if not ok:
        failures.append(label)


def _read_key() -> str | None:
    """The environment first, then a local .env if you keep one.

    Nothing is bundled and nothing is committed: this reads a key you own.
    """
    key = os.environ.get("EDINET_API_KEY")
    if key:
        return key.strip()

    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[1] / ".env"):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("EDINET_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def main() -> int:
    key = _read_key()
    if not key:
        print("Set EDINET_API_KEY. A key is free: https://api.edinet-fsa.go.jp/")
        return 2

    client = EdinetClient(api_key=key)

    for edinet_code, name, fye, expected_standard in TARGETS:
        print(f"\n=== {name} ({edinet_code}) — fiscal year end {fye[0]}/{fye[1]} ===")

        try:
            docs = client.find_annual_reports(edinet_code, fye, years_back=1)
        except EdinetError as exc:
            check(f"{name}: 有報を探せた", False, str(exc))
            continue

        check(f"{name}: 有報が見つかった", bool(docs),
              f"{len(docs)} 件" if docs else "0件 — 決算期末の指定が違う可能性")
        if not docs:
            continue

        doc = docs[-1]
        print(f"       docID={doc.doc_id}  filer={doc.filer_name}")
        print(f"       secCode={doc.sec_code}  → ticker={doc.ticker}")

        # secCode は5桁。4桁で join すると1件も一致しない。
        check(f"{name}: secCode が5桁", doc.sec_code is not None and len(doc.sec_code) == 5,
              f"secCode={doc.sec_code}")
        check(f"{name}: ticker が4桁に落ちる", doc.ticker is not None and len(doc.ticker) == 4,
              f"ticker={doc.ticker}")

        # ここが本番。UTF-16 タブ区切りを本当に読めるか。
        try:
            files = client.fetch_csv(doc.doc_id)
        except EdinetError as exc:
            check(f"{name}: CSV を取得できた", False, str(exc))
            continue
        check(f"{name}: ZIP を取得できた", bool(files), f"{len(files)} ファイル")

        try:
            facts = parse(files)
        except Exception as exc:  # noqa: BLE001
            check(f"{name}: CSV をパースできた（UTF-16）", False, f"{type(exc).__name__}: {exc}")
            continue
        check(f"{name}: CSV をパースできた（UTF-16）", len(facts) > 100, f"{len(facts)} facts")

        standard = detect_accounting_standard(facts)
        check(f"{name}: 会計基準を判定できた", standard == expected_standard,
              f"検出={standard} 期待={expected_standard}")

        # 「－」(U+FF0D) が None になっているか。0 になっていたらデータ破損。
        # 全角ダッシュ「だけ」を数える。ASCIIハイフンや空文字と混ぜて数えると、
        # README に書く件数が「何を数えた数字なのか」分からなくなる。
        fullwidth = [f for f in facts if f.raw_value.strip() == "－"]
        zeros_from_dash = [f for f in fullwidth if f.value == 0]
        check(f"{name}: 全角ダッシュが None（0ではない）", not zeros_from_dash,
              f"U+FF0D {len(fullwidth)} 件 / 誤って0にした {len(zeros_from_dash)} 件")

        # マッピングが実データで機能するか
        norm = normalize(facts)
        revenue = norm.get("external_revenue") or norm.get("operating_revenue")
        check(f"{name}: 売上をマッピングで取れた", revenue is not None,
              f"revenue={revenue:,}" if revenue else "取れなかった")

        debt = interest_bearing_debt(facts)
        check(f"{name}: 有利子負債を合算できた", debt is not None,
              f"debt={debt:,}" if debt is not None else "コンポーネントが1つも無い")

        # セグメント名に企業コードのゴミ (E04430-000...) が残っていないか
        bad = [s for s in norm.segments if s[:1].isdigit()]
        check(f"{name}: セグメント名が綺麗", not bad,
              f"{sorted(norm.segments)}" if norm.segments else "セグメント無し")

        # 全社の値が、セグメントの1つと同じになっていないか（＝取り違え）
        if norm.segments and revenue:
            seg_revs = [v.get("external_revenue") or v.get("operating_revenue")
                        for v in norm.segments.values()]
            check(f"{name}: 全社の売上をセグメントと取り違えていない",
                  revenue not in [r for r in seg_revs if r],
                  f"全社={revenue:,}")

    print("\n" + "=" * 60)
    if failures:
        print(f"NG: {len(failures)} 件の検証に失敗")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("実データ検証: すべて合格")
    return 0


if __name__ == "__main__":
    sys.exit(main())
