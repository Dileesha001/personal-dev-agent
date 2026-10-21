FROM python:3.14.7-slim@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d
LABEL personal-dev-agent.worker.version="2"
COPY bootstrap.py /opt/worker/bootstrap.py
COPY collect.py /opt/worker/collect.py
USER 10001:10001
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/python", "-I", "-B", "/opt/worker/bootstrap.py"]
