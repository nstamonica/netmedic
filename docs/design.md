# Design Decisions

Why I made each choice in the network lab. One or two lines each.

## Sites
- 3 sites: HQ, Branch A, Branch B
- Why: HQ and the two additional branches demonstrates the smallest setup that still shows real multi-site routing and allows one site to fail while the others stay up

## VLANs
| VLAN ID | Name       |               Purpose             |
|---------|------------|-----------------------------------|
| 10      | Users      | employee laptops and desktops     |
| 20      | Servers    | internal apps and services        |
| 30      | Guest      | visitor wi-fi, internet only      |
| 99      | Management | logging into routers and switches |

- Why a separate Guest VLAN: Since we can't really trust visitors, we only allow their devices to use internet and not access company servers
- Why a separate Management VLAN: Only allows admins to log into network devices

## IP Plan
| Site     | Block        | Users         | Servers       | Guest         | Mgmt          |
|----------|--------------|---------------|---------------|---------------|---------------|
| HQ       | 10.1.0.0/16  | 10.1.10.0/24  | 10.1.20.0/24  | 10.1.30.0/24  | 10.1.99.0/24  |
| Branch A | 10.2.0.0/16  | 10.2.10.0/24  | 10.2.20.0/24  | 10.2.30.0/24  | 10.2.99.0/24  |
| Branch B | 10.3.0.0/16  | 10.3.10.0/24  | 10.3.20.0/24  | 10.3.30.0/24  | 10.3.99.0/24  |

- Gateway for each VLAN is the .1 address (e.g. 10.1.10.1)

### Links between sites
| Link            | Subnet         | Router IPs                |
|-----------------|----------------|---------------------------|
| HQ – Branch A   | 10.255.0.0/30  | HQ .1, Branch A .2        |
| HQ – Branch B   | 10.255.0.4/30  | HQ .5, Branch B .6        |

- Why /24s for VLANs: Easy to read and troubleshoot and 254 usable addresses is plenty for a small office
- Why small subnets for links: Link only contains two routers and a /30 gives exactly two usable addresses and doesn't waste space

## Routing
- Inside each site: OSPF (area 0) between the edge router and the switch
- Between sites: eBGP, each site has its own private ASN (HQ 65001, Branch A 65002, Branch B 65003)
- Why: OSPF finds paths quickly and automatically inside one site; BGP lets each site control and filter exactly what it shares with the others

## More Phase 1 decisions
- **Hub and spoke (HQ in the middle):** common for small companies; a broken HQ↔branch link has a clear, testable effect.
- **Inside-site addresses follow the same pattern:** 10.<site>.254.0/30 for the router↔switch link, 10.<site>.255.x/32 for loopbacks.
- **eBGP route filters (prefix-list + route-maps):** only site summaries (/16) can cross the WAN, so a mistake at one site can't leak junk routes to the others. FRR also refuses to send eBGP routes without a policy.
- **Blackhole route for the site /16 on the edge router:** BGP only advertises a route that exists; the blackhole is that route, and real traffic still uses the more specific OSPF routes.
- **Redistribute BGP into OSPF:** the switches learn the other sites' routes. Fine at 3 sites; at large scale I'd send a default or summary route instead.
- **OSPF point-to-point on router↔switch links:** skips the DR/BDR election, so neighbours come up faster.
- **Passive OSPF on VLAN gateways:** advertises the VLAN subnets without sending OSPF hellos to end devices.
- **Layer-3 switch per site (VLAN-aware Linux bridge + SVIs):** matches a real branch setup, where the switch is the gateway for each VLAN.
- **Guest VLAN is built now, locked down later:** the "internet only" rule comes with the firewall phase.
- **Loopbacks as router IDs:** a loopback never goes down with a cable, so the ID stays stable.
- **Lab management network (172.30.30.0/24):** Containerlab gives every device a separate out-of-band connection; monitoring and automation use it, so they still work when the main network is broken. VLAN 99 is the in-band management VLAN.
- **All configs in Git:** Phase 6 restores a router by pushing its known-good config from here.

