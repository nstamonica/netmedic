#!/usr/bin/env bash
# Phase 3 "done" check: the monitoring stack is up and healthy.
#   sudo ./scripts/check_phase3.sh            quick health check (a few seconds)
#   sudo ./scripts/check_phase3.sh --outage   also cut the HQ <-> Branch B link and
#                                             check SiteUnreachable fires (about 3 min)
# Run from the netmedic folder, after deploying the lab and the demo app.
set -u
LAB=netmedic
BB=172.30.30.101:9115      # Blackbox exporter
PROM=172.30.30.102:9090    # Prometheus
AM=172.30.30.103:9093      # Alertmanager
GRAF=172.30.30.104:3000    # Grafana
pass=0; fail=0

check() {  # check "description" command...
  local desc=$1; shift
  if "$@" >/dev/null 2>&1; then echo "PASS  $desc"; pass=$((pass+1))
  else echo "FAIL  $desc"; fail=$((fail+1)); fi
}

# Read JSON from stdin and run a small Python expression on it (d = the JSON).
json() { python3 -c "import json,sys; d=json.load(sys.stdin); $1"; }

echo "== Monitoring containers =="
for n in hq-mon-bb hq-mon-prom hq-mon-am hq-mon-graf; do
  check "$n is running" sh -c "docker inspect -f '{{.State.Running}}' clab-$LAB-$n | grep -q true"
done

echo
echo "== Blackbox exporter =="
check "can ping Branch B's PC through the lab" \
  sh -c "curl -s 'http://$BB/probe?module=icmp&target=10.3.10.10' | grep -q '^probe_success 1'"
check "can load the demo app" \
  sh -c "curl -s 'http://$BB/probe?module=http_2xx&target=http://10.1.20.20:30080' | grep -q '^probe_success 1'"

echo
echo "== Prometheus =="
check "all 11 scrape targets are up" sh -c "curl -s http://$PROM/api/v1/targets | python3 -c \"
import json,sys; t=json.load(sys.stdin)['data']['activeTargets']
sys.exit(0 if len(t)==11 and all(x['health']=='up' for x in t) else 1)\""
check "4 alert rules are loaded" sh -c "curl -s http://$PROM/api/v1/rules | python3 -c \"
import json,sys; g=json.load(sys.stdin)['data']['groups']
sys.exit(0 if sum(len(x['rules']) for x in g)==4 else 1)\""
check "is connected to Alertmanager" sh -c "curl -s http://$PROM/api/v1/alertmanagers | grep -q '172.30.30.103:9093'"
check "no alerts firing" sh -c "curl -s http://$PROM/api/v1/alerts | python3 -c \"
import json,sys; a=json.load(sys.stdin)['data']['alerts']
sys.exit(0 if not [x for x in a if x['state']=='firing'] else 1)\""

echo
echo "== Alertmanager =="
check "is ready" curl -sf "http://$AM/-/ready"

echo
echo "== Grafana =="
check "is healthy" sh -c "curl -s http://$GRAF/api/health | grep -q '\"database\": *\"ok\"'"
check "NetMedic Overview dashboard is loaded" curl -sf "http://$GRAF/api/dashboards/uid/netmedic-overview"

if [ "${1:-}" = "--outage" ]; then
  echo
  echo "== Outage test: cut HQ <-> Branch B (hq-r1 eth3) =="
  # Always plug the link back in, even if the script is stopped with Ctrl+C.
  trap 'docker exec clab-$LAB-hq-r1 ip link set eth3 up' EXIT
  docker exec clab-$LAB-hq-r1 ip link set eth3 down

  site_alert() {  # prints firing / pending / none for SiteUnreachable{site="brb"}
    curl -s http://$PROM/api/v1/alerts | json "
a=[x['state'] for x in d['data']['alerts'] if x['labels'].get('alertname')=='SiteUnreachable' and x['labels'].get('site')=='brb']
print(a[0] if a else 'none')"
  }

  start=$(date +%s); state=none
  while [ $(( $(date +%s) - start )) -lt 120 ]; do
    state=$(site_alert); [ "$state" = firing ] && break; sleep 5
  done
  took=$(( $(date +%s) - start ))
  check "SiteUnreachable fires for brb (took ${took}s)" test "$state" = firing

  sleep 15   # give Alertmanager time to receive it
  check "Alertmanager shows 1 alert for brb (HostUnreachable inhibited)" sh -c "curl -s 'http://$AM/api/v2/alerts?inhibited=false&silenced=false' | python3 -c \"
import json,sys; a=[x for x in json.load(sys.stdin) if x['labels'].get('site')=='brb']
sys.exit(0 if [x['labels']['alertname'] for x in a]==['SiteUnreachable'] else 1)\""

  echo "     plugging the link back in, waiting for BGP and the alert to clear..."
  docker exec clab-$LAB-hq-r1 ip link set eth3 up
  trap - EXIT
  start=$(date +%s)
  while [ $(( $(date +%s) - start )) -lt 240 ]; do
    state=$(site_alert); [ "$state" = none ] && break; sleep 10
  done
  took=$(( $(date +%s) - start ))
  check "alert clears after the link comes back (took ${took}s)" test "$state" = none
fi

echo
want=13; [ "${1:-}" = "--outage" ] && want=16
echo "Result: $pass passed, $fail failed (want $want passed, 0 failed)"
[ "$fail" -eq 0 ]
