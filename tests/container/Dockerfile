ARG BASE_IMAGE=debian:12
FROM ${BASE_IMAGE} AS defaults

ENV DEBIAN_FRONTEND=noninteractive
RUN printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d \
    && chmod +x /usr/sbin/policy-rc.d \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl python3 python3-venv git jq \
    && useradd --create-home --shell /bin/bash developer \
    && install -d -o developer -g developer /home/developer/.cache /home/developer/.cache/rosetta
WORKDIR /opt/bootstrap-source
COPY bootstrap.sh setup.py ./
# Exercise the standalone-download check using a local, tracked checkout.
RUN git init -q && git add bootstrap.sh setup.py
RUN bash ./bootstrap.sh --noninteractive --profile container \
    --components default,fzf --target-user developer \
    --target-home /home/developer --report /home/developer/report.json \
    && cp /home/developer/report.json /home/developer/first-report.json \
    && chown developer:developer /home/developer/first-report.json \
    && bash ./bootstrap.sh --noninteractive --profile container \
    --components default,fzf --target-user developer \
    --target-home /home/developer --report /home/developer/report.json
COPY tests/container/verify.py /opt/verify-bootstrap.py
RUN python3 /opt/verify-bootstrap.py
COPY scripts ./scripts
COPY tests ./tests
RUN python3 -m unittest discover -s tests -p 'test_*.py'

FROM defaults AS optional-node
RUN bash ./bootstrap.sh --noninteractive --profile container \
    --components node,gemini --target-user developer --target-home /home/developer \
    --report /home/developer/node-report.json \
    && bash ./bootstrap.sh --noninteractive --profile container \
    --components node,gemini --target-user developer --target-home /home/developer \
    --report /home/developer/node-report.json \
    && python3 -c 'import json; r=json.load(open("/home/developer/node-report.json")); assert r["status"] == "ok"; assert all(c["change"] == "unchanged" for c in r["components"]); assert all(t["status"] == "ok" and t["version"] for c in r["components"] for t in c["tools"])'