## Phase 2 decisions
- **Kubernetes node routes only the 3 site prefixes, not all of 10.0.0.0/8:** WSL's DNS server is at 10.255.255.254. A 10.0.0.0/8 route sent DNS lookups into the lab, so the node couldn't pull images. Narrowing the route fixed it.
- **Demo app goes in the Servers VLAN (10.1.20.0/24) at HQ:** it's an internal service, which is what VLAN 20 is for.
- **kind started by Containerlab:** saves a step, since Containerlab creates the cable to hq-sw1 eth5 instead of me wiring it by hand, and keeps the whole lab (network + cluster) in one file that starts and stops with one command.
- **externalTrafficPolicy: Local:** keeps the visitor's real IP. Without it, Kubernetes swaps it for an internal cluster address, so /api/status couldn't prove a request came from Branch A or B, and later logs and firewall rules couldn't tell the sites apart. The trade-off is that traffic only goes to pods on the node it arrives at, which is fine with one node.
- **2 api replicas + /health probes:** if one pod crashes, the other keeps serving, so users don't see an outage. The probes let Kubernetes spot a broken pod, stop sending it traffic and restart it. Those restarts are also what Phase 5 will look for to diagnose a crash loop.
- **api uses only the Python standard library:** no packages to install, so it starts fast and there's nothing extra to break or patch. It only needs to return a little JSON.
- **FAIL_MODE=crash hook:** Phase 4's chaos script needs a safe, repeatable way to crash the app on command. Flipping one setting is easier to trigger and undo than editing code.

## Phase 3 decisions
- **Blackbox exporter inside HQ VLAN 99:** its pings and page loads go through the real switches and routers, so it sees what a user at HQ sees. VLAN 99 is the management VLAN, which is where a monitoring box belongs.
- **Prometheus, Alertmanager and Grafana on the management network only:** out-of-band monitoring. When I break the lab, the monitoring keeps running and records the outage instead of going down with it.
- **Probe 3 devices per site (router loopback, switch loopback, user PC):** one failing device is a HostUnreachable; all three failing means the whole site is cut off.
- **SiteUnreachable = the best result at the site is 0 (`max by (site)`):** if even one device answers, the site isn't cut off.
- **`for: 30s` on every alert:** one lost ping doesn't wake anyone up; it has to stay broken for 30 seconds.
- **Inhibit HostUnreachable while SiteUnreachable fires:** one alert per root cause. A cut WAN link gives 1 alert, not 4, so on-call isn't flooded and the Phase 5 engine gets one clear problem to diagnose.
- **Alertmanager receiver named `incident-engine` with no target yet:** Phase 5 only has to add a webhook URL; the routing is already in place.
- **Grafana dashboard stored in Git (provisioned), not clicked together:** every fresh deploy comes up with the same dashboard. Grafana keeps no data of its own; it reads Prometheus, so it can be deleted and redeployed anytime.
- **Pinned image versions (v0.25.0, v3.0.0, v0.27.0, 11.3.0):** the lab behaves the same every time it's deployed, instead of changing when a new `latest` comes out.
- **Known limitation, one vantage point:** everything is probed from HQ. If HQ's own link breaks, every branch looks down. Real setups probe from several sites so the prober isn't a single point of failure.

## Phase 4 decisions

