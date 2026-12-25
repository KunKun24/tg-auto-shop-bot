# telegram BOT开发认准 @sad1881
# Telegram 自助发卡机器人 —— 标准库 + segno（纯 Python，二维码）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

# 时区数据（stats 的「今日」按本地零点计算）
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 10001 shop

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN mkdir -p /app/data && chown -R shop:shop /app
USER shop

EXPOSE 8080
VOLUME ["/app/data"]

# 健康检查：仅当配置了 PUBLIC_URL（HTTP 服务已启动）时才有意义
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=3).status==200 else 1)"

CMD ["python3", "-m", "app.main", "run"]
