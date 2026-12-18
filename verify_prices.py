#!/usr/bin/env python3
"""
verify_prices.py
用商品編號去官網詳情頁驗證原價，同時補充 .Wallet 優惠期間
只處理有商品編號的商品（官網/daybuy 都有）
"""

import re
import time
import datetime
from typing import Dict, List, Optional

BASE_URL = "https://www.costco.com.tw"


def verify_product_price(item_code: str, page) -> Optional[Dict]:
    """
    去官網 /p/{item_code} 抓取正確的原價、折扣、優惠期間
    """
    url = f"{BASE_URL}/p/{item_code}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        time.sleep(2)
    except Exception:
        return None

    result = page.evaluate("""() => {
        // 從 product-price-detail 區塊抓（這是詳情頁的標準一般會員價格區塊）
        const detailBlock = document.querySelector('.product-price-detail, .price-with-discount');
        let origPrice = '', disc = '', sale = '';

        if (detailBlock) {
            const origEl = detailBlock.querySelector('.price-original .product-price-amount, .price-value');
            const discEl = detailBlock.querySelector('.discount-value, .discount .product-price-amount');
            const saleEl = detailBlock.querySelector('.price-after-discount .product-price-amount');
            origPrice = origEl ? origEl.innerText.trim() : '';
            disc      = discEl ? discEl.innerText.trim() : '';
            sale      = saleEl ? saleEl.innerText.trim() : '';
        }

        // 最穩的方式：用詳情頁文字標籤解析（商品原價 $X / 商品折扣 -$Y / 小計 $Z）
        // 舊選擇器在促銷頁會抓到小計當原價，造成重複折扣（原價589折140→449，實際729/140/589）
        const bodyText = document.body.innerText;
        const mOrig = bodyText.match(/商品原價\s*\$?([\d,]+)/);
        const mDisc = bodyText.match(/商品折扣\s*-?\s*\$?([\d,]+)/);
        const mSale = bodyText.match(/小計\s*\$?([\d,]+)/);
        if (mOrig) origPrice = mOrig[1];
        if (mDisc) disc = mDisc[1];
        if (mSale) sale = mSale[1];
        const origFromLabel = !!mOrig;  // 有「商品原價」標籤才可信；小計是折後價，不可當原價

        // fallback：直接抓 .price-value（第一個）
        if (!origPrice) {
            const pvEl = document.querySelector('.price-value');
            if (pvEl) origPrice = pvEl.innerText.trim();
        }
        // fallback：.discount-value（第一個）
        if (!disc) {
            const dvEl = document.querySelector('.discount-value');
            if (dvEl) disc = dvEl.innerText.trim();
        }

        // .Wallet 優惠期間
        const w = document.querySelector('.Wallet');
        const walletText = w ? w.innerText.trim() : '';
        const actualUrl = window.location.href;

        // 商品圖片：找 alt 跟頁面標題(商品名稱)一致、且夠大的 medias 圖
        // 避免抓到頁面下方「您可能也喜歡」等推薦商品的圖片
        const pageTitle = document.title.split('|')[0].trim();
        let imgUrl = '';
        let fallbackImg = '';
        for (const img of document.querySelectorAll('img')) {
            if (!img.src || !img.src.includes('medias') || img.naturalWidth < 200) continue;
            if (!fallbackImg) fallbackImg = img.src;  // 保底：第一張夠大的圖
            const alt = (img.alt || '').trim();
            if (alt && pageTitle && (pageTitle.includes(alt) || alt.includes(pageTitle.slice(0, 10)))) {
                imgUrl = img.src;
                break;
            }
        }
        if (!imgUrl) imgUrl = fallbackImg;

        return {origPrice, disc, sale, walletText, actualUrl, imgUrl, origFromLabel};
    }""")

    if not result or result.get("actualUrl", "").endswith("/404"):
        return None

    # 解析數字（只取第一個價格，見 _parse_first_price）
    parse_num = _parse_first_price

    orig = parse_num(result.get("origPrice", ""))
    disc = parse_num(result.get("disc", ""))
    sale = parse_num(result.get("sale", ""))

    from_label = bool(result.get("origFromLabel"))
    # 沒有「商品原價」標籤時 orig 來自 .price-value 等 fallback：一般商品（無折扣）可用，
    # 有折扣商品可能是折後價，呼叫端（verify_all_products）會依「原價來自標籤」決定是否採用
    if orig and disc and not sale:
        sale = orig - disc
    if orig and sale and not disc:
        disc = orig - sale
    # 三元組必須自洽：原價 − 折扣 = 小計；不一致就不回傳價格（寧可保留爬蟲值，也不寫入矛盾資料）
    if orig and disc and sale and abs(orig - disc - sale) > 1:
        orig = disc = sale = None

    # 優惠期間
    wallet_text = result.get("walletText", "")
    period = ""
    if wallet_text and "優惠期間" in wallet_text:
        m = re.search(r"(\d{4}/\d{2}/\d{2}[^\d]+\d{4}/\d{2}/\d{2})", wallet_text)
        if m:
            period = m.group(1)
        else:
            period = re.sub(r"[*\s]*(優惠期間|更多|»|>)\s*", " ", wallet_text).strip()
            period = re.sub(r"更多.*$", "", period).strip()

    return {
        "原價":     orig,
        "折扣金額": disc,
        "折扣後售價": sale,
        "折扣幅度": f"{round(disc/orig*100, 1)}%" if orig and disc else None,
        "原價來自標籤": from_label,
        "優惠期間_官網": period,
        "官網連結": f"{BASE_URL}/p/{item_code}",
        "圖片URL":  result.get("imgUrl", ""),
    }


