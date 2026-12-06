#!/usr/bin/env bash
# Обновление «UX-рецензента» (docker compose, сервисы backend и frontend):
# пересоздаёт контейнеры, только если в реестре новые образы; проверяет healthy, при сбое откатывает.
# Запуск: из cron раз в 15 минут; весь вывод — в syslog (logger -t ux-update).
# Коды выхода: 0 — всё в порядке или вмешиваться не нужно; 1 — ошибка (pull, обновление, откат).
set -euo pipefail                     # стоп при любой ошибке, неизвестной переменной, ошибке в конвейере

DIR="/root/apps/ux-reviewer"          # здесь лежат docker-compose.yml и .env
BAD="$DIR/bad-image"                  # ID пары образов, которая не заработала: повторно её не пробуем
TAG="ux-update"                       # метка в syslog

# Сервисы по порядку: имя контейнера (container_name) и образ из docker-compose.yml.
# Образы прописаны здесь, а не берутся из «docker compose config»: он печатает значения из .env
CONTAINERS=(ux-backend ux-frontend)
IMAGES=(
  "ghcr.io/voxedge77/ux-reviewer-backend:latest"
  "ghcr.io/voxedge77/ux-reviewer-frontend:latest"
)

# Сколько ждать healthy, секунд. Расчёт по healthcheck образов (start_period + interval × retries):
#   backend  10 + 30 × 3 = 100 с, frontend 5 + 30 × 3 = 95 с, плюс до 5 с timeout на пробу;
#   с запасом около 30 % — 150 с. Unhealthy возвращает ошибку сразу, ждём только статус starting
WAIT_MAX=150
WAIT_STEP=3

# Строка в syslog: log [приоритет] текст. Приоритет по умолчанию info
log() { logger -t "$TAG" -p user.info -- "$*"; }
log_err() { logger -t "$TAG" -p user.err -- "$*"; }
# Вывод чужих команд (docker tag) — построчно в syslog как ошибки
pipe_err() { logger -t "$TAG" -p user.err; }
# Сохранённый вывод команды (pull, up) — построчно в syslog как ошибки; пустой вывод не пишем
log_out() {
  local line
  if [ -n "$1" ]; then
    while IFS= read -r line; do log_err "$line"; done <<< "$1"
  fi
}

# ID образа по тегу (пусто, если образа нет локально)
image_id() { docker image inspect --format '{{.Id}}' "$1" 2> /dev/null || true; }

# ID образа, на котором создан контейнер (пусто, если контейнера нет)
container_image() { docker container inspect --format '{{.Image}}' "$1" 2> /dev/null || true; }

# Короткий вид ID для журнала: без «sha256:», 12 символов
short() { local v="${1#sha256:}"; echo "${v:0:12}"; }

# Ждать healthy у обоих контейнеров. Возврат 0 — оба healthy; 1 — нет, причина в переменной STATE.
# Вызывается только внутри if, поэтому ненулевой код не обрывает скрипт
wait_healthy() {
  local waited=0 i st all_ok
  while [ "$waited" -lt "$WAIT_MAX" ]; do
    all_ok=1
    for i in "${!CONTAINERS[@]}"; do
      # Статус контейнера и здоровья одной строкой; --format — чтобы не показать переменные окружения
      st=$(docker container inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}без-healthcheck{{end}}' \
        "${CONTAINERS[$i]}" 2> /dev/null || echo "нет-контейнера -")
      case "$st" in
        "running healthy") ;;                                   # этот готов
        "running starting" | "restarting "*) all_ok=0 ;;        # ещё стартует — ждём
        *) STATE="${CONTAINERS[$i]}: $st"; return 1 ;;           # unhealthy, exited, нет healthcheck и т.п.
      esac
    done
    [ "$all_ok" -eq 1 ] && return 0
    sleep "$WAIT_STEP"
    waited=$((waited + WAIT_STEP))
  done
  STATE="тайм-аут ${WAIT_MAX} с, healthy не достигнут"
  return 1
}

