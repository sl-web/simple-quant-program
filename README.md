# ETF 动量轮动策略看板

一个**只出主意、不动手**的 ETF 轮动系统：每天收盘后算出该持有什么、该买多少份，推给人，由人手动下单，再把成交价填回来算账。

对应需求文档：`../量化策略看板_需求文档.md`

---

## 快速开始

```bash
# 1. 装依赖（建议虚拟环境）
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -e .

# 2. 拉行情（默认用内置合成数据，无需联网）
etfm fetch

# 3. 看今天该买什么
etfm signal --no-push

# 4. 跑回测
etfm backtest

# 5. 启动 Web 系统（React 前端 + FastAPI）
pip install -e ".[web]"
cd frontend && npm install && npm run build && cd ..
etfm api                    # http://127.0.0.1:8000

# 6.（可选）生成离线快照，单文件 HTML
etfm dashboard
```

`etfm fetch` 正常输出 6 只标的、各 1500+ 行。若看到 `数据源 mock`，说明当前用的是合成数据。

`etfm dashboard` 会生成 `reports/dashboard.html`：零外部依赖、不依赖 JavaScript，
双击用浏览器打开即可看到总览 / 今日信号 / 持仓 / 回测报告四个模块。

---

## 目录结构

```
etf-momentum/
├── config.yaml               全部业务参数（唯一来源）
├── holdings.yaml             当前持仓镜像（首次运行自动生成，含真实资产，不入库）
├── etf_momentum/
│   ├── config.py             yaml → 强类型 dataclass
│   ├── domain.py             Target / Signal / Order / Fill / Position
│   ├── cli.py                命令行入口
│   ├── data/
│   │   ├── provider.py       行情源抽象 + 数据校验（DQ-01/04）
│   │   ├── mock_provider.py  合成行情（离线可用）
│   │   ├── akshare_provider.py
│   │   ├── store.py          parquet 缓存 + 增量更新
│   │   └── universe.py       流动性过滤（近 20 日均成交额）
│   ├── factors/
│   │   └── momentum.py       纯函数因子，无副作用
│   ├── strategy/
│   │   └── rotation.py       动量轮动 → 目标权重
│   ├── execution/
│   │   ├── sizing.py         权重差 → 份数 + 佣金（回测/实盘同源）
│   │   ├── state.py          订单状态机与合法迁移
│   │   ├── plan.py           订单身份绑定 + 幂等键 + 快照哈希
│   │   ├── guard.py          下单前硬风控（纯函数）
│   │   ├── engine.py         预览 / 确认 / 同步 / 撤单 / 对账编排
│   │   └── broker/
│   │       ├── base.py       券商适配器契约
│   │       └── paper.py      纸面撮合（可注入部分成交/超时/拒单）
│   ├── backtest/
│   │   ├── engine.py         逐日事件驱动
│   │   └── metrics.py        全部指标口径的唯一实现
│   ├── report/
│   │   ├── dashboard.py      离线快照：单文件 HTML 渲染
│   │   └── svg.py            内联 SVG 图表（净值 / 回撤 / 环形）
│   ├── api/
│   │   ├── app.py            FastAPI 路由 + SPA 静态托管
│   │   └── service.py        业务数据 → JSON（与 CLI 同源）
│   └── live/
│       ├── pipeline.py       每日信号管线
│       ├── holdings.py       持仓镜像（执行后自动回写）
│       ├── ledger.py         sqlite 记账 + 真实滑点 + 执行订单表
│       ├── killswitch.py     一键停止（文件 + DB 双写）
│       ├── positions_sync.py 成交落账与对账
│       └── notify.py         推送（console / Server酱）
├── frontend/                 React + TypeScript 前端
│   ├── src/
│   │   ├── pages/            总览 / 今日信号 / 持仓 / 回测 / 执行
│   │   ├── components/       布局、图表、回填面板、确认弹窗
│   │   └── api/              请求封装与 TanStack Query hooks
│   └── dist/                 构建产物（etfm api 自动托管）
├── data/                     parquet 缓存（自动生成）
├── db/                       sqlite（自动生成）
├── runtime/                  纸面账户 + KILL 标志（自动生成）
└── reports/                  回测输出（自动生成）
    └── dashboard.html        离线快照（etfm dashboard 生成）
```

---

## 三条核心设计

### 1. 策略层只输出权重，不输出股数

```
strategy/rotation.py  →  {510500: 0.245, 518880: 0.245, 513100: 0.21, 511010: 0.30}
execution/sizing.py   →  {买入 510500 4800 份 @ 9.72, ...}
```

