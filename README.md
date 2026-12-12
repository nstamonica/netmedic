# NetMedic

A 3-site network (HQ, Branch A, Branch B) running in Containerlab with FRRouting.

- **Inside each site:** edge router + layer-3 switch, OSPF, VLANs 10 (users), 20 (servers), 30 (guest), 99 (management)
- **Between sites:** eBGP, HQ is the hub
- **Demo app:** web (nginx) + api (Python) on Kubernetes (kind) at HQ, 10.1.20.20
- **Monitoring:** Blackbox exporter + Prometheus + Alertmanager + Grafana. Cutting a WAN link fires a `SiteUnreachable` alert
- **Chaos:** `scripts/chaos.py` breaks 3 things on purpose (a WAN link, OSPF, the app) and puts them back
- **Plan and reasons:** `docs/ip-plan.md`, `docs/design.md`, `diagrams/topology.md`

## Run it

From the Containerlab WSL distro (`wsl -d Containerlab`), in this folder:

```bash
sudo containerlab deploy -t netmedic.clab.yml   # start (first run downloads images)
sleep 30                                        # give OSPF + BGP time to come up
sudo ./scripts/check_phase1.sh                  # Phase 1 test: 30 pings should pass
```

Stop it with `sudo containerlab destroy -t netmedic.clab.yml --cleanup`.

## Demo app

A small app runs on Kubernetes (kind) at HQ, so later phases can break the app and not just the network. `web` (nginx) passes `/api/` requests to `api` (Python, 2 replicas). Namespace: `netmedic`. Files: `app/`.

The cluster node (`hq-k8s-control-plane`) is plugged into `hq-sw1` eth5, VLAN 20, at 10.1.20.20.

The app is **not** redeployed automatically. After every `containerlab deploy`, run:

~~~bash
sudo docker exec hq-k8s-control-plane rm -rf /netmedic-app
sudo docker cp app hq-k8s-control-plane:/netmedic-app
sudo ./scripts/kubectl.sh apply -k /netmedic-app
sudo ./scripts/kubectl.sh -n netmedic get pods   # wait until all are Running
~~~

Test it from a branch PC:

~~~bash
sudo docker exec clab-netmedic-bra-pc1 curl -s http://10.1.20.20:30080/api/status
# expected: {"app": "netmedic-demo", "pod": "api-...", "client": "10.2.10.10"}
~~~

`client` should be the branch PC's real IP. That works because of `externalTrafficPolicy: Local`.

## Monitoring

![Branch B cut off, seen in Grafana](docs/images/grafana-brb-down.png)

*The HQ to Branch B link is cut: Branch B shows DOWN, its devices turn red, and alerts fire.*

| Box | What it does | Open it |
|---|---|---|
| `hq-mon-bb` (Blackbox exporter) | Pings devices and loads the app on request. Sits in HQ VLAN 99, so its checks go through the real routers | |
| `hq-mon-prom` (Prometheus) | Asks the exporter to check every site's router, switch and PC, and the app, every 15s. Stores the results and checks the alert rules | http://localhost:9090 |
| `hq-mon-am` (Alertmanager) | Receives alerts and decides who gets told. When a whole site is down it shows 1 alert, not 1 per device | http://localhost:9093 |
| `hq-mon-graf` (Grafana) | The dashboard. Loaded from `configs/monitoring/grafana/`, so it comes back the same after every deploy | http://localhost:3000/d/netmedic-overview |

Prometheus, Alertmanager and Grafana only use the out-of-band management network, so they keep working when the lab breaks.

| Alert | Fires when (for 30s) |
|---|---|
| `SiteUnreachable` | no device at a site answers ping |
| `HostUnreachable` | one device doesn't answer ping (hidden while its site is `SiteUnreachable`) |
| `AppDown` | the app's `/api/status` doesn't load (checks web → api, not just the front page) |
| `ProbeDown` | the Blackbox exporter itself is down |

Check it (after deploying the lab and the app):

~~~bash
sudo ./scripts/check_phase3.sh            # health check: 13 should pass
sudo ./scripts/check_phase3.sh --outage   # also cuts HQ <-> Branch B and checks the alert fires (about 3 min)
~~~

Measured: a cut WAN link fires `SiteUnreachable` in about 55s, and it clears about 20s after BGP comes back.

Break it by hand and watch the dashboard:

~~~bash
sudo docker exec clab-netmedic-hq-r1 ip link set eth3 down   # cut HQ <-> Branch B
sudo docker exec clab-netmedic-hq-r1 ip link set eth3 up     # plug it back in (BGP takes 1-2 min)
~~~

## Chaos

`scripts/chaos.py` breaks the lab on purpose and puts it back, so the incident engine has real failures to diagnose.

```bash
sudo ./scripts/chaos.py list                 # the 3 scenarios
sudo ./scripts/chaos.py status               # what's broken right now
sudo ./scripts/chaos.py break link-down      # break one thing (one at a time)
sudo ./scripts/chaos.py restore link-down    # put it back
```

| Scenario | What it breaks | Alerts that fire |
|---|---|---|
| `link-down` | turns off hq-r1 eth3 (HQ ↔ Branch B) | SiteUnreachable brb |
| `ospf-bad-config` | wrong OSPF hello timer on hq-r1 eth1 | SiteUnreachable bra + brb, HostUnreachable hq |
| `pod-crash` | api pods crash on start | AppDown |

Every break and restore is logged to `logs/chaos.jsonl` (UTC) as the answer key for the incident engine.

## Poke around

```bash
# Open a router's CLI
sudo docker exec -it clab-netmedic-hq-r1 vtysh

# Handy commands inside vtysh
show ip route
show ip ospf neighbor
show bgp ipv4 unicast summary
show bgp ipv4 unicast

# See the VLANs on a switch
sudo docker exec clab-netmedic-hq-sw1 bridge vlan show

# Ping from one host to another site
sudo docker exec clab-netmedic-bra-pc1 ping -c 3 10.3.20.10
```

## Layout

```
netmedic.clab.yml      the lab: nodes and cables
configs/<device>/      FRR config for each router/switch (known-good copies)
configs/common/        shared files (FRR daemons, VLAN setup script)
configs/monitoring/    Prometheus, alert rules, Alertmanager, Grafana dashboard
scripts/               check scripts and the chaos script
docs/                  IP plan and design decisions
diagrams/              topology diagram
app/                   demo app: Kubernetes files and api code
```