#!/usr/bin/env bash
# =============================================================================
# AUra — stop what `dev_up.sh` started.
#
#     ./scripts/dev_down.sh              stop app processes, leave data
#     ./scripts/dev_down.sh --volumes    also delete the database volumes
#
# Only processes recorded in var/run/*.pid are stopped, so a Postgres or Redis
# belonging to another project is never touched. Containers are stopped but
# their named volumes are kept by default: losing an indexed corpus because a
# teardown script was tidy is not a trade worth making. `--volumes` is the
# explicit way to ask for that, and it says what it is about to destroy.
# =============================================================================

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

RUN_DIR="var/run"
DROP_VOLUMES=0
[ "${1:-}" = "--volumes" ] && DROP_VOLUMES=1

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
ok() { printf '    \033[32mok\033[0m  %s\n' "$*"; }
info() { printf '        %s\n' "$*"; }

# Resolve the OS process listening on a port.
#
# Needed because under Git Bash `$!` is an MSYS process id that `taskkill` has
# never heard of, while `kill` cannot reach the Windows process tree that npm
# and uvicorn actually spawn. Killing the recorded pid therefore left Vite
# holding port 5173, and the next `dev_up.sh` then reported success while the
# *stale* server answered. The socket is the one identifier both worlds agree
# on, so stop by port as well as by pid.
listening_pid() {
  local port="$1"
  if command -v netstat >/dev/null 2>&1 && [ "${OS:-}" = "Windows_NT" ]; then
    netstat -ano 2>/dev/null |
      awk -v p=":$port" '$1=="TCP" && $2 ~ p"$" && $4=="LISTENING" {print $5; exit}'
  elif command -v lsof >/dev/null 2>&1; then
    lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null | head -1
  fi
}

stop_port() {
  local port="$1" label="$2" pid
  pid="$(listening_pid "$port")"
  [ -n "$pid" ] || return 0
  if [ "${OS:-}" = "Windows_NT" ] && command -v taskkill >/dev/null 2>&1; then
    # //T kills the whole tree: npm spawns node, which spawns Vite.
    taskkill //PID "$pid" //T //F >/dev/null 2>&1 || true
  else
    pkill -P "$pid" 2>/dev/null || true
    kill -9 "$pid" 2>/dev/null || true
  fi
  if [ -n "$(listening_pid "$port")" ]; then
    info "warning: port $port ($label) is still bound by pid $pid"
  else
    ok "$label released port $port"
  fi
}

say "Stopping application processes"
if [ -d "$RUN_DIR" ]; then
  for pidfile in "$RUN_DIR"/*.pid; do
    [ -e "$pidfile" ] || continue
    name="$(basename "$pidfile" .pid)"
    pid="$(cat "$pidfile" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      # Children first: uvicorn --reload and npm both spawn a child that
      # outlives the parent and keeps the port bound.
      pkill -P "$pid" 2>/dev/null || true
      kill "$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null || true
      ok "$name stopped (pid $pid)"
    else
      info "$name was not running"
    fi
    # dev_up.sh records the port next to the pid, so the port we clean up is
    # only ever one this pair of scripts bound. A port with no matching file
    # belongs to someone else and is left alone.
    portfile="$RUN_DIR/$name.port"
    if [ -f "$portfile" ]; then
      port="$(tr -dc '0-9' < "$portfile")"
      [ -n "$port" ] && stop_port "$port" "$name"
      rm -f "$portfile"
    fi
    rm -f "$pidfile"
  done
else
  info "no var/run directory; nothing was started by dev_up.sh"
fi

say "Stopping containers"
if [ "$DROP_VOLUMES" -eq 1 ]; then
  printf '\033[31mThis will DELETE the aura_pgdata and aura_redisdata volumes.\033[0m\n'
  printf 'Every indexed document, embedding and conversation will be lost.\n'
  printf 'Type DELETE to confirm: '
  read -r reply
  if [ "$reply" = "DELETE" ]; then
    docker compose down --volumes
    ok "containers and volumes removed"
  else
    info "not confirmed; volumes kept"
    docker compose down
    ok "containers stopped, volumes kept"
  fi
else
  docker compose down
  ok "containers stopped, volumes kept"
  info "data survives; './scripts/dev_up.sh' brings it all back"
fi

printf '\nAUra stopped.\n\n'
