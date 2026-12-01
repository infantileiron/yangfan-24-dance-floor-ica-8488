# 踏汐舞台·压力舞板信号拆分

把联体排练舞板的混合压力读数拆成左右区域脚步信号，给音响组生成触发对照表。

踏汐舞台互动装置组，7 人维护 4 套巡演压力舞板。排练时四个公共拉桥传感头同时感知左右舞板。技术员人工逐拍对照参考压力垫，把候选触发分别填入左右区。

- 空间串扰让独踩被登记为双区触发。
- 逐场换线后传感头权重变化，旧固定组合失准。
- 只有顺序触发清单的结果才可导入音响控制流程。

**上游** 四路去零的压力传感头读数，以及标定和留出阶段两块独立压力垫的参考值。

**下游** 音响编程员取得左右区强度、双触发候选、静默拍号与每个通道的 cue 清单。

## 业务接口

| 模块 | 接口 |
|---|---|
| 舞板读数版本 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 双机分录版本 | `POST /api/stamp-datasets` 登记舞板机/压力垫机分开录制的逐拍数据，`GET /api/datasets/{id}/stamp-csv` 导出 |
| 压力解混运行 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 左右区触发结果 | `GET /api/domain/sound-cues/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 音响 cue 通道表 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 按幕对拍运行 | `POST /api/scene-runs` 按幕提交双机对拍解混，`GET /api/scene-runs/{id}` 读取各对法指标与待核状态 |
| 幕级音响 cue | `GET /api/domain/scene-sound-cues/{id}` 按舞板拍号输出通道表，`GET /api/scene-runs/{id}/handoff.csv` 导出已签发幕 |
| 幕级复核 | `POST /api/scene-runs/{id}/review` 按幕签发或退回，`GET /api/scene-reviews` 查询 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回记录 |

## 双机分录与按幕对拍

舞板机与压力垫机分开录制，换幕时两台钟各自归零，钟面只在同一幕内可比。乱序到达的录制数据按 `scene_id` 归组、按各机 `clock_seconds` 排序，对拍模型把压力垫时间映射到舞板时间轴：

```
pad_seconds = rate * board_seconds + offset
```

- **参考跺脚**同时踩在两机上、登记同一个舞板拍号，用于拟合钟差 `offset` 与走速 `rate`；三套对法并行：中位偏差（走速固定为 1）、最小二乘、Theil-Sen 稳健斜率。
- **留出跺脚只验收不拟合**。配对必须拍号一致且时间差不超过半拍（`60 / tempo_bpm / 2` 秒）；任一对法留出最大残差超过半拍，该对法不予交接；没有对法走通时幕记为 `failed`。
- 几套对法在参考跺脚上都偏不到半拍、解混后的触发拍却不同，幕标 `ambiguous` 待核并冻结交接（`handoff_blocked`），首选对法取 Theil-Sen 的结果供复核员核对。
- 各幕独立建单、独立交接。worker 租约过期后按幕续跑，重试上限 3 次；一幕至多一条复核记录，重试与重复提交都不会重复签发，已签发幕拒绝重算。
- 音响 cue 清单沿用舞板机 `beat_no` 作为拍号，按拍号数值排列左右通道与静默拍。

双机录制 CSV 字段：`scene_id, source(board/pad), role(reference/holdout/pending), beat_no, clock_seconds, tempo_bpm, bridge_1..4, left_ref, right_ref`。压力垫机不登记待处理拍、无桥路电压；舞板机待处理拍无参考压力。

## 模型与输入

**FastICA 两源分离与独立参考对齐**

仅用参考拍拟合两成分 FastICA。用参考压力垫的最大总绝对相关确定成分顺序，再用最小二乘固定符号、幅度与零点。留出拍独立计算每区 MAE。待处理拍的双区强度分别与阈值比较，交接表按左右通道排列。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 样本编号 | text |
| `split` | 阶段 | 参考 / 留出 / 待处理 |
| `bridge_1` | 传感头 1（mV） | -30–30 |
| `bridge_2` | 传感头 2（mV） | -30–30 |
| `bridge_3` | 传感头 3（mV） | -30–30 |
| `bridge_4` | 传感头 4（mV） | -30–30 |
| `left_ref` | 左参考压力 | -10–10 · 可空 |
| `right_ref` | 右参考压力 | -10–10 · 可空 |

运行参数 `trigger_force` 默认 1.6，范围 0.25–6。对比去零后两区的压力强度，达到阈值即列入该通道。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19503/healthz
```

API `http://127.0.0.1:19503`，OpenAPI 入口 `/docs`，数据库端口 `18003`（loopback）。
网关、FastAPI、计算 worker、MySQL 8、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19503/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `踏汐_双区压感复排_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 08:35 读取四路传感头桥式电压与独立压力垫。
2. 08:50 上传 240 参考拍、64 留出拍和 6 待处理 cue。
3. 09:03 提交 1.6 强度门槛的解混。
4. 09:05 对照留出 MAE 和两区对齐相关。
5. 09:10 核对 TX-P01 左区、TX-P02 双区和 TX-P03 静默。
6. 09:20 复核后交给音响员导入左右通道 cue 表。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次；种子同时灌入单流演示集与双机分录两幕演示集。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- 不依赖容器的测试：设置 `DATABASE_URL` 等环境变量后执行 `python -m pytest tests/`（使用 SQLite 内存库与假 Redis）。
- `backend/src/business` 存放数据生成、核心算法和业务交接：`clock_sync.py` 管按幕对拍，`scene_pipeline.py` 管幕级编排与待核裁决，`separation.py` 管 FastICA 解混；`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
