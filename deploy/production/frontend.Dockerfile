FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS builder
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG VITE_GOOGLE_CLIENT_ID
ENV VITE_GOOGLE_CLIENT_ID=$VITE_GOOGLE_CLIENT_ID
ENV VITE_API_BASE_URL=""
ENV NODE_OPTIONS="--max-old-space-size=1280"
RUN find src -name '*.test.js' -print0 | xargs -0 node --test
RUN npm run build
FROM finmind-frontend:cleanup-697e48cc
RUN rm -rf /usr/share/nginx/html/*
COPY --from=builder /app/dist /usr/share/nginx/html
ARG REVISION
RUN printf '%s\n' "$REVISION" > /usr/share/nginx/html/deployment.txt
LABEL org.opencontainers.image.revision=$REVISION
LABEL finmind.managed-by="branch-deployer"
