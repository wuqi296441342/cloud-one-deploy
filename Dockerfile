FROM python:3.12-slim
WORKDIR /app
COPY careers_radar/ ./careers_radar/
COPY jobs_dataset/ ./jobs_dataset/
COPY cloud_deploy/ ./cloud_deploy/
ENV PORT=10000 HOST=0.0.0.0 PYTHONUNBUFFERED=1
EXPOSE 10000
CMD ["python", "cloud_deploy/cloud_server.py"]
