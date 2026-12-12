# CloudFlow Tier 1: ingress / preprocessor image  ->  cloudflow-ingress:local
# Build from Project/CloudFlow:  sudo docker build -t cloudflow-ingress:local -f Dockerfile .
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY preprocessor/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY preprocessor/app.py .
RUN groupadd -g 10001 cloudflow && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin cloudflow
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
