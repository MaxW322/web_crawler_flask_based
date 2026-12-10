# 股吧观察

基于 Flask 的股票讨论观察工具。支持股票看板、评论全文搜索、情绪词统计、K 线、词云、抓取任务和 Electron 桌面启动。

## 快速开始

需要 Python 3.11+（SQLite 3.35+）。以下命令在 Windows PowerShell 中执行。macOS 或 Linux 激活虚拟环境时使用 `source .venv/bin/activate`。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

打开 [http://127.0.0.1:5000](http://127.0.0.1:5000)。第一次运行会导入仓库附带的 2023 年 300059 评论和历史 K 线样本，可直接查看图表和搜索。用户与后续抓取结果保存在 `instance/stockdesk.sqlite3`。

发起抓取前，使用 CLI 创建本机账号：

```powershell
python -m flask --app stockdesk create-user 13800138000 "我的账号"
```

也可在启动前设置 `$env:STOCKDESK_DEMO_REGISTRATION='true'`，使用浏览器完成本机演示注册。演示验证码显示在页面上。登录使用一次性图片验证码。

## 数据流程与功能

| 页面 | 功能 |
| --- | --- |
| 股票看板 | 最新评论、抓取任务、情绪占比、词汇构成、K 线及最近一天热词 |
| 评论分析 | 日趋势、情绪净值、热度日历、逐条词频、按日热词和最近 100 条评论 |
| 评论搜索 | 当前期次内关键词匹配、结果总数及分页 |
| 登录 / 注册 | 图形验证码登录、退出、管理员创建用户及本机演示注册 |

抓取开始时间使用北京时间，精确到分钟。采集器读取东方财富股吧公开列表中的摘要或标题、页面公布的更新时间，以及同期间可用的沪深日线行情。抓取任务按顺序读取、统计、取行情并发布新期次。遇到行情源不可用时，评论分析照常保存并提示。抓取失败会保留上一个有效期次。每个数据库同一时间只运行一个抓取任务。

情绪统计沿用原仓库的词表，修正积极与消极的归类，并按日期汇总每条记录。热词使用中文二字组合与拉丁词统计。逐条情绪图展示最近 2,000 条；评论搜索包含当前期次中的全部记录。

## 旧数据迁移

导入已有 CSV 时支持 UTF-8 和 GB18030。要求含 `comment_text`、`comment_date` 两列，缺失年份的旧日期使用 `--year` 补全。

```powershell
python -m flask --app stockdesk import-comments output/data_300059.csv --symbol 300059 --year 2023
```

如需保留旧 MySQL 账号，先安装 PyMySQL，再用有旧 `admin` 表读取权限的账号运行迁移。命令会交互式读取 MySQL 密码。迁入账号可以继续使用原密码，SQLite 中保存密码哈希。

```powershell
python -m pip install "PyMySQL>=1.1,<2"
python -m flask --app stockdesk migrate-mysql-users --user your_readonly_user
```

业务页面对当前 SQLite 库操作。旧版账号种子脚本可在原始 Git 提交中查阅。

## 开发与测试

| 路径 | 职责 |
| --- | --- |
| `app.py` | 本地 Web / Electron 启动入口 |
| `stockdesk/__init__.py`、`views.py` | 应用工厂、配置、蓝图、表单及页面接口 |
| `stockdesk/crawler.py`、`analysis.py` | 来源适配、评论清洗、词频和行情 |
| `stockdesk/jobs.py`、`storage.py`、`cli.py` | 后台任务、数据存储与迁移 |
| `templates/`、`static/fluent.css`、`static/desk.js` | Fluent 风格页面、交互和本地图表 |
| `tests/` | 离线回归测试 |

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
node --check static/desk.js
node --check main.js
```

日志输出到标准错误，包含任务 ID 和来源失败原因。请求响应携带 `X-Request-ID`。可通过 `STOCKDESK_LOG_LEVEL` 调整等级。

| 环境变量 | 默认值 / 用途 |
| --- | --- |
| `STOCKDESK_DATABASE` | 默认 `instance/stockdesk.sqlite3`，更改后 Web 与 CLI 应指向同一数据库 |
| `STOCKDESK_SECRET_KEY` | 可指定固定密钥。省略时保存在本地数据库中 |
| `STOCKDESK_DEMO_REGISTRATION` | 默认 `false`，设为 `true` 后仅允许本机演示注册 |
| `STOCKDESK_SEED_SAMPLE` | 默认 `true`，设为 `false` 可跳过历史样本导入 |
| `STOCKDESK_MAX_CRAWL_PAGES` | 默认 `10`，每次任务最多访问的页数 |
| `STOCKDESK_SESSION_COOKIE_SECURE` | 默认 `false`，HTTPS 部署时设为 `true` |

后台任务由 Web 进程线程执行。应用退出时若有运行中任务，停止所有实例，再运行 `python -m flask --app stockdesk recover-jobs --confirm-stopped`，随后可重新发起任务。

### Electron（可选）

在已安装 Python 依赖的终端运行 `npm ci`、`npm start`。桌面启动器会等待 Flask 就绪后再打开窗口。若需要指定 Python，设置 `STOCKDESK_PYTHON` 为解释器绝对路径。桌面应用使用自己的用户数据目录。若要用已有 SQLite 库，停机后将其复制到 Electron 用户数据目录的 `stockdesk.sqlite3`。

`npm run dist1` 构建 Windows 安装包。目标机器仍须提供 Python 环境及 `requirements.txt` 中的依赖。

开发体检和验收口径见 [改造记录](docs/modernization.md)。
