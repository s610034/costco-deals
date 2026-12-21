#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""generate_html.py - 產生手機優先的響應式 HTML 報告"""

import json, os, datetime, re, hashlib, html as _html
from typing import List, Dict



def sighting_original_price(d: dict):
    """現場目擊卡的原價。只有「特價」沒有原價/折扣時，原價未知，回傳 None（只顯示現場價）。
    舊寫法 (特價 + 折扣 or 0) 在折扣缺漏時會得到 特價+0 = 特價，網站就顯示「$299 → $299」。"""
    if d.get("原價"):
        return d["原價"]
    if d.get("特價") and d.get("折扣"):
        return d["特價"] + d["折扣"]
    return None

def _esc(s) -> str:
    """HTML escape：所有插進 HTML 內文/屬性的外部資料（商品名稱/連結/情報標題等，
    可能來自 daybuy/PTT/OCR 這些非官方來源）都要過這層，避免儲存型 XSS。"""
    return _html.escape(str(s if s is not None else ""), quote=True)


def _esc_url(url) -> str:
    """href 專用：只允許 http(s)，避免 javascript: 這類 scheme 被塞進連結造成 XSS。"""
    url = str(url or "")
    if not url.lower().startswith(("http://", "https://")):
        return "#"
    return _html.escape(url, quote=True)


def _safe_json_for_script(obj) -> str:
    """塞進 <script> 標籤內的 JSON 資料：json.dumps 不會處理 '</script>' 這種字串，
    一旦資料裡剛好出現這個子字串（例如 GitHub overrides.json 被直接改過），
    會提前把 <script> 標籤截斷、後面接的內容變成真的 HTML/JS 被執行。
    把 '<' 轉成 \\u003c 是業界標準做法，JS 解析時 \\u003c 照樣會還原成 '<'，不影響資料本身。"""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")


def _esc_js(s) -> str:
    """塞進 onclick='...' 裡的 JS 字串參數：先用 json.dumps 產生安全的字串常值本體，
    跳脫外層 HTML 屬性用的單引號，最後再做一層 HTML escape——
    因為瀏覽器解析屬性值時會先做 HTML 實體解碼才交給 JS，
    只跳脫字面上的引號字元擋不住用 &#39; 這種實體繞過，必須再包一層。"""
    js_body = json.dumps(str(s if s is not None else ""), ensure_ascii=False)[1:-1].replace("'", "\\'")
    return _html.escape(js_body, quote=True)


def fetch_sighting_articles(days: int = 7) -> list:
    """從 daybuy 抓最近 N 天內的賣場目擊情報文章（兩個來源）"""
    try:
        import requests
        from bs4 import BeautifulSoup
        import datetime

        headers = {"User-Agent": "Mozilla/5.0"}
        # 三個來源：賣場優惠目擊 + 隱藏優惠懶人包 + 品牌特展目擊（哈根達斯等現場特展）
        sources = [
            "https://www.daybuy.tw/costco/hypermarket-news/",
            "https://www.daybuy.tw/costco/hypermarket-news/hypermarket-sale/",
            "https://www.daybuy.tw/costco/hypermarket-news/brand-event/",
        ]
        combined_html = ""
        for src_url in sources:
            try:
                r = requests.get(src_url, headers=headers, timeout=8)
                combined_html += r.text
            except Exception:
                pass
        soup = BeautifulSoup(combined_html, "html.parser")

        today = datetime.date.today()
        cutoff = today - datetime.timedelta(days=days)

        articles, seen = [], set()
        for a in soup.select('a[href*="/costco/"]'):
            href = a.get("href", "")
            title = a.get_text(strip=True)
            if not title or len(title) < 8 or href in seen:
                continue
            if not (re.search(r"/costco/\d+/", href) and any(
                kw in title for kw in ["賣場", "隱藏", "情報", "目擊", "現場", "穿搭", "週報", "特展"]
            )):
                continue

            # 從標題解析日期，取所有日期中最晚的（週報用結束日期）
            # 支援 2026/06/09、2026.06.09、06.09(二) 等格式
            year = today.year
            parsed = []
            # 完整日期 yyyy/mm/dd 或 yyyy.mm.dd
            for y, m, d in re.findall(r"(\d{4})[/\.](\d{1,2})[/\.](\d{1,2})", title):
                try: parsed.append(datetime.date(int(y), int(m), int(d)))
                except ValueError: pass
            # 短日期 mm.dd 或 mm/dd（補當年）
            for m, d in re.findall(r"(?<!\d)(\d{1,2})[./](\d{2})(?![\d/.])", title):
                try:
                    dt = datetime.date(year, int(m), int(d))
                    # 如果超過今天很多，可能是去年
                    if dt > today + datetime.timedelta(days=30):
                        dt = datetime.date(year - 1, int(m), int(d))
                    parsed.append(dt)
                except ValueError: pass
            if parsed:
                art_date = max(parsed)
                if art_date < cutoff:
                    continue

            seen.add(href)
            articles.append({"title": title, "url": href})

        # 列表頁若暫時故障(如 daybuy 500 錯誤)，文章抓不到時用已知清單 fallback
        # 這份清單會隨時間過期，daybuy 恢復正常後上面的爬取邏輯會自動取代它
        if not articles:
            fallback = [
                {"title": "COSTCO好市多 本週限時隱藏優惠懶人包 2026 06.22(一)~06.28(日)",
                 "url": "https://www.daybuy.tw/costco/256120/"},
                {"title": "COSTCO好市多 2026/06/23 週二賣場隱藏優惠目擊情報",
                 "url": "https://www.daybuy.tw/costco/256283/"},
                {"title": "HAAGEN DAZS 哈根達斯冰淇淋特展 2026.06.08~2026.07.05",
                 "url": "https://www.daybuy.tw/costco/256402/"},
            ]
            return fallback

        return articles
    except Exception as e:
        print(f"  ⚠️  抓取目擊情報失敗：{e}")
        return []

CATEGORY_RULES = [
    ("🐾 寵物用品", ["貓","狗","寵物","貓糧","狗糧","貓砂","Mon Petit","貓倍麗","愛貓","愛犬","Cat","Dog","Pet","Litter"]),
    ("🍱 食品飲料", ["咖啡","茶","飲料","果汁","零食","餅乾","糖果","巧克力","冰淇淋","哈根達斯","HAAGEN","Dazs","堅果","麵包","蛋糕","米","麵","泡麵","醬","油","鹽","糖","牛奶","優格","起司","雞蛋","肉","魚","海鮮","蔬菜","水果","冷凍","罐頭","即食","披薩","烘焙","食品","料理","湯","粥","燕麥","穀物","蜂蜜","果醬","汽水","氣泡水","卡迪那","野村","椰子汁","乾酪","豆腐","蛋捲","果乾","洋芋片","果凍","奶酪","拿鐵","威化","乳酸菌","高麗蔘","Barista","Coffee","Tea","Snack","Food","A&W","KOH","Tree Top","Laughing Cow","啤酒","麒麟","一番搾","Kirin","拉麵","炸物","RODEO", "卜蜂", "棒腿", "雞腿", "雞胸", "豬排"]),
    ("🧴 保健美妝", ["維他命","魚油","保健","益生菌","葉黃素","膠原蛋白","乳清蛋白","營養","保養","面膜","乳液","精華","洗面","防曬","沐浴乳","洗髮","護髮","牙膏","牙刷","護齦","電動牙刷","音波","美妝","香水","刮鬍","除毛","蔘","威德","補給","Blackmores","Webber","Vitamin","Omega","Fish Oil","Protein","Probiotic","Collagen","sum37","su:m","漱口水","LISTERINE","李施德霖","牙周","潔牙","舒酸定","PRONAMEL","口腔","Sonicare", "衛生棉", "護墊", "衛生褲", "棉條"]),
    ("📺 家電 3C",  ["電視","冰箱","洗衣機","冷氣","空調","除濕","空氣清淨","吸塵器","掃地機","烤箱","微波爐","電鍋","咖啡機","果汁機","電磁爐","電熱水瓶","手機","平板","筆電","電腦","耳機","喇叭","相機","印表機","路由器","充電","電池","吹風機","升降桌","Samsung","Panasonic","LG","Sony","Philips","Honeywell","Dyson","Roomba","Tescom","Flexispot","iPhone","iPad","Apple","Daikin","大金","國際牌","象印","Zojirushi","Oster","Breville","Nespresso","Duracell","金頂","TV","Washer","Fridge","Purifier","Vacuum"]),
    ("🏠 生活用品", ["衛生紙","紙巾","廚房紙","濕紙巾","垃圾袋","保鮮膜","清潔劑","洗碗","洗衣精","柔軟精","除菌","消毒","收納","整理箱","燈泡","蠟燈","濾水","廚具","鍋具","餐具","保溫瓶","保溫杯","水壺","小蘇打","除臭","滅蟑","花灑","保鮮盒","折疊椅","Kirkland","科克蘭","ARM","HAMMER","Neoflam","Stakmore","Tissue","Paper","Detergent","Cleaner"]),
    ("👕 服飾寢具", ["衣服","褲子","上衣","外套","羽絨","襪子","內衣","運動服","泳衣","鞋","包包","帽子","棉被","枕頭","床墊","床單","毛毯","毛巾","浴巾","寢具","Polo衫","Jacket","Shirt","Pants","Shoes","Bedding","Pillow","Blanket","Towel","Timberland","Advent","Well Worn"]),
    ("🧸 玩具育兒", ["玩具","積木","嬰兒","尿布","拉拉褲","紙尿褲","奶粉","奶瓶","推車","兒童","童裝","桌遊","拼圖","幫寶適","好奇","Toy","Baby","Diaper","Kids","LEGO","Pampers","Huggies"]),
    ("🏋️ 運動戶外", ["運動","健身","瑜珈","自行車","登山","露營","帳篷","球","球拍","游泳","跑步","舉重","按摩","Coleman","Sport","Fitness","Outdoor","Camping","Gym"]),
]
OTHER_CATEGORY = "📦 其他"
ALL_CATS = [r[0] for r in CATEGORY_RULES] + [OTHER_CATEGORY]

