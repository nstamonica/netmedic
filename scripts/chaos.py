#!/usr/bin/env python3
"""chaos.py: break parts of the NetMedic lab on purpose, and put them back."""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "chaos.jsonl"
KUBECTL = Path(__file__).resolve().parent / "kubectl.sh"


def run(cmd):
    """Run a command and return its output. Stop the script if it fails."""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"command failed: {' '.join(cmd)}\n{result.stderr.strip()}")
    return result.stdout.strip()


def lab(device, *cmd):
    """Run a command inside a lab container, e.g. lab("hq-r1", "ip", "link")."""
    return run(["docker", "exec", f"clab-netmedic-{device}", *cmd])


def kubectl(*args, namespace="netmedic"):
    """Run kubectl in a namespace (netmedic unless told otherwise), through scripts/kubectl.sh."""
    return run([str(KUBECTL), "-n", namespace, *args])


def try_kubectl(*args, namespace="netmedic"):
    """Like kubectl(), but returns None if the command fails instead of stopping the script."""
    result = subprocess.run([str(KUBECTL), "-n", namespace, *args], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def log_event(scenario, action):
    """Add one line to logs/chaos.jsonl: the ground truth for Phase 5."""
    LOG_FILE.parent.mkdir(exist_ok=True)
    event = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "scenario": scenario,
        "action": action,
    }
    with LOG_FILE.open("a") as f:
        f.write(json.dumps(event) + "\n")


# ---------- Scenario 1: link down ----------
def link_down_break():
    lab("hq-r1", "ip", "link", "set", "eth3", "down")


def link_down_restore():
    lab("hq-r1", "ip", "link", "set", "eth3", "up")


def link_down_is_broken():
    # Output looks like: "4: eth3@if5: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu ..."
    # The UP flag inside <...> is the admin state that `ip link set down` clears.
    out = lab("hq-r1", "ip", "-o", "link", "show", "eth3")
    flags = out.split("<", 1)[1].split(">", 1)[0].split(",")
    return "UP" not in flags


# ---------- Scenario 2: OSPF broken by a bad config change ----------
# hq-sw1 expects hellos every 10s (the default). Setting 25s on hq-r1 makes
# hq-sw1 ignore them, so the neighbour drops when the 40s dead timer runs out.
# Only the running config changes, like someone typing a bad command live.
def ospf_bad_config_break():
    lab("hq-r1", "vtysh", "-c", "configure terminal", "-c", "interface eth1",
        "-c", "ip ospf hello-interval 25")


def ospf_bad_config_restore():
    # The original config sets no timer, so removing ours puts it back exactly.
    lab("hq-r1", "vtysh", "-c", "configure terminal", "-c", "interface eth1",
        "-c", "no ip ospf hello-interval")


def ospf_bad_config_is_broken():
    # Checks the config we changed, not the neighbour, so status says BROKEN
    # right away, even before the neighbour drops.
    out = lab("hq-r1", "vtysh", "-c", "show ip ospf interface eth1")
    return "Hello 10s" not in out


# ---------- Scenario 3: pod crash ----------
# FAIL_MODE=crash makes the api quit as soon as it starts. With the default
# RollingUpdate, Kubernetes keeps the old pods until a new one is Ready, so
# nothing breaks (tested Dec 11). Recreate stops all old pods first, so we get
# a real outage, like a bad release shipped without a safe rollout.
CRASH_PATCH = {
    "spec": {
        "strategy": {"type": "Recreate", "rollingUpdate": None},
        "template": {"spec": {"containers": [
            {"name": "api", "env": [{"name": "FAIL_MODE", "value": "crash"}]},
        ]}},
    }
}

# Back to exactly what's in app/api.yaml: FAIL_MODE "none" and the default
# RollingUpdate strategy (Kubernetes fills in its default settings).
RESTORE_PATCH = {
    "spec": {
        "strategy": {"type": "RollingUpdate", "rollingUpdate": None},
        "template": {"spec": {"containers": [
            {"name": "api", "env": [{"name": "FAIL_MODE", "value": "none"}]},
        ]}},
    }
}


def pod_crash_break():
    kubectl("patch", "deployment", "api", "-p", json.dumps(CRASH_PATCH))


def pod_crash_restore():
    kubectl("patch", "deployment", "api", "-p", json.dumps(RESTORE_PATCH))

