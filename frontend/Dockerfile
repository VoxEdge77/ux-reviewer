# Образ фронтенда «UX-рецензент сайта»: сборка Vite и раздача через nginx.
# Сборка из папки урока: docker build -t ux-reviewer-frontend frontend
#
# Версии (Docker Hub, API тегов, проверено 06.12.26):
# - node:22.23.5-alpine3.25 — мажор 22, как локальный Node (v22.23.1);
#   тот же образ (дайджест), что node:22-alpine;
# - nginxinc/nginx-unprivileged:1.30.6-alpine3.24 — тот же образ (дайджест),
#   что stable-alpine; nginx без root, слушает порт выше 1024.

# --- Этап 1: сборка ----------------------------------------------------------
FROM node:22.23.5-alpine3.25 AS build

WORKDIR /app

# Сначала только описание зависимостей: слой кэшируется, пока они не меняются
COPY package.json package-lock.json ./
RUN npm ci

# Остальной код и сборка в dist/ (tsc -b && vite build)
COPY . .
RUN npm run build

# --- Этап 2: раздача статики -------------------------------------------------
FROM nginxinc/nginx-unprivileged:1.30.6-alpine3.24

# worker_processes auto берёт число ядер хоста (на ноутбуке — больше 12 процессов),
# а штатный скрипт подстройки на read-only диске не работает. Для статики хватит 2:
# так процессы укладываются в pids_limit и mem_limit из docker-compose.prod.yml
USER root
RUN sed -i 's/^worker_processes .*/worker_processes  2;/' /etc/nginx/nginx.conf \
    && grep -q '^worker_processes  2;' /etc/nginx/nginx.conf
USER 101

# Наш server-блок вместо стандартного
COPY nginx.conf /etc/nginx/conf.d/default.conf
# Только собранные файлы; Node и исходники в итоговый образ не попадают
COPY --from=build /app/dist /usr/share/nginx/html

# Пользователь nginx (uid 101) задан в базовом образе, root не нужен
EXPOSE 8080
