#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fix_product.py — 受控修正工具【預演版：只檢查、只顯示差異，絕不寫入】

用途：讓人或 AI（Codex / worker Claude）把「複查發現的錯誤」寫成結構化提案，
先在這裡預演：驗證規則、顯示改前改後、列出風險，再由人決定是否真的套用。
本版本沒有 --apply，連線也設為 query_only，所以不可能改到 DB。

用法：
  python3 fix_product.py --example > proposal.json     # 看提案格式
  python3 fix_product.py --proposal proposal.json      # 預演
  python3 fix_product.py --proposal proposal.json --json out.json   # 另存預演結果

提案格式：
  {"actor": "ai:codex" | "ai:worker" | "human:eric",
   "changes": [
     {"code": "147362",
      "set": {"原價": 1599, "折扣金額": 340, "折扣後售價": 1259},
      "reason": "官網詳情頁 商品原價/折扣/小計 為 1599/340/1259",
      "evidence_url": "https://www.costco.com.tw/p/147362"},
     {"code": "151524", "set": {"細分類": "寵物用品"}, "reason": "..."}
   ]}

規則：
  - 價格三欄必須整組一起給，且通過不變式（原價−折扣=售價、0<售價<原價、原價<=1,000,000）
  - 價格提案必須附官網證據網址（https://www.costco.com.tw/p/<code>），網域與商品編號都要吻合
  - 商品必須已存在於 products_master；不能改商品編號、不能新增/硬刪
  - 一次最多 20 筆；單筆價格變動超過 50% 標為「需 admin 人工核准」
  - 細分類必須是 DB 內既有的類別名稱
  - 爬蟲下次抓到該商品，價格會被官網值重寫（這是「官網為真」的預期行為，預演會提醒）