def pod_crash_is_broken():
    # Checks the setting we changed, not the pods, same idea as scenarios 1-2.
    dep = json.loads(kubectl("get", "deployment", "api", "-o", "json"))
    env = dep["spec"]["template"]["spec"]["containers"][0].get("env", [])
    return any(e["name"] == "FAIL_MODE" and e.get("value") == "crash" for e in env)


# ---------- Scenario 4: BGP neighbour shut ----------
# Someone shut the Branch B peer for maintenance and forgot to turn it back on.
# The link stays up, so this must be told apart from link-down.
def bgp_down_break():
    lab("hq-r1", "vtysh", "-c", "configure terminal", "-c", "router bgp 65001",
        "-c", "neighbor 10.255.0.6 shutdown")


def bgp_down_restore():
    lab("hq-r1", "vtysh", "-c", "configure terminal", "-c", "router bgp 65001",
        "-c", "no neighbor 10.255.0.6 shutdown")


def bgp_down_is_broken():
    # Checks the config we changed, same idea as the other scenarios.
    out = lab("hq-r1", "vtysh", "-c", "show running-config")
    return "neighbor 10.255.0.6 shutdown" in out


# ---------- Scenario 5: bad image tag ----------
# A release shipped with a typo in the image tag (alpinee), so Kubernetes
# can't pull the image. Recreate for the same reason as pod-crash: with
# RollingUpdate the old pods keep serving and nothing breaks.
BAD_IMAGE_PATCH = {
    "spec": {
        "strategy": {"type": "Recreate", "rollingUpdate": None},
        "template": {"spec": {"containers": [
            {"name": "api", "image": "python:3.12-alpinee"},
        ]}},
    }
}

# Back to exactly what's in app/api.yaml: the real image tag and the default
# RollingUpdate strategy.
BAD_IMAGE_RESTORE_PATCH = {
    "spec": {
        "strategy": {"type": "RollingUpdate", "rollingUpdate": None},
        "template": {"spec": {"containers": [
            {"name": "api", "image": "python:3.12-alpine"},
        ]}},
    }
}


def bad_image_tag_break():
    kubectl("patch", "deployment", "api", "-p", json.dumps(BAD_IMAGE_PATCH))


def bad_image_tag_restore():
    kubectl("patch", "deployment", "api", "-p", json.dumps(BAD_IMAGE_RESTORE_PATCH))


def bad_image_tag_is_broken():
    # Checks the image we changed, not the pods, same idea as the other scenarios.
    dep = json.loads(kubectl("get", "deployment", "api", "-o", "json"))
    image = dep["spec"]["template"]["spec"]["containers"][0]["image"]
    return image == "python:3.12-alpinee"


# ---------- Scenario 6: MTU mismatch ----------
# Someone changed the MTU on one side of the HQ router <-> switch link.
# Routers only compare MTU while forming an adjacency (in the DBD packets),
# so a neighbour that's already Full wouldn't notice: clearing the OSPF
# process makes it form again, and it gets stuck in ExStart. The cable stays
# up and the timers match, so link and timer checks both pass.
def mtu_mismatch_break():
    lab("hq-r1", "ip", "link", "set", "eth1", "mtu", "1500")
    lab("hq-r1", "vtysh", "-c", "clear ip ospf process")


def mtu_mismatch_restore():
    # 9500 is the Containerlab default, which matches hq-sw1.
    lab("hq-r1", "ip", "link", "set", "eth1", "mtu", "9500")
    lab("hq-r1", "vtysh", "-c", "clear ip ospf process")


def mtu_mismatch_is_broken():
    # Checks the setting we changed (the MTU), not the OSPF neighbour.
    data = json.loads(lab("hq-r1", "ip", "-j", "link", "show", "eth1"))[0]
    return data["mtu"] == 1500


# ---------- Scenario 7: firewall block ----------
# Someone meant to block Branch B's guest VLAN (10.3.30.0/24) but typed /16,
# which blocks all of Branch B. The link and BGP stay up: BGP to 10.255.0.6
# is hq-r1's own traffic, not forwarded, so only traffic to the site dies.
# A lab rebuild gives a fresh container without iptables, so break installs it.
def hq_r1_has_iptables():
    # "|| true" so a missing iptables gives empty output instead of an error
    # (lab() stops the whole script on any error).
    return lab("hq-r1", "sh", "-c", "command -v iptables || true") != ""


