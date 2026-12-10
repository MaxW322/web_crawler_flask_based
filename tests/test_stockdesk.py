from datetime import datetime
import re
from threading import Event
import time

import pytest

from stockdesk import create_app
from stockdesk.analysis import chart_data, dashboard, prepare_comments
from stockdesk.crawler import CrawlError, fetch_discussions, parse_page
from stockdesk.storage import get_db, read_csv_comments, save_snapshot


@pytest.fixture
def app(tmp_path):
    return create_app({
        "TESTING": True, "SECRET_KEY": "test-only", "DATABASE": str(tmp_path / "stockdesk.sqlite"),
        "SEED_SAMPLE": False, "DEMO_REGISTRATION": True,
    })


def post(client, path, data):
    with client.session_transaction() as session:
        token = session["csrf"]
    return client.post(path, json=data, headers={"X-CSRF-Token": token})


def register(client, mobile="13812345678"):
    client.get("/register")
    code = post(client, "/api/send_register_sms", {"mobile": mobile}).json["demo_code"]
    return post(client, "/api/register", {
        "mobile": mobile, "nickname": "测试用户", "password": "test-password",
        "vercode": code,
    })


def login(client, monkeypatch, mobile="13812345678"):
    monkeypatch.setattr("stockdesk.views.secrets.randbelow", lambda _limit: 1234)
    client.get("/login")
    image = client.get("/get_captcha")
    assert image.data.startswith(b"\x89PNG")
    assert image.headers["Cache-Control"] == "no-store"
    return post(client, "/api/login", {"username": mobile, "password": "test-password", "captcha": "1234"})


def wait_job(client, job_id):
    stop = time.monotonic() + 5
    while time.monotonic() < stop:
        result = client.get(f"/progress/?job_id={job_id}").json
        if result["state"] in {"succeeded", "failed"}:
            return result
        time.sleep(.02)
    pytest.fail("job did not finish")


def test_empty_pages_and_route_compatibility(app):
    client = app.test_client()
    routes = ("/", "/main_page", "/page_all", "/page_search", "/login", "/register",
              "/all_comment", "/kline", "/main_liquid", "/main_wordcloud", "/main_pie",
              "/daily_comment_line", "/daily_horizon", "/calendar")
    for route in routes:
        response = client.get(route)
        assert response.status_code == 200
        assert "Content-Security-Policy" in response.headers
    assert client.get("/api/search").json["count"] == 0
    assert client.get("/api/charts/calendar").json == {"data": []}
    assert client.get("/api/charts/unknown").status_code == 404
    assert client.get("/api/search?snapshot=999").status_code == 404
    assert client.get("/api/search?snapshot=999999999999999999999").status_code == 400
    assert client.get("/api/search?limit=1000").status_code == 400


def test_accounts_csrf_and_single_use_captcha(app, monkeypatch):
    client = app.test_client()
    assert client.post("/api/register", json={}).status_code == 403
    assert register(client).status_code == 201
    with app.app_context():
        stored = get_db().execute("SELECT password_hash FROM users").fetchone()[0]
        assert stored.startswith("scrypt:") and stored != "test-password"
    assert login(client, monkeypatch).status_code == 200
    assert "开始抓取" in client.get("/main_page").get_data(as_text=True)
    assert post(client, "/api/quit", {}).status_code == 200
    client.get("/login")
    client.get("/get_captcha")
    old_cookie = client.get_cookie("session").value
    data = {"username": "13812345678", "password": "wrong", "captcha": "1234"}
    assert post(client, "/api/login", data).status_code == 401
    client.set_cookie("session", old_cookie)
    assert post(client, "/api/login", data).status_code == 400


def test_registration_verification_is_bound_to_mobile(app):
    client = app.test_client()
    client.get("/register")
    code = post(client, "/api/send_register_sms", {"mobile": "13812345678"}).json["demo_code"]
    result = post(client, "/api/register", {
        "mobile": "13912345678", "nickname": "其他用户", "password": "test-password", "vercode": code,
    })
    assert result.status_code == 400
    assert client.get("/register", environ_overrides={"REMOTE_ADDR": "192.0.2.2"}).get_data(as_text=True).find("获取验证码") == -1


def test_literal_search_and_snapshot_isolation(app):
    with app.app_context():
        db = get_db()
        with db:
            first = save_snapshot(db, "300059", "historical", prepare_comments([
                ("100% 涨停", "2023-08-31T09:00"), ("100 点 利空", "2023-09-01T08:00"),
                ("亏损", "2023-09-01T10:00"),
            ]))
            save_snapshot(db, "000001", "import", prepare_comments([("新期次", "2024-01-01T10:00")]))
    client = app.test_client()
    assert client.get("/api/search").json["data"][0]["comment_text"] == "新期次"
    result = client.get("/api/search", query_string={"snapshot": first, "comment_text": "100%", "limit": 1})
    assert result.json["count"] == 1
    assert result.json["data"][0]["comment_text"] == "100% 涨停"
    page = client.get(f"/api/search?snapshot={first}&page=2&limit=1")
    assert page.json["count"] == 3 and page.json["data"][0]["comment_text"] == "100 点 利空"
    result = client.get(f"/api/charts/main_wordcloud?snapshot={first}&day=2023-08-31")
    assert ["涨停", 1] in result.json["data"]


