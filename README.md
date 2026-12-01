# 生态巡护协同台

保护站、巡护员和管理局协同记录巡护路线、上报动植物观测、跟踪违法线索、评估栖息地变化并进行年度统计归档。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/JointReview.vue        联合巡查合并审核工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/joint_review.py  联合巡查合并审核接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/joint_review.py  合并审核单与原盒交接领域逻辑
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
| 巡护路线 | `patrol_route` | 路线 | 路线名称、覆盖区域、路线长度 |
| 物种观测 | `observation` | 观测记录 | 观测物种、观测数量、发现位置 |
| 违法线索 | `illegal_clue` | 线索 | 线索编号、违法类型、发现地点 |
| 栖息地评估 | `habitat` | 评估记录 | 评估区域、植被覆盖率、水源情况 |
| 红外相机 | `camera_trap` | 相机 | 相机编号、安装位置、安装日期 |
| 样本采集 | `sample` | 样本 | 样本编号、样本类型、采集地点 |
| 突发事件 | `incident` | 事件 | 事件类型、发生地点、发生时间 |
| 社区共管 | `community` | 共管记录 | 社区名称、共管区域、共管事项 |
| 装备管理 | `equipment` | 装备 | 装备名称、型号规格、配备人员 |
| 培训管理 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 气象记录 | `meteorology` | 气象数据 | 记录站点、气温、降水量 |
| 防火监测 | `fire_prevention` | 监测记录 | 监测区域、监测方式、火险等级 |
| 访客管理 | `tourism` | 访客 | 访客姓名、到访日期、到访区域 |
| 科研合作 | `research` | 合作项目 | 项目名称、合作单位、研究方向 |
| 种质保存 | `seed_bank` | 保存记录 | 物种名称、采集地点、采集数量 |
| 资金使用 | `funding` | 资金单 | 资金编号、资金来源、拨付金额 |
| 年度报告 | `report` | 报告 | 报告年份、报告类型、报告内容 |
| 志愿者管理 | `volunteer` | 志愿者 | 姓名、专业背景、服务领域 |
| 疫病监测 | `disease` | 监测记录 | 监测物种、疑似症状、样本送检 |
| 植被恢复 | `restoration` | 恢复记录 | 恢复区域、恢复面积、种植物种 |

## 联合巡查合并审核

物种观测之外另有一条合并审核入口（前端 `/joint-review`，后端 `/api/joint-review`），
用于北坡两队联合巡查的批量审核：

- 合并审核单按批次幂等，同一次批量审核重复提交只保留一张可复核的单。
- 同一次目击的多份报告按 `sighting_key` 归组，计数只计一次，报告数量合计单独留痕。
- 迟到补报并入原组时保留原审核成员和计数；属于另一时段的补报单独成组，可独立采纳。
- 只有已按采集号签收、归属已核的原盒才能作为采用依据；第二盒归属待核时只能查、
  不能算作合并依据。
- 一盒原物只有一份。已受理的现场比对和封存会签同时压在同一盒上时，第二项转为
  「未办联」，等交回或解除封存后重新打开原单、重送申请，从未办联接续。
- 现场比对和柜内封签都必须查验原封条，照片不能代替原盒。
- 原盒交割结果回写物种观测的 `审核详情`，下一次交接收按实际持盒人的签收记录安排。

示例场景：`JB-2026-1201-AM` 批次（观测 5、6 为两队早报，观测 7 为迟到补报），
首盒 `BOX-2026-1201-01`（采集号 `JC-2026-1201-01`，已由样本员周岚签收），
第二盒 `BOX-2026-1201-02`（采集号 `JC-2026-1201-02`，归属待核）。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个业务模块的领域逻辑位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
