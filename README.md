# PatrolX 巡检系统

PatrolX 是一个面向系统维护场景的**离线巡检系统**：不连接被检系统、不做在线采集，用户将预先收集好的数据打包上传，系统对包内数据执行规则化巡检，输出契约化结果与 HTML 报告。

当前活动普通巡检规则仅保留 `kpi.measurement_units`。告警、配置、日志、资源和话统类规则的实现已下线；历史任务中的既有结果仍可按原内容只读查看，但不能重新启停、重跑或重建。包解压、分类、台账归档和证据保留能力不受规则收缩影响。

设计文档见 [docs/architecture.md](docs/architecture.md)，Agent 开发约定见 [AGENTS.md](AGENTS.md)，长期项目约束见 [`.specify/memory/constitution.md`](.specify/memory/constitution.md)。

## 快速开始

在线服务只有一个启动入口：

```bash
python run_online.py
```

首次运行会自动创建 `.venv`，按 `requirements-lock.txt` 精确安装后端依赖。每天首次启动会
删除并重建 `.venv`，当天后续启动复用同一环境；每次启动都会校验 Python 版本、标准安装标记、
锁文件指纹和 `system-site-packages=false`。后端始终由 `.venv` 中的 Python 启动，不会读取或
回退到宿主机全局依赖。重建不保留旧环境备份；删除、安装或校验失败时启动器直接报错退出。

启动参数直接传给 `run_online.py`，例如关闭后端自动重载：

```bash
python run_online.py --no-reload
```

其他开发与验证命令按需使用：

```bash
python main.py                              # 本地调试：扫描 local_run/
python build.py verify                      # 全流程验证：扫描 uploads/
python build.py verify-one --rule <code>    # 单规则重跑
python build.py contract                    # 导出/校验 OpenAPI
python build.py gen-web-api                 # 生成前端 API 客户端
python build.py test                        # pytest
python build.py lint                        # Ruff check + format check
```

`python build.py install` 是构建和 CI 使用的底层环境维护命令；在线启动不要求单独执行它。
`fcntl` 是 POSIX 标准库模块，不是 pip 依赖；Windows 上由系统级 `msvcrt` 提供等价文件锁，
请勿执行 `pip install fcntl`。

### 任务 ID 规则

在线和离线使用统一格式：`task-<包名清洗后的标识>`，同一包 → 同一任务 → 同一输出目录。

```text
sample.zip → task-sample
```

### 规则调试闭环

```text
1. `python build.py verify`       → 全流程跑完，数据准备好
2. `python run_online.py`          → 启动 Web
3. 浏览器打开前端                  → 看到任务结果
4. 改规则代码                      → 只改目标规则逻辑
5. `python build.py verify-one --rule xxx` → 秒级重跑该规则
6. 浏览器刷新                      → 直接看到最新效果
```

单条规则在数据未准备时会 SKIP 并提示先执行全量巡检，不会回溯解压。

### 重复上传

在线重复上传同一个包时，若包 checksum 一致则复用既有任务现场；若 checksum 不同则返回 `409 package_checksum_conflict`，不会删除或覆盖既有任务。

前端技术栈：React + TypeScript + Vite + Ant Design + ECharts；API 客户端由契约自动生成：

```bash
python build.py gen-web-api    # 由 docs/api/openapi.yaml 重新生成 web/src/api/client.ts
```

页面：任务列表（上传/重跑/删除）、任务详情（摘要/规则分组/单规则重跑）、规则详情（指标图表/发现/建议）、报告预览（iframe）、执行日志、规则管理（只读）、数据字典。本地与在线模式共用同一套页面与 API。

## 用户与认证

系统支持访客浏览与任务执行；基础指标分类和 KPI 动态口径等配置修改仅管理员可操作。账号不支持在线注册，管理员可在 Web 页面的「用户管理」中创建用户、重置密码、调整角色或删除用户。

首次部署可用脚本初始化默认管理员；目标管理员已存在时，脚本会直接重置该管理员密码，并使其旧登录会话失效：

```bash
.venv/bin/python scripts/create_default_admin.py --username admin --password '请输入至少 8 位密码'
```

脚本会检查目标用户名；目标用户不是管理员、或已有其他管理员但目标账号不存在时会报错。也可以通过环境变量传入密码：

```bash
PATROLX_INITIAL_ADMIN_PASSWORD='请输入至少 8 位密码' .venv/bin/python scripts/create_default_admin.py
```

Docker 部署可执行：

```bash
docker compose exec api python scripts/create_default_admin.py --username admin --password '请输入至少 8 位密码'
```

## 可观测

- `GET /healthz`：健康检查；`GET /metrics`：Prometheus 指标（任务/规则计数、任务耗时直方图）。
- 日志：structlog 结构化日志——开发环境彩色控制台，`PATROLX_ENV=production` 或 `PATROLX_LOG_JSON=1` 时输出 JSON；级别用 `PATROLX_LOG_LEVEL` 覆盖（默认 dev=DEBUG / prod=INFO）。
- 任务执行日志独立落盘：`output/<task_id>/execution.log`（JSON Lines，前端「执行日志」页查看）。

## 容器化部署（Docker 可选）

```bash
docker compose up --build -d    # 构建并启动（8000 端口；uploads/output/data 挂载持久卷）
```

镜像基于 `python:3.12-slim`，默认以生产模式启动（`PATROLX_ENV=production`、JSON 日志）。已内置健康检查。

## 常用命令

```bash
python build.py contract       # 校验 OpenAPI 契约
python build.py test           # 运行 pytest
python build.py lint           # Ruff check + format check
python build.py verify         # 本地全流程
python build.py web-install    # 安装前端依赖
python build.py web-build      # 构建前端
python build.py e2e-install    # 首次安装 E2E 浏览器
python build.py e2e            # Playwright UI/API 端到端
```
