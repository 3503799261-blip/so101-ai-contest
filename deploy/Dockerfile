FROM python:3.11-slim

WORKDIR /app
COPY main.py motion.py intent.py feetech.py poses.py recordings.py simulator.py ./
COPY static/ ./static/

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8766
ENTRYPOINT ["python", "-B", "main.py", "--container", "--port", "8766"]
