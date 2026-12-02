FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS nodefeed
WORKDIR /feed
COPY backend/market-live-js/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
FROM finmind-backend:hybrid-financial-20261202
COPY --from=nodefeed /usr/local/bin/node /usr/local/bin/node
COPY --from=nodefeed /feed/node_modules /app/backend/market-live-js/node_modules
COPY backend/market-live-js /app/backend/market-live-js
COPY backend/src/market_data /app/backend/src/market_data
RUN node --version
ARG REVISION
RUN printf '%s\n' "$REVISION" > /app/REVISION
LABEL org.opencontainers.image.revision=$REVISION
LABEL finmind.market.feed="vnstock-js-2.0.0-vci-poll"