"""
import argparse
import json
import os
import re
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "costco_history.db")

PRICE_FIELDS = ("原價", "折扣金額", "折扣後售價")
ALLOWED_SET_KEYS = set(PRICE_FIELDS) | {"細分類"}
MAX_CHANGES = 20
BIG_CHANGE_RATIO = 0.5
MAX_ORIG = 1_000_000
EVIDENCE_RE = re.compile(r"^https://www\.costco\.com\.tw/(?:[^?#]*/)?p/(\d+)(?:[/?#].*)?$")

EXAMPLE = {
    "actor": "ai:codex",
    "changes": [
        {"code": "147362",
         "set": {"原價": 1599, "折扣金額": 340, "折扣後售價": 1259},
         "reason": "官網詳情頁 商品原價/折扣/小計 為 1599/340/1259",
         "evidence_url": "https://www.costco.com.tw/p/147362"},
        {"code": "151524", "set": {"細分類": "寵物用品"}, "reason": "分類錯誤"},
    ],
}


def connect_readonly():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA query_only=ON")   # 任何寫入都會被 SQLite 拒絕
    return conn


def known_categories(conn) -> set:
    cats = {r[0] for r in conn.execute("SELECT DISTINCT 細分類 FROM products_master WHERE 細分類 IS NOT NULL")}
    cats |= {r[0] for r in conn.execute("SELECT DISTINCT 細分類 FROM category_overrides")}
    cats.discard("")
    return cats


def validate_price(code, new, evidence_url, current):
    """回傳 (errors, warnings)"""
    errors, warnings = [], []
    missing = [k for k in PRICE_FIELDS if k not in new]
    if missing:
        return [f"價格必須三欄一起提供，缺少：{missing}"], warnings
    if not all(isinstance(new[k], int) and not isinstance(new[k], bool) for k in PRICE_FIELDS):
        return ["價格三欄必須是整數"], warnings
    o, d, s = new["原價"], new["折扣金額"], new["折扣後售價"]
    if d < 0:
        errors.append("折扣金額不可為負")
    if o - d != s:
        errors.append(f"不變式失敗：原價{o} − 折扣{d} = {o - d}，但售價給 {s}")
    if not (0 < s < o):
        errors.append(f"售價 {s} 必須大於 0 且小於原價 {o}")
    if o > MAX_ORIG:
        errors.append(f"原價 {o} 超過上限 {MAX_ORIG:,}")
    m = EVIDENCE_RE.match(evidence_url or "")
    if not m:
        errors.append("價格提案必須附官網證據網址 https://www.costco.com.tw/p/<商品編號>")
    elif m.group(1) != code:
        errors.append(f"證據網址的商品編號 {m.group(1)} 與提案商品 {code} 不同")
    cur_sale = current["折扣後售價"] if current else None
    if cur_sale and s and abs(s - cur_sale) / cur_sale > BIG_CHANGE_RATIO:
        warnings.append(f"售價變動超過 {int(BIG_CHANGE_RATIO * 100)}%（{cur_sale} → {s}），需 admin 人工核准")
    return errors, warnings


def preview(conn, proposal) -> dict:
    out = {"mode": "DRY_RUN（不會寫入）", "actor": proposal.get("actor"), "results": [],
           "summary": {"ok": 0, "error": 0, "needs_admin": 0}}
    actor = proposal.get("actor") or ""
    top_errors = []
    if not re.match(r"^(human|ai):[\w.-]+$", actor):
        top_errors.append("actor 必須是 human:<名稱> 或 ai:<名稱>")
    changes = proposal.get("changes")
    if not isinstance(changes, list) or not changes:
        top_errors.append("changes 必須是非空清單")
        changes = []
    if len(changes) > MAX_CHANGES:
        top_errors.append(f"一次最多 {MAX_CHANGES} 筆，收到 {len(changes)} 筆")
        changes = []
    out["errors"] = top_errors
    cats = known_categories(conn)
    seen = set()

    for ch in changes:
        code = str(ch.get("code", "")).strip()
        res = {"code": code, "errors": [], "warnings": [], "before": None, "after": None, "would_write": []}
        setv = ch.get("set") or {}
        if not code.isdigit():
            res["errors"].append("商品編號必須是數字")
        if code in seen:
            res["errors"].append("同一提案重複出現此商品編號")
        seen.add(code)
        if not (ch.get("reason") or "").strip():
            res["errors"].append("必須填寫修改原因 reason")
        bad_keys = set(setv) - ALLOWED_SET_KEYS
        if bad_keys:
            res["errors"].append(f"不允許的欄位：{sorted(bad_keys)}（只開放 價格三欄、細分類）")
        if not setv:
            res["errors"].append("set 不可為空")

        master = None
        if code.isdigit():
            master = conn.execute("SELECT * FROM products_master WHERE 商品編號=?", (code,)).fetchone()
            if not master:
                res["errors"].append("products_master 找不到此商品（本工具不新增商品）")
        if master:
            res["name"] = master["商品名稱"]
            res["before"] = {k: master[k] for k in PRICE_FIELDS + ("細分類",)}
            after = dict(res["before"])

            if any(k in setv for k in PRICE_FIELDS):
                e, w = validate_price(code, {k: setv[k] for k in PRICE_FIELDS if k in setv},
                                      ch.get("evidence_url"), master)
                res["errors"] += e
                res["warnings"] += w
                if not e:
                    after.update({k: setv[k] for k in PRICE_FIELDS})
                    res["would_write"].append("products_master：原價/折扣金額/折扣後售價")
                    rows = conn.execute(
                        """SELECT crawl_date, 原價, 折扣金額, 折扣後售價 FROM products
                           WHERE 商品編號=? AND crawl_date=(SELECT MAX(crawl_date) FROM products WHERE 商品編號=?)""",
                        (code, code)).fetchall()
                    if rows:
                        res["would_write"].append(
                            f"products：最新一批（crawl_date={rows[0]['crawl_date']}）{len(rows)} 列")
                    res["warnings"].append("爬蟲下次抓到此商品會用官網價重寫；若官網價與提案不同，以官網為準")
            if "細分類" in setv:
                if setv["細分類"] not in cats:
                    res["errors"].append(f"細分類「{setv['細分類']}」不是 DB 內既有類別")
                else:
                    after["細分類"] = setv["細分類"]
                    res["would_write"].append("category_overrides：upsert（爬蟲不會覆蓋）")
            res["after"] = after

        if any("需 admin" in w for w in res["warnings"]):
            out["summary"]["needs_admin"] += 1
        out["summary"]["error" if res["errors"] else "ok"] += 1
        out["results"].append(res)
    if top_errors:
        out["summary"]["error"] += len(top_errors)
    return out


def show(report):
    print(f"\n【預演】{report['mode']}  操作者：{report['actor']}")
    for e in report["errors"]:
        print(f"  ❌ {e}")
    for r in report["results"]:
        flag = "❌" if r["errors"] else "✅"
        print(f"\n{flag} {r['code']} {r.get('name', '')[:28]}")
        if r["before"] and r["after"]:
            for k in PRICE_FIELDS + ("細分類",):
                if r["before"][k] != r["after"][k]:
                    print(f"     {k}：{r['before'][k]} → {r['after'][k]}")
        for e in r["errors"]:
            print(f"     ❌ {e}")
        for w in r["warnings"]:
            print(f"     ⚠️ {w}")
        for w in r["would_write"]:
            print(f"     將寫入（套用時）：{w}")
    s = report["summary"]
    print(f"\n小結：可套用 {s['ok']}，有錯誤 {s['error']}，需 admin 核准 {s['needs_admin']}。本次沒有寫入任何資料。")


def main():
    ap = argparse.ArgumentParser(description="受控修正工具（預演版，不寫入）")
    ap.add_argument("--proposal", help="提案 JSON 檔")
    ap.add_argument("--json", help="另存預演結果 JSON")
    ap.add_argument("--example", action="store_true", help="印出提案範例")
    args = ap.parse_args()
    if args.example:
        print(json.dumps(EXAMPLE, ensure_ascii=False, indent=2))
        return
    if not args.proposal:
        ap.error("需要 --proposal（或用 --example 看格式）")
    with open(args.proposal, encoding="utf-8") as f:
        proposal = json.load(f)
    conn = connect_readonly()
    try:
        report = preview(conn, proposal)
    finally:
        conn.close()
    show(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    sys.exit(1 if report["summary"]["error"] else 0)


if __name__ == "__main__":
    main()