换策略不动执行，换券商不动策略。这是需求文档 §5.2 FR-06 的落地。

### 2. 回测与实盘走同一条代码路径

`backtest/engine.py` 和 `live/pipeline.py` 都调用同一对函数：

```python
targets = build_targets(mom, config, tradable)      # strategy
orders  = build_orders(targets, positions, nav, ...) # execution
```

区别只在最后一步：回测里本地撮合，实盘里生成清单——可以人工下单，也可以走
`execution/engine.py` 提交给券商（纸面 / 仿真 / 实盘）。所以回测里扣的佣金和实盘付的佣金
是同一个函数算的；执行层只负责"把订单送出去"，不重算金额。

### 3. 成本是一等公民

`config.yaml` 里的 `commission_min: 5.0` 会真实影响结果：

- 单笔金额小时，佣金被最低 5 元锁死，成本占比飙升
- 订单备注会标出「触发最低佣金」
- 回测引擎在现金不足时按整手缩减，绝不允许现金为负

---

## 自动下单（执行层）

> ⚠️ 需求文档原本把「系统不具备下单能力」写成目标 G4，本节是**对该边界的显式推翻**。
> 默认 `mode: paper`（本地纸面撮合），不触达任何券商；实盘需要 `mode: live` +
> `allow_live: true` 双开关，缺一不可。

### 流程

```
生成信号 → preview（只读） → 人工确认 → 提交 → 同步回报 → 成交落账 → 对账
```

1. **preview**：算订单、绑 signal_id、跑风控、返回确认令牌（10 分钟有效）。不写订单、不连券商。
2. **confirm**：校验令牌与持仓快照 → Kill switch / 时段 / 模式闸门 → 向券商查真实资金与持仓 →
   风控二检 → **先落库 SUBMITTED 再发单** → 任一硬检查失败整批不下。
3. **sync**：轮询券商回报，收敛 PARTIAL / UNKNOWN；终态时写 trade 表并按成交回写 `holdings.yaml`。

### 风控（顺序即短路优先级）

`Kill switch → 模式双开关 → 交易时段 → 标的白名单 → 涨跌停/停牌 → 限价偏离
→ 单笔限额 → 单日累计 → 卖出持仓 → 买入资金 → 大额二次确认`

- 单笔超过上限**自动按整手拆单**（20 万账户买 30% 国债 ≈ 6 万，会拆成 2 笔）。
- 大额（默认 ≥ 3 万）要求在界面上手动输入合计金额，后端复算比对。
- `touch runtime/KILL` 或点「紧急停止」即刻阻断所有提交。

### 异常处理

| 场景 | 系统动作 |
|---|---|
| 资金不足 | 拒绝该笔，其余继续，提示缺口金额 |
| 持仓不足 | 按可卖量拒绝，提示"可卖 N 份" |
| 涨跌停 / 停牌 | 预检阻断，标注原因 |
| 废单 | 置 REJECTED，记录券商原始码，不重试 |
| 网络超时 | 置 UNKNOWN，只允许查单收敛，**绝不重发** |
| 部分成交 | 置 PARTIAL，按成交份额落账，余量可撤 |
| 重复提交 | `intent_id` 唯一约束，返回既有订单 |
| 券商维护 | 整批阻塞，接口返回 503 |

### 用法

```bash
etfm exec state                 # 模式 / 通道 / Kill switch / 限额
etfm exec preview               # 生成预览与风控结果，拿到确认令牌
etfm exec confirm --token X --amount 190705.85
etfm exec orders                # 委托列表
etfm exec sync --id 3           # 同步单笔回报
etfm exec cancel --id 3
etfm exec kill --on --reason "手动停止"
etfm exec reconcile             # 本地镜像 vs 券商
```

界面在「执行」页：生成预览 → 弹窗逐项展示订单与风控 → 大额输入确认 → 提交 →
委托列表自动轮询状态。

### 当前阶段

- **P0（已完成）**：纸面撮合全链路、四项硬风控、拆单、幂等、对账、UI、测试。
- **P1（待接）**：`QmtBroker` 券商仿真适配。需要 miniQMT 客户端与仿真账号；
  `broker/qmt.py` 按 `execution/broker/base.py` 的契约实现即可，engine 无需改动。

---

## Web 系统

完整前后端，替代静态页面：

| 层 | 技术 |
|---|---|
| 前端 | React 19 + TypeScript + Vite、React Router、TanStack Query、ECharts |
| 后端 | FastAPI + Uvicorn，复用现有回测/信号/记账模块，不重算口径 |
| 部署 | 前端构建后由 FastAPI 同端口托管，一个命令跑全栈 |