# Поднять (создать заново) оба сервиса на тех образах, что сейчас стоят под тегами, и дождаться healthy.
# --pull never: ничего не скачивать, использовать локальные образы
up_and_wait() {
  STATE="docker compose up не удался"
  # Вывод сохраняем: при успехе в журнал ничего не пишем, при неудаче — построчно как ошибки
  local out
  if ! out=$(docker compose up -d --pull never 2>&1); then
    log_out "$out"
    return 1
  fi
  wait_healthy
}

# Вернуть под теги :latest образы, на которых работают контейнеры (ID из массива OLD)
restore_tags() {
  local i
  for i in "${!IMAGES[@]}"; do
    if [ "${OLD[$i]}" != "нет" ] && ! docker tag "${OLD[$i]}" "${IMAGES[$i]}" 2>&1 | pipe_err; then
      log_err "КРИТИЧНО: прежний образ ${CONTAINERS[$i]} $(short "${OLD[$i]}") не найден (удалён?), откат невозможен"
      exit 1
    fi
  done
}

# Блокировка: второй экземпляр скрипта сразу выходит
exec 9> /run/lock/ux-update.lock
flock -n 9 || exit 0

cd "$DIR"

# 1. Контейнер остановлен вручную — не вмешиваемся. Падения перезапускает restart policy
#    (unless-stopped), поэтому статус exited означает docker stop. Если контейнера нет, идём дальше
for c in "${CONTAINERS[@]}"; do
  STATUS=$(docker container inspect --format '{{.State.Status}}' "$c" 2> /dev/null || true)
  if [ "$STATUS" = "exited" ]; then
    log "Пропуск: $c остановлен вручную, ничего не трогаю"
    exit 0
  fi
done

# 2. Скачать образы; при ошибке контейнеры не трогаем
if ! out=$(docker compose pull -q 2>&1); then
  log_out "$out"
  log_err "ОШИБКА: pull не удался, контейнеры работают на прежних версиях"
  exit 1
fi

# 3. Сравнить ID образов из реестра (теги) с ID образов работающих контейнеров
NEW=() OLD=()
CHANGED=0
for i in "${!IMAGES[@]}"; do
  NEW[i]=$(image_id "${IMAGES[$i]}")
  if [ -z "${NEW[$i]}" ]; then
    log_err "ОШИБКА: после pull нет образа ${IMAGES[$i]}"
    exit 1
  fi
  OLD[i]=$(container_image "${CONTAINERS[$i]}")
  OLD[i]=${OLD[$i]:-нет}                                # контейнера нет
  [ "${NEW[$i]}" = "${OLD[$i]}" ] || CHANGED=1
done
[ "$CHANGED" -eq 0 ] && exit 0                          # версии те же — ничего не делаем

# Эта пара образов уже не заработала — молча выходим и ждём следующий образ.
# Теги возвращаем на работающие образы, чтобы ручной «compose up» не поднял плохие
PAIR="${NEW[*]}"
if [ -f "$BAD" ] && [ "$PAIR" = "$(cat "$BAD")" ]; then
  restore_tags
  exit 0
fi

# 4. Пересоздать контейнеры и проверить новые версии
log "Новые образы: backend $(short "${NEW[0]}") (был $(short "${OLD[0]}")), frontend $(short "${NEW[1]}") (был $(short "${OLD[1]}")), обновляю"
if up_and_wait; then
  rm -f "$BAD"
  log "OK: обновлено, оба контейнера healthy"
  exit 0
fi

# 5. Новая версия не работает: запомнить её и вернуть прежние образы (по сохранённым ID)
log_err "ОШИБКА: новая версия не работает ($STATE), откат на прежние образы"
echo "$PAIR" > "$BAD"
for i in "${!OLD[@]}"; do
  if [ "${OLD[$i]}" = "нет" ]; then
    log_err "КРИТИЧНО: откатываться не на что (нет прежнего образа ${CONTAINERS[$i]}), сервис не работает"
    exit 1
  fi
done
restore_tags
if up_and_wait; then
  log "OK: откат выполнен, работают прежние версии"
else
  log_err "КРИТИЧНО: откат не удался ($STATE), сервис не работает"
fi
exit 1
