import json
import subprocess


def run(node, cmd):
    """Run a command inside a lab container and return its output."""
    result = subprocess.run(
        ["docker", "exec", f"clab-netmedic-{node}", *cmd],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{node}: {' '.join(cmd)} failed: {result.stderr.strip()}")
    return result.stdout


def interface(node, ifname):
    """Is an interface up? Returns {'admin_up': True/False, 'oper': 'UP'/'DOWN'}."""
    data = json.loads(run(node, ["ip", "-j", "link", "show", ifname]))[0]
    return {"admin_up": "UP" in data["flags"], "oper": data["operstate"]}


def kubectl(*args):
    """Run kubectl inside the kind node."""
    result = subprocess.run(
        ["docker", "exec", "hq-k8s-control-plane", "kubectl",
         "--kubeconfig", "/etc/kubernetes/admin.conf", *args],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def pods(prefix, namespace="netmedic"):
    """Status of each pod whose name starts with prefix (e.g. 'api-')."""
    data = json.loads(kubectl("get", "pods", "-n", namespace, "-o", "json"))
    found = []
    for p in data["items"]:
        name = p["metadata"]["name"]
        if not name.startswith(prefix):
            continue
        cs = (p["status"].get("containerStatuses") or [{}])[0]
        found.append({
            "name": name,
            "image": p["spec"]["containers"][0]["image"],
            "ready": cs.get("ready", False),
            "restarts": cs.get("restartCount", 0),
            "waiting": cs.get("state", {}).get("waiting", {}).get("reason"),
        })
    return found


def app_http_code():
    """HTTP status of the app as seen from hq-pc1. '000' means no answer (timeout)."""
    r = subprocess.run(
        ["docker", "exec", "clab-netmedic-hq-pc1", "curl", "-s", "-o", "/dev/null",
         "-w", "%{http_code}", "-m", "5", "http://10.1.20.20:30080/api/status"],
        capture_output=True, text=True,
    )
    return r.stdout.strip() or "000"

def ospf_interface(node, ifname):
    """OSPF timers, MTU, and how many neighbours an interface sees vs. has fully connected."""
    out = run(node, ["vtysh", "-c", f"show ip ospf interface {ifname} json"])
    i = json.loads(out)["interfaces"][ifname]
    return {
        "hello_s": i["timerMsecs"] // 1000,
        "dead_s": i["timerDeadSecs"],
        "neighbors_full": i["nbrAdjacentCount"],
        "mtu": i["mtuBytes"],
        "neighbors_seen": i["nbrCount"],
    }

def bgp_neighbor(node, neighbor_ip):
    """BGP peer state, whether an admin shut it, and why it last reset."""
    out = run(node, ["vtysh", "-c", f"show bgp neighbors {neighbor_ip} json"])
    n = json.loads(out)[neighbor_ip]
    return {
        "state": n["bgpState"],
        "admin_shutdown": n.get("adminShutDown", False),
        "last_reset": n.get("lastResetDueTo", "never"),
    }


def firewall_drops(node):
    """FORWARD rules that DROP or REJECT: destination, action and the full rule. [] if no iptables."""
    if not run(node, ["sh", "-c", "command -v iptables || true"]).strip():
        return []
    drops = []
    # -S prints each rule on one line, the way you'd type it: "-A FORWARD -d 10.3.0.0/16 -j DROP"
    for line in run(node, ["iptables", "-S", "FORWARD"]).splitlines():
        parts = line.split()
        if parts[:2] != ["-A", "FORWARD"] or "-j" not in parts:
            continue
        action = parts[parts.index("-j") + 1]
        if action not in ("DROP", "REJECT"):
            continue
        # No -d means the rule matches every destination
        dest = parts[parts.index("-d") + 1] if "-d" in parts else "0.0.0.0/0"
        drops.append({"dest": dest, "action": action, "rule": line})
    return drops


def coredns():
    """Cluster DNS: how many CoreDNS pods are wanted vs. ready."""
    dep = json.loads(kubectl("get", "deployment", "coredns", "-n", "kube-system", "-o", "json"))
    return {
        "desired": dep["spec"]["replicas"],
        # Kubernetes leaves readyReplicas out when none are ready
        "ready": dep["status"].get("readyReplicas", 0),
    }