def test_csv_gb18030_and_final_day(app, tmp_path):
    csv = tmp_path / "old.csv"
    csv.write_bytes(",comment_text,comment_date,comment_time\n0,大涨,12-31 00:21,12-31\n"
                    "0,亏损,2024-01-01 08:00,01-01\n".encode("gb18030"))
    prepared = prepare_comments(read_csv_comments(csv, 2023))
    assert len(prepared) == 2
    assert prepared[0][2:4] == (1, 0)
    assert prepared[1][2:4] == (0, 1)
    result = app.test_cli_runner().invoke(args=["import-comments", str(csv), "--symbol", "300059", "--year", "2023"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        db = get_db()
        snapshot = db.execute("SELECT * FROM snapshots").fetchone()
        daily = dashboard(db, snapshot)
        assert [(day["day"], day["total"]) for day in daily] == [("2023-12-31", 1), ("2024-01-01", 1)]
        assert chart_data(db, snapshot, "kline") == []


def test_parser_pairs_records_and_infers_year():
    now = datetime(2026, 1, 2, 12)
    source = """
    <div class="listitem"><div class="title"><a>标题甲</a></div><div class="update">12-31 10:30</div></div>
    <div class="listitem"><div class="title">无日期</div></div>
    <div class="listitem"><div class="title">标题乙</div><div class="update">今天 09:00</div></div>
    <a class="nextp" href="/list,300059,f_2.html">下一页</a>
    """
    rows, next_link = parse_page(source, now)
    assert rows == [("标题甲", datetime(2025, 12, 31, 10, 30)), ("标题乙", datetime(2026, 1, 2, 9))]
    assert next_link == "/list,300059,f_2.html"


def test_crawler_paginates_and_filters(monkeypatch):
    monkeypatch.setattr("stockdesk.crawler.china_now", lambda: datetime(2026, 1, 4, 12))
    monkeypatch.setattr("stockdesk.crawler.sleep", lambda _seconds: None)
    fetched = []

    def download(_session, url):
        fetched.append(url)
        if len(fetched) == 1:
            return ('<table><tr><td>0</td><td>0</td><td>当日讨论</td><td>01-04 10:00</td></tr></table>'
                    '<a rel="next" href="/list,300059,f_2.html">下一页</a>')
        return '<table><tr><td>0</td><td>0</td><td>更早讨论</td><td>01-01 10:00</td></tr></table>'

    monkeypatch.setattr("stockdesk.crawler.download", download)
    rows, note = fetch_discussions("300059", datetime(2026, 1, 2), 5)
    assert len(fetched) == 2 and note == ""
    assert rows == [("当日讨论", "2026-01-04T10:00")]


def test_job_progress_conflict_and_graceful_quote_failure(app, monkeypatch):
    running, release = Event(), Event()

    def collect(*_):
        running.set()
        assert release.wait(4)
        return [("大涨", "2024-01-02T09:00")], ""

    def no_prices(*_):
        raise CrawlError("行情暂不可用。")

    app.config.update(DISCUSSION_COLLECTOR=collect, PRICE_COLLECTOR=no_prices)
    first = app.test_client()
    other = app.test_client()
    assert register(first).status_code == 201
    assert register(other, "13912345678").status_code == 201
    assert login(first, monkeypatch).status_code == 200
    assert login(other, monkeypatch, "13912345678").status_code == 200
    payload = {"input_code": "300059", "last_day": "2024-01-01T00:00"}
    first.get("/main_page")
    other.get("/main_page")
    accepted = post(first, "/receive_code", payload)
    assert accepted.status_code == 202 and running.wait(3)
    job_id = accepted.json["job_id"]
    try:
        assert post(other, "/receive_code", payload).status_code == 409
        assert other.get(f"/progress/?job_id={job_id}").status_code == 404
        assert first.get("/progress/").json["state"] == "running"
    finally:
        release.set()
    finished = wait_job(first, job_id)
    assert finished["state"] == "succeeded" and finished["n"] == 5
    assert "未取得行情" in finished["message"]
    assert first.get(finished["result_url"]).status_code == 200
    assert first.get("/api/search").json["count"] == 1


def test_failed_job_preserves_previous_snapshot_and_allows_retry(app, monkeypatch):
    client = app.test_client()
    assert register(client).status_code == 201
    assert login(client, monkeypatch).status_code == 200
    client.get("/main_page")
    with app.app_context():
        db = get_db()
        with db:
            save_snapshot(db, "300059", "historical", prepare_comments([("原数据", "2023-08-01T08:00")]))

    def fail(*_):
        raise CrawlError("数据源不可用。")

    app.config["DISCUSSION_COLLECTOR"] = fail
    payload = {"input_code": "300059", "last_day": "2024-01-01T00:00"}
    assert post(client, "/receive_code", {**payload, "input_code": "../abc"}).status_code == 400
    first = post(client, "/receive_code", payload).json["job_id"]
    assert wait_job(client, first)["state"] == "failed"
    assert client.get("/api/search").json["data"][0]["comment_text"] == "原数据"
    second = post(client, "/receive_code", payload)
    assert second.status_code == 202
    assert wait_job(client, second.json["job_id"])["state"] == "failed"


def test_persistent_secret(tmp_path):
    config = {"DATABASE": str(tmp_path / "persistent.sqlite"), "SEED_SAMPLE": False, "SECRET_KEY": None}
    assert create_app(config).secret_key == create_app(config).secret_key


def test_repository_sample_starts_offline(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "sample.sqlite"), "SEED_SAMPLE": True})
    client = app.test_client()
    assert client.get("/api/search").json["count"] == 2979
    assert len(client.get("/api/charts/kline").json["data"]) == 6
    assert client.get("/page_all").status_code == 200
