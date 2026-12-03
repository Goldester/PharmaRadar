FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PHARMARADAR_HOME=/workspace
WORKDIR /app
COPY . .
RUN test -f pharmaradar/static/THIRD_PARTY_NOTICES.txt \
    && apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && python -m pip install --no-cache-dir '.[explain]' \
    && python tools/python_notices.py /app/PYTHON_NOTICES.txt \
    && mkdir /workspace && chown 10001:10001 /workspace
USER 10001:10001
CMD ["python", "-m", "pharmaradar", "--port", "8765", "--no-browser"]
