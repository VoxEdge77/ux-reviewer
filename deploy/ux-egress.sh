#!/usr/bin/env bash
# Изоляция исходящего трафика backend UX-рецензента (VCd03, 06.12.26, v2).
# Запрещает контейнеру ux-backend (172.30.0.10) открывать соединения
# с частными сетями (n8n, PostgreSQL, Caddy, сеть провайдера) и с самим сервером.
# Защита от SSRF и DNS rebinding. Caddy и фронтенд правила не затрагивают.
# v2: плюс таблица nftables семейства bridge — запрет backend открывать соединения
# к соседям по мосту br-ux (Caddy, frontend). Причина: в Docker 29 без br_netfilter
# трафик внутри моста не проходит через iptables (DOCKER-USER), проверено 06.12.26.
# Использование: ux-egress.sh apply | remove | status
set -euo pipefail

BACKEND_IP="172.30.0.10"    # фиксированный адрес backend в ux_net (см. docker-compose.yml)
BRIDGE="br-ux"              # мост сети ux_net на сервере
TAG="ux-egress"             # комментарий на каждом нашем правиле: по нему их видно и удаляют
PRIVATE_NETS=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16)

IPT=(iptables -w)           # -w: ждать, если правила сейчас меняет кто-то ещё (UFW, Docker)
NFT_TABLE="ux_egress"       # своя таблица nftables (семейство bridge), Docker и UFW её не трогают

# Правила моста: отбрасываем только попытки backend самому открыть соединение
# (TCP-пакет с флагом SYN без ACK) и любой UDP к соседям. Ответы backend на
# соединения от Caddy (SYN-ACK и дальше) проходят. Первые две строки делают
# повторное применение безопасным: таблица создаётся, если её нет, и очищается.
bridge_rules() {
  cat <<NFT
table bridge $NFT_TABLE {}
flush table bridge $NFT_TABLE
table bridge $NFT_TABLE {
    chain forward {
        type filter hook forward priority 0; policy accept;
        meta ibrname "$BRIDGE" ip saddr $BACKEND_IP tcp flags & (syn | ack) == syn counter drop
        meta ibrname "$BRIDGE" ip saddr $BACKEND_IP meta l4proto udp counter drop
    }
}
NFT
}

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
  nft delete table bridge "$NFT_TABLE" 2>/dev/null || true   # таблицы может не быть — не ошибка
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
  # Мост: соседи по br-ux. nft -f - читает правила со стандартного входа и
  # применяет всю таблицу атомарно (или ничего, если в тексте ошибка)
  bridge_rules | nft -f -
}

status() {
  echo "DOCKER-USER:"; "${IPT[@]}" -S DOCKER-USER | grep -- "$TAG" || echo "  (нет правил $TAG)"
  echo "INPUT:";       "${IPT[@]}" -S INPUT       | grep -- "$TAG" || echo "  (нет правил $TAG)"
  echo "BRIDGE (nft):"; nft list table bridge "$NFT_TABLE" 2>/dev/null || echo "  (нет таблицы $NFT_TABLE)"
}

case "${1:-}" in
  apply)  apply;  status ;;
  remove) remove; status ;;
  status) status ;;
  *) echo "Использование: $0 apply | remove | status" >&2; exit 2 ;;
esac
