FROM docker.io/library/node:22-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM docker.io/library/nginx:stable-alpine
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY deploy/workplace.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist/ /usr/share/nginx/html/
ENV CNC_UI_PORT=18080 CNC_GPU_API_ORIGIN=http://127.0.0.1:18180
CMD ["nginx", "-e", "stderr", "-g", "daemon off;"]
