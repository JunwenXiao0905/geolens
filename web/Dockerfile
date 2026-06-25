# geolens web — multi-stage: build the Vite SPA, serve with nginx.
# Vite inlines VITE_* env at BUILD time, so tokens come in as build args.
FROM node:20-slim AS build
WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
ARG VITE_CESIUM_ION_TOKEN
ARG VITE_TIANDITU_TOKEN
ARG VITE_API_BASE_URL
ARG VITE_STANDALONE_URL
ENV VITE_CESIUM_ION_TOKEN=$VITE_CESIUM_ION_TOKEN \
    VITE_TIANDITU_TOKEN=$VITE_TIANDITU_TOKEN \
    VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_STANDALONE_URL=$VITE_STANDALONE_URL
RUN pnpm build

FROM nginx:1.27-slim
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
