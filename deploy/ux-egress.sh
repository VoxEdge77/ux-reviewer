#!/usr/bin/env bash
# Изоляция исходящего трафика backend UX-рецензента (VCd03, 06.12.26).
# Запрещает контейнеру ux-backend (172.30.0.10) открывать соединения
# с частными сетями (n8n, PostgreSQL, Caddy, сеть провайдера) и с самим сервером.
# Защита от SSRF и DNS rebinding. Caddy и фронтенд правила не затрагивают.
# Использование: ux-egress.sh apply | remove | status
set -euo pipefail

BACKEND_IP="172.30.0.10"    # фиксированный адрес backend в ux_net (см. docker-compose.yml)
BRIDGE="br-ux"              # мост сети ux_net на сервере
TAG="ux-egress"             # комментарий на каждом нашем правиле: по нему их видно и удаляют
PRIVATE_NETS=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16)

IPT=(iptables -w)           # -w: ждать, если правила сейчас меняет кто-то ещё (UFW, Docker)

# Удалить правило, сколько бы копий ни было; отсутствие правила — не ошибка
del_rule() {
  while "${IPT[@]}" -D "$@" 2>/dev/null; do :; done
}

remove() {
  del_rule DOCKER-USER -s "$BACKEND_IP" -m conntrack --ctstate ESTABLISHED,RELATED \
    -m comment --comment "$TAG" -j RETURN
  for net in "${PRIVATE_NETS[@]}"; do
    del_rule DOCKER-USER -s "$BACKEND_IP" -d "$net" -m comment --comment "$TAG" -j DROP
  done
  del_rule INPUT -i "$BRIDGE" -s "$BACKEND_IP" -m comment --comment "$TAG" -j DROP
}

apply() {
  # Сначала убираем свои старые правила: так повторный запуск не плодит копии
  # и порядок всегда правильный
  remove
  # FORWARD → DOCKER-USER: запрет новых соединений backend в частные сети.
  # -I вставляет в начало цепочки, поэтому правило ESTABLISHED добавляется
  # последним и оказывается выше запретов
  for net in "${PRIVATE_NETS[@]}"; do
    "${IPT[@]}" -I DOCKER-USER -s "$BACKEND_IP" -d "$net" -m comment --comment "$TAG" -j DROP
  done
  # Ответы backend на уже открытые соединения (Caddy → backend) пропускаем
  "${IPT[@]}" -I DOCKER-USER -s "$BACKEND_IP" -m conntrack --ctstate ESTABLISHED,RELATED \
    -m comment --comment "$TAG" -j RETURN
  # INPUT: обращения backend к самому серверу (шлюз 172.30.0.1, публичный IP) —
  # первым правилом, раньше цепочек UFW
  "${IPT[@]}" -I INPUT 1 -i "$BRIDGE" -s "$BACKEND_IP" -m comment --comment "$TAG" -j DROP
}

status() {
  echo "DOCKER-USER:"; "${IPT[@]}" -S DOCKER-USER | grep -- "$TAG" || echo "  (нет правил $TAG)"
  echo "INPUT:";       "${IPT[@]}" -S INPUT       | grep -- "$TAG" || echo "  (нет правил $TAG)"
}

case "${1:-}" in
  apply)  apply;  status ;;
  remove) remove; status ;;
  status) status ;;
  *) echo "Использование: $0 apply | remove | status" >&2; exit 2 ;;
esac
