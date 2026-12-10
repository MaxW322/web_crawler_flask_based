from datetime import date, datetime
from functools import wraps
from hashlib import sha256
import hmac
from io import BytesIO
import re
import secrets
import sqlite3
import time

from flask import (
    Blueprint, abort, current_app, jsonify, redirect, render_template, request,
    send_file, session, url_for,
)
from PIL import Image, ImageDraw, ImageFont
from werkzeug.security import check_password_hash, generate_password_hash

from . import jobs, storage
from .analysis import chart_data, dashboard
from .crawler import SYMBOL, china_now

bp = Blueprint("desk", __name__)
MOBILE = re.compile(r"1[3-9][0-9]{9}")
CHARTS = {
    "all_comment": "逐条评论情绪", "kline": "股票 K 线", "main_liquid": "当日情绪占比",
    "main_wordcloud": "评论热词", "main_pie": "当日词汇构成",
    "daily_comment_line": "每日情绪词趋势", "daily_horizon": "情绪净值",
    "calendar": "情绪日历",
}


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def mutation(view):
    @wraps(view)
    def run(*args, **kwargs):
        token = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf", "")
        if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
            return reply("页面会话已过期，请刷新后重试。", 403)
        return view(*args, **kwargs)
    return run


def reply(message, status=200, **extra):
    return jsonify(code=0 if status < 400 else -1, message=message, **extra), status


def body():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def value(data, field, trim=True):
    text = data.get(field)
    if not isinstance(text, str):
        return ""
    return text.strip() if trim else text


def challenge_digest(kind, nonce, answer, identifier):
    key = current_app.secret_key
    key = key.encode() if isinstance(key, str) else key
    return hmac.new(key, f"{kind}:{nonce}:{identifier}:{answer}".encode(), sha256).hexdigest()


def challenge(kind, answer, identifier=""):
    nonce = secrets.token_hex(16)
    now = int(time.time())
    db = storage.get_db()
    with db:
        db.execute("DELETE FROM challenges WHERE expires <= ? OR id = ?", (now, session.get(kind)))
        db.execute("INSERT INTO challenges VALUES (?, ?, ?, ?, ?)",
                   (nonce, kind, challenge_digest(kind, nonce, answer, identifier), identifier, now + 300))
    session[kind] = nonce


def verify(kind, answer, identifier=""):
    nonce = session.pop(kind, None)
    if not nonce:
        return False
    db = storage.get_db()
    with db:
        record = db.execute("DELETE FROM challenges WHERE id=? AND kind=? RETURNING *", (nonce, kind)).fetchone()
    return bool(
        record and record["identifier"] == identifier and time.time() < record["expires"]
        and hmac.compare_digest(record["digest"], challenge_digest(kind, nonce, answer, identifier))
    )


def demo_enabled():
    return bool(
        current_app.config["DEMO_REGISTRATION"]
        and request.remote_addr in ("127.0.0.1", "::1")
        and request.host.split(":")[0] in ("127.0.0.1", "localhost")
    )


@bp.get("/")
def index():
    return render_template("index.html")


@bp.get("/login")
def login_view():
    return render_template("login.html")


@bp.get("/register")
def register_view():
    return render_template("register.html", demo=demo_enabled())


@bp.get("/get_captcha")
def get_captcha():
    code = str(secrets.randbelow(10_000)).zfill(4)
    challenge("captcha", code)
    image = Image.new("RGB", (132, 42), "#eaf3fc")
    draw = ImageDraw.Draw(image)
    for _ in range(18):
        x, y = secrets.randbelow(132), secrets.randbelow(42)
        draw.line((x, y, x + 8, y - 4), fill="#a1bbd6", width=1)
    font = ImageFont.load_default(size=25)
    for index, digit in enumerate(code):
        draw.text((15 + index * 27, 4 + secrets.randbelow(7)), digit, font=font, fill="#17375b")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png")
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/api/send_register_sms")
@mutation
def send_register_sms():
    if not demo_enabled():
        return reply("注册演示仅在本机开启。", 403)
    mobile = value(body(), "mobile")
    if not MOBILE.fullmatch(mobile):
        return reply("请输入有效的 11 位手机号。", 400)
    code = str(secrets.randbelow(1_000_000)).zfill(6)
    challenge("registration", code, mobile)
    return reply("本机演示验证码已生成。", demo_code=code)


@bp.post("/api/register")
@mutation
def register_api():
    if not demo_enabled():
        return reply("注册演示仅在本机开启。", 403)
    data = body()
    mobile, nickname = value(data, "mobile"), value(data, "nickname")
    password, code = value(data, "password", False), value(data, "vercode")
    if not MOBILE.fullmatch(mobile) or not 1 <= len(nickname) <= 40 or not 8 <= len(password) <= 128:
        return reply("请填写有效手机号、昵称及 8–128 位密码。", 400)
    if not verify("registration", code, mobile):
        return reply("验证码错误或已过期，请重新获取。", 400)
    db = storage.get_db()
    try:
        with db:
            db.execute("INSERT INTO users VALUES (?, ?, ?)", (mobile, nickname, generate_password_hash(password)))
    except sqlite3.IntegrityError:
        return reply("该手机号已注册。", 409)
    return reply("注册成功。", 201)


