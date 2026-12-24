# node:26.15.1-trixie-slim, pinned by digest
FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS runtime
WORKDIR /app
ENV NODE_ENV=production
# Local mode refuses non-loopback binds; server mode sets HOST/AUTH_MODE explicitly.
ENV HOST=127.0.0.1
ENV PORT=3000
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
COPY --from=build /app/build ./build
COPY --from=build /app/server.js ./server.js
COPY --from=build /app/src/lib/server ./src/lib/server
EXPOSE 3000
# Run as the unprivileged user shipped with the Node image.
USER node
CMD ["node", "server.js"]