def _parse_first_price(text):
    """從價格文字取「第一個」價格整數；沒有數字回傳 None。
    舊寫法是去掉所有非數字再 int()：多規格商品（如尿布 S/M/L/XL）詳情頁同時有好幾個價格，
    "$1,349 $1,349 $1,349 $1,079" 會被接成 1349134913491079；"$1,349.00" 也會變成 134900。"""
    if not text:
        return None
    m = re.search(r"\d[\d,]*", str(text))
    if not m:
        return None
    digits = m.group().replace(",", "")
    return int(digits) if digits else None


def reconcile_sale_price(p: Dict) -> bool:
    """原價以官網詳情頁為準之後，讓「折扣後售價／折扣幅度」跟原價、折扣金額維持同一個基準。
    不變式：折扣後售價 = 原價 − 折扣金額；折扣幅度 = 折扣金額 ÷ 原價。
    （快取路徑本來就會重算；詳情頁路徑只覆寫原價、沿用爬蟲當時用另一個基準算的售價，
    結果變成 原價 − 2×折扣，網頁上出現「$1,999 → $1,199 省 $400」這種自相矛盾的卡片。）
    回傳是否有修正。"""
    orig, disc = p.get("原價"), p.get("折扣金額")
    if not (isinstance(orig, (int, float)) and isinstance(disc, (int, float))):
        return False
    if orig <= 0 or disc <= 0 or disc >= orig:
        return False
    sale = int(orig - disc)
    pct = str(round(disc / orig * 100, 1)) + "%"
    changed = p.get("折扣後售價") != sale or p.get("折扣幅度") != pct
    p["折扣後售價"], p["折扣幅度"] = sale, pct
    return changed