@bp.post("/api/login")
@mutation
def login_api():
    data = body()
    mobile, password = value(data, "username"), value(data, "password", False)
    if not verify("captcha", value(data, "captcha")):
        return reply("图形验证码错误或已过期。", 400)
    if not MOBILE.fullmatch(mobile) or not 1 <= len(password) <= 128:
        return reply("手机号或密码错误。", 401)
    user = storage.get_db().execute("SELECT * FROM users WHERE mobile=?", (mobile,)).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return reply("手机号或密码错误。", 401)
    session.clear()
    session.update(user=mobile, nickname=user["nickname"], is_login=True)
    return reply("登录成功。")


@bp.route("/api/quit", methods=["GET", "POST"])
def logout():
    if request.method == "GET":
        return redirect(url_for("desk.index"))
    return end_session()


@mutation
def end_session():
    session.clear()
    return reply("已退出登录。")


def current_snapshot():
    raw = request.args.get("snapshot")
    if raw is None:
        return storage.snapshot_for()
    snapshot_id = request.args.get("snapshot", type=int)
    if snapshot_id is None or not 1 <= snapshot_id < 2**63:
        abort(400, "数据期次无效。")
    snapshot = storage.snapshot_for(snapshot_id)
    if snapshot is None:
        abort(404)
    return snapshot


def latest(snapshot, limit):
    return storage.search(snapshot["id"], "", 1, limit) if snapshot else (0, [])


@bp.get("/main_page")
def main():
    snapshot = current_snapshot()
    total, rows = latest(snapshot, 1)
    daily = dashboard(storage.get_db(), snapshot) if snapshot else []
    return render_template(
        "main_page.html", snapshot=snapshot, total=total, rows=rows, daily=daily,
        today=china_now().strftime("%Y-%m-%dT%H:%M"), charts=CHARTS,
    )


@bp.get("/page_all")
def all_comments():
    snapshot = current_snapshot()
    total, rows = latest(snapshot, 100)
    daily = dashboard(storage.get_db(), snapshot) if snapshot else []
    return render_template("page_all.html", snapshot=snapshot, total=total, rows=rows, daily=daily, charts=CHARTS)


@bp.get("/page_search")
def search_page():
    return render_template("page_search.html", snapshot=current_snapshot())


@bp.get("/api/search")
def search_api():
    snapshot = current_snapshot()
    keyword = request.args.get("comment_text", "").strip()
    page = request.args.get("page", 1, type=int)
    limit = request.args.get("limit", 10, type=int)
    if not 1 <= page <= 1_000_000 or not 1 <= limit <= 100 or len(keyword) > 200:
        return reply("搜索参数超出范围。", 400)
    total, rows = storage.search(snapshot["id"], keyword, page, limit) if snapshot else (0, [])
    return jsonify(code=0, msg="查询成功", count=total, data=[
        {"comment_text": row["text"], "create_at": row["posted_at"].replace("T", " ")}
        for row in rows
    ])


@bp.post("/receive_code")
@mutation
def receive_code():
    owner = session.get("user")
    if not owner:
        return reply("请先登录后再发起抓取。", 401)
    data = body()
    symbol, raw = value(data, "input_code"), value(data, "last_day")
    try:
        start = datetime.strptime(raw, "%Y-%m-%dT%H:%M")
    except ValueError:
        return reply("请输入有效的开始时间。", 400)
    if not SYMBOL.fullmatch(symbol) or start < datetime(1990, 1, 1) or start > china_now():
        return reply("股票代码须为六位数字，开始时间须介于 1990 年和当前时间之间。", 400)
    job_id = jobs.enqueue(current_app._get_current_object(), owner, symbol, start)
    if not job_id:
        return reply("已有抓取任务运行中，请稍后重试。", 409)
    return reply("抓取任务已创建。", 202, job_id=job_id)


@bp.get("/progress/")
def progress():
    job_id = request.args.get("job_id")
    owner = session.get("user")
    job = jobs.get_job(owner, job_id) if owner else None
    if job_id and not job:
        abort(404)
    if not job:
        return jsonify(status="等待抓取", n=0, total=5, state="idle", message="", job_id=None)
    return jsonify(
        status=job["stage"], n=job["step"], total=5, state=job["status"],
        message=job["message"], job_id=job["id"],
        result_url=url_for("desk.main", snapshot=job["snapshot"]) if job["snapshot"] else None,
    )


@bp.get("/api/charts/<kind>")
def chart_api(kind):
    if kind not in CHARTS:
        abort(404)
    snapshot = current_snapshot()
    day = request.args.get("day")
    if day:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            return reply("图表日期无效。", 400)
    return jsonify(data=chart_data(storage.get_db(), snapshot, kind, day) if snapshot else [])


@bp.get("/<any(all_comment,kline,main_liquid,main_wordcloud,main_pie,daily_comment_line,daily_horizon,calendar):kind>")
def chart_page(kind):
    return render_template(
        "chart_page.html", chart=kind, title=CHARTS[kind], snapshot=current_snapshot(),
        day=request.args.get("day", ""),
    )
