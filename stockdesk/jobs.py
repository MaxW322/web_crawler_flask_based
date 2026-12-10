from contextlib import closing
from datetime import datetime
from threading import Thread
from uuid import uuid4

from .analysis import prepare_comments
from .crawler import CrawlError, fetch_discussions, fetch_prices
from .storage import connect, get_db, save_snapshot


def enqueue(app, owner, symbol, start):
    job_id = uuid4().hex
    db = get_db()
    with db:
        result = db.execute(
            "INSERT INTO jobs(id, owner, symbol, start_at, status, stage) "
            "SELECT ?, ?, ?, ?, 'queued', '等待启动' "
            "WHERE NOT EXISTS (SELECT 1 FROM jobs WHERE status IN ('queued', 'running'))",
            (job_id, owner, symbol, start.isoformat(timespec="minutes")),
        )
    if not result.rowcount:
        return None
    try:
        Thread(target=run_job, args=(app, job_id), daemon=True, name=f"crawl-{job_id[:8]}").start()
    except RuntimeError:
        app.logger.exception("Unable to start crawl job %s", job_id)
        with db:
            update_job(db, job_id, "failed", "启动失败", 0, "抓取任务启动失败，请重试。")
    return job_id


def update_job(db, job_id, status, stage, step, message=""):
    result = db.execute(
        "UPDATE jobs SET status=?, stage=?, step=?, message=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND status IN ('queued', 'running')",
        (status, stage, step, message, job_id),
    )
    if result.rowcount != 1:
        raise CrawlError("任务已结束。")


def run_job(app, job_id):
    step = 0
    with closing(connect(app.config["DATABASE"])) as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None or row["status"] != "queued":
            return
        symbol = row["symbol"]
        start = datetime.fromisoformat(row["start_at"])
        try:
            with db:
                step = 1
                update_job(db, job_id, "running", "读取股吧", step)
            collector = app.config.get("DISCUSSION_COLLECTOR", fetch_discussions)
            comments, note = collector(symbol, start, app.config["MAX_CRAWL_PAGES"])
            with db:
                step = 2
                update_job(db, job_id, "running", "统计情绪词", step)
            prepared = prepare_comments(comments)
            if not prepared:
                raise CrawlError("没有可保存的评论。")
            with db:
                step = 3
                update_job(db, job_id, "running", "读取行情", step)
            price_collector = app.config.get("PRICE_COLLECTOR", fetch_prices)
            try:
                prices = price_collector(symbol, start)
            except CrawlError as error:
                app.logger.warning("Quote lookup failed for job %s: %s", job_id, error)
                prices = []
            if not prices:
                note = " ".join(filter(None, (note, "本次未取得行情，评论分析仍可查看。")))
            with db:
                step = 4
                update_job(db, job_id, "running", "保存结果", step)
            with db:
                snapshot = save_snapshot(db, symbol, "crawl", prepared, prices, note)
                db.execute("INSERT INTO job_results VALUES (?, ?)", (job_id, snapshot))
                update_job(db, job_id, "succeeded", "抓取完成", 5, note)
            app.logger.info("Crawl job %s completed (%s, %d records)", job_id, symbol, len(prepared))
        except Exception as error:
            message = str(error) if isinstance(error, CrawlError) else "抓取任务失败，请稍后重试。"
            if isinstance(error, CrawlError):
                app.logger.warning("Crawl job %s failed: %s", job_id, error)
            else:
                app.logger.exception("Crawl job %s failed", job_id)
            with db:
                active = db.execute(
                    "SELECT 1 FROM jobs WHERE id=? AND status IN ('queued', 'running')", (job_id,),
                ).fetchone()
                if active:
                    update_job(db, job_id, "failed", "抓取失败", step, message)


def get_job(owner, job_id=None):
    query = "SELECT jobs.*, job_results.snapshot FROM jobs LEFT JOIN job_results ON job_results.job = jobs.id "
    if job_id:
        return get_db().execute(query + "WHERE owner=? AND id=?", (owner, job_id)).fetchone()
    return get_db().execute(
        query + "WHERE owner=? ORDER BY jobs.rowid DESC LIMIT 1", (owner,),
    ).fetchone()
