from pathlib import Path

import click
from werkzeug.security import generate_password_hash

from .analysis import prepare_comments
from .crawler import SYMBOL
from .storage import get_db, read_csv_comments, save_snapshot


def register_commands(app):
    @app.cli.command("create-user")
    @click.argument("mobile")
    @click.argument("nickname")
    @click.password_option()
    def create_user(mobile, nickname, password):
        from .views import MOBILE
        if not MOBILE.fullmatch(mobile) or not 1 <= len(nickname.strip()) <= 40 or not 8 <= len(password) <= 128:
            raise click.ClickException("请输入有效手机号、昵称及 8–128 位密码。")
        db = get_db()
        with db:
            result = db.execute(
                "INSERT OR IGNORE INTO users VALUES (?, ?, ?)",
                (mobile, nickname.strip(), generate_password_hash(password)),
            )
        if not result.rowcount:
            raise click.ClickException("该手机号已存在。")
        click.echo("用户已创建。")

    @app.cli.command("import-comments")
    @click.argument("csv_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--symbol", required=True)
    @click.option("--year", required=True, type=click.IntRange(1900, 9999), help="缺少年份的旧日期所用的年份。")
    def import_comments(csv_path, symbol, year):
        if not SYMBOL.fullmatch(symbol):
            raise click.ClickException("股票代码须为六位数字。")
        try:
            rows = prepare_comments(read_csv_comments(csv_path, year))
        except (ValueError, OSError) as error:
            raise click.ClickException(f"无法读取 CSV：{error}") from error
        if not rows:
            raise click.ClickException("CSV 中没有可导入的记录。")
        db = get_db()
        with db:
            snapshot = save_snapshot(db, symbol, "import", rows, note="来自导入的评论 CSV。")
        click.echo(f"期次 {snapshot} 已导入 {len(rows)} 条评论。")

    @app.cli.command("migrate-mysql-users")
    @click.option("--host", default="127.0.0.1", show_default=True)
    @click.option("--port", default=3306, show_default=True)
    @click.option("--database", default="web_project", show_default=True)
    @click.option("--user", required=True)
    @click.password_option(confirmation_prompt=False)
    def migrate_mysql_users(host, port, database, user, password):
        try:
            import pymysql
        except ImportError as error:
            raise click.ClickException("请先安装 PyMySQL。") from error
        from .views import MOBILE
        try:
            with pymysql.connect(host=host, port=port, user=user, password=password,
                                 database=database, charset="utf8mb4", connect_timeout=5,
                                 read_timeout=10) as source:
                with source.cursor() as cursor:
                    cursor.execute("SELECT mobile, nickname, password FROM admin")
                    rows = cursor.fetchall()
        except pymysql.MySQLError as error:
            raise click.ClickException("无法读取旧 MySQL 用户，请检查连接与权限。") from error
        db = get_db()
        with db:
            count = 0
            for mobile, nickname, old_password in rows:
                if MOBILE.fullmatch(str(mobile)) and nickname and old_password:
                    result = db.execute(
                        "INSERT OR IGNORE INTO users VALUES (?, ?, ?)",
                        (str(mobile), nickname, generate_password_hash(str(old_password))),
                    )
                    count += result.rowcount
        click.echo(f"已迁移 {count} 个用户，已有账号保留原密码。")

    @app.cli.command("recover-jobs")
    @click.option("--confirm-stopped", is_flag=True, help="确认所有 Web 进程已停止。")
    def recover_jobs(confirm_stopped):
        if not confirm_stopped:
            raise click.ClickException("请先停止所有 Web 进程，再用 --confirm-stopped 重置中断任务。")
        db = get_db()
        with db:
            result = db.execute(
                "UPDATE jobs SET status='failed', stage='运行中断', message='请重新发起抓取。', "
                "updated_at=CURRENT_TIMESTAMP WHERE status IN ('queued', 'running')",
            )
        click.echo(f"已标记 {result.rowcount} 个中断任务。")
