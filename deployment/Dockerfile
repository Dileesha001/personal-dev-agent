FROM python:3.14-slim
WORKDIR /app
COPY personal_dev_agent/ ./personal_dev_agent/
USER 10001:10001
CMD ["python", "-m", "personal_dev_agent", "--message", "Container smoke test"]
