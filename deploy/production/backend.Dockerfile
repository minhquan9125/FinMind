ARG RUNTIME_BASE=finmind-backend:vnstock-js-20261202
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS nodefeed
WORKDIR /feed
COPY backend/market-live-js/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
FROM ${RUNTIME_BASE}
WORKDIR /app/backend
ENV PYTHONPATH=/app:/app/backend
COPY backend/requirements*.txt /tmp/finmind-requirements/
RUN pip install --no-cache-dir -r /tmp/finmind-requirements/requirements.txt -c /tmp/finmind-requirements/requirements.docker.constraints.txt
RUN rm -rf /app/backend/src /app/backend/scripts /app/backend/resources /app/backend/market-live-js
COPY backend/src /app/backend/src
COPY backend/scripts /app/backend/scripts
COPY backend/resources /app/backend/resources
COPY backend/market-live-js /app/backend/market-live-js
COPY --from=nodefeed /feed/node_modules /app/backend/market-live-js/node_modules
COPY --from=nodefeed /usr/local/bin/node /usr/local/bin/node
COPY data_pipeline /app/data_pipeline
COPY backend/tests /app/backend/tests
COPY deploy/production/news_daemon.py /app/backend/daemon.py
RUN python -m compileall -q /app/backend/src /app/backend/scripts /app/data_pipeline
ARG REVISION
RUN printf '%s\n' "$REVISION" > /app/REVISION
LABEL org.opencontainers.image.revision=$REVISION
LABEL finmind.managed-by="branch-deployer"