def firewall_block_break():
    if not hq_r1_has_iptables():
        lab("hq-r1", "apk", "add", "--no-cache", "iptables")
    lab("hq-r1", "iptables", "-I", "FORWARD", "-d", "10.3.0.0/16", "-j", "DROP")


def firewall_block_restore():
    lab("hq-r1", "iptables", "-D", "FORWARD", "-d", "10.3.0.0/16", "-j", "DROP")


def firewall_block_is_broken():
    # Checks the rule we added. No iptables means no rule, so not broken.
    if not hq_r1_has_iptables():
        return False
    out = lab("hq-r1", "iptables", "-S", "FORWARD")
    return "-A FORWARD -d 10.3.0.0/16 -j DROP" in out.splitlines()


# ---------- Scenario 8: DNS failure ----------
# Cluster DNS (CoreDNS) goes down. Nothing breaks at first: running pods
# already know the addresses. nginx only looks up "api" when it starts, so
# once the web pods restart (like after a node reboot) it fails with
# "host not found in upstream api" and crash-loops.
def wait_for_no_coredns_pods():
    # CoreDNS keeps answering for 5s after it's told to stop (lameduck in its
    # Corefile), so web pods restarted too soon could still resolve api.
    for _ in range(60):
        if not kubectl("get", "pods", "-l", "k8s-app=kube-dns", "-o", "name",
                       namespace="kube-system"):
            return
        time.sleep(1)
    sys.exit("coredns pods still running after 60s; run restore dns-failure to undo")


def dns_failure_break():
    kubectl("scale", "deployment", "coredns", "--replicas=0", namespace="kube-system")
    wait_for_no_coredns_pods()
    kubectl("delete", "pods", "-l", "app=web")


def dns_failure_restore():
    kubectl("scale", "deployment", "coredns", "--replicas=2", namespace="kube-system")
    # Wait until DNS answers again: web restarted before that just crashes again.
    kubectl("rollout", "status", "deployment/coredns", "--timeout=90s",
            namespace="kube-system")
    # Deleting the pods (not rollout restart) skips the CrashLoopBackOff wait
    # and leaves the deployment exactly as in app/web.yaml.
    kubectl("delete", "pods", "-l", "app=web")


def dns_failure_is_broken():
    # Checks the setting we changed (desired replicas), not the web pods.
    dep = json.loads(kubectl("get", "deployment", "coredns", "-o", "json",
                             namespace="kube-system"))
    return dep["spec"]["replicas"] == 0


# ---------- Scenario 9: disk full ----------
# The api logs every request to /data/requests.log. /data is a 20Mi in-memory
# volume (tmpfs, see app/api.yaml), so this never touches the real disk.
# Once it's full, /api/status answers 500, but /health doesn't write, so the
# pods stay Ready: up, but broken.
def api_pods():
    return kubectl("get", "pods", "-l", "app=api",
                   "-o", "jsonpath={.items[*].metadata.name}").split()


def data_is_tmpfs(pod):
    # /proc/mounts lines look like: "tmpfs /data tmpfs rw,size=20480k 0 0"
    mounts = kubectl("exec", pod, "--", "cat", "/proc/mounts")
    return any(line.split()[1:3] == ["/data", "tmpfs"] for line in mounts.splitlines())


def disk_full_break():
    pods = api_pods()
    if not pods:
        sys.exit("no api pods to fill")
    # Guard 1: only ever fill a tmpfs. Without the /data volume (app not
    # redeployed yet), dd would write into the container's own filesystem,
    # which is the real disk. Checks every pod before filling any.
    not_tmpfs = [p for p in pods if not data_is_tmpfs(p)]
    if not_tmpfs:
        sys.exit(f"/data isn't a tmpfs in {', '.join(not_tmpfs)}; redeploy the app first")
    for pod in pods:
        # 1. Remove the old rotated log first: if mv replaced it after dd, its
        #    space would be freed and the app could write again.
        # 2. Guard 2: count=25 caps dd at 25 MiB, whatever happens. dd ends with
        #    "No space left on device" (that's the point), hence "; true".
        # 3. Rotate the log: its last 4 KiB page still has room, so appends would
        #    keep working for ~70 lines. A new file needs a new page: none left.
        kubectl("exec", pod, "--", "sh", "-c",
                "rm -f /data/requests.log.1; "
                "dd if=/dev/zero of=/data/filler bs=1M count=25 2>/dev/null; "
                "mv /data/requests.log /data/requests.log.1 2>/dev/null; true")


