from collections import Counter
import json
import re

POSITIVE = frozenset([
    "多",
    "利多",
    "利好",
    "收涨",
    "大涨",
    "暴涨",
    "开放",
    "增加",
    "入场",
    "上涨",
    "看涨",
    "看多",
    "涨",
    "盈利",
    "拉盘",
    "拉升",
    "主力进场",
    "买",
    "补",
    "追",
    "追涨",
    "流入",
    "发力",
    "吃肉",
    "多头",
    "赚",
    "涨幅",
    "大阳线",
    "阳线",
    "潜力无限",
    "业绩暴增",
    "业绩暴涨",
    "金叉",
    "大增",
    "提振",
])
NEGATIVE = frozenset([
    "空",
    "利空",
    "收跌",
    "大跌",
    "暴跌",
    "收紧",
    "离场",
    "下跌",
    "看空",
    "看跌",
    "跌",
    "亏损",
    "亏钱",
    "亏了",
    "亏麻了",
    "割韭菜",
    "被割了",
    "套住",
    "被套",
    "深套",
    "砸盘",
    "砸",
    "主力离场",
    "主力抛售",
    "主力出货",
    "卖",
    "抛售",
    "出货",
    "杀跌",
    "流出",
    "空头",
    "跌停",
    "出手",
    "涨不起来",
    "做空",
    "回本之路",
    "大跌",
    "阴跌",
    "亏",
    "大阴线",
    "断崖式",
    "阴线",
    "没有未来",
    "死叉",
    "大减",
    "高开低走",
    "减持",
    "害死",
    "亏了",
    "垃圾",
    "输",
    "割肉",
])
SENTIMENT = re.compile("|".join(
    sorted(map(re.escape, POSITIVE | NEGATIVE), key=lambda word: (-len(word), word))
))
WORD = re.compile(r"[\u3400-\u9fff]+|[A-Za-z][A-Za-z0-9]{1,}")
CHINESE = re.compile(r"[\u3400-\u9fff]+")
STOP = {"今天", "明天", "今年", "我们", "这个", "就是", "不是", "没有", "一个", "什么"}


def tokens(text):
    for word in WORD.findall(text):
        if CHINESE.fullmatch(word):
            yield from (word[index:index + 2] for index in range(len(word) - 1))
        else:
            yield word.lower()


def prepare_comments(comments):
    prepared = []
    for text, stamp in dict.fromkeys(comments):
        matches = SENTIMENT.findall(text)
        positive = sum(word in POSITIVE for word in matches)
        negative = len(matches) - positive
        words = dict(Counter(word for word in tokens(text) if word not in STOP))
        prepared.append((text, stamp, positive, negative, words))
    return sorted(prepared, key=lambda item: item[1])


def dashboard(db, snapshot):
    daily = db.execute(
        "SELECT substr(posted_at, 1, 10) AS day, count(*) AS total, "
        "sum(positive) AS positive, sum(negative) AS negative "
        "FROM comments WHERE snapshot = ? GROUP BY day ORDER BY day",
        (snapshot["id"],),
    ).fetchall()
    return [dict(row) for row in daily]


def chart_data(db, snapshot, kind, day=None):
    if kind == "kline":
        return json.loads(snapshot["prices"])
    if kind == "all_comment":
        rows = db.execute(
            "SELECT posted_at, positive, negative FROM comments WHERE snapshot = ? "
            "ORDER BY posted_at DESC, id DESC LIMIT 2000", (snapshot["id"],),
        ).fetchall()
        return [{"day": row["posted_at"], "positive": row["positive"], "negative": row["negative"]}
                for row in reversed(rows)]
    daily = dashboard(db, snapshot)
    if kind != "main_wordcloud":
        return daily
    if not daily:
        return []
    day = day or daily[-1]["day"]
    rows = db.execute(
        "SELECT tokens FROM comments WHERE snapshot = ? AND posted_at >= ? AND posted_at < ?",
        (snapshot["id"], day, f"{day}T24:00"),
    )
    counts = Counter()
    for row in rows:
        counts.update(json.loads(row["tokens"]))
    return counts.most_common(32)
