from contextlib import closing
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    mobile TEXT PRIMARY KEY, nickname TEXT NOT NULL, password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL,
    source TEXT NOT NULL, note TEXT NOT NULL, prices TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY, snapshot INTEGER NOT NULL REFERENCES snapshots(id),
    text TEXT NOT NULL, posted_at TEXT NOT NULL, positive INTEGER NOT NULL,
    negative INTEGER NOT NULL, tokens TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS comments_snapshot_date
    ON comments(snapshot, posted_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, symbol TEXT NOT NULL,
    start_at TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_job
    ON jobs ((1)) WHERE status IN ('queued', 'running');
CREATE TABLE IF NOT EXISTS job_results (
    job TEXT PRIMARY KEY REFERENCES jobs(id), snapshot INTEGER NOT NULL REFERENCES snapshots(id)
);
CREATE TABLE IF NOT EXISTS challenges (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, digest TEXT NOT NULL,
    identifier TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def read_csv_comments(path, year):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not {"comment_text", "comment_date"}.issubset(reader.fieldnames or []):
        raise ValueError("CSV 缺少 comment_text 或 comment_date 列")
    comments = []
    for row in reader:
        value = (row["comment_text"] or "").strip()
        stamp = (row["comment_date"] or "").strip()
        if not value or not stamp:
            continue
        try:
            moment = datetime.fromisoformat(stamp)
        except ValueError:
            moment = datetime.strptime(f"{year}-{stamp}", "%Y-%m-%d %H:%M")
        comments.append((value, moment.replace(tzinfo=None).isoformat(timespec="minutes")))
    return comments


def historical_prices(path):
    html = path.read_text(encoding="utf-8")
    option = html.split("var option_", 1)[1].split(" = ", 1)[1]
    data, _ = json.JSONDecoder().raw_decode(option)
    return list(zip(data["xAxis"][0]["data"], data["series"][0]["data"]))


def initialize(config, root):
    path = Path(config["DATABASE"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        if not config["SEED_SAMPLE"]:
            return
        if db.execute("SELECT 1 FROM settings WHERE key = 'sample_loaded'").fetchone():
            return
        csv_path = root / "output" / "data_300059.csv"
        if not csv_path.is_file():
            return
        from .analysis import prepare_comments
        prepared = prepare_comments(read_csv_comments(csv_path, 2023))
        prices_path = root / "templates" / "graphic" / "kline_300059.html"
        prices = historical_prices(prices_path) if prices_path.is_file() else []
        db.execute("BEGIN IMMEDIATE")
        marker = db.execute("INSERT OR IGNORE INTO settings VALUES ('sample_loaded', '1')")
        if marker.rowcount and prepared:
            save_snapshot(db, "300059", "historical", prepared, prices)


def save_snapshot(db, symbol, source, comments, prices=(), note=""):
    snapshot = db.execute(
        "INSERT INTO snapshots(symbol, source, note, prices) VALUES (?, ?, ?, ?)",
        (symbol, source, note, json.dumps(prices)),
    ).lastrowid
    db.executemany(
        "INSERT INTO comments(snapshot, text, posted_at, positive, negative, tokens) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ((snapshot, text, stamp, positive, negative, json.dumps(tokens, ensure_ascii=False))
         for text, stamp, positive, negative, tokens in comments),
    )
    return snapshot


def snapshot_for(snapshot_id=None):
    db = get_db()
    if snapshot_id is not None:
        return db.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    return db.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()


def search(snapshot, keyword, page, limit):
    db = get_db()
    where = "WHERE snapshot = ?"
    params = [snapshot]
    if keyword:
        where += " AND instr(lower(text), lower(?)) > 0"
        params.append(keyword)
    count = db.execute(f"SELECT count(*) FROM comments {where}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT text, posted_at FROM comments {where} "
        "ORDER BY posted_at DESC, id DESC LIMIT ? OFFSET ?",
        [*params, limit, (page - 1) * limit],
    ).fetchall()
    return count, rows