### 运行

生产模式（一个端口）：

```bash
pip install -e ".[web]"
cd frontend && npm install && npm run build && cd ..
etfm api --port 8000            # http://127.0.0.1:8000
```

开发模式（前后端分离，前端热更新，`/api` 自动代理到 8000）：

```bash
# 终端 1
etfm api --port 8000
# 终端 2
cd frontend && npm run dev       # http://127.0.0.1:5173
```

### 页面与交互

- **总览**：4 KPI、净值双线、调仓摘要、目标权重环形图、历史调仓
- **今日信号**：目标持仓表（当前/目标权重条）、调仓清单、复制清单、生成并落库
- **持仓**：汇总 + 明细，支持在页面上增删标的、改现金并保存回 `holdings.yaml`
- **回测报告**：8 个参数可直接改，点「运行回测」实时重算；指标会显示相对上一次运行的
  变化（±pp）；净值与回撤同步刷新；最近调仓明细可下钻

状态处理：全局加载态、失败重试、Toast 提示、空状态、演示数据徽章、数据过期警告。

### API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 数据源、最新日期、是否过期 |
| GET | `/api/overview` | 总览聚合（KPI、曲线、订单、目标、历史） |
| GET | `/api/signal` | 今日信号（只算不落库） |
| POST | `/api/signal/generate` | 生成并落库，供回填 |
| GET / PUT | `/api/positions` | 读取 / 保存持仓与现金 |
| GET | `/api/backtest` | 回测，支持 `momentum_window`、`top_n`、`max_risk_weight`、`commission_rate`、`commission_min`、`slippage`、`start`、`end` |
| GET | `/api/ledger/unfilled` | 待回填信号 |
| POST | `/api/ledger/fills` | 回填成交，返回真实滑点 |
| POST | `/api/data/fetch` | 更新行情缓存 |

交互式文档：`http://127.0.0.1:8000/docs`。

### 关于文档 NFR-01/02

需求文档要求"单文件、无 JavaScript"，与"复杂前端逻辑"天然冲突。现在的取舍是：

- **主系统**用 React SPA，承担参数研究、持仓编辑、成交回填等交互；
- `etfm dashboard` 保留为**离线快照**，仍然零依赖、无 JS，适合截图存档或发给别人看。

两套产物的数据口径都来自同一套后端模块，不会出现两份数字。

---

## 离线快照（etfm dashboard）

```bash
etfm dashboard                       # 生成 reports/dashboard.html
etfm dashboard --output out.html     # 指定输出路径
```

主系统是上面的 React Web 应用；这个命令生成一份**静态快照**，
是一个单文件 HTML：CSS 内联、图表是服务端生成的 SVG、不含一行 JavaScript。
适合存档、发人、或在没有服务端的机器上查看（需求文档 NFR-01/02 的原始要求）。

四个模块与文档 §5 一一对应：

| 模块 | 内容 |
|---|---|
| 总览 | 4 个 KPI（年化 / 回撤 / 夏普 / 目标仓位）、净值双线、今日调仓摘要、目标权重环形图、历史调仓 |
| 今日信号 | 目标持仓表（当前/目标权重条、动作、信号依据）、调仓清单（份数、预估佣金、最低佣金提示） |
| 持仓 | 总市值 / 总成本 / 浮动盈亏 / 仓位，以及逐标的明细 |
| 回测报告 | 参数区、8 项指标（含年换手率）、净值对比、回撤曲线、样本外提示 |

数据口径与 CLI 完全同源：指标来自 `backtest/metrics.py`，信号来自 `live/pipeline.py`，
持仓来自 `holdings.yaml`。不存在"看板另算一遍"的分叉。

已按文档 §9 修正的问题：

- **ISS-01**：副标题按 `top_n` 动态生成，不再写死"Top 2"
- **ISS-02**：目标仓位 70% 明确标注为"风险资产合计"，目标权重合计另标 100%
- **ISS-03**：总览标"调仓后目标"，持仓标"调仓前实际快照"
- **ISS-04**：mock 数据时右上角显示"演示数据"徽章，页脚附免责声明

---

## 配置说明

所有参数集中在 `config.yaml`，改完直接重跑，无需改代码。

| 参数 | 默认 | 说明 |
|---|---|---|
| `strategy.momentum_window` | 60 | 动量窗口（交易日） |
| `strategy.top_n` | 3 | 持有数量 |
| `strategy.weights` | [0.35, 0.35, 0.30] | 相对权重 |
| `strategy.max_risk_weight` | 0.70 | 风险资产上限，其余进防御仓 |
| `strategy.weight_threshold` | 0.01 | 小于 1% 的调仓不做，省手续费 |
| `cost.commission_min` | 5.0 | **对结果影响最大的参数** |
| `data.source` | mock | 改 `akshare` 接真实行情 |

