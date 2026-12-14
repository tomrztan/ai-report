# =============================================================================
# 职业卫生智能管理系统 · 后端镜像（FastAPI + Uvicorn）
# 构建：docker build -t oh-backend ./backend
# 说明：
#   * 基础镜像 python:3.11-slim（Debian bookworm）；
#   * 系统层安装 WeasyPrint 运行库、Noto CJK 中文字体、libmagic（S7 文件类型识别）；
#   * 凭证（LLM_API_KEY / JWT_SECRET / API_KEY / LS_TOKEN）一律不经镜像注入，
#     运行时由 docker-compose.yml 的 env_file / environment 注入（见 .dockerignore 排除 .env）。
# =============================================================================

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# ---- 系统依赖 ---------------------------------------------------------------
# WeasyPrint（HTML→PDF）需要 pango / cairo / harfbuzz / gdk-pixbuf；
# fonts-noto-cjk 提供容器内中文字体（容器内无 Windows 字体，PDF_FONT_FILES 必须指向此处）。
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz0b \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        fonts-noto-cjk \
        fontconfig \
        libmagic1 \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

# ---- Python 依赖（先拷贝清单以利用层缓存）-----------------------------------
COPY requirements.txt ./
RUN pip install -r requirements.txt

# ---- 源码 -------------------------------------------------------------------
COPY . .

RUN chmod +x /app/docker-entrypoint.sh \
    && mkdir -p /app/data/uploads /app/data/reports

# ---- 运行时配置 -------------------------------------------------------------
# 容器内中文字体（fonts-noto-cjk 安装路径）；family 取文件名以命中 pdf_renderer 的 @font-face 注册
ENV PDF_RENDERER=auto \
    PDF_FONT_FILES=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc \
    PDF_FONT_FAMILY=NotoSansCJK-Regular

EXPOSE 8000

# /health 为匿名探针（app/api/router.py public_router），返回 {code:0,data:{status:...}}
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/app/docker-entrypoint.sh"]
