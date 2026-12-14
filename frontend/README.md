# 职业卫生智能管理系统 · 前端（frontend/）

面向职业卫生技术服务机构的智能管理系统前端：**对话式 Agent 表单填报 / 报告生成 / 置信度分级审核**，Web 桌面端与 H5 移动端双端适配。

> 实现基线：仓库根《职业卫生智能填报生成需求和架构设计说明书.md》v6.0 + `docs/API契约-P0.md`（70 个 P0 接口）+ `docs/功能清单.md`（P0 = 70 条）。
> 功能点 → 页面 → API 的映射详见 [IMPLEMENTATION.md](./IMPLEMENTATION.md)。

---

## 1. 技术栈

| 组件 | 选型 |
|------|------|
| 框架 | React 18.3 + TypeScript 5.6（`strict: true`） |
| 构建 | Vite 5.4 |
| UI | Ant Design 5.21 + @ant-design/icons（CSS Modules 样式，未引入 Tailwind） |
| 路由 | React Router 6.27 |
| 状态 | Zustand 4.5（auth / session / thinking / upload 四个模块） |
| 服务端状态 | TanStack Query 5.59（列表/详情/统计；SSE 对话走事件流，不经过 Query） |
| HTTP | Axios 1.7（统一解包 `{code, message, data}`） |
| Markdown | react-markdown 9 + remark-gfm 4（SSE 逐字流式渲染） |
| 时间 | dayjs 1.11（zh-cn） |

## 2. 环境要求

- Node.js **22 LTS+**（≥20 亦可运行）
- 包管理器：npm / pnpm / yarn 任一
- 后端 FastAPI 服务（默认 `http://127.0.0.1:8000`）

## 3. 安装与启动

```bash
# 进入前端目录
cd frontend

# ---- 方式一：npm ----
npm install
npm run dev          # http://localhost:5173

# ---- 方式二：pnpm ----
pnpm install
pnpm dev

# ---- 方式三：yarn ----
yarn install
yarn dev
```

### 常用脚本

| 命令 | 说明 |
|------|------|
| `npm run dev` | 启动开发服务器（含 /api 代理） |
| `npm run build` | 先 `tsc --noEmit` 类型检查，再产出 `dist/` |
| `npm run build:only` | 跳过类型检查直接打包 |
| `npm run preview` | 本地预览构建产物 |
| `npm run typecheck` | 仅执行 TypeScript 类型检查 |
| `npm run lint` | ESLint 检查（0 warning 阈值） |
| `npm run lint:fix` | ESLint 自动修复 |
| `npm run format` | Prettier 格式化 |

## 4. 代理与后端联调

开发期 `vite.config.ts` 已配置代理，**无需处理跨域**：

| 代理路径 | 目标 | 说明 |
|---------|------|------|
| `/api` | `http://127.0.0.1:8000` | 全部业务接口 |
| `/health` | `http://127.0.0.1:8000` | 健康检查（SYS-01） |

修改后端地址的两种方式：

```bash
# 1) 环境变量（优先）
VITE_PROXY_TARGET=http://192.168.1.10:8000 npm run dev

# 2) 直接编辑 vite.config.ts 中 backendTarget 默认值
```

`VITE_API_BASE_URL` 留空时走代理；若设置为完整地址（如 `https://api.example.com`），则直连该地址（需后端开启 CORS）。

## 5. 环境变量

| 变量 | 说明 | 默认 |
|------|------|------|
| `VITE_API_BASE_URL` | API 基础地址；留空走 vite proxy | 空 |
| `VITE_API_KEY` | 服务端 API Key，注入 `X-API-Key` 请求头 | 空 |
| `VITE_AUTH_TOKEN` | JWT，注入 `Authorization: Bearer <token>` | 空 |
| `VITE_PROXY_TARGET` | 开发代理目标 | `http://127.0.0.1:8000` |

> 质量红线：**密钥只存环境变量或浏览器本地，不入库、不入日志。**
> 页面左下角（Web）/ 右上角（H5）「接口凭证」支持运行时录入 API Key / Token（仅写 localStorage），便于联调，不会随请求写入数据库或后端日志。

## 6. H5 移动端预览

布局按响应式断点自动切换：**≥768px 为桌面（左侧边栏 + 内容区）**，**<768px 为 H5（顶部栏 + 底部导航）**，无需单独构建。

```bash
npm run dev
```

- **同局域网手机**：`npm run dev` 已设 `server.host: true`，按终端提示的 Network 地址（如 `http://192.168.x.x:5173`）在手机浏览器打开。
- **本机模拟**：Chrome DevTools → `Ctrl+Shift+M`（设备工具栏）→ 选择 iPhone / Android 机型。

H5 端行为差异：

| 维度 | Web | H5 |
|------|-----|----|
| 布局 | 侧边栏 + 内容区（多栏） | 底部导航 + 内容区（单栏，「更多」收纳其余菜单） |
| Agent 对话 | 左侧会话列表常驻 | 会话列表抽屉 / 沉浸式对话 |
| 思考过程面板 | 右侧抽屉 | 底部抽屉（62% 高度） |
| 资料上传 | 拖拽 + 点击 | 点击选择（可调起相机/相册） |
| 表单预览 | 完整预览 + 独立操作按钮 | 卡片式简化预览 + 滑动 |