### 权重推导规则

```
风险仓总权重 R = min(Σ weights[:k], max_risk_weight)
第 i 名权重     = weights[i] × R / Σ weights[:k]
防御仓权重      = 1 − R
```

所以 Top3 全入选时：24.5% / 24.5% / 21.0% + 30% 国债，合计 100%。

---

## 切换到真实数据

```bash
pip install akshare
# config.yaml 里把 data.source 改成 akshare
etfm fetch
etfm backtest
```

akshare 是第三方爬虫封装，接口会变。若报列名错误，改 `data/akshare_provider.py` 的 `COLUMN_MAP` 即可，上层无感。

---

## 日常使用

```bash
etfm signal                 # 生成信号并推送
etfm status                 # 看哪些信号还没回填
etfm fill --id 2 --price 9.05 --shares 4900 --fee 7.23   # 手工回填成交
etfm exec preview           # 自动执行的预览与风控
etfm exec confirm --token X --amount Y   # 人工确认后提交
etfm dashboard              # 生成单文件看板
```

回填后系统会算出**真实滑点** = (成交价 − 信号日收盘价) / 收盘价 × 方向系数。
这个数字积累几个月后，可以反过来校准回测里的 `cost.slippage` —— 这是回测和实盘唯一的校准点。

---

## 已知限制

| 限制 | 说明 |
|---|---|
| 仿真盘未接 | 当前只有纸面撮合；QMT 仿真适配器是 P1，需要客户端与账号 |
| 实盘默认关闭 | `mode: live` 且 `allow_live: true` 双开关才启用，防止误触真实资金 |
| 持仓需初始录入 | 首次使用要填 `holdings.yaml` 或页面录入；执行后会自动回写 |
| 停牌未处理 | 回测仍按最后价成交，会高估收益（执行层已阻断当日停牌标的） |
| 涨跌停未处理 | 文档 §4.3 要求"顺延至下一交易日"，回测未模拟（执行层只做当日阻断） |
| 无样本外自动切分 | 需手动改 `--start / --end` 验证；看板会明确标注"全样本" |

后三条是回测侧的下一轮迭代（需求文档 §10 阶段三）重点。看板不会掩盖这些限制：
样本外、演示数据、数据未更新都会在页面上显式标注。

### 已修复

- **mock 数据增量更新导致假暴跌**：`fetch` 第二次运行时，合成行情会从起始价
  重新生成当日路径（510300 曾从 7.20 跳到 3.80），净值单日 −32%，直接污染
  回撤与年化。现在 mock 一律从固定锚点生成完整路径再切片，并对缓存全量重刷。
  修复后指标与下方"验证过的输出"一致。

---

## 测试

```bash
python -m unittest discover -s tests -v
```

覆盖十类回归（共 46 个用例）：

1. mock 行情增量拉取与全量拉取价格一致（防末日价格重置的假暴跌）
2. 目标权重合计为 1，风险资产不超过 `max_risk_weight`
3. 动量全为负时全部转入防御仓
4. 离线快照 HTML 不含 `<script>`、四个模块齐全、mock 数据带演示徽章
5. API 总览与回测接口的 KPI 逐项一致（防两处口径分叉）
6. API 返回的 JSON 不含 NaN，参数覆盖生效且越界报错
7. 订单状态机：非法迁移（如 FILLED → SUBMITTED、UNKNOWN 重发）必须抛错
8. 风控逐条拒单：Kill switch、非交易时段/周末、白名单、单笔/单日限额、
   持仓不足、资金不足、涨停不买、跌停不卖、停牌、限价偏离
9. 纸面撮合：买入扣款、卖出持仓不足、部分成交、超时、模拟拒单、查单一致
10. 执行全链路：preview → confirm 后订单 FILLED、`holdings.yaml` 回写、
    trade 落账、对账无差异；令牌一次性、Kill switch 阻断、超限自动拆单

---

## 验证过的输出

```
年化收益      +8.05%
最大回撤     -13.57%
夏普比率        0.77
卡玛比率        0.59
年化波动       7.91%
周胜率        56.0%
超额收益      -2.48%
年换手率       4.20x
累计收益     +60.61%

调仓次数 69 · 成交笔数 184 · 总佣金 ¥1,291
```

以上为 **mock 合成数据**结果，只用于验证链路通畅，不代表任何真实策略表现。
接真实数据后必须重跑。
