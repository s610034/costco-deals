#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_site.py — 唯讀稽核：網站（docs/index.html）上呈現的內容對不對

不寫 DB、不改網站、不推播。只做兩件事：
  1. 本機檢查（不連網）：卡片自身是否矛盾（原價−省=售價、折扣%、優惠期間已過、重複商品）
  2. 官網比對（連網，可用 --no-web 關閉）：官方商品的 原價/折扣/售價 是否與官網詳情頁一致

用法：
  python3 audit_site.py                      # 全部官方商品（約 15 分鐘）
  python3 audit_site.py --limit 20           # 只比對前 20 張官方卡
  python3 audit_site.py --codes 147362,78299 # 只比對指定商品
  python3 audit_site.py --no-web             # 只做本機檢查
  python3 audit_site.py --html docs/index.html --out logs/audit

輸出：logs/audit/audit_<時間>.json（供 AI/人複查）＋終端摘要。
結論分類（status）：
  OK          官網「商品原價/折扣/小計」區塊與網站三欄一致
  MISMATCH    官網區塊存在，但與網站不一致（diffs 列出欄位）
  AMBIGUOUS   官網頁沒有折扣區塊，只有單一價格，無法驗證折扣（需人工判斷）
  NOT_FOUND   官網頁打不開 / 404
  SKIP_SOURCE 非官網來源（daybuy、PTT、照片目擊），本腳本不驗證