def verify_all_products(products: List[Dict], page, max_verify: int = 30) -> List[Dict]:
    """
    對商品去官網詳情頁驗證價格。
    已在 DB 有正確原價的直接套用，不重複進詳情頁（節省時間）。
    只對沒有原價、或 DB 沒有記錄的才去詳情頁驗證。
    """
    import sqlite3, os
    db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "costco_history.db")

    # 從 DB 讀已驗證過的原價
    verified_codes = {}
    try:
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT 商品編號, MAX(原價) as orig FROM products WHERE 商品編號 != '' AND 原價 IS NOT NULL GROUP BY 商品編號"
        ).fetchall()
        verified_codes = {r[0]: r[1] for r in rows}
        conn.close()
    except Exception:
        pass

    verified = 0
    skipped = 0

    for p in products:
        code = p.get("商品編號", "")
        if not code:
            skipped += 1
            continue

        # 社群來源（daybuy/PTT）：一定要去官網確認折扣，不能只用 DB 快取
        source = p.get("來源", "")
        is_social = source in ("daybuy_tg", "ptt_hypermall", "daybuy_sighting")

        # 官網直接爬的商品：DB 原價與本次爬到的一致才跳過詳情頁驗證。
        # 不一致時絕不讓 DB 勝出（舊版會用 DB 的 MAX(原價) 覆蓋，把歷史錯價永久固定）；
        # 改進詳情頁以官網「商品原價/折扣/小計」為準（受 max_verify 配額限制，超過者保留爬蟲值）。
        if code in verified_codes and not is_social:
            db_orig = verified_codes[code]
            if db_orig and db_orig == p.get("原價"):
                skipped += 1
                continue

        # DB 沒有，去詳情頁驗證
        if verified >= max_verify:
            skipped += 1
            continue

        result = verify_product_price(code, page)
        if not result:
            skipped += 1
            continue

        # 更新原價（以官網詳情頁為準；但沒有「商品原價」標籤時詳情頁價格可能已是折後價，不採用）
        if result.get("原價") and result.get("原價來自標籤"):
            p["原價"] = result["原價"]
        if result.get("折扣金額"):
            p["折扣金額"] = result["折扣金額"]
        if result.get("折扣後售價"):
            p["折扣後售價"] = result["折扣後售價"]
        if result.get("折扣幅度"):
            p["折扣幅度"] = result["折扣幅度"]
        # 詳情頁沒給自己的特價時（精選優惠的優惠券商品只標原價），用「官網原價 − 折扣金額」重算，
        # 避免沿用爬蟲當時不同基準算出的售價
        if not result.get("折扣後售價"):
            reconcile_sale_price(p)

        # 優惠期間（詳情頁有就用，沒有保留原本的）
        if result.get("優惠期間_官網") and not p.get("優惠期間"):
            p["優惠期間"] = result["優惠期間_官網"]

        # 保留官網連結（和 daybuy 連結並存）
        official_url = result.get("官網連結", "")
        current_link = p.get("商品連結", "")
        if official_url and official_url != current_link:
            p["官網連結"] = official_url
            # 如果原本是 daybuy/PTT，保留原連結，官網另存
            if "daybuy.tw" in current_link or "pttweb" in current_link:
                p["討論連結"] = current_link  # daybuy 連結
                p["商品連結"] = official_url   # 主連結改成官網
            # 如果原本已是官網但路徑較短，更新為正確路徑不變（/p/編號 就夠了）

        verified += 1
        print(f"  ✅ #{code} {p['商品名稱'][:30].ljust(30)} 原={result['原價']} 折={result['折扣金額']}")
        time.sleep(0.5)

    print(f"  驗證 {verified} 筆，跳過 {skipped} 筆")
    return products


if __name__ == "__main__":
    # 測試單一商品
    import sys
    sys.path.insert(0, '/Users/ericchen/Developer/costco-deals')
    from playwright.sync_api import sync_playwright

    UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, locale="zh-TW")
        page = ctx.new_page()
        goto_home(page)
        time.sleep(1)
        try:
            btn = page.query_selector("button:has-text('同意')")
            if btn: btn.click(); time.sleep(1)
        except Exception: pass

        test_codes = ["247284", "125482", "488431", "158560"]
        for code in test_codes:
            print(f"\n=== #{code} ===")
            r = verify_product_price(code, page)
            if r:
                print(f"  原價: {r['原價']}  折扣: {r['折扣金額']}  特價: {r['折扣後售價']}")
                print(f"  期間: {r['優惠期間_官網']}")
                print(f"  URL: {r['官網連結']}")
            else:
                print("  找不到")

        browser.close()


def goto_home(page, attempts: int = 3):
    """開官網首頁；暫時性逾時（2026-12-09、12-17 Hermes 補原價因此整支崩潰）退避後重試。"""
    last = None
    for n in range(attempts):
        try:
            page.goto("https://www.costco.com.tw/", wait_until="domcontentloaded", timeout=30000)
            return
        except Exception as e:
            last = e
            print(f"  ⚠️ 開首頁失敗（{n + 1}/{attempts}）：{str(e).splitlines()[0][:120]}")
            if n < attempts - 1:
                time.sleep(10 * (n + 1))
    raise last


def check_price_invariants(products: List[Dict]):
    """價格不變式（部署前最後防線）：有原價/折扣/售價三者時必須 原價−折扣=售價（容差 1 元）、
    0 < 售價 < 原價、原價不得是天文數字（多個價格被串接）。
    回傳 (通過清單, 違規清單[(商品, 原因)])。缺欄位的商品（如只有社群文字價）不在此檢查範圍。"""
    good, bad = [], []
    for p in products:
        o, d, s = p.get("原價"), p.get("折扣金額"), p.get("折扣後售價")
        reason = None
        if isinstance(o, (int, float)) and o > 1_000_000:
            reason = f"原價異常大 {o}"
        elif all(isinstance(v, (int, float)) for v in (o, d, s)):
            if abs(o - d - s) > 1:
                reason = f"原價{o}−折扣{d}≠售價{s}"
            elif not (0 < s < o):
                reason = f"售價{s}不在 0~原價{o} 之間"
        (bad if reason else good).append((p, reason) if reason else p)
    return good, bad
