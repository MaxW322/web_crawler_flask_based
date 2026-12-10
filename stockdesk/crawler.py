import re
from datetime import datetime, timedelta
from math import isfinite
from time import sleep
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from datetime import timezone

from bs4 import BeautifulSoup
import requests

FORUM = "https://guba.eastmoney.com"
QUOTES = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SYMBOL = re.compile(r"[0-9]{6}")
STAMP = re.compile(r"(?:(?:\d{4}-)?\d{2}-\d{2}\s+|(?:今天|昨天)\s*)\d{1,2}:\d{2}(?::\d{2})?")
MAX_BYTES = 2_000_000


class CrawlError(Exception):
    pass


def china_now():
    try:
        zone = ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        zone = timezone(timedelta(hours=8))
    return datetime.now(zone).replace(tzinfo=None)


def parse_stamp(raw, now):
    match = STAMP.search(raw)
    if not match:
        return None
    value = match.group()
    if value.startswith(("今天", "昨天")):
        day = now.date() - timedelta(days=int(value.startswith("昨天")))
        value = f"{day.isoformat()} {value[2:].strip()}"
    pieces = value.split()
    if len(pieces[0]) == 10:
        return datetime.strptime(" ".join(pieces), "%Y-%m-%d %H:%M" + (":%S" if pieces[1].count(":") == 2 else ""))
    for year in range(now.year, now.year - 5, -1):
        try:
            moment = datetime.strptime(f"{year}-{pieces[0]} {pieces[1]}", "%Y-%m-%d %H:%M" + (":%S" if pieces[1].count(":") == 2 else ""))
        except ValueError:
            continue
        if moment <= now + timedelta(minutes=5):
            return moment
    return None


def parse_page(html, now):
    soup = BeautifulSoup(html, "html.parser")
    comments = []
    for row in soup.select('.listitem, tr, #list > div, #list > ul > li, #list [class=" "]'):
        title = row.select_one(".content, .title, .l3, td:nth-of-type(3)")
        stamp = row.select_one(".basic_info, .update, .time, .l5, td:last-of-type")
        if not title or not stamp:
            continue
        try:
            moment = parse_stamp(stamp.get_text(" ", strip=True), now)
        except ValueError:
            continue
        link = title.select_one("a")
        # The historical digest carries the summary under .content.
        text = title.get_text(" ", strip=True) if "content" in title.get("class", []) else (
            link.get_text(" ", strip=True) if link else title.get_text(" ", strip=True)
        )
        if moment and text:
            comments.append((text[:5000], moment))
    next_link = soup.select_one("a.nextp[href], a[rel=next][href], .pager a.next[href]")
    if not next_link:
        next_link = next((link for link in soup.select("a[href]")
                          if link.get_text(strip=True) in {"下一页", "下页"}), None)
    return comments, next_link["href"] if next_link else None


def download(session, url, params=None):
    for attempt in range(2):
        try:
            with session.get(url, params=params, timeout=(4, 8), stream=True,
                             allow_redirects=False) as response:
                if not 200 <= response.status_code < 300:
                    if response.status_code in (500, 502, 503, 504) and attempt == 0:
                        sleep(0.5)
                        continue
                    raise CrawlError(f"数据源返回 HTTP {response.status_code}。")
                payload = bytearray()
                for chunk in response.iter_content(16_384):
                    payload.extend(chunk)
                    if len(payload) > MAX_BYTES:
                        raise CrawlError("数据源响应超过大小限制。")
                encoding = response.encoding
                if not encoding or encoding.lower() == "iso-8859-1":
                    encoding = "utf-8"
                try:
                    return payload.decode(encoding)
                except (LookupError, UnicodeDecodeError):
                    return payload.decode("gb18030", errors="replace")
        except (requests.ConnectionError, requests.Timeout) as error:
            if attempt:
                raise CrawlError("无法连接数据源，请检查网络后重试。") from error
            sleep(0.5)
        except requests.RequestException as error:
            raise CrawlError("读取数据源响应失败。") from error
    raise CrawlError("数据源暂时不可用。")


def fetch_discussions(symbol, start, max_pages):
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("股票代码必须为六位数字")
    url = f"{FORUM}/list,{symbol}.html"
    now = china_now()
    found = {}
    visited = set()
    note = ""
    with requests.Session() as session:
        session.headers["User-Agent"] = "StockDesk/2.0"
        for page in range(max_pages):
            visited.add(url)
            rows, link = parse_page(download(session, url), now)
            if not rows:
                raise CrawlError("未识别到股吧列表内容，数据源页面可能已变更。")
            for text, moment in rows:
                if moment >= start:
                    found[(text, moment.isoformat(timespec="minutes"))] = None
            if not any(moment >= start for _, moment in rows):
                break
            if not link:
                if all(moment >= start for _, moment in rows):
                    note = "当前仅取得数据源公开分页中可访问的记录。"
                break
            next_url = urljoin(url, link)
            part = urlsplit(next_url)
            if (part.scheme != "https" or part.netloc != "guba.eastmoney.com"
                    or not re.fullmatch(rf"/list,{symbol}(?:,[A-Za-z0-9_]+)?\.html", part.path)
                    or next_url in visited):
                note = "分页链接不可用，已保留本次取得的记录。"
                break
            if page == max_pages - 1:
                note = f"已达到 {max_pages} 页上限，当前结果可能未覆盖完整日期范围。"
                break
            url = next_url
            sleep(0.7)
    if not found:
        raise CrawlError("所选日期范围没有可用记录。")
    return list(found), note


def fetch_prices(symbol, start):
    if symbol.startswith(("4", "8", "9")):
        raise CrawlError("当前行情接口仅配置沪深股票。")
    market = "1" if symbol.startswith("6") else "0"
    with requests.Session() as session:
        raw = download(session, QUOTES, {
            "secid": f"{market}.{symbol}", "klt": 101, "fqt": 0,
            "beg": start.strftime("%Y%m%d"), "end": china_now().strftime("%Y%m%d"),
            "lmt": 1000, "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55",
        })
    import json
    try:
        payload = json.loads(raw)
        rows = (payload.get("data") or {}).get("klines") or []
        prices = []
        for row in rows:
            stamp, opening, closing, high, low = row.split(",")[:5]
            datetime.strptime(stamp, "%Y-%m-%d")
            values = [float(value) for value in (opening, closing, low, high)]
            if all(isfinite(value) for value in values):
                prices.append((stamp, values))
        return prices
    except (AttributeError, TypeError, ValueError) as error:
        raise CrawlError("行情数据格式异常。") from error
