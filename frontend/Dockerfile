# =============================================================================
# 职业卫生智能管理系统 · 前端镜像（Vite 构建 + Nginx 托管）
# 构建：docker build -t oh-frontend ./frontend
# 说明：
#   * 多阶段构建：node:22-alpine 执行 npm install + npm run build（tsc --noEmit + vite build）；
#   * 产物 dist 交由 nginx:1.27-alpine 托管，/api、/health、/metrics 反代 backend:8000；
#   * VITE_* 为编译期注入的公开前端变量（会打进 JS 包，禁止放任何服务端密钥），
#     默认留空：认证凭证可在页面右上角运行时录入（src/stores/authStore.ts）。
# =============================================================================

# ---- 阶段 1：构建 -----------------------------------------------------------
FROM node:22-alpine AS builder

WORKDIR /app

# 依赖清单先行拷贝，利用 Docker 层缓存
COPY package.json ./
# 注：仓库暂未提交 package-lock.json，故用 npm install；提交 lockfile 后建议改为 `npm ci`
RUN npm install --no-audit --no-fund

# 构建期公开变量（均为可选项，留空即走同源 /api 相对路径）
ARG VITE_API_BASE_URL=""
ARG VITE_API_KEY=""
ARG VITE_AUTH_TOKEN=""
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_API_KEY=$VITE_API_KEY \
    VITE_AUTH_TOKEN=$VITE_AUTH_TOKEN

COPY . .
RUN npm run build

# ---- 阶段 2：运行 -----------------------------------------------------------
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

# 探活：本机首页可访问即视为健康（busybox wget）
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1

CMD ["nginx", "-g", "daemon off;"]