def disk_full_restore():
    for pod in api_pods():
        kubectl("exec", pod, "--", "rm", "-f", "/data/filler")


def disk_full_is_broken():
    # Checks what we changed (the filler file). A pod we can't exec into
    # (e.g. during pod-crash) can't be checked, so it counts as not filled.
    return any(try_kubectl("exec", pod, "--", "test", "-e", "/data/filler") is not None
               for pod in api_pods())


SCENARIOS = {
    "link-down": {
        "about": "cut the HQ <-> Branch B link (hq-r1 eth3)",
        "break": link_down_break,
        "restore": link_down_restore,
        "is_broken": link_down_is_broken,
    },
    "ospf-bad-config": {
        "about": "wrong OSPF hello timer on hq-r1 eth1 (to hq-sw1)",
        "break": ospf_bad_config_break,
        "restore": ospf_bad_config_restore,
        "is_broken": ospf_bad_config_is_broken,
    },
    "pod-crash": {
        "about": "api pods crash on start (FAIL_MODE=crash, Recreate rollout)",
        "break": pod_crash_break,
        "restore": pod_crash_restore,
        "is_broken": pod_crash_is_broken,
    },
    "bgp-down": {
        "about": "BGP peer to Branch B shut on hq-r1 (link stays up)",
        "break": bgp_down_break,
        "restore": bgp_down_restore,
        "is_broken": bgp_down_is_broken,
    },
    "bad-image-tag": {
        "about": "api image tag typo (python:3.12-alpinee), Recreate rollout",
        "break": bad_image_tag_break,
        "restore": bad_image_tag_restore,
        "is_broken": bad_image_tag_is_broken,
    },
    "mtu-mismatch": {
        "about": "hq-r1 eth1 MTU 1500 vs hq-sw1 9500 (OSPF stuck in ExStart)",
        "break": mtu_mismatch_break,
        "restore": mtu_mismatch_restore,
        "is_broken": mtu_mismatch_is_broken,
    },
    "firewall-block": {
        "about": "DROP rule on hq-r1 for 10.3.0.0/16 (meant the 10.3.30.0/24 guest VLAN)",
        "break": firewall_block_break,
        "restore": firewall_block_restore,
        "is_broken": firewall_block_is_broken,
    },
    "dns-failure": {
        "about": "CoreDNS scaled to 0, web pods restarted (nginx can't resolve api)",
        "break": dns_failure_break,
        "restore": dns_failure_restore,
        "is_broken": dns_failure_is_broken,
    },
    "disk-full": {
        "about": "api /data (20Mi in-memory volume) filled in every api pod",
        "break": disk_full_break,
        "restore": disk_full_restore,
        "is_broken": disk_full_is_broken,
    },
}


def main():
    parser = argparse.ArgumentParser(description="Break the NetMedic lab on purpose.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show the scenarios")
    sub.add_parser("status", help="show what's broken right now")
    for name in ("break", "restore"):
        p = sub.add_parser(name)
        p.add_argument("scenario", choices=SCENARIOS)
    args = parser.parse_args()

    if args.command == "list":
        width = max(len(n) for n in SCENARIOS)
        for name, s in SCENARIOS.items():
            print(f"{name:<{width}}  {s['about']}")

    elif args.command == "status":
        width = max(len(n) for n in SCENARIOS)
        for name, s in SCENARIOS.items():
            state = "BROKEN" if s["is_broken"]() else "ok"
            print(f"{name:<{width}}  {state}")

    elif args.command == "break":
        broken = [n for n, s in SCENARIOS.items() if s["is_broken"]()]
        if broken:
            sys.exit(f"already broken: {', '.join(broken)}. Restore it first.")
        SCENARIOS[args.scenario]["break"]()
        log_event(args.scenario, "break")
        print(f"broke {args.scenario}")

    elif args.command == "restore":
        s = SCENARIOS[args.scenario]
        if not s["is_broken"]():
            print(f"{args.scenario} isn't broken, nothing to do")
            return
        s["restore"]()
        log_event(args.scenario, "restore")
        print(f"restored {args.scenario}")


if __name__ == "__main__":
    main()
