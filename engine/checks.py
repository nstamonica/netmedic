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


def bgp_state(node, neighbor_ip):
    """BGP session state, e.g. 'Established', 'Active', 'Idle'."""
    out = run(node, ["vtysh", "-c", f"show bgp neighbors {neighbor_ip} json"])
    return json.loads(out)[neighbor_ip]["bgpState"]