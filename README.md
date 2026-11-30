# 航空气象情报协作台

观测站、气象中心和签派员协同采集气象观测数据、编制航线预警报告、发布航班简报并进行情报质量评估与归档。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
| 观测站点 | `station` | 站点 | 站点名称、站点代码、经纬度 |
| 气象观测 | `observation` | 观测记录 | 观测站点、气温、气压 |
| 气象报告 | `report` | 报告单 | 报告类型、发布单位、有效时段 |
| 航线预警 | `route_alert` | 预警单 | 航线编号、预警类型、影响航段 |
| 航班简报 | `flight_briefing` | 简报 | 航班号、起降机场、计划时刻 |
| 仪器管理 | `instrument` | 仪器 | 仪器名称、型号规格、安装位置 |
| 数据校准 | `calibration` | 校准记录 | 校准对象、校准方法、原始数值 |
| 质量评估 | `quality` | 评估记录 | 评估对象、站点代码、考核时段、评估标准、数据完整率 |
| 应报计划 | `report_plan` | 应报计划 | 站点代码、考核时段、应报时刻 |
| 计分回执 | `score_receipt` | 计分回执 | 回执编号、应报数、实报数、交付对象 |
| 补评申请 | `reassess_request` | 补评申请 | 申请单号、关联回执、站点代码、考核时段 |
| 情报归档 | `archive` | 归档记录 | 归档编号、情报类型、原始数据 |
| 交叉验证 | `com_audit` | 验证记录 | 验证对象、对比来源、偏差阈值 |
| 趋势分析 | `trend_analysis` | 分析报告 | 分析对象、分析时段、分析指标 |
| 特情记录 | `incident` | 特情 | 特情类型、发生时间、影响程度 |
| 值班日志 | `shift_log` | 日志 | 值班日期、值班人员、接班人员 |
| 设备运维 | `capacity` | 设备 | 设备名称、所属站点、上次保养 |
| 数据同步 | `data_sync` | 同步记录 | 同步来源、同步对象、同步频率 |
| 预警发布 | `notification` | 发布记录 | 预警内容、发布范围、发布渠道 |
| 人员培训 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 手册维护 | `regulation` | 手册 | 手册名称、版本号、修订日期 |
| 系统集成 | `integration` | 集成记录 | 集成对象、对接协议、数据格式 |
| 周期复盘 | `review_cycle` | 复盘记录 | 复盘周期、覆盖范围、数据准确率 |

## 约定

- 全部模块共享 `frontend/src/views/WorkbenchView.vue` 和一套资源路由。
- 后端各业务模块位于 `backend/app/services/`，业务字段及动作由各服务声明。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 站点完整率计分规则

- **分母**：完整率只取该站点该考核时段「已下达」应报计划中的应报时刻数，
  不同站点、不同考核时段各自计分，互不混用。
- **分子**：应报时刻中至少有一条「已审核」观测的时刻数；同一站点同一时刻
  重复提交的观测只算一次实报，重传不能掩盖漏报。
- **签认交付**：专员在质量评估执行「签认评估」时按上口径计分，系统生成
  计分回执交付气象中心；回执冻结交付时的应报数、实报数与观测快照，
  之后的迟审、重传、补评都不改写已交付回执，可随时还原交付口径。
- **迟审补评**：与签认同时或之后提交的迟到审核不计入本次回执；值班员在
  `GET /api/cross/quality/receipts/{id}/recheck` 核对回执（交付快照 vs
  当前实报），当前实报超过最新交付实报即具备补评资格，可登记补评申请；
  申请受理后「办理补评」回到原评估时段按原应报计划重评，交付补评回执。
- 实时口径查询：`GET /api/cross/quality/completeness/{station}?period=...`。

