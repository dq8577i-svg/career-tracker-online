# Career Tracker · 个人求职管理工作台

本地单用户工作台。用五个页面录入并查找岗位、记录真实投递、管理多轮面试、查看进展及工作台统计。数据保存在 SQLite，可以按当前筛选导出 CSV，也可以使用本地维护工具备份和隔离恢复。

## Windows 启动

需要 Python 3.13、Node.js 22.12 或以上、PowerShell。项目从指定根目录运行。已实测 Python 3.13.5、Node 24.15.0、npm 12.0.1 和 SQLite 3.49.1。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.lock
npm.cmd ci
npm.cmd run build
pwsh -NoProfile -File scripts/start-demo.ps1
```

服务就绪后打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。演示脚本通过终端提示设置账户 `demo` 的密码。首页点「进入演示体验」，使用演示账户登录。保留启动终端，按 Ctrl+C 停止。每次演示启动创建新的独立合成库。已有演示数据可通过 `serve` 打开原路径。API 健康检查为 `/api/health`。

## 独立空库与迁移

```powershell
$careerData = Join-Path ([IO.Path]::GetTempPath()) ("career-local-" + [guid]::NewGuid())
.\.venv\Scripts\python -m src.app init --isolated --data-dir $careerData
.\.venv\Scripts\python -m src.modules.auth issue-bootstrap --isolated --data-dir $careerData
.\.venv\Scripts\python -m src.app serve --isolated --data-dir $careerData
```

默认回环端口为 8765，使用 `--port` 可选空闲端口。显式 `init` 创建新库并应用 Alembic 迁移，已存在的库初始化失败。服务启动检查迁移版本。已经获准升级的隔离库先停机，再执行 `python -m src.app migrate --isolated --data-dir <绝对路径>`。升级前生成独立一致备份。

新建个人工作台时，在浏览器输入维护命令签发的短时初始化凭证，并创建密码。已有旧业务数据的隔离副本升级需显式加 `--legacy-owner <用户名>`，再由终端交互输入该个人账户密码。凭证在本机终端使用，避免记录到日志。

常规本地实例的默认数据位置为 `%LOCALAPPDATA%\CareerTracker\data`，发布时按授权分别执行 `init` 与 `serve`。对已有真实库的迁移、覆盖、恢复后切换等操作需单独授权。开发代理可使用 `serve --dev` 配合另一终端的 `npm.cmd run dev`，访问 127.0.0.1 的 5173 端口。

## 使用工作台

| 页面 | 操作 |
| --- | --- |
| 工作台 | 查看实际投递计数、状态分布、近期面试和最近更新，快速新增岗位。 |
| 岗位机会 | 用名称或公司搜索、组合筛选、翻页。新增时选已有公司或新建公司。可归档、恢复、预览并导出当前筛选范围。 |
| 岗位详情 | 查看原始 JD、薪资原文、备注与公司。登记实际投递和历史事实，更新状态，阅读历史，追加受控纠错。 |
| 进度看板 | 浏览七个状态组，使用与详情一致的状态操作。 |
| 面试记录 | 查看待进行、时间未定、过期及历史。安排多轮面试，改期、完成或取消，记录结果和复盘。 |

确定性重复会阻止创建。疑似重复可核对本次匹配后继续。过期版本可重新读取并核对服务器值。CSV 使用 UTF-8 BOM，含九个概要字段。完整文本随数据库备份保留。

## 备份和隔离恢复

以下示例以已经启动的空库或演示实例目录 `$careerData` 为源。备份与恢复目录使用绝对路径。

```powershell
$careerBackup = Join-Path ([IO.Path]::GetTempPath()) ("career-backup-" + [guid]::NewGuid())
$careerTarget = Join-Path ([IO.Path]::GetTempPath()) ("career-restored-" + [guid]::NewGuid())
$careerLog = Join-Path ([IO.Path]::GetTempPath()) 'career-maintenance.log'
.\.venv\Scripts\python -m src.modules.maintenance backup --isolated --data-dir $careerData --output $careerBackup |
  Tee-Object -FilePath $careerLog -Append
$careerManifest = (Get-ChildItem -LiteralPath $careerBackup -Filter '*.json').FullName
.\.venv\Scripts\python -m src.modules.maintenance verify --manifest $careerManifest |
  Tee-Object -FilePath $careerLog -Append
.\.venv\Scripts\python -m src.modules.maintenance restore-isolated --manifest $careerManifest --target $careerTarget --confirm |
  Tee-Object -FilePath $careerLog -Append
.\.venv\Scripts\python -m src.app serve --isolated --data-dir $careerTarget --port 8770
```

先核对源、清单和目标，再执行带 `--confirm` 的命令。备份发布数据库和清单两个同名文件。运维输出包含操作 ID、摘要、版本及校验结果。恢复使用空的独立临时目录，验证后在另一个回环端口读回结果。

## 测试与证据

```powershell
.\.venv\Scripts\python -m pytest -q
npm.cmd run generate:api
npm.cmd run build
npx.cmd playwright install chromium
pwsh -NoProfile -File scripts/test-browser.ps1
```

- [最终交付验收](docs/03-delivery/DELIVERY_REPORT.md)
- [需求追踪](docs/03-delivery/TRACEABILITY_MATRIX.md)
- [运行截图](docs/03-delivery/screenshots/)
- [AI 辅助工程复盘](docs/03-delivery/AI_ENGINEERING_RETROSPECTIVE.md)
- [V1.1 增量设计候选与现行行为复核](docs/06-v1.1/README.md)
- [V1.1 首批实现与隔离验收](docs/06-v1.1/IMPLEMENTATION.md)
- [V1.1 交付候选独立审查](docs/03-delivery/V11_RELEASE_REVIEW.md)
- [面试演示与技术问答](docs/03-delivery/INTERVIEW_WALKTHROUGH.md)
- [V1.2 产品交付版增量规格审查](docs/07-v1.2/README.md)
- [总 PRD](docs/00-product/PRD.md)、[审批登记](docs/04-decisions/DECISION_REVIEW.md)、[项目状态](PROJECT_STATE.json)

## 首版边界

首版为 Windows 本机单用户，回环同源访问。使用 SQLAlchemy 2.x、FastAPI、React 和 Vite。运行时无需模型密钥。首发范围包括五页及本地数据维护工具。P1、拖拽、外部招聘自动化及对外部署延后。SQLite 备份当前验证并恢复同一应用 schema 版本，旧业务库升级走独立迁移入口。验收未设性能指标门禁。
