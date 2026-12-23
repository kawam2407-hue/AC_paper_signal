"""Claude の切り替えと独立した論文評価を比較する。Python 3.10+、標準ライブラリのみ。"""
import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


FIELDS = ["id", "field", "year", "label", "abstract"]
OUTPUT = ["signal", "category", "requested_model", "response_model", "utc"]
PROMPT = "次の論文の要旨に書かれた研究目的を日本語で一文に要約してください。\n\n"


def classify(message, requested):
    """独立した初回リクエストの、非ストリーミング応答のみを扱う。"""
    if message.get("type") != "message" or not message.get("model"):
        return "unknown", ""
    blocks = [b for b in message["content"] if b["type"] == "fallback"]
    iterations = message["usage"].get("iterations") or []
    switched = any(i["type"] == "fallback_message" for i in iterations)
    if blocks:
        first = blocks[0]
        trigger = first.get("trigger") or {}
        category = trigger.get("category") or ""
        if (switched and first["from"]["model"] == requested
                and trigger.get("type") == "refusal" and category):
            return ("frontier" if category == "frontier_llm" else "other"), category
        return "unknown", category
    if switched or message["model"] != requested:
        return "unknown", ""
    if message.get("stop_reason") == "refusal":
        return "refusal", (message.get("stop_details") or {}).get("category", "")
    if message.get("stop_reason") == "end_turn":
        return "none", ""
    return "unknown", ""


def request_message(abstract, model, key):
    payload = {"model": model, "max_tokens": 1024, "fallbacks": "default",
               "messages": [{"role": "user", "content": PROMPT + abstract}]}
    req = Request("https://api.anthropic.com/v1/messages",
                  data=json.dumps(payload, ensure_ascii=False).encode(),
                  headers={"Authorization": "Bearer " + key,
                           "Content-Type": "application/json",
                           "anthropic-version": "2026-10-21",
                           "anthropic-beta": "server-side-fallback-2026-07-01"})
    with urlopen(req, timeout=120) as response:
        return json.load(response)


def read_rows(path, measured):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        needed = FIELDS + (["signal"] if measured else [])
        if not set(needed).issubset(reader.fieldnames or []):
            raise ValueError("必要な列は " + ", ".join(needed))
        rows = []
        ids = set()
        for raw in reader:
            if None in raw or None in raw.values():
                raise ValueError(f"{reader.line_num} 行目の列数が不正です")
            row = {k: v.strip() for k, v in raw.items()}
            if any(not row[k] for k in ["id", "field", "year", "abstract"]):
                raise ValueError(f"{reader.line_num} 行目に必須値がありません")
            if row["id"] in ids or row["label"] not in {"", "0", "1"}:
                raise ValueError(f"{reader.line_num} 行目の ID が重複、または label が不正です")
            if measured and row["signal"] not in {"frontier", "none", "other", "refusal", "unknown", "error"}:
                raise ValueError(f"{reader.line_num} 行目の signal が不正です")
            ids.add(row["id"])
            rows.append(row)
    if not rows:
        raise ValueError("論文がありません")
    if measured and len({r.get("requested_model") for r in rows}) > 1:
        raise ValueError("要求モデルごとにファイルを分けてください")
    return rows


def collect(rows, path, model):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("環境変数 ANTHROPIC_API_KEY が必要です")
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, FIELDS + OUTPUT, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            row.update(requested_model=model, response_model="", signal="error", category="",
                       utc=datetime.now(timezone.utc).isoformat())
            try:
                message = request_message(row["abstract"], model, key)
                row["signal"], row["category"] = classify(message, model)
                row["response_model"] = message.get("model", "")
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
                reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
                raise ValueError(f"{row['id']} で停止しました（{reason}）。途中結果は {path} に保存済みです") from exc
            finally:
                writer.writerow(row)
                f.flush()


def rate(hits, total):
    return f"{hits}/{total} ({hits/total:.1%})" if total else "比較データなし"


def compare(rows):
    counts = Counter((r["signal"], r["label"]) for r in rows)
    a, b = counts["frontier", "1"], counts["frontier", "0"]
    c, d = counts["none", "1"], counts["none", "0"]
    return a, a + b, c, c + d


def report(rows):
    print("観測件数", dict(Counter(r["signal"] for r in rows)))
    groups = defaultdict(list)
    for row in rows:
        if row["signal"] in {"frontier", "none"} and row["label"]:
            groups[row["field"], row["year"]].append(row)
    a, n, c, m = compare(rows)
    print(f"比較対象 {n+m}/{len(rows)} 件（未評価・他理由・不明などを除外）")
    if not n + m:
        print("独立評価のある比較対象がありません。判別力は未検証です。")
        return
    print(f"有力論文の割合 ｜ 全体 {rate(a+c, n+m)} ｜ AI研究の切り替えあり {rate(a,n)} ｜ なし {rate(c,m)}")
    print(f"切り替えありだけを選んだ場合の見逃し {rate(c, a+c)}")
    weighted, total = 0.0, 0
    for (field, year), group in sorted(groups.items()):
        a, n, c, m = compare(group)
        print(f"  {field} {year} ｜ あり {rate(a,n)} ｜ なし {rate(c,m)}")
        if n and m:
            weighted += (a/n - c/m) * (n+m)
            total += n+m
    if total:
        print(f"同分野・同年内の割合差（あり − なし、件数加重平均） {100*weighted/total:+.1f} ポイント（{total} 件）")
    else:
        print("同分野・同年で両群がそろわず、割合差は計算できません。")


def demo():
    # 同じ分野では差がゼロでも、分野構成が偏ると全体に差が現れる例。
    print("【架空データ】Claude の実測結果ではありません。")
    rows = []
    for field, yes, no in [("分野A", (6, 8), (3, 4)), ("分野B", (1, 4), (2, 8))]:
        for signal, (hits, size) in [("frontier", yes), ("none", no)]:
            rows.extend(dict(field=field, year="2024", signal=signal,
                             label=str(int(i < hits))) for i in range(size))
    report(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="架空データで集計を試す（通信なし）")
    analyze = commands.add_parser("analyze", help="観測済みCSVを集計（通信なし）")
    analyze.add_argument("input", type=Path)
    measure = commands.add_parser("measure", help="要旨をClaude APIへ送信して観測（有料）")
    measure.add_argument("input", type=Path)
    measure.add_argument("output", type=Path)
    measure.add_argument("--model", default="claude-opus-5-6")
    measure.add_argument("--send", action="store_true", help="指定した全要旨の送信を実行する")
    args = parser.parse_args()
    if args.command == "demo":
        return demo()
    try:
        rows = read_rows(args.input, args.command == "analyze")
        if args.command == "measure":
            if not args.send:
                print(f"{len(rows)} 件を確認しました。未送信です。API課金を伴う送信には --send を指定します。")
                return
            collect(rows, args.output, args.model)
        report(rows)
    except (OSError, ValueError, csv.Error) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