LIMITED_TIME_KEYWORDS = ["優惠週","限時","特展","期間限定","只到","限量","快閃"]


def parse_period_end(period: str):
    """解析優惠期間的結束日，回傳 datetime.date 或 None。
    年份採「離今天最近」的解讀（去年/今年/明年三個候選取最近），
    修正舊邏輯 end_month >= 當月 → 今年、否則明年 的錯誤：
    7 月時看到 06/30 會被誤判成明年 6 月，導致過期商品顯示「剩 300+ 天」。"""
    import re as _re, datetime as _dt
    if not period:
        return None
    # daybuy 手動確認資料用點號（2026.12.07~2026.12.20），先轉成斜線格式再解析；
    # 舊邏輯解析不到結束日，已過期的卡片會一直留在網站上（2026-12-21 麒麟冰結氣泡芒果）
    period = _re.sub(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", r"\1/\2/\3", period)
    tail = period.replace("~", "-").split("-")[-1].strip()
    m = _re.search(r"(?:(\d{4})/)?(\d{1,2})/(\d{1,2})(?:\(.*?\))?\s*$", tail)
    if not m:
        return None
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    today = _dt.date.today()
    if y:  # 期間本身帶年份，直接用
        try:
            return _dt.date(int(y), mo, d)
        except ValueError:
            return None
    candidates = []
    for yy in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(_dt.date(yy, mo, d))
        except ValueError:
            pass
    return min(candidates, key=lambda dd: abs((dd - today).days)) if candidates else None


def sighting_deal_is_fresh(d: dict, fetched, today=None) -> bool:
    """現場目擊（價牌照片）是否還有效。舊邏輯只看「抓取時間」，不看照片本身多舊，
    結果 91 天前（2026-09）、42 天前的價牌被當成現場價掛在網站上。
    規則：有期限 → 期限(含當天)未過才有效；沒期限 → 照片日期(檔名 YYMMDD)距抓取日 <= 14 天；
    都判斷不出來才保留（不因資料缺漏誤砍）。"""
    import re as _re, datetime as _dt
    today = today or _dt.date.today()
    fetched = fetched if isinstance(fetched, _dt.date) else today
    lim = (d.get("期限") or "").strip()
    m = _re.match(r"^(?:(\d{4})/)?(\d{1,2})/(\d{1,2})$", lim)
    if m:
        y, mo, dd = m.group(1), int(m.group(2)), int(m.group(3))
        cands = []
        for yy in ([int(y)] if y else [fetched.year - 1, fetched.year, fetched.year + 1]):
            try:
                cands.append(_dt.date(yy, mo, dd))
            except ValueError:
                pass
        if cands:
            end = min(cands, key=lambda x: abs((x - fetched).days))
            return end >= today
    mp = _re.search(r"_(\d{6})_", d.get("照片URL", "") or "")
    if mp:
        try:
            pd = _dt.datetime.strptime(mp.group(1), "%y%m%d").date()
            return (fetched - pd).days <= 14
        except ValueError:
            pass
    return True


def needs_price_check(p: dict) -> bool:
    """非官網來源（daybuy/PTT）、沒有折扣金額可核對，且售價不到原價 45%：
    常見成因是把「每罐單價」「單件價」當成整組售價（麒麟 $33、GUM $90）。標「價格待確認」，不猜、不改價。"""
    if p.get("資料來源") not in ("daybuy", "ptt", ""):
        return False
    o, s_, d = p.get("原價"), p.get("折扣後售價"), p.get("折扣金額")
    return bool(o and s_ and not d and s_ < o * 0.45)


def classify_product(name: str) -> str:
    for cat_name, keywords in CATEGORY_RULES:
        for kw in keywords:
            if kw.lower() in name.lower():
                return cat_name
    return OTHER_CATEGORY


def normalize_deal_category(product: Dict) -> Dict:
    deal_cat = product.get("分類", "")
    if "限時" in deal_cat:
        return product
    combined = " ".join([
        deal_cat,
        product.get("ptt_標題", "") or "",
        product.get("優惠期間", "") or "",
        product.get("商品名稱", "") or "",
    ])
    for kw in LIMITED_TIME_KEYWORDS:
        if kw in combined:
            product["分類"] = "限時優惠"
            return product
    return product


def generate_html(products: List[Dict], output_path: str) -> str:
    # 讀取 DB 分類覆蓋
    try:
        from database import get_all_category_overrides
        db_overrides = get_all_category_overrides()
    except Exception:
        db_overrides = {}

    # 讀取密碼 hash
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_pw = "costco2024"
    try:
        with open(os.path.join(base_dir, ".env")) as f:
            for line in f:
                line = line.strip()
                if line.startswith("EDITOR_PASSWORD="):
                    env_pw = line.split("=", 1)[1].strip()
                    break
    except Exception:
        pass
    # PBKDF2-SHA256 + 固定鹽 + 高迭代次數（取代單純一次性 SHA-256）
    # 這是純前端網站沒有後端，驗證用的雜湊值本來就一定要讓瀏覽器抓得到、必然公開可見，
    # 加鹽+高迭代次數只是拉高離線暴力破解成本，不是讓它「不公開」——那需要後端才做得到。
    pw_salt_hex = "160e22445bb088a176ac6a27e51a6254"
    pw_iterations = 210000
    pw_hash = hashlib.pbkdf2_hmac(
        "sha256", env_pw.encode(), bytes.fromhex(pw_salt_hex), pw_iterations
    ).hex()

    today      = datetime.datetime.now()
    date_str   = today.strftime("%Y/%m/%d")
    week_range = _get_week_range()

    # 🏪 現場特價目擊 → 併入主列表（限時優惠格式，加小標籤）
    try:
        _pp = os.path.join(base_dir, "data", "sighting_photos.json")
        if os.path.exists(_pp):
            with open(_pp, encoding="utf-8") as _pf:
                _payload = json.load(_pf)
            _fetched = _payload.get("fetched_at", "")
            _fresh = True
            _fetched_date = None
            try:
                _fetched_dt = datetime.datetime.fromisoformat(_fetched)
                _fetched_date = _fetched_dt.date()
                _fresh = (datetime.datetime.now() - _fetched_dt).days <= 8
            except Exception:
                pass
            _deals = [d for d in _payload.get("deals", [])
                      if _fresh and d.get("商品編號") and not d.get("照片錯位")
                      and (d.get("特價") or d.get("折扣"))
                      and sighting_deal_is_fresh(d, _fetched_date)]
            # 官網商品圖（master 有就用，沒有就用價牌照）
            import sqlite3 as _sq
            _mc = _sq.connect(os.path.join(base_dir, "data", "costco_history.db"), timeout=30)
            _mimg = dict(_mc.execute(
                "SELECT 商品編號, 圖片URL FROM products_master WHERE 圖片URL != ''").fetchall())
            _mc.close()
            _main_by_code = {p.get("商品編號"): p for p in products if p.get("商品編號")}
            _added = _tagged = 0
            for d in _deals:
                _dc = d["商品編號"]
                if _dc in _main_by_code:
                    # 兩邊都有優惠：價差時在主卡加現場價提示
                    _mp = _main_by_code[_dc].get("折扣後售價")
                    _sp = d.get("特價")
                    if _sp and _mp and int(_sp) != int(_mp):
                        _main_by_code[_dc]["_現場價標"] = f"🏪 現場 ${int(_sp):,}"
                        _tagged += 1
                    continue
                _orig = sighting_original_price(d)
                _pct = round(d["折扣"] / _orig * 100, 1) if d.get("折扣") and _orig else None
                products.append({
                    "商品名稱": d.get("商品名稱", ""),
                    "商品編號": _dc,
                    "原價": _orig,
                    "折扣金額": d.get("折扣"),
                    "折扣幅度": _pct,
                    "折扣後售價": d.get("特價"),
                    "優惠期間": f"~{d['期限']}" if d.get("期限") else "",
                    "分類": "限時優惠",
                    "實體賣場": True,
                    "限定門市": "",
                    "圖片URL": _mimg.get(_dc) or d.get("照片URL", ""),
                    "商品連結": f"https://www.costco.com.tw/p/{_dc}",
                    "討論連結": d.get("文章連結", ""),
                    "資料來源": "photo_sighting",
                    "_現場目擊": True,
                })
                _added += 1
            if _added or _tagged:
                print(f"  🏪 現場目擊併入主列表：新增 {_added} 張卡、標記價差 {_tagged} 張")
    except Exception as _pe:
        print(f"  ⚠️  現場目擊併入失敗（略過）：{_pe}")

    # 套用分類和限時歸類
    for p in products:
        normalize_deal_category(p)
        p["細分類"] = classify_product(p.get("商品名稱", ""))

    # 移除優惠已結束的商品（結束日在今天之前），統計與卡片才會一致
    _today = datetime.date.today()
    _before = len(products)
    products = [p for p in products
                if not (parse_period_end(p.get("優惠期間", "")) or _today) < _today]
    if _before - len(products):
        print(f"⏰ 已過濾過期優惠：{_before - len(products)} 筆")

    # DB 覆蓋：用商品連結的 card_id 對應
    link_overrides: Dict[str, str] = {}
    for card_id, cat in db_overrides.items():
        link_overrides[card_id] = cat

    # 分組
    categories: Dict[str, List] = {}
    for p in products:
        categories.setdefault(p["細分類"], []).append(p)
    for cat in categories:
        categories[cat].sort(key=lambda x: x.get("折扣金額") or 0, reverse=True)

    ordered_cats = [r[0] for r in CATEGORY_RULES if r[0] in categories]
    if OTHER_CATEGORY in categories:
        ordered_cats.append(OTHER_CATEGORY)

    total       = len(products)
    hotbuys_cnt = sum(1 for p in products if "限時" in p.get("分類",""))
    # 抓取最新目擊情報（隱藏優惠區塊用）
    sighting_articles = fetch_sighting_articles(days=7)
    coupon_cnt  = sum(1 for p in products if "精選" in p.get("分類","") and "限時" not in p.get("分類",""))
    both_cnt    = sum(1 for p in products if "限時" in p.get("分類","") and "精選" in p.get("分類",""))
    all_cats_js = _safe_json_for_script(ALL_CATS)
    db_overrides_js = _safe_json_for_script(db_overrides)

    # 產生卡片
    all_cards_html = ""
    for cat in ordered_cats:
        for p in categories[cat]:
            name      = p.get("商品名稱", "")
            orig      = p.get("原價")
            amt       = p.get("折扣金額")
            sale      = p.get("折扣後售價")
            pct       = p.get("折扣幅度", "")
            period    = p.get("優惠期間", "").strip()
            img       = p.get("圖片URL", "")
            link      = p.get("商品連結", "#")
            deal_cat  = p.get("分類", "")
            disc_url  = p.get("討論連結", "")
            days      = p.get("距上次折扣天數")
            price_chg = p.get("價格變化", "")
            cat_id    = re.sub(r"[^\w]", "_", p["細分類"])
            # card_id 優先用商品編號（穩定不變），沒有編號才用連結片段當備援
            _code = p.get("商品編號", "")
            if _code:
                card_id = "p_" + _code
            else:
                card_id = "c_" + re.sub(r"[^\w]", "_", link[-35:])

            # 套用 DB 覆蓋分類
            actual_cat_id = link_overrides.get(card_id, cat_id)

            if "限時" in deal_cat and "精選" in deal_cat: deal_val = "both"
            elif "限時" in deal_cat:  deal_val = "hotbuys"
            elif "精選" in deal_cat:  deal_val = "coupon"
            else:                     deal_val = "other"

            # 優惠類型小標籤
            if deal_val == "hotbuys":
                deal_badge_html = '<span class="deal-type-badge badge-hot">⏰ 限時優惠</span>'
            elif deal_val == "coupon":
                deal_badge_html = '<span class="deal-type-badge badge-coup">🏷️ 精選優惠</span>'
            elif deal_val == "both":
                deal_badge_html = '<span class="deal-type-badge badge-hot">⏰ 限時優惠</span>'
            else:
                deal_badge_html = ''

            # 資料來源標籤（動態判斷，反映折扣資料時效性，不寫死 DB）
            disc_url = p.get("討論連結", "") or ""
            data_src = p.get("資料來源", "") or ""
            is_hidden = data_src == "hidden_sighting" or ("daybuy.tw" in disc_url and p.get("實體賣場"))
            if is_hidden:
                deal_badge_html += '<span class="deal-type-badge badge-hidden" title="人工confirm的賣場隱藏優惠，折扣可能隨時異動">🏪 賣場隱藏</span>'
            elif "daybuy.tw" in disc_url and not p.get("分類","") in ("限時優惠","精選優惠"):
                deal_badge_html += '<span class="deal-type-badge badge-daybuy" title="daybuy情報來源，建議以官網現場為準">📰 daybuy</span>'

            orig_str = f"${orig:,}" if orig else ""
            sale_str = f"${sale:,}" if sale else ""
            amt_str  = f"省 ${amt:,}" if amt else ""

            img_html    = f'<img src="{_esc_url(img)}" alt="{_esc(name)}" loading="lazy" onerror="this.style.display=\'none\'">' if img else '<div class="no-img">📦</div>'
            badge_html  = f'<div class="badge">-{pct}</div>' if pct else ""
            # 限定門市標籤
            location = p.get("限定門市", "")
            location_html = f'<span class="location-badge">📍 {_esc(location)}限定</span>' if location else ""

            # 優惠期間標籤：有日期就顯示日期，沒有則依分類顯示標籤
            # 解析結束日，計算倒數
            countdown_html = ""
            _end_date = parse_period_end(period)
            if _end_date:
                import datetime as _dt
                days_left = (_end_date - _dt.date.today()).days
                if deal_val in ("hotbuys", "both") and days_left >= 0:
                    if days_left == 0:
                        countdown_html = '<span class="countdown urgent">⏰ 今天到期！</span>'
                    elif days_left <= 3:
                        countdown_html = f'<span class="countdown urgent">⏰ 倒數 {days_left} 天</span>'
                    else:
                        countdown_html = f'<span class="countdown">⏰ 剩 {days_left} 天</span>'

            # 賣場隱藏優惠：顯示「最後確認日」暫時性標籤（折扣可能已變動，提醒使用者）
            confirm_date_html = ""
            if is_hidden:
                cdate = p.get("crawl_date", "")
                if cdate and len(cdate) == 8:
                    cdate_fmt = f"{cdate[4:6]}/{cdate[6:8]}"
                    confirm_date_html = f'<span class="confirm-date-hint" title="此折扣為人工confirm的暫時性資料，僅代表{cdate_fmt}當時確認狀態，可能已變動">🕐 {cdate_fmt}確認</span>'

            if period:
                # daybuy 來源的期間可能是從文章頁面推測的，加上標記
                period_src = p.get("期間來源", "")
                if period_src in ("daybuy_article", "daybuy_tg") and deal_val not in ("hotbuys",):
                    period_html = f'<p class="deal-period">📅 {_esc(period)} <span class="period-hint">（daybuy）</span>{confirm_date_html}</p>'
                else:
                    period_html = f'<p class="deal-period">📅 {_esc(period)}{confirm_date_html}</p>'
            elif "把握" in deal_cat:
                period_html = '<p class="deal-period">🔥 把握優惠（數量有限）</p>'
            else:
                period_html = ""

            src_icon = ""
            daybuy_link_html = ""
            disc_url = p.get("討論連結", "") or p.get("商品連結_官網", "")

            # 判斷是否有 daybuy 連結
            orig_link = p.get("商品連結", "")
            has_daybuy = "daybuy.tw" in orig_link or ("daybuy.tw" in disc_url)

            code = p.get("商品編號", "")

            if has_daybuy:
                daybuy_url = orig_link if "daybuy.tw" in orig_link else disc_url
                # 官網連結
                official_url = p.get("官網連結", "") or (f"https://www.costco.com.tw/p/{code}" if code else "")
                # 如果主連結是官網，官網連結就是主連結本身
                if not official_url and "costco.com.tw" in orig_link:
                    official_url = orig_link
                src_icon = f'<a class="src-icon" href="{_esc_url(daybuy_url)}" target="_blank" onclick="event.stopPropagation()" title="daybuy 情報">📰</a>'
                if official_url and official_url != daybuy_url:
                    daybuy_link_html = (
                        f'<a class="daybuy-link official-link" href="{_esc_url(official_url)}" target="_blank" onclick="event.stopPropagation()">🛒 好市多官網</a>'
                        f'<a class="daybuy-link" href="{_esc_url(daybuy_url)}" target="_blank" onclick="event.stopPropagation()">📰 daybuy 情報頁</a>'
                    )
                else:
                    daybuy_link_html = f'<a class="daybuy-link" href="{_esc_url(daybuy_url)}" target="_blank" onclick="event.stopPropagation()">📰 daybuy 情報頁</a>'
            elif disc_url and "daybuy.tw" in disc_url:
                # 主連結是官網但有 daybuy 討論連結
                official_url = orig_link if "costco.com.tw" in orig_link else (f"https://www.costco.com.tw/p/{code}" if code else "")
                src_icon = f'<a class="src-icon" href="{_esc_url(disc_url)}" target="_blank" onclick="event.stopPropagation()" title="daybuy 情報">📰</a>'
                if official_url:
                    daybuy_link_html = (
                        f'<a class="daybuy-link official-link" href="{_esc_url(official_url)}" target="_blank" onclick="event.stopPropagation()">🛒 好市多官網</a>'
                        f'<a class="daybuy-link" href="{_esc_url(disc_url)}" target="_blank" onclick="event.stopPropagation()">📰 daybuy 情報頁</a>'
                    )
                else:
                    daybuy_link_html = f'<a class="daybuy-link" href="{_esc_url(disc_url)}" target="_blank" onclick="event.stopPropagation()">📰 daybuy 情報頁</a>'
            elif p.get("實體賣場"):
                src_icon = '<span class="src-icon" title="線上售價與賣場相同">🏪</span>'

            history_html = ""
            if days is not None:
                history_html = f'<p class="history">🕐 距上次折扣 {days} 天</p>'
            elif price_chg == "首次出現":
                history_html = '<p class="history">🆕 首次出現</p>'

            name_esc = _esc_js(name)
            link_esc = _esc_js(link)

            sighting_tag_html = ""
            if p.get("_現場目擊"):
                sighting_tag_html = '<span class="sighting-live-tag" title="價格來自賣場價牌照片（點💬看原文照片）">🏪 現場特價目擊</span>'
            elif p.get("_現場價標"):
                sighting_tag_html = f'<span class="sighting-live-tag" title="賣場現場另有不同優惠價，點💬看價牌照片">{p["_現場價標"]}</span>'
            if needs_price_check(p):
                sighting_tag_html += '<span class="sighting-live-tag" style="background:#fee2e2;color:#991b1b" title="來源價格未經官網驗證，售價可能是單件價或單位價">⚠️ 價格待確認</span>'
            all_cards_html += f'''<div class="card" id="{card_id}" data-cat="{actual_cat_id}" data-deal="{deal_val}">
  <a href="{_esc_url(link)}" target="_blank" rel="noopener" class="card-link">
    <div class="card-img">{img_html}{badge_html}{src_icon}</div>
    <div class="card-body">
      <p class="card-name">{_esc(name)}</p>
      {deal_badge_html}{countdown_html}{sighting_tag_html}
      {location_html}
      {period_html}
      <div class="card-price">
        <span class="orig">{orig_str}</span>{"<span class='arrow'>→</span>" if orig_str else ""}
        <span class="sale">{sale_str}</span>
      </div>
      <p class="card-save">{amt_str}</p>
      {history_html}
    </div>
  </a>
  <button class="change-cat-btn" onclick="openCatModal('{card_id}','{actual_cat_id}','{name_esc}','{link_esc}')" title="修改分類（需登入）">✏️</button>
  {daybuy_link_html}
</div>
'''

    # Header 篩選
    both_btn = f'<button class="hf-btn hf-both" onclick="dealFilter(\'both\',this)">🔥 兩者皆有 <span>{both_cnt}</span></button>' if both_cnt else ""
    # 隱藏優惠區塊 HTML
    if sighting_articles:
        sighting_cards = ""
        for art in sighting_articles:
            title = art['title']
            url = art['url']
            # 判斷類型 emoji
            if "懶人包" in title:
                icon = "📋"
            elif "隱藏" in title:
                icon = "🕵️"
            elif "穿搭" in title:
                icon = "👗"
            elif "新商品" in title or "週報" in title:
                icon = "🆕"
            elif "試吃" in title:
                icon = "🍽️"
            else:
                icon = "🏪"
            sighting_cards += f'''<a class="sighting-card" href="{_esc_url(url)}" target="_blank" rel="noopener">
  <span class="sighting-icon">{icon}</span>
  <span class="sighting-title">{_esc(title)}</span>
  <span class="sighting-arrow">→</span>
</a>
'''
        sighting_section = f'''<div class="sighting-section" id="sightingSection">
  <div class="sighting-header">🕵️ 賣場隱藏優惠情報 <span class="sighting-sub">（資料來源：daybuy，點擊查看圖片）</span></div>
  {sighting_cards}
</div>'''
    else:
        sighting_section = ""

    photo_section = ""  # 已整合進主列表限時優惠

    header_filters = f'''<div class="header-filters">
  <button class="hf-btn hf-all active" onclick="dealFilter(\'all\',this)">全部 <span>{total}</span></button>
  <button class="hf-btn hf-hot" onclick="dealFilter(\'hotbuys\',this)">⏰ 限時優惠 <span>{hotbuys_cnt}</span></button>
  <button class="hf-btn hf-coup" onclick="dealFilter(\'coupon\',this)">🏷️ 精選優惠 <span>{coupon_cnt}</span></button>
  {both_btn}
</div>'''

    # Tabs
    tabs_html = '<button class="tab active" data-catid="all" onclick="catFilter(\'all\',this)">🏠 全部 <span class="tab-count">' + str(total) + '</span></button>\n'
    for cat in ordered_cats:
        cid = re.sub(r"[^\w]", "_", cat)
        tabs_html += f'<button class="tab" data-catid="{cid}" onclick="catFilter(\'{cid}\',this)">{cat} <span class="tab-count">{len(categories[cat])}</span></button>\n'

    # Modal 選項
    modal_options = "\n".join(
        f'<button class="modal-cat-btn" data-cat="{re.sub(chr(92) + "W", "_", c)}" onclick="selectCat(\'{re.sub(chr(92) + "W", "_", c)}\')">{c}</button>'
        for c in ALL_CATS
    )

    build_time = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>好市多折扣週報 {date_str}</title>
<style>
*,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
:root{{--red:#E3001B;--orange:#d97706;--bg:#f4f4f4;--text:#1a1a1a;--sub:#666;--border:#e0e0e0;--radius:12px;--shadow:0 2px 12px rgba(0,0,0,.08)}}
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang TC","Noto Sans TC",sans-serif;background:var(--bg);color:var(--text)}}
header{{background:var(--red);color:#fff;padding:14px 16px 0;position:sticky;top:0;z-index:100;box-shadow:0 2px 8px rgba(0,0,0,.2)}}
.header-row{{display:flex;align-items:center;gap:8px;flex-wrap:wrap}}
header h1{{font-size:1.1rem;font-weight:700}}
header .meta{{font-size:.72rem;opacity:.85}}
header .total{{background:rgba(255,255,255,.2);border-radius:20px;padding:2px 10px;font-size:.72rem;font-weight:600;margin-left:auto}}
.login-wrap{{position:relative;margin-left:8px}}
.login-btn{{background:rgba(255,255,255,.15);border:1px solid rgba(255,255,255,.4);color:#fff;border-radius:20px;padding:3px 10px;font-size:.7rem;cursor:pointer}}
.login-btn.logged-in{{background:rgba(255,255,255,.3)}}
.editor-menu{{position:absolute;top:calc(100% + 6px);right:0;background:#fff;border-radius:10px;box-shadow:0 4px 20px rgba(0,0,0,.15);overflow:hidden;min-width:130px;display:none;z-index:300}}
.editor-menu button{{display:block;width:100%;padding:10px 16px;border:none;background:none;font-size:.82rem;cursor:pointer;text-align:left}}
.editor-menu button:hover{{background:#f5f5f5}}
.editor-menu .logout-btn{{color:#dc2626;border-top:1px solid #eee}}
.header-filters{{display:flex;gap:6px;margin-top:10px;overflow-x:auto;padding-bottom:10px;scrollbar-width:none}}
.header-filters::-webkit-scrollbar{{display:none}}
.hf-btn{{flex-shrink:0;border:none;border-radius:20px;padding:5px 13px;font-size:.75rem;font-weight:700;cursor:pointer;white-space:nowrap}}
.sighting-section{{display:none;padding:12px 12px 4px;border-bottom:1px solid var(--color-border-tertiary)}}
.sighting-section.visible{{display:block}}
.sighting-header{{font-size:.78rem;font-weight:700;color:var(--color-text-secondary);margin-bottom:8px}}
.sighting-sub{{font-weight:400;font-size:.72rem;opacity:.75}}
.sighting-card{{display:flex;align-items:center;gap:8px;padding:8px 10px;margin-bottom:6px;background:var(--color-background-secondary);border-radius:8px;text-decoration:none;color:var(--color-text-primary);border:1px solid var(--color-border-tertiary);transition:.15s}}
.sighting-card:hover{{background:var(--color-background-tertiary);border-color:var(--color-border-secondary)}}
.sighting-icon{{font-size:1.1rem;flex-shrink:0}}
.sighting-title{{flex:1;font-size:.78rem;line-height:1.3}}
.sighting-arrow{{color:var(--color-text-secondary);font-size:.8rem;flex-shrink:0}}
.hf-btn span{{background:rgba(0,0,0,.15);border-radius:20px;padding:1px 7px;margin-left:4px;font-size:.68rem}}
.hf-all{{background:rgba(255,255,255,.2);color:#fff}}.hf-all.active{{background:#fff;color:var(--red)}}
.hf-hot{{background:rgba(255,200,0,.3);color:#fff}}.hf-hot.active{{background:#fef9c3;color:#854d0e}}
.hf-coup{{background:rgba(99,102,241,.3);color:#fff}}.hf-coup.active{{background:#e0e7ff;color:#4338ca}}
.hf-both{{background:rgba(239,68,68,.3);color:#fff}}.hf-both.active{{background:#fee2e2;color:#b91c1c}}
.tabs-wrap{{background:#fff;border-bottom:2px solid var(--border);overflow-x:auto;white-space:nowrap;scrollbar-width:thin;-webkit-overflow-scrolling:touch;padding:0 4px;position:sticky;top:var(--header-h,0px);z-index:90;box-shadow:0 2px 4px rgba(0,0,0,.06)}}
.tab{{display:inline-block;padding:10px 12px;font-size:.78rem;font-weight:600;color:var(--sub);border:none;background:none;border-bottom:3px solid transparent;cursor:pointer;white-space:nowrap}}
.tab:hover,.tab.active{{color:var(--red);border-bottom-color:var(--red)}}
.tab-count{{background:var(--border);border-radius:20px;padding:1px 5px;font-size:.65rem;margin-left:2px}}.tab.active .tab-count{{background:var(--red);color:#fff}}
.search-wrap{{padding:10px 16px;background:#fff;border-bottom:1px solid var(--border)}}
.search-wrap input{{width:100%;padding:8px 14px;border:1.5px solid var(--border);border-radius:24px;font-size:.88rem;outline:none}}
.search-wrap input:focus{{border-color:var(--red)}}
main{{padding:12px;max-width:960px;margin:0 auto}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(155px,1fr));gap:10px}}
.empty{{text-align:center;padding:48px 16px;color:var(--sub);font-size:.9rem;display:none}}
.card{{background:#fff;border-radius:var(--radius);box-shadow:var(--shadow);overflow:hidden;display:flex;flex-direction:column;border:1px solid var(--border);position:relative}}
.card:hover{{transform:translateY(-3px);box-shadow:0 6px 20px rgba(0,0,0,.12)}}
.card-link{{text-decoration:none;color:var(--text);display:flex;flex-direction:column;flex:1}}
.card-img{{position:relative;width:100%;aspect-ratio:1;background:#f9f9f9;overflow:hidden}}
.card-img img{{width:100%;height:100%;object-fit:contain;padding:8px}}
.no-img{{display:flex;align-items:center;justify-content:center;height:100%;font-size:2.5rem;opacity:.25}}
.badge{{position:absolute;top:6px;right:6px;background:var(--red);color:#fff;font-size:.66rem;font-weight:700;padding:2px 7px;border-radius:20px}}
.src-icon{{position:absolute;bottom:5px;left:6px;font-size:.85rem;text-decoration:none;opacity:.8}}
.deal-period{{font-size:.68rem;font-weight:600;color:#9a3412;background:#fff7ed;border-radius:4px;padding:2px 7px;margin-top:2px;margin-bottom:2px;display:inline-block}}
.card-body{{padding:9px;flex:1;display:flex;flex-direction:column;gap:3px}}
.card-name{{font-size:.8rem;font-weight:600;line-height:1.4;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}}
.card-price{{display:flex;align-items:center;gap:4px;flex-wrap:wrap;margin-top:auto;padding-top:5px}}
.orig{{font-size:.72rem;color:var(--sub);text-decoration:line-through}}
.arrow{{font-size:.65rem;color:var(--sub)}}
.sale{{font-size:.92rem;font-weight:700;color:var(--red)}}
.card-save{{font-size:.72rem;color:var(--orange);font-weight:600}}
.history{{font-size:.65rem;color:var(--sub);margin-top:2px}}
.cat-badge{{display:inline-block;font-size:.6rem;background:#e0f2fe;color:#0369a1;padding:1px 6px;border-radius:10px;margin-top:2px}}
.location-badge{{display:inline-block;font-size:.62rem;font-weight:700;color:#fff;background:#dc2626;padding:1px 7px;border-radius:10px;margin-top:2px}}
.deal-type-badge{{display:inline-block;font-size:.6rem;font-weight:600;padding:1px 6px;border-radius:8px;margin-top:2px}}
.countdown{{display:inline-block;font-size:.6rem;font-weight:700;padding:1px 6px;border-radius:8px;margin-top:2px;margin-left:3px;background:#fef9c3;color:#854d0e}}
.badge-hidden{{background:#fce7f3;color:#9d174d}}
.badge-daybuy{{background:#e0f2fe;color:#075985}}
.countdown.urgent{{background:#fee2e2;color:#991b1b;animation:pulse 1.5s infinite}}
@keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.6}}}}
.badge-hot{{background:#fef3c7;color:#92400e}}
.badge-coup{{background:#ede9fe;color:#5b21b6}}
.change-cat-btn{{position:absolute;bottom:6px;right:6px;border:none;background:transparent;font-size:.75rem;cursor:pointer;opacity:0;pointer-events:none;padding:2px;transition:opacity .2s}}
.daybuy-link{{display:block;font-size:.65rem;color:#0369a1;text-align:center;padding:4px 8px;border-top:1px solid var(--border);background:#f0f9ff;text-decoration:none}}
.daybuy-link:hover{{background:#dbeafe}}
.official-link{{background:#f0fdf4;color:#166534}}
.official-link:hover{{background:#dcfce7}}
.period-hint{{font-size:.6rem;color:#92400e;opacity:.75}}
.confirm-date-hint{{font-size:.6rem;color:#9d174d;opacity:.85;margin-left:4px;background:#fce7f3;padding:1px 5px;border-radius:8px}}
.sighting-live-tag{{display:inline-block;font-size:.62rem;color:#92400e;background:#fef3c7;border:1px solid #fde68a;padding:1px 6px;border-radius:8px;font-weight:600;margin:2px 0}}
.photo-deals{{margin:14px 10px;border:1px solid #e5e7eb;border-radius:12px;background:#fff;overflow:hidden}}
.photo-deals summary{{cursor:pointer;padding:12px 14px;font-weight:700;font-size:.95rem;list-style:none;display:flex;align-items:center;gap:8px;flex-wrap:wrap}}
.photo-deals summary::-webkit-details-marker{{display:none}}
.photo-deals summary::after{{content:"▾";margin-left:auto;transition:transform .2s}}
.photo-deals[open] summary::after{{transform:rotate(180deg)}}
.photo-deals-count{{background:#dc2626;color:#fff;font-size:.7rem;padding:2px 8px;border-radius:10px}}
.photo-deals-sub{{font-size:.68rem;color:#6b7280;font-weight:400}}
.photo-deals-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;padding:0 12px 14px}}
.photo-card{{border:1px solid #f1f5f9;border-radius:10px;overflow:hidden;background:#fafafa}}
.photo-card img{{width:100%;height:110px;object-fit:cover;display:block}}
.photo-card-name{{font-size:.72rem;padding:6px 8px 2px;line-height:1.3;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}}
.photo-card-code{{color:#9ca3af;font-size:.65rem}}
.photo-card-link{{display:block;font-size:.68rem;color:#2563eb;padding:2px 8px 8px;text-decoration:none}}
.photo-card-price{{padding:5px 8px 0;font-size:.85rem;color:#dc2626;font-weight:700}}
.pc-disc{{background:#dc2626;color:#fff;font-size:.65rem;padding:1px 6px;border-radius:8px;font-weight:600;margin-left:2px}}
.pc-exp{{color:#6b7280;font-size:.65rem;font-weight:400;margin-left:2px}}
.pc-store{{display:inline-block;background:#f0fdf4;color:#166534;border:1px solid #bbf7d0;font-size:.62rem;padding:1px 6px;border-radius:8px;font-weight:600;margin-top:2px}}
body.editor-mode .change-cat-btn{{opacity:.35;pointer-events:auto}}
body.editor-mode .change-cat-btn:hover{{opacity:1}}
.modal-overlay{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:200;align-items:flex-end;justify-content:center}}
.modal-overlay.open{{display:flex}}
.modal{{background:#fff;border-radius:20px 20px 0 0;width:100%;max-width:480px;padding:20px;max-height:80vh;overflow-y:auto}}
.modal-box{{background:var(--color-background-primary);border-radius:12px;width:90%;max-width:360px;padding:20px;margin:auto}}
.modal-title{{font-size:.95rem;font-weight:700;margin-bottom:4px}}
.modal-subtitle{{font-size:.75rem;color:var(--sub);margin-bottom:16px}}
.modal-cats{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:16px}}
.modal-cat-btn{{border:2px solid var(--border);background:#fff;border-radius:10px;padding:10px 8px;font-size:.82rem;cursor:pointer;text-align:center}}
.modal-cat-btn:hover,.modal-cat-btn.selected{{border-color:var(--red);color:var(--red);background:#fff0f0;font-weight:700}}
.modal-cancel{{width:100%;padding:12px;border:none;background:var(--bg);border-radius:10px;font-size:.9rem;cursor:pointer;font-weight:600;color:var(--sub)}}
.login-modal{{background:#fff;border-radius:20px;width:90%;max-width:320px;padding:24px;margin:auto}}
.login-modal h3{{font-size:1rem;font-weight:700;margin-bottom:16px;text-align:center}}
.login-modal input{{width:100%;padding:10px 14px;border:1.5px solid var(--border);border-radius:10px;font-size:.9rem;outline:none;margin-bottom:12px}}
.login-modal input:focus{{border-color:var(--red)}}
.login-submit{{width:100%;padding:12px;background:var(--red);color:#fff;border:none;border-radius:10px;font-size:.9rem;font-weight:700;cursor:pointer}}
.login-error{{color:#dc2626;font-size:.78rem;text-align:center;margin-top:8px;display:none}}
.login-cancel{{width:100%;padding:10px;border:none;background:var(--bg);border-radius:10px;font-size:.9rem;cursor:pointer;font-weight:600;color:var(--sub);margin-top:8px}}
footer{{text-align:center;padding:20px;font-size:.72rem;color:var(--sub)}}
@media(min-width:600px){{.grid{{grid-template-columns:repeat(auto-fill,minmax(175px,1fr))}}.modal{{border-radius:20px;margin-bottom:20px}}}}
</style>
<script>
  // 版本控制：每次部署時更新，強制瀏覽器重新載入
  const BUILD_TIME = '{build_time}';
  const stored = localStorage.getItem('costco_build');
  if (stored && stored !== BUILD_TIME) {{
    localStorage.setItem('costco_build', BUILD_TIME);
    window.location.reload(true);
  }} else {{
    localStorage.setItem('costco_build', BUILD_TIME);
  }}
</script>
</head>
<body>
<header>
  <div class="header-row">
    <h1>🛒 好市多折扣週報</h1>
    <span class="meta">📅 {date_str}（{week_range}）</span>
    <span class="total">共 {total} 項</span>
    <div class="login-wrap">
      <button class="login-btn" id="loginToggleBtn" onclick="toggleLogin()">🔐 登入</button>
      <div class="editor-menu" id="editorMenu">
        <button onclick="syncNow()">☁️ 同步到雲端</button>
        <button onclick="openSetToken()">🔑 設定 GitHub Token</button>
        <button onclick="openChangePw()">🔒 修改密碼</button>
        <button class="logout-btn" onclick="logout()">🚪 登出</button>
      </div>
    </div>
  </div>
  {header_filters}
</header>

{sighting_section}
{photo_section}

<div class="tabs-wrap">
{tabs_html}</div>

<div class="search-wrap">
  <input type="search" id="searchInput" placeholder="🔍 搜尋商品名稱..." oninput="applyFilter()">
</div>

<main>
  <div class="grid" id="grid">{all_cards_html}</div>
  <div class="empty" id="empty">😢 找不到符合的商品</div>
</main>

<div class="modal-overlay" id="tokenModal" onclick="if(event.target===this)closeTokenModal()">
  <div class="modal-box">
    <h3>🔑 GitHub Token 設定</h3>
    <div id="tokenCurrentStatus" style="font-size:.8rem;padding:8px;border-radius:6px;margin:.5rem 0;background:var(--color-background-secondary)">
      載入中...
    </div>
    <p style="font-size:.75rem;color:var(--color-text-secondary);margin:.25rem 0 .5rem">Token 僅存於本裝置，不會上傳至任何地方。<br>取得方式：github.com/settings/tokens → Generate new token (classic) → 勾選 repo + workflow</p>
    <input type="password" id="ghTokenInput" placeholder="ghp_xxxx 或 github_pat_xxxx" style="width:100%;padding:8px;border:1px solid var(--color-border-tertiary);border-radius:6px;font-size:.82rem;margin:.25rem 0;background:var(--color-background-secondary);color:var(--color-text-primary);box-sizing:border-box">
    <div style="display:flex;gap:8px;margin-top:.5rem">
      <button onclick="testToken()" style="flex:1;padding:8px;background:var(--color-background-tertiary);border:1px solid var(--color-border-secondary);border-radius:6px;cursor:pointer;font-size:.82rem">🧪 測試</button>
      <button onclick="saveToken()" style="flex:1;padding:8px;background:#1d4ed8;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:.82rem">💾 儲存</button>
      <button onclick="clearToken()" style="padding:8px 12px;background:var(--color-background-tertiary);border:1px solid var(--color-border-secondary);border-radius:6px;cursor:pointer;font-size:.82rem">🗑️</button>
    </div>
    <p id="tokenStatus" style="font-size:.75rem;margin-top:.5rem;min-height:1.2em;color:var(--color-text-secondary)"></p>
  </div>
</div>

<footer>🤖 Hermes Agent 自動整理｜資料來源：costco.com.tw｜更新：{today.strftime("%Y-%m-%d %H:%M")}<br>🏪=賣場同售 📰=daybuy情報 ✏️=登入後可修改分類</footer>

<!-- 分類 Modal -->
<div class="modal-overlay" id="catModal" onclick="if(event.target===this)closeModal()">
  <div class="modal">
    <div class="modal-title">修改商品分類</div>
    <div class="modal-subtitle" id="modalProductName"></div>
    <div class="modal-cats">{modal_options}</div>
    <button class="modal-cancel" onclick="closeModal()">取消</button>
  </div>
</div>

<!-- 登入 Modal -->
<div class="modal-overlay" id="loginModal" onclick="if(event.target===this)closeLoginModal()">
  <div class="login-modal">
    <div id="loginView">
      <h3>🔐 編輯者登入</h3>
      <input type="password" id="loginPwInput" placeholder="請輸入密碼" onkeydown="if(event.key==='Enter')doLogin()">
      <button class="login-submit" onclick="doLogin()">登入</button>
      <div class="login-error" id="loginError">密碼錯誤，請再試一次</div>
    </div>
    <div id="changePwView" style="display:none">
      <h3>🔑 修改密碼</h3>
      <input type="password" id="oldPwInput" placeholder="目前密碼">
      <input type="password" id="newPwInput" placeholder="新密碼（至少6字）">
      <input type="password" id="newPwInput2" placeholder="確認新密碼">
      <button class="login-submit" onclick="doChangePw()">確認修改</button>
      <div class="login-error" id="changePwError"></div>
      <button class="login-cancel" onclick="closeLoginModal()">取消</button>
    </div>
  </div>
</div>

<script>
const ALL_CATS = {all_cats_js};
const DB_OVERRIDES = {db_overrides_js};
const PW_HASH_DEFAULT = "{pw_hash}";
const PW_SALT_HEX = "{pw_salt_hex}";
const PW_ITERATIONS = {pw_iterations};
const CONFIG_URL = "https://raw.githubusercontent.com/s610034/costco-deals/main/data/config.json";
const CONFIG_API = "https://api.github.com/repos/s610034/costco-deals/contents/data/config.json";
const STORAGE_KEY = "costco_cat_overrides";
const SESSION_KEY = "costco_editor_session";
let currentDeal = "all", currentCat = "all";
let modalCardId = null, modalProductLink = "";
let isLoggedIn = false;
let _pwHash = PW_HASH_DEFAULT;

// 動態計算 header 高度，讓 tabs sticky 緊貼在 header 下
function updateHeaderHeight() {{
  const h = document.querySelector('header');
  if (h) document.documentElement.style.setProperty('--header-h', h.offsetHeight + 'px');
}}
window.addEventListener('DOMContentLoaded', updateHeaderHeight);
window.addEventListener('resize', updateHeaderHeight);

// 從 GitHub 載入最新密碼 hash
async function loadConfig() {{
  try {{
    const r = await fetch(CONFIG_URL + "?t=" + Date.now());
    if (r.ok) {{
      const cfg = await r.json();
      if (cfg.editor_pw_hash) _pwHash = cfg.editor_pw_hash;
    }}
  }} catch(e) {{}}
}}
loadConfig();

// PBKDF2-SHA256（加鹽+高迭代次數，取代單純一次性 SHA-256，拉高離線破解成本）
async function sha256(msg) {{
  const saltBytes = new Uint8Array(PW_SALT_HEX.match(/.{{2}}/g).map(b => parseInt(b, 16)));
  const keyMaterial = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(msg), {{name: "PBKDF2"}}, false, ["deriveBits"]
  );
  const bits = await crypto.subtle.deriveBits(
    {{name: "PBKDF2", salt: saltBytes, iterations: PW_ITERATIONS, hash: "SHA-256"}},
    keyMaterial, 256
  );
  return Array.from(new Uint8Array(bits)).map(b => b.toString(16).padStart(2,"0")).join("");
}}

// 登入
async function doLogin() {{
  const pw = document.getElementById("loginPwInput").value;
  const hash = await sha256(pw);
  if (hash === _pwHash) {{
    isLoggedIn = true;
    sessionStorage.setItem(SESSION_KEY, "1");
    document.body.classList.add("editor-mode");
    document.getElementById("loginToggleBtn").textContent = "✏️ 編輯中 ▾";
    document.getElementById("loginToggleBtn").classList.add("logged-in");
    document.getElementById("loginError").style.display = "none";
    closeLoginModal();
  }} else {{
    document.getElementById("loginError").style.display = "block";
    document.getElementById("loginPwInput").value = "";
  }}
}}

function toggleLogin() {{
  if (isLoggedIn) {{
    const menu = document.getElementById("editorMenu");
    menu.style.display = menu.style.display === "block" ? "none" : "block";
    return;
  }}
  document.getElementById("loginView").style.display = "block";
  document.getElementById("changePwView").style.display = "none";
  document.getElementById("loginModal").classList.add("open");
  setTimeout(() => document.getElementById("loginPwInput").focus(), 100);
}}

function logout() {{
  isLoggedIn = false;
  sessionStorage.removeItem(SESSION_KEY);
  document.body.classList.remove("editor-mode");
  document.getElementById("loginToggleBtn").textContent = "🔐 登入";
  document.getElementById("loginToggleBtn").classList.remove("logged-in");
  document.getElementById("editorMenu").style.display = "none";
}}

function openChangePw() {{
  document.getElementById("editorMenu").style.display = "none";
  document.getElementById("loginView").style.display = "none";
  document.getElementById("changePwView").style.display = "block";
  document.getElementById("changePwError").style.display = "none";
  document.getElementById("oldPwInput").value = "";
  document.getElementById("newPwInput").value = "";
  document.getElementById("newPwInput2").value = "";
  document.getElementById("loginModal").classList.add("open");
  setTimeout(() => document.getElementById("oldPwInput").focus(), 100);
}}

async function doChangePw() {{
  const oldPw  = document.getElementById("oldPwInput").value;
  const newPw  = document.getElementById("newPwInput").value;
  const newPw2 = document.getElementById("newPwInput2").value;
  const errEl  = document.getElementById("changePwError");
  errEl.style.display = "none";
  if (newPw.length < 6) {{ errEl.textContent = "新密碼至少 6 字元"; errEl.style.display = "block"; return; }}
  if (newPw !== newPw2) {{ errEl.textContent = "兩次輸入不一致"; errEl.style.display = "block"; return; }}
  const oldHash = await sha256(oldPw);
  if (oldHash !== _pwHash) {{ errEl.textContent = "目前密碼錯誤"; errEl.style.display = "block"; return; }}
  const newHash = await sha256(newPw);
  _pwHash = newHash;
  const token = localStorage.getItem("costco_gh_token") || "";
  if (token) {{
    try {{
      const getR = await fetch(CONFIG_API, {{headers: {{"Authorization": "token " + token, "Accept": "application/vnd.github.v3+json"}}}});
      const data = await getR.json();
      const sha  = data.sha || "";
      const content = btoa(unescape(encodeURIComponent(JSON.stringify({{"editor_pw_hash": newHash, "version": 1}}, null, 2))));
      await fetch(CONFIG_API, {{method: "PUT", headers: {{"Authorization": "token " + token, "Content-Type": "application/json"}}, body: JSON.stringify({{"message": "update password hash", "content": content, "sha": sha}})}});
      closeLoginModal();
      alert("密碼已更新並同步到所有設備");
      return;
    }} catch(e) {{}}
  }}
  closeLoginModal();
  alert("密碼本次已更新（僅此分頁）");
}}

function closeLoginModal() {{
  document.getElementById("loginModal").classList.remove("open");
  document.getElementById("loginPwInput").value = "";
}}

// 恢復 session
if (sessionStorage.getItem(SESSION_KEY)) {{
  isLoggedIn = true;
  document.body.classList.add("editor-mode");
  document.getElementById("loginToggleBtn").textContent = "✏️ 編輯中 ▾";
  document.getElementById("loginToggleBtn").classList.add("logged-in");
}}

// 點其他地方關閉 editorMenu
document.addEventListener("click", e => {{
  const menu = document.getElementById("editorMenu");
  const btn  = document.getElementById("loginToggleBtn");
  if (!menu.contains(e.target) && e.target !== btn) menu.style.display = "none";
}});

// 分類 overrides（localStorage）
function getOverrides() {{
  try {{ return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{{}}"); }} catch {{ return {{}}; }}
}}
function saveOverride(id, cat) {{
  const o = getOverrides(); o[id] = cat;
  localStorage.setItem(STORAGE_KEY, JSON.stringify(o));
}}

// 手動觸發同步（下載方向：以 GitHub 為準）
// 單筆修改在儲存當下就會即時推上 GitHub（syncToGitHub），
// 這裡不再把整包 localStorage 合併上傳——舊版此處的 Object.assign(existing, local)
// 會把本機囤積的過時分類灌回 GitHub，造成清理過的垃圾資料復活
async function syncNow() {{
  document.getElementById("editorMenu").style.display = "none";
  try {{
    const applied = await applyGitHubOverrides();
    alert("✅ 已從雲端更新分類（" + applied + " 筆）");
  }} catch(e) {{
    alert("❌ 同步失敗：" + e.message);
  }}
}}

// Token 設定
function openSetToken() {{
  const existing = localStorage.getItem("costco_gh_token") || "";
  document.getElementById("ghTokenInput").value = existing ? "●".repeat(20) : "";
  document.getElementById("ghTokenInput").dataset.hasToken = existing ? "1" : "";
  document.getElementById("tokenStatus").textContent = "";
  // 顯示目前狀態
  const statusEl = document.getElementById("tokenCurrentStatus");
  if (existing) {{
    const masked = existing.slice(0,8) + "..." + existing.slice(-4);
    statusEl.innerHTML = "✅ 已設定 Token：<code style='background:var(--color-background-tertiary);padding:1px 4px;border-radius:3px'>" + masked + "</code>";
    statusEl.style.color = "var(--color-text-success)";
  }} else {{
    statusEl.textContent = "❌ 尚未設定 Token，同步功能無法使用";
    statusEl.style.color = "var(--color-text-danger)";
  }}
  document.getElementById("tokenModal").classList.add("open");
  setTimeout(() => document.getElementById("ghTokenInput").focus(), 100);
}}
function closeTokenModal() {{
  document.getElementById("tokenModal").classList.remove("open");
}}
async function testToken() {{
  const inputVal = document.getElementById("ghTokenInput").value.trim();
  const hasExisting = document.getElementById("ghTokenInput").dataset.hasToken;
  const token = (inputVal === "●".repeat(20) && hasExisting)
    ? localStorage.getItem("costco_gh_token")
    : inputVal;
  if (!token) {{ document.getElementById("tokenStatus").textContent = "⚠️ 請先輸入 Token"; return; }}
  document.getElementById("tokenStatus").textContent = "測試中...";
  try {{
    const r = await fetch("https://api.github.com/repos/s610034/costco-deals", {{
      headers: {{"Authorization": "token " + token, "Accept": "application/vnd.github.v3+json"}}
    }});
    if (r.ok) {{
      document.getElementById("tokenStatus").textContent = "✅ Token 有效！可以正常同步";
    }} else if (r.status === 401) {{
      document.getElementById("tokenStatus").textContent = "❌ Token 無效或已過期";
    }} else {{
      document.getElementById("tokenStatus").textContent = "⚠️ 狀態碼 " + r.status;
    }}
  }} catch(e) {{
    document.getElementById("tokenStatus").textContent = "❌ 測試失敗：" + e.message;
  }}
}}
function saveToken() {{
  const inputVal = document.getElementById("ghTokenInput").value.trim();
  const hasExisting = document.getElementById("ghTokenInput").dataset.hasToken;
  const token = (inputVal === "●".repeat(20) && hasExisting)
    ? localStorage.getItem("costco_gh_token")
    : inputVal;
  if (token && token !== "●".repeat(20)) {{
    localStorage.setItem("costco_gh_token", token);
    document.getElementById("tokenStatus").textContent = "✅ 已儲存";
    setTimeout(closeTokenModal, 800);
  }} else if (!token) {{
    clearToken();
  }}
}}
function clearToken() {{
  localStorage.removeItem("costco_gh_token");
  document.getElementById("ghTokenInput").value = "";
  document.getElementById("ghTokenInput").dataset.hasToken = "";
  document.getElementById("tokenCurrentStatus").textContent = "❌ 尚未設定 Token";
  document.getElementById("tokenStatus").textContent = "🗑️ Token 已清除";
  setTimeout(closeTokenModal, 800);
}}

// GitHub overrides.json 同步
// 同步佇列：連續快速修改時序列化執行，避免 sha 競態造成部分修改靜默丟失
let _syncQueue = Promise.resolve();

function syncToGitHub(cardId, catId, productName, productLink) {{
  _syncQueue = _syncQueue.then(() =>
    _doSyncToGitHub(cardId, catId, productName, productLink)
  ).catch(() => {{}});
  return _syncQueue;
}}

async function _doSyncToGitHub(cardId, catId, productName, productLink) {{
  const token = localStorage.getItem("costco_gh_token") || "";
  if (!token) return;
  const apiUrl = "https://api.github.com/repos/s610034/costco-deals/contents/data/overrides.json";
  for (let attempt = 1; attempt <= 3; attempt++) {{
    try {{
      const getR = await fetch(apiUrl + "?t=" + Date.now(), {{headers: {{"Authorization": "token " + token, "Accept": "application/vnd.github.v3+json"}}}});
      let sha = "", existing = {{}};
      if (getR.ok) {{
        const d = await getR.json();
        sha = d.sha;
        const _b64 = d.content.replaceAll(String.fromCharCode(10), "");
        const _bytes = Uint8Array.from(atob(_b64), c => c.charCodeAt(0));
        existing = JSON.parse(new TextDecoder("utf-8").decode(_bytes));
      }}
      const _now = new Date();
      const _pad = n => String(n).padStart(2, "0");
      existing[cardId] = {{cat: catId, name: productName, link: productLink,
        updated: _now.getFullYear() + "-" + _pad(_now.getMonth()+1) + "-" + _pad(_now.getDate()) + " " + _pad(_now.getHours()) + ":" + _pad(_now.getMinutes()) + ":" + _pad(_now.getSeconds())}};
      const encoded = new TextEncoder().encode(JSON.stringify(existing, null, 2));
      const content = btoa(String.fromCharCode(...encoded));
      const putR = await fetch(apiUrl, {{method: "PUT", headers: {{"Authorization": "token " + token, "Content-Type": "application/json"}}, body: JSON.stringify({{"message": "update category: " + cardId, "content": content, "sha": sha}})}});
      if (putR.ok) return;  // 成功
      // 409/422 = sha 過期，下一輪重抓再試
    }} catch(e) {{}}
    await new Promise(r => setTimeout(r, 800 * attempt));
  }}
  alert("⚠️ 分類同步失敗：" + productName + String.fromCharCode(10) + "請稍後對此商品再改一次");
}}

// 套用分類覆蓋
function _applyCatToCard(card, catId, showBadge) {{
  card.dataset.cat = catId;
  const body = card.querySelector(".card-body");
  const ex = body.querySelector(".cat-badge");
  if (ex) ex.remove();
  // 不顯示手動改分類的標籤（保持和自動分類一樣的樣式）
}}

// Tab 數字更新
function updateTabCounts() {{
  // 根據目前的 deal 篩選計算各分類數量
  const counts = {{}};
  let total = 0;
  document.querySelectorAll(".card").forEach(card => {{
    const mDeal = currentDeal === "all" || card.dataset.deal === currentDeal;
    if (!mDeal) return;
    const cat = card.dataset.cat || "__其他";
    counts[cat] = (counts[cat] || 0) + 1;
    total++;
  }});
  document.querySelectorAll(".tab[data-catid]").forEach(tab => {{
    const catid = tab.dataset.catid;
    const span = tab.querySelector(".tab-count");
    if (!span) return;
    if (catid === "all") span.textContent = total;
    else span.textContent = counts[catid] || 0;
  }});
}}

// 初始化
const OVERRIDES_URL = "https://raw.githubusercontent.com/s610034/costco-deals/main/data/overrides.json";

// 從 GitHub 即時拉最新 overrides 並套用（每台設備都能拿到最新分類）
async function applyGitHubOverrides() {{
  try {{
    const r = await fetch(OVERRIDES_URL + "?t=" + Date.now());
    if (!r.ok) return 0;
    const overrides = await r.json();
    let applied = 0;
    const cache = {{}};
    Object.entries(overrides).forEach(([id, data]) => {{
      const catId = typeof data === "object" ? data.cat : data;
      if (catId) cache[id] = catId;
      const card = document.getElementById(id);
      if (card && catId) {{ _applyCatToCard(card, catId, false); applied++; }}
    }});
    // 以 GitHub 為準覆蓋本機快取，避免過時資料囤積
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cache));
    updateTabCounts();
    applyFilter();
    return applied;
  }} catch(e) {{ return 0; }}
}}

window.addEventListener("DOMContentLoaded", () => {{
  // 套用 DB 覆蓋（後端分好的）
  Object.entries(DB_OVERRIDES).forEach(([id, catId]) => {{
    const card = document.getElementById(id);
    if (card) _applyCatToCard(card, catId, false);
  }});
  // 套用 localStorage 覆蓋（離線備用）
  Object.entries(getOverrides()).forEach(([id, catId]) => {{
    const card = document.getElementById(id);
    if (card) _applyCatToCard(card, catId, true);
  }});
  updateTabCounts();
  applyFilter();
  // 從 GitHub 即時拉最新 overrides（覆蓋上面的，確保所有設備同步）
  applyGitHubOverrides();
}});

// 篩選
function dealFilter(val, el) {{
  // 再點一次同一個按鈕 → 取消篩選
  currentDeal = (currentDeal === val) ? "all" : val;
  // 隱藏優惠區塊：全部或限時優惠時顯示
  const sightEl = document.getElementById("sightingSection");
  if (sightEl) {{
    sightEl.classList.toggle("visible", currentDeal === "all" || currentDeal === "hotbuys");
  }}
  // 更新 hf-btn active 狀態
  document.querySelectorAll(".hf-btn").forEach(t => t.classList.remove("active"));
  if (currentDeal === "all") {{
    document.querySelector(".hf-all").classList.add("active");
  }} else {{
    el.classList.add("active");
  }}
  // 不重置 currentCat，讓分類篩選繼續作用
  updateTabCounts();
  applyFilter();
}}
function catFilter(cat, el) {{
  currentCat = cat;
  // 不重置 currentDeal，讓優惠類型篩選繼續作用
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  el.classList.add("active");
  applyFilter();
}}
function applyFilter() {{
  const search = document.getElementById("searchInput").value.trim().toLowerCase();
  let visible = 0;
  document.querySelectorAll(".card").forEach(card => {{
    const mDeal   = currentDeal === "all" || card.dataset.deal === currentDeal;
    const mCat    = currentCat  === "all" || card.dataset.cat  === currentCat;
    const mSearch = !search || card.querySelector(".card-name").textContent.toLowerCase().includes(search);
    const show = mDeal && mCat && mSearch;
    card.style.display = show ? "" : "none";
    if (show) visible++;
  }});
  // 📸 現場特價照片卡也納入搜尋（不受分類/檔期篩選影響）
  let photoVisible = 0;
  document.querySelectorAll(".photo-card").forEach(pc => {{
    const nameEl = pc.querySelector(".photo-card-name");
    const m = !search || (nameEl && nameEl.textContent.toLowerCase().includes(search));
    pc.style.display = m ? "" : "none";
    if (m) photoVisible++;
  }});
  const pd = document.querySelector(".photo-deals");
  if (pd) {{
    if (search && photoVisible > 0) pd.open = true;      // 有搜尋命中 → 自動展開
    if (search && photoVisible === 0) pd.style.display = "none";
    else pd.style.display = "";
    const cnt = pd.querySelector(".photo-deals-count");
    if (cnt) cnt.textContent = (search ? photoVisible : document.querySelectorAll(".photo-card").length) + " 筆";
  }}
  document.getElementById("empty").style.display = (visible === 0 && photoVisible === 0) ? "block" : "none";
}}

// 分類 Modal
function openCatModal(cardId, curCat, name, productLink) {{
  if (!isLoggedIn) {{
    document.getElementById("loginView").style.display = "block";
    document.getElementById("changePwView").style.display = "none";
    document.getElementById("loginModal").classList.add("open");
    setTimeout(() => document.getElementById("loginPwInput").focus(), 100);
    return;
  }}
  modalCardId = cardId;
  modalProductLink = productLink || "";
  document.getElementById("modalProductName").textContent = name || "";
  const card = document.getElementById(cardId);
  document.querySelectorAll(".modal-cat-btn").forEach(b =>
    b.classList.toggle("selected", b.dataset.cat === card.dataset.cat)
  );
  document.getElementById("catModal").classList.add("open");
}}
function closeModal() {{ document.getElementById("catModal").classList.remove("open"); modalCardId = null; }}
function selectCat(catId) {{
  if (!modalCardId || !isLoggedIn) return;
  const card = document.getElementById(modalCardId);
  const productName = document.getElementById("modalProductName").textContent;
  card.dataset.cat = catId;
  saveOverride(modalCardId, catId);
  _applyCatToCard(card, catId, true);
  syncToGitHub(modalCardId, catId, productName, modalProductLink);
  closeModal();
  updateTabCounts();
  applyFilter();
}}
</script>
</body>
</html>"""

    # 注入密碼 hash（已在 pw_hash 變數裡）
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"🌐 HTML 報告已產生：{output_path}")

    # 產生 status.json：deploy.py 的品質閘門、GitHub Actions 健康檢查都靠這份檔案
    # 判斷「這次要部署的內容夠不夠完整」「本機今天有沒有真的成功跑過」，
    # 不要去解析 index.html 的內容（太脆弱，模板一改就壞）
    try:
        source_counts = {}
        for p in products:
            src = p.get("資料來源") or "(未標記)"
            source_counts[src] = source_counts.get(src, 0) + 1
        status = {
            "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "item_count": len(products),
            "source_counts": source_counts,
        }
        status_path = os.path.join(os.path.dirname(output_path), "status.json")
        with open(status_path, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
        print(f"📋 status.json 已產生：{status['item_count']} 筆")
    except Exception as e:
        print(f"⚠️  status.json 產生失敗（不影響主流程）：{e}")

    return output_path


def _get_week_range() -> str:
    today  = datetime.date.today()
    monday = today - datetime.timedelta(days=today.weekday())
    sunday = monday + datetime.timedelta(days=6)
    return f"{monday.strftime('%m/%d')}～{sunday.strftime('%m/%d')}"


if __name__ == "__main__":
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DATA_DIR = os.path.join(BASE_DIR, "data")
    files = sorted([f for f in os.listdir(DATA_DIR) if f.startswith("costco_deals_") and f.endswith(".json")])
    if not files:
        print("找不到資料"); exit(1)
    with open(os.path.join(DATA_DIR, files[-1]), encoding="utf-8") as f:
        products = json.load(f)
    out = os.path.join(BASE_DIR, "docs", "index.html")
    generate_html(products, out)
    import subprocess
    subprocess.run(["open", out])
