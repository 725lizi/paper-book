# 纸书智伴 M0 · 电子-崔铭阳 交付镜像（备选部署方式）
#
# 说明：本机未安装 Docker，本文件作为换机器 / 多服务编排的备选；
# 日常演示优先用 deploy/scripts/start.cmd（零依赖、双击即起）。
# 装好 Docker 后在交付根目录执行：
#     docker compose -f deploy/docker-compose.yml up -d --build
#
FROM python:3.12-slim

LABEL org.opencontainers.image.title="paperbook-cmy" \
      org.opencontainers.image.description="纸书智伴 M0 设备探针/延迟埋点/降级演练 mock 服务" \
      org.opencontainers.image.version="0.1.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY cmy/ /app/cmy/
COPY web/ /app/web/
COPY configs/ /app/configs/
COPY tools/ /app/tools/
COPY tests/ /app/tests/
COPY assets_ledger.csv /app/assets_ledger.csv
COPY deploy/ /app/deploy/

RUN mkdir -p /app/logs /app/reports \
    && adduser --disabled-password --gecos "" appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import json,sys,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8765/health',timeout=2)); sys.exit(0 if d.get('ok') else 1)"

# 容器里必须监听 0.0.0.0，否则宿主机访问不到
CMD ["python", "-m", "cmy.cli", "serve", "--host", "0.0.0.0", "--port", "8765", "--quiet"]
