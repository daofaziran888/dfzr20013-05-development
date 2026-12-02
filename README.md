# 婚庆策划执行平台

策划师、新人、供应商三方协作完成婚礼方案的提案设计、预算审核、流程编排和现场执行调度，确保每个环节按时落地。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 婚礼方案 | `proposal` | 方案书 | 婚礼主题、场地类型、宾客规模 |
| 场地面审 | `venue` | 场地记录 | 场地名称、可用档期、容纳人数 |
| 供应商报价 | `vendor_quote` | 报价单 | 供应商名称、服务品类、单价明细 |
| 流程彩排 | `runway` | 彩排记录 | 彩排日期、参与人员、环节时长 |
| 费用管控 | `cost_control` | 支出记录 | 费用项目、预算额度、实际支出 |
| 宾客名册 | `guest_list` | 宾客信息 | 宾客姓名、关系分类、席位安排 |
| 仪式流程 | `ceremony_flow` | 流程环节 | 环节名称、预定时间、负责人选 |
| 餐饮桌次 | `catering` | 宴席方案 | 菜单套餐、桌数安排、忌口清单 |
| 布置工程 | `decoration` | 布置方案 | 设计效果、材料清单、搭建日期 |
| 礼服试穿 | `dress_fitting` | 试穿记录 | 礼服款式、尺码修改、试穿日期 |
| 妆发造型 | `makeup` | 造型方案 | 化妆师、发型设计、试妆日期 |
| 摄影录像 | `photo_video` | 拍摄计划 | 摄影师、拍摄清单、取景地点 |
| 演出节目 | `entertainment` | 节目单 | 节目类型、表演时长、演员名单 |
| 婚车调度 | `transport` | 车辆安排 | 车辆型号、司机安排、接送路线 |
| 应急预案 | `emergency` | 应急方案 | 风险场景、备选方案、联系人 |
| 排期统筹 | `rehearsal_schedule` | 时间节点 | 任务名称、开始时间、截止时间 |
| 合同管理 | `contract` | 服务合同 | 签约方、服务内容、合同金额 |
| 善后收尾 | `post_wedding` | 收尾记录 | 归还事项、结算金额、完成日期 |

## 撤场交接（租赁物料按出库批次归还）

善后收尾下新增独立的「撤场交接」入口：左侧导航 `撤场交接`（路由 `/withdrawal`），
善后收尾工作台顶部也有入口卡片。前端为 `frontend/src/views/WithdrawalView.vue`，
后端领域逻辑在 `backend/app/services/withdrawal.py`，路由在 `backend/app/routers/withdrawal.py`，
演示台账在 `backend/app/withdrawal_demo.py`，数据仍存入统一的 SQLite JSON 仓库（模块键 `withdrawal`）。

业务闭环（严格按箱号驱动）：

1. **发布归还装车单**：撤场负责人按实际出库批次发「撤场车单」（`CC-日期-车次`），
   用车次 `seq` 排序，用实际箱号关联布置箱号台账（箱号带所属布置清单、搭建验收数量、验收结论）。
2. **司机装车上报**：箱件阶段 `待装 → 已装上`；只装车不计归还。支持 `submit_id` 幂等。
3. **搭建负责人更正清单**：复点发现下一场预留箱时，把该箱从本车卸下并打 `reserve` 标记，
   预留箱回到现场，不随离场批次扣减。
4. **布置工程受理校验**：逐箱核对「箱号存在 + 搭建验收合格 + 验收数量覆盖本单 + 已装车 + 非预留 +
   所属布置清单已确认搭建验收」，给出每箱 `releaseable` 结论与原因，形成交接单。
5. **放行出门**：只有受理结论中可放行的箱号能办理出门；同一箱不能凭同一份或两份车单重复出门
   （挂单、出门两道校验 + 箱状态兜底）。
6. **租方签收销账**：租方按实际交还箱号签收后，仓库才把对应箱号置为 `returned` 并写销账台账、
   扣减库存；已归还箱号永久保留当时所属布置清单编号快照。
7. **断网补传**：装车 / 出门 / 签收 / 更正均可带 `submit_id`，批量补传走 `POST /api/withdrawal/sync`
   并带 `event_id`；重复提交返回原回执（`replayed: true`），签收另有箱号状态兜底，绝不重复销账。

主要接口（同时挂载在 `/api/withdrawal/...` 与 `/api/post_wedding/withdrawal/...`）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/withdrawal/board` | 车单看板：车次排序、每车待装/已装/出门/签收箱件、三档验收数量、箱号台账、审计流水 |
| `POST /api/withdrawal/reset-demo` | 重置为标准试演场景（12 箱灯架已装第 1 车、DJ-07 预留、第 2 车 4 箱待装） |
| `POST /api/withdrawal/boxes` | 登记实际箱号台账 |
| `GET/POST /api/withdrawal/vehicles` | 车单列表 / 发布归还装车单 |
| `GET /api/withdrawal/vehicles/{code}` | 车单详情（含逐箱阶段与受理结论） |
| `POST /api/withdrawal/vehicles/{code}/load` | 司机装车上报（`submit_id` 幂等） |
| `POST /api/withdrawal/vehicles/{code}/correct` | 搭建负责人更正清单 / 标记下一场预留卸车 |
| `POST /api/withdrawal/vehicles/{code}/handovers` | 撤场负责人发起交接请求 |
| `POST /api/withdrawal/vehicles/{code}/accept` | 布置工程受理并按箱号校验当场可放行 |
| `POST /api/withdrawal/vehicles/{code}/depart` | 门岗放行出门（重复出门拦截） |
| `POST /api/withdrawal/vehicles/{code}/sign` | 租方签收实际交还数并按箱号销账 |
| `POST /api/withdrawal/sync` | 司机断网批量补传（`event_id` 幂等） |
| `GET /api/withdrawal/audit` | 审计事件与销账台账 |

### 标准试演与自动校验

启动后端后执行（仅用 Python 标准库）：

```bash
python3 scripts/verify_withdrawal.py
```

脚本会自动重置场景并完整走一遍：第 1 车 12 箱灯架装车 → 更正 DJ-07 为下一场
`DECO-YQ-20261203-B` 预留并卸车 → 受理校验放行 11 箱 → 拦截预留箱强行出门与跨车单重复挂单 →
第 1 车先走、租方签收实际归还 **11 箱**（重复补传不重复销账）→ 第 2 车办理剩余
`HJ-01~HJ-03、DD-01` 共 4 箱的交接签收。终态：累计归还销账 **15 箱**、DJ-07 预留留场 **1 箱**，
脚本内 60 余条不变量断言全部通过，并在结束后把看板重置回试演起点，方便在
`http://127.0.0.1:5173/withdrawal` 界面手工走查。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
