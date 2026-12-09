FROM node:24.13.0-bookworm-slim AS build
RUN npm install --global pnpm@11.24.0
WORKDIR /src
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src/ ./src/
RUN pnpm build

FROM nginx:1.28.0-alpine
COPY docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY docker/frontend-entrypoint.sh /opt/chaco/frontend-entrypoint.sh
COPY --from=build /src/dist/ /usr/share/nginx/html/
EXPOSE 8080
ENTRYPOINT ["/bin/sh", "/opt/chaco/frontend-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]
