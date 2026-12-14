#!/usr/bin/env python3
"""data.json の形式チェック。

リポジトリ内のすべての data.json について、次を確かめる。
- JSON として読めること（重複キー・NaN などは不可）
- 各明細（records）と各会派（parties）に必要な項目がそろい、型が合っていること
- 会派ごとの件数・合計・差額（parties の n / sum / diff）が明細と合っていること
- 「1明細10万円以上」のタグが、金額10万円以上の明細とちょうど対応していること

使い方: python3 .github/scripts/check_data.py [data.json ...]
引数がなければリポジトリ内の data.json をすべて調べる。
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_REPORT = 50

RECORD_FIELDS = {
    "party": str, "pkey": str, "item": str, "kubun": str, "no": str,
    "date": str, "amount": (int, type(None)), "payee": str, "content": str,
    "members": str, "src": dict, "tags": list, "check": str,
}
NON_EMPTY = ("party", "pkey", "item")
PARTY_FIELDS = {"key": str, "name": str, "report": int, "sum": int, "n": int, "diff": int}
CHECK_VALUES = {"AI読み取り", "別のAIで原本と照合済み", "要確認"}
BIG_TAG = "1明細10万円以上"
BIG_AMOUNT = 100_000


def is_type(value, expected):
    # bool は int のサブクラスなので、数値の項目では明示的に弾く
    if isinstance(value, bool):
        return expected is bool
    return isinstance(value, expected)


def type_name(expected):
    names = {str: "文字列", int: "整数", dict: "オブジェクト", list: "配列", type(None): "null"}
    if isinstance(expected, tuple):
        return "または".join(names[t] for t in expected)
    return names[expected]


def no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"キー {key!r} が重複しています")
        seen[key] = value
    return seen


def reject_constant(name):
    raise ValueError(f"JSON にない値 {name} が使われています")


def check_file(path: Path) -> list[str]:
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        return [f"UTF-8 として読めません: {e}"]
    try:
        data = json.loads(text, object_pairs_hook=no_duplicate_keys, parse_constant=reject_constant)
    except json.JSONDecodeError as e:
        return [f"JSON として読めません（{e.lineno}行目 {e.colno}文字目）: {e.msg}"]
    except ValueError as e:
        return [f"JSON として不正です: {e}"]

    if not isinstance(data, dict):
        return ["いちばん外側が JSON オブジェクトではありません"]

    for key in ("records", "parties"):
        if not isinstance(data.get(key), list):
            errors.append(f"{key} が配列としてありません")
    if not (isinstance(data.get("source"), str) and re.match(r"https?://", data["source"])):
        errors.append("source（出典のURL）が http(s) の文字列としてありません")
    if not (isinstance(data.get("updated"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["updated"])):
        errors.append("updated（更新日）が YYYY-MM-DD 形式の文字列としてありません")
    if errors:
        return errors

    parties = {}
    for i, p in enumerate(data["parties"]):
        where = f"parties[{i}]"
        if not isinstance(p, dict):
            errors.append(f"{where} がオブジェクトではありません")
            continue
        bad = False
        for field, expected in PARTY_FIELDS.items():
            if field not in p:
                errors.append(f"{where} に {field} がありません")
                bad = True
            elif not is_type(p[field], expected):
                errors.append(f"{where}.{field} が{type_name(expected)}ではありません: {p[field]!r}")
                bad = True
        if bad:
            continue
        if p["name"] in parties:
            errors.append(f"{where}: 会派名 {p['name']!r} が重複しています")
        parties[p["name"]] = p

    totals = {name: [0, 0] for name in parties}  # [件数, 金額の合計]
    for i, r in enumerate(data["records"]):
        where = f"records[{i}]"
        if not isinstance(r, dict):
            errors.append(f"{where} がオブジェクトではありません")
            continue
        bad = False
        for field, expected in RECORD_FIELDS.items():
            if field not in r:
                errors.append(f"{where} に {field} がありません")
                bad = True
            elif not is_type(r[field], expected):
                errors.append(f"{where}.{field} が{type_name(expected)}ではありません: {r[field]!r}")
                bad = True
        if bad:
            continue
        label = f"{where}（{r['party']} No.{r['no'] or '-'}）"
        for field in NON_EMPTY:
            if not r[field].strip():
                errors.append(f"{label}: {field} が空です")
        src = r["src"]
        if not (isinstance(src.get("label"), str) and src["label"].strip()):
            errors.append(f"{label}: src.label（原本の資料名）が空か、ありません")
        p = src.get("p")
        if not (is_type(p, int) and p > 0):
            errors.append(f"{label}: src.p（原本のページ）が1以上の整数ではありません: {p!r}")
        if not all(isinstance(t, str) and t for t in r["tags"]):
            errors.append(f"{label}: tags に空や文字列でないものがあります")
        if r["check"] not in CHECK_VALUES:
            errors.append(f"{label}: check の値 {r['check']!r} が想定外です（{'・'.join(sorted(CHECK_VALUES))}）")
        is_big = r["amount"] is not None and r["amount"] >= BIG_AMOUNT
        if is_big != (BIG_TAG in r["tags"]):
            errors.append(f"{label}: 金額 {r['amount']} と「{BIG_TAG}」タグが合っていません")
        party = parties.get(r["party"])
        if party is None:
            errors.append(f"{label}: 会派 {r['party']!r} が parties にありません")
            continue
        if r["pkey"] != party["key"]:
            errors.append(f"{label}: pkey {r['pkey']!r} が parties の key {party['key']!r} と違います")
        totals[r["party"]][0] += 1
        totals[r["party"]][1] += r["amount"] or 0

    for name, p in parties.items():
        n, total = totals[name]
        if p["n"] != n:
            errors.append(f"会派 {name}: parties の n={p['n']} ですが、明細は {n} 件です")
        if p["sum"] != total:
            errors.append(f"会派 {name}: parties の sum={p['sum']} ですが、明細の合計は {total} です")
        if p["diff"] != p["sum"] - p["report"]:
            errors.append(f"会派 {name}: diff={p['diff']} が sum - report（{p['sum'] - p['report']}）と合っていません")
    return errors


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or sorted(
        p for p in ROOT.rglob("data.json") if ".git" not in p.parts and "node_modules" not in p.parts
    )
    if not files:
        print("data.json が見つかりません")
        return 1
    failed = 0
    for path in files:
        rel = path.resolve().relative_to(ROOT) if path.resolve().is_relative_to(ROOT) else path
        errors = check_file(path)
        if not errors:
            print(f"OK  {rel}")
            continue
        failed += 1
        print(f"NG  {rel}（{len(errors)}件）")
        for msg in errors[:MAX_REPORT]:
            print(f"::error file={rel}::{msg}")
        if len(errors) > MAX_REPORT:
            print(f"…ほか {len(errors) - MAX_REPORT} 件")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