## 7. 目录结构

```
frontend/
├── index.html / package.json / vite.config.ts / tsconfig.json / .eslintrc.cjs / .prettierrc.json
├── .env.development / .env.production
└── src/
    ├── main.tsx              # 入口：Provider（ConfigProvider zhCN / QueryClient / Router）
    ├── App.tsx               # 路由表（11 个 P0 页面，路由级懒加载）
    ├── api/
    │   ├── http.ts           # Axios 封装：X-API-Key / Bearer、解包 {code,message,data}、429 降级提示、文件流下载
    │   ├── sse.ts            # SSE 客户端：fetch + ReadableStream，解析契约六类事件帧
    │   ├── task.ts           # A1~A5 检测任务
    │   ├── material.ts       # B1~B5 资料处理
    │   ├── agent.ts          # C1~C8 Agent 对话 / AI 结果
    │   ├── template.ts       # D1~D12 模板与自定义校验规则
    │   ├── report.ts         # E1~E6 报告 + F1 合规检查
    │   ├── audit.ts          # G1~G4 置信度审核
    │   ├── prompt.ts         # H1~H8 提示词版本
    │   ├── standard.ts       # I1~I6 知识库标准
    │   ├── annotation.ts     # J1~J6 标注管理
    │   ├── log.ts            # K1~K5 日志查询
    │   └── system.ts         # L1 健康检查 + M1/M2 用户偏好
    ├── types/                # 契约类型（snake_case，与 docs/API契约-P0.md 一一对应）
    ├── stores/               # authStore / sessionStore / thinkingStore / uploadStore
    ├── hooks/                # useAgentChat（SSE 编排）/ useIsMobile / useLocalTitles
    ├── utils/                # constants（枚举中文文案）/ confidence / format / download / trace
    ├── components/
    │   ├── Layout/           # AppLayout：Web 侧边栏 + H5 底部导航、凭证配置、健康徽标
    │   ├── common/           # PageContainer / QueryState / StatusTag / ConfidenceTag
    │   ├── AgentChat/        # index(组装) / SessionList / MessageList / MessageBubble / ChatInput / TemplateSelector / ChatFileUpload
    │   ├── ThinkingPanel/    # 七步推理链分步展示、可展开详情与耗时
    │   ├── FormPreview/      # SchemaRenderer（字段/表格/章节）+ FormPreview（置信度与下载）
    │   └── AuditModal/       # 审核弹窗（评分 / 明细 / 通过驳回 / 备注 / 人工修正）
    └── views/                # 11 个页面 + NotFoundPage
```

## 8. 关键交互说明

### 8.1 Agent 对话（AG-01~09）

1. 左侧「新建会话」→ 右上「选择模板」（可多选，**单次 ≤20 个，超限禁用并提示 LIM-02**）→「上传资料」（**单次 ≤10 个，超限禁用并提示 LIM-01**）。
2. 输入描述发送后，走 `POST /api/agent/chat` SSE 流式：
   `session` → `thinking` × N → `message` × N → `result` → `done` / `error`。
3. 顶栏「思考过程」开关（记忆到 Zustand localStorage），开启后七步推理链分步展示：
   `intent_recognition → template_matching → knowledge_retrieval → field_mapping → data_filling → validation → generation`，每步含状态 / 耗时 / 可展开详情；支持「历史记录」追溯（`GET /api/agent/sessions/{id}/thinking`）。
4. 生成结果以表单预览卡片内嵌对话：严格按模板 Schema 渲染字段/表格/章节，空字段保留占位并高亮，标注置信度高/中/低与审核策略；提供 **PDF 下载（P0 可用）**，Word/Excel 为 P1 占位。
5. 会话列表支持新建 / 重命名 / 删除 / 按时间分组（今天 / 昨天 / 近 7 天 / 近 30 天 / 更早）。
   > P0 契约（C2~C4）未提供会话重命名接口，重命名结果仅保存在浏览器本地，待契约扩展后接入服务端。

### 8.2 置信度分级审核（CF-01~03）

`≥0.95 自动通过 / 0.85~0.94 抽样审核 / <0.85 强制人工审核`。列表可按策略一键筛选并查看分布统计；审核弹窗含环形置信度评分、四维明细展开、填充内容与模板 Schema 对照、通过/驳回（驳回必填备注）、可选人工修正 JSON（回流 CF-04）。

## 9. 验收自查清单

- [ ] `npm run build` 通过（含 `tsc --noEmit` strict 检查）
- [ ] 桌面端（≥768px）侧边栏布局 + H5（<768px）底部导航均正常渲染
- [ ] Agent 对话 SSE 流式逐字渲染、思考过程面板可开关且 Web/H5 抽屉方向正确
- [ ] 上传超 10 个文件 / 模板超 20 个时按钮禁用并给出明确提示
- [ ] 所有列表页具备加载（Skeleton）/ 空态（Empty）/ 错误（Result + 重试）三态
- [ ] trace_id 可在日志页跨 Agent / LLM / 审核 / 任务四类日志联查
