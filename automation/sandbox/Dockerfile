# Runs self-contained article examples. Started with no network, no credentials,
# a read-only filesystem and an unprivileged user (see automation/sandbox_runner.py).
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.6.0 pandas==3.1.2 scikit-learn==1.10.0
USER 65534:65534
WORKDIR /tmp