"""
import argparse
import datetime
import html as htmllib
import json
import os
import re
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def _num(text):
    m = re.search(r"\d[\d,]*", text or "")
    return int(m.group().replace(",", "")) if m else None


def parse_cards(html_text: str) -> list:
    """從 index.html 拆出每張商品卡的顯示內容（網站實際呈現的數字）。"""
    cards = []
    parts = re.split(r'(?=<div class="card" id="p_)', html_text)
    for part in parts:
        m = re.match(r'<div class="card" id="p_([^"]+)" data-cat="([^"]*)"', part)
        if not m:
            continue
        code, cat = m.group(1), m.group(2)
        block = part.split('<button class="change-cat-btn"')[0]

        def pick(pattern):
            mm = re.search(pattern, block, re.S)
            return htmllib.unescape(mm.group(1)).strip() if mm else ""

        href = pick(r'<a href="([^"]+)"[^>]*class="card-link"')
        badge = pick(r'class="badge">([^<]*)<')
        cards.append({
            "code": code,
            "name": pick(r'<p class="card-name">(.*?)</p>'),
            "category": cat,
            "href": href,
            "orig": _num(pick(r'<span class="orig">(.*?)</span>')),
            "sale": _num(pick(r'<span class="sale">(.*?)</span>')),
            "save": _num(pick(r'<p class="card-save">(.*?)</p>')),
            "badge_pct": float(re.search(r"[\d.]+", badge).group()) if re.search(r"[\d.]+", badge) else None,
            "period": pick(r'<p class="deal-period">(.*?)</p>'),
        })
    return cards


def local_checks(cards: list, today: datetime.date) -> list:
    """不連網的自洽檢查，回傳 [{code, issue, detail}]"""
    issues = []
    seen = {}
    for c in cards:
        code = c["code"]
        seen.setdefault(code, 0)
        seen[code] += 1
        o, s, v = c["orig"], c["sale"], c["save"]
        if o and s and v is not None and o - s != v:
            issues.append({"code": code, "issue": "ARITHMETIC",
                           "detail": f"原價{o} − 售價{s} = {o - s}，但卡片寫省 {v}"})
        if o and s and not (0 < s < o):
            issues.append({"code": code, "issue": "ORDER", "detail": f"售價{s} 不小於原價{o}"})
        if o and o > 1_000_000:
            issues.append({"code": code, "issue": "TOO_BIG", "detail": f"原價{o} 超過 1,000,000"})
        if o and v is not None and c["badge_pct"] is not None:
            expect = round(v / o * 100, 1)
            if abs(expect - c["badge_pct"]) > 0.3:
                issues.append({"code": code, "issue": "BADGE",
                               "detail": f"折扣徽章 {c['badge_pct']}% 與 省/原價 {expect}% 不符"})
        dates = re.findall(r"(\d{4})[/.](\d{1,2})[/.](\d{1,2})", c["period"] or "")
        if dates:
            try:
                end = datetime.date(*map(int, dates[-1]))
                if end < today:
                    issues.append({"code": code, "issue": "EXPIRED",
                                   "detail": f"優惠期間已於 {end} 結束，網站仍顯示"})
            except ValueError:
                pass
        if not c["name"]:
            issues.append({"code": code, "issue": "NO_NAME", "detail": "沒有商品名稱"})
    for code, n in seen.items():
        if n > 1:
            issues.append({"code": code, "issue": "DUPLICATE", "detail": f"同一商品出現 {n} 張卡"})
    return issues


def is_official(c: dict) -> bool:
    return "costco.com.tw" in c["href"] and "/p/" in c["href"]


def compare_with_official(card: dict, off: dict):
    """回傳 (status, diffs, official_dict)"""
    if not off:
        return "NOT_FOUND", [], None
    o, d, s = off.get("原價"), off.get("折扣金額"), off.get("折扣後售價")
    has_block = bool(off.get("原價來自標籤")) and o and s
    official = {"原價": o, "折扣金額": d, "折扣後售價": s, "有折扣區塊": bool(has_block),
                "官網連結": off.get("官網連結"), "優惠期間_官網": off.get("優惠期間_官網")}
    if not has_block:
        return "AMBIGUOUS", [], official
    diffs = []
    if card["orig"] != o:
        diffs.append({"field": "原價", "site": card["orig"], "official": o})
    if card["sale"] != s:
        diffs.append({"field": "折扣後售價", "site": card["sale"], "official": s})
    if card["save"] != d:
        diffs.append({"field": "折扣金額", "site": card["save"], "official": d})
    return ("MISMATCH" if diffs else "OK"), diffs, official


def web_audit(cards: list, delay: float) -> list:
    from playwright.sync_api import sync_playwright
    from verify_prices import verify_product_price, goto_home

    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, locale="zh-TW")
        page = ctx.new_page()
        goto_home(page)
        for i, c in enumerate(cards, 1):
            try:
                off = verify_product_price(c["code"], page)
            except Exception as e:  # 單筆失敗不影響整體
                off = None
                print(f"  ⚠️ {c['code']} 查詢例外：{str(e).splitlines()[0][:80]}")
            status, diffs, official = compare_with_official(c, off)
            results.append({"code": c["code"], "name": c["name"], "status": status,
                            "diffs": diffs, "site": {k: c[k] for k in ("orig", "sale", "save", "period")},
                            "official": official})
            if status in ("MISMATCH", "NOT_FOUND"):
                print(f"  [{i}/{len(cards)}] {status} {c['code']} {c['name'][:24]} {diffs}")
            time.sleep(delay)
        browser.close()
    return results


def main():
    ap = argparse.ArgumentParser(description="唯讀稽核網站商品內容（不寫 DB、不改網站）")
    ap.add_argument("--html", default=os.path.join(BASE_DIR, "docs", "index.html"))
    ap.add_argument("--out", default=os.path.join(BASE_DIR, "logs", "audit"))
    ap.add_argument("--limit", type=int, default=0, help="只比對前 N 張官方卡")
    ap.add_argument("--codes", default=None, help="只比對指定商品編號（逗號分隔）")
    ap.add_argument("--no-web", action="store_true", help="只做本機檢查，不連官網")
    ap.add_argument("--delay", type=float, default=0.5, help="每筆官網查詢間隔秒數")
    args = ap.parse_args()

    with open(args.html, encoding="utf-8") as f:
        cards = parse_cards(f.read())
    today = datetime.date.today()
    print(f"網站卡片 {len(cards)} 張（{args.html}）")

    issues = local_checks(cards, today)
    official_cards = [c for c in cards if is_official(c)]
    other = [c for c in cards if not is_official(c)]
    if args.codes is not None:   # 空字串＝沒有符合的商品，不是「全部」
        want = {x.strip() for x in args.codes.split(",") if x.strip()}
        official_cards = [c for c in official_cards if c["code"] in want]
    if args.limit:
        official_cards = official_cards[:args.limit]

    web = []
    if not args.no_web and official_cards:
        print(f"連官網比對 {len(official_cards)} 張官方卡片…")
        web = web_audit(official_cards, args.delay)
    web += [{"code": c["code"], "name": c["name"], "status": "SKIP_SOURCE", "diffs": [],
             "site": {k: c[k] for k in ("orig", "sale", "save", "period")}, "official": None} for c in other]

    counts = {}
    for r in web:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    icount = {}
    for i in issues:
        icount[i["issue"]] = icount.get(i["issue"], 0) + 1

    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, f"audit_{datetime.datetime.now():%Y%m%d_%H%M%S}.json")
    report = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "html": args.html, "cards": len(cards), "local_issues": issues,
              "local_issue_counts": icount, "web_results": web, "web_counts": counts}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    print("\n=== 稽核摘要 ===")
    print(f"本機自洽檢查：{len(issues)} 項問題 {icount or ''}")
    print(f"官網比對：{counts or '（未執行）'}")
    for i in issues[:15]:
        print(f"  - {i['code']} {i['issue']}：{i['detail']}")
    print(f"完整報告：{path}")
    # 結束碼：有 MISMATCH 或本機矛盾回 1，方便排程/腳本判斷；不代表程式錯誤
    bad = counts.get("MISMATCH", 0) + sum(1 for i in issues if i["issue"] in ("ARITHMETIC", "ORDER", "TOO_BIG"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
