#!/usr/bin/env bash
# Capture a labelled snapshot of the memtest stack's resource use.
#
# Everything here is read from the kernel's own accounting inside each
# container -- cgroup v2 counters and /proc -- rather than from the Windows
# host, because Windows working-set and private-bytes figures do not translate
# into Linux RSS and must not be used to size an EC2 instance.
#
# Usage: scripts/memtest_measure.sh <label>
set -uo pipefail

LABEL="${1:-snapshot}"
CONTAINERS="auramem-api-1 auramem-worker-1 auramem-postgres-1 auramem-redis-1"

echo "===== ${LABEL} ====="
echo "captured: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

# docker stats is a one-shot sample of the same cgroup counters, plus CPU.
echo "--- docker stats ---"
docker stats --no-stream --format \
  "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.PIDs}}" $CONTAINERS
echo

echo "--- cgroup v2 counters (MiB) ---"
printf "%-22s %10s %10s %10s %10s %8s\n" container current peak swap swap_peak oom_kill
for c in $CONTAINERS; do
  read -r cur peak swp swppk oomk <<<"$(docker exec "$c" sh -c '
    m() { [ -r "$1" ] && cat "$1" 2>/dev/null || echo 0; }
    cur=$(m /sys/fs/cgroup/memory.current)
    peak=$(m /sys/fs/cgroup/memory.peak)
    swp=$(m /sys/fs/cgroup/memory.swap.current)
    swppk=$(m /sys/fs/cgroup/memory.swap.peak)
    oomk=$(awk "/^oom_kill /{print \$2}" /sys/fs/cgroup/memory.events 2>/dev/null)
    [ -z "$oomk" ] && oomk=0
    echo "$cur $peak $swp $swppk $oomk"
  ' 2>/dev/null)"
  printf "%-22s %10s %10s %10s %10s %8s\n" "$c" \
    "$(( ${cur:-0} / 1048576 ))" "$(( ${peak:-0} / 1048576 ))" \
    "$(( ${swp:-0} / 1048576 ))" "$(( ${swppk:-0} / 1048576 ))" "${oomk:-0}"
done
echo

# VmRSS is the process's resident set right now; VmHWM is its high-water mark
# since it started -- the number that decides whether it would have survived.
echo "--- per-process RSS / peak RSS (MiB) ---"
printf "%-22s %10s %10s %-28s\n" container VmRSS VmHWM cmd
for c in $CONTAINERS; do
  docker exec "$c" sh -c '
    for p in /proc/[0-9]*; do
      [ -r "$p/status" ] || continue
      rss=$(awk "/^VmRSS:/{print \$2}" "$p/status" 2>/dev/null)
      hwm=$(awk "/^VmHWM:/{print \$2}" "$p/status" 2>/dev/null)
      [ -z "$rss" ] && continue
      [ "$rss" -lt 20000 ] && continue   # skip trivia; we want the real consumers
      cmd=$(tr "\0" " " < "$p/cmdline" 2>/dev/null | cut -c1-28)
      echo "$rss $hwm $cmd"
    done | sort -rn | head -3
  ' 2>/dev/null | while read -r rss hwm cmd; do
    printf "%-22s %10s %10s %-28s\n" "$c" "$(( rss / 1024 ))" "$(( hwm / 1024 ))" "$cmd"
  done
done
echo

echo "--- restarts / exit codes ---"
for c in $CONTAINERS; do
  printf "%-22s restarts=%s oom_killed=%s status=%s\n" "$c" \
    "$(docker inspect -f '{{.RestartCount}}' "$c" 2>/dev/null)" \
    "$(docker inspect -f '{{.State.OOMKilled}}' "$c" 2>/dev/null)" \
    "$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null)"
done
echo