- **A chaos script, not manual commands:** `scripts/chaos.py` breaks and restores each failure the same way every time, so the incident engine can be tested on failures I can repeat.
- **One table of scenarios:** each scenario has `break`, `restore` and `is_broken`. Adding a new failure means adding one entry.
- **`status` asks the lab, not a state file:** a file goes stale if someone fixes things by hand. The lab is always right.
- **One failure at a time:** `break` refuses if something is already broken, so every incident has exactly one cause.
- **Safe to re-run:** restoring something that isn't broken, or breaking it twice, does nothing.
- **Ground-truth log:** every break and restore goes to `logs/chaos.jsonl` with a UTC time (the same clock as Prometheus and Alertmanager). Phase 5 checks the engine's answer against it and times it. The log is gitignored.
- **`is_broken` checks what was changed, not the symptom:** the `UP` flag on hq-r1 eth3, not `operstate` (which also says down if Branch B's side fails); the hello timer, not the OSPF neighbour (so `status` is right before the 40 s dead timer runs out).
- **OSPF break = hello-timer mismatch on hq-r1 eth1:** the cable stays up, so a simple link check passes and diagnosis has to look at OSPF itself. Running config only, like someone typing a bad command live.
- **Pod crash uses the Recreate strategy:** with the default RollingUpdate, Kubernetes kept the old pods because the new pod never became Ready, so the bad version never took over (tested Dec 11). Recreate stops the old pods first, like a bad release with no safe rollout.
- **Restore matches git exactly:** the pod-crash restore sets `FAIL_MODE=none` and RollingUpdate, as in `app/api.yaml`. The pods came back with the same ReplicaSet name, which shows there's no config drift.
- **The app check goes through the api:** the probe loaded `/`, a static page nginx serves by itself, so a dead api fired no alert. It now loads `/api/status` (web → api). Check what users actually use.
- **Each failure has its own alert pattern** (input for Phase 5):

  | Scenario | Alerts |
  |---|---|
  | link-down | SiteUnreachable brb, HostUnreachable brb |
  | ospf-bad-config | SiteUnreachable bra + brb, HostUnreachable bra + brb + hq |
  | pod-crash | AppDown hq (the api returns 502 Bad Gateway) |

- **The single vantage point shows up:** the OSPF break makes both branches *look* down, because the Blackbox exporter sits behind hq-sw1. Engine rule: if every branch is down at once, check HQ first.
- **After a host restart, redeploy:** Docker brings the containers back but not Containerlab's links (hq-r1 said eth3 "does not exist"). Always destroy and deploy.

## Phase 5 decisions

1. The engine runs on the WSL host, not in a container. It was the quickest way to get `docker exec` working on the routers. A container would need the Docker socket mounted, which is basically root on the host. I can move it into a container later (with SSH to the routers instead).
2. An incident = alert fingerprint + start time. Alertmanager resends the same alert, and the fingerprint is the same for every outage of that alert at that site. The start time is what tells two outages apart. The database enforces this with a UNIQUE rule.
3. SQLite instead of PostgreSQL: one file, no extra container, and plenty for a lab. Easy to swap later.
4. The webhook replies "ok" right away and runs the checks in the background. If Alertmanager had to wait for slow checks, it could time out and send the alert again. Accept fast, process after.
5. The link-down runbook checks admin state, then signal, then BGP, in that order, so it reports the root cause and not the symptom. BGP drops because the link is down, not the other way round.
6. HostUnreachable alerts get past the inhibit rule, because a host alert fires before the site alert exists, so there's nothing to inhibit it yet. For now the engine only diagnoses SiteUnreachable and AppDown and just records HostUnreachable.
7. First measurement: break to root cause in 69 s. About 58 s of that is detection (probe interval + `for: 30s`), and about 10 s is Alertmanager's `group_wait`. The checks take under 1 s. To go faster I'd shorten those timers, at the cost of more false alarms from short blips.
8. The OSPF check runs first in the SiteUnreachable runbook. The monitor sits behind hq-sw1, so a break inside HQ makes every branch look down even when their links and BGP are fine. I check from the monitor outward: hq-sw1, hq-r1, WAN link, branch. Before this, an OSPF break was diagnosed as "unknown".
9. The OSPF hello interval is `timerMsecs`. `timerHelloInMsecs` looks like it, but it's a countdown to the next hello and changes every second.
10. One OSPF break made 7 incidents (5 HostUnreachable + 2 SiteUnreachable), plus a flap while it recovered. Next improvement: group related alerts into one incident (correlation) and ignore short blips (flap damping).
11. After adding the OSPF check, I re-ran link-down to make sure it was still diagnosed correctly (regression test). It was, and the evidence now shows OSPF was checked and found fine first.
12. Pod-crash: a 502 means nginx is up but the api behind it is down. "000" (no answer at all) with healthy pods would point to the network path instead. The runbook checks the pods (cause) before the HTTP code (symptom).

## Phase 5b decisions

- **bgp-down:** fires the same alert as link-down (SiteUnreachable brb). The runbook tells them apart by checking the interface first (it's up), then BGP (`adminShutDown: true`), so it reports "shut by an admin" instead of just "down". Who caused it changes the fix.
- **bgp-down changes the fix:** the peer was shut on purpose, so the fix is turning it back on, not chasing a cable.
- **bad-image-tag uses Recreate on purpose:** with RollingUpdate, the old pods keep serving while the new ones can't pull their image, so nothing breaks.
- **That's what safe rollouts are for:** RollingUpdate is what keeps a bad image from taking the app down. The chaos turns it off to get a real outage.
- **The image comes from the pod spec, not the status:** the status can be missing while the image is still being pulled. The spec always shows what was asked for, typo included.
- **Both pull errors count:** `ErrImagePull` is the first failure and `ImagePullBackOff` is the wait before the next try. Same cause.
- **An unplanned test passed:** after a lab rebuild, before the app was redeployed, incident #30 (AppDown, Dec 16) was diagnosed "no api pods exist". No chaos scenario caused it, and the answer was still right.
- **mtu-mismatch is checked after the timers:** a timer mismatch stops OSPF at the first stage (hellos). An MTU mismatch stops it later, in ExStart, when the routers swap database descriptions. The runbook checks in the same order.
- **mtu-mismatch signature:** the neighbour is seen (`nbrCount` 1) but never gets to Full (`nbrAdjacentCount` 0).
- **The mtu-mismatch chaos clears the OSPF process:** MTU is only compared while a neighbourship is forming. A neighbour that's already Full never notices the change.
- **firewall-block story:** someone meant to block Branch B's guest VLAN (10.3.30.0/24) but typed /16, which blocks all of Branch B.
- **BGP stays up during firewall-block:** BGP is hq-r1's own traffic, so iptables handles it in INPUT/OUTPUT. The DROP rule is in FORWARD, which only sees traffic passing through.
- **Only blame a rule that covers the whole site:** the runbook uses `subnet_of`, not `overlaps`. A correct guest-only rule overlaps Branch B, but it can't make the whole site unreachable.
- **The firewall-block chaos installs iptables if it's missing:** a lab rebuild gives a fresh hq-r1 without it.
- **dns-failure is silent at first:** with CoreDNS at 0, nothing broke until a pod restarted. nginx looks up "api" only once, when it starts.
- **That's a monitoring gap:** no alert fired while DNS was down, only for the outage later. A direct CoreDNS alert would catch it sooner.
- **The dns-failure break waits for CoreDNS to be fully gone:** CoreDNS keeps answering for 5 s after it's told to stop (`lameduck`), so web pods restarted too soon could still find the api.
- **The dns-failure restore waits for CoreDNS to be ready:** web restarted before DNS answers just crashes again.
- **The dns-failure restore deletes the web pods, not `rollout restart`:** the deployment stays exactly as in git, like the Phase 4 rule "Restore matches git exactly".
- **DNS comes right after "no api pods" in the app runbook:** every pod depends on DNS, so it's the lowest layer.
- **disk-full uses a 20Mi in-memory disk:** `/data` is a tmpfs (`medium: Memory`), so filling it never touches the real disk. Writing past 20Mi gives "No space left on device", and the pod isn't evicted (tested Dec 16).
- **disk-full is "up but broken":** `/health` never writes, so the pods stay Ready while users get 500s. Kubernetes' health checks can say "fine" when the app isn't.
- **The disk-full chaos has two guards:** break refuses unless `/data` is a tmpfs in every api pod, and `dd` can't write more than 25 MiB.
- **The disk-full chaos rotates the log:** on a full tmpfs, appends to the existing log still worked, because its last 4 KiB page had room. A new file needs a new page, so the 500s start right away.
- **Only blame the disk on a 500:** a full disk makes the api answer 500. "000" means no answer at all, which points to the network instead.
- **The disk check survives a pod dying mid-check:** that pod is recorded as an error instead of crashing the runbook.
- **Alert patterns of the new scenarios** (as the engine recorded them, host alerts included):

  | Scenario | Alerts |
  |---|---|
  | bgp-down | SiteUnreachable brb, HostUnreachable brb (same alerts as link-down) |
  | bad-image-tag | AppDown hq (502: nginx is up, the api isn't) |
  | mtu-mismatch | SiteUnreachable bra + brb, HostUnreachable hq (both branches look down, like ospf-bad-config) |
  | firewall-block | SiteUnreachable brb, HostUnreachable brb (same alerts as link-down) |
  | dns-failure | AppDown hq (000: nginx itself is down, so nothing answers) |
  | disk-full | AppDown hq (500: everything is up, but the api answers with an error) |

- **Before and after each new branch:** three scenarios ran once before their runbook branch existed, then again after. bad-image-tag went from "unknown" (#31) to the right cause (#32). dns-failure went from the symptom, "web (nginx) pod not ready" (#52), to the cause (#53). disk-full went from "unknown" (#54) to the right cause (#55).
