#!/usr/bin/env python3
"""chaos.py: break parts of the NetMedic lab on purpose, and put them back."""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "chaos.jsonl"


def run(cmd):
    """Run a command and return its output. Stop the script if it fails."""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"command failed: {' '.join(cmd)}\n{result.stderr.strip()}")
    return result.stdout.strip()


def lab(device, *cmd):
    """Run a command inside a lab container, e.g. lab("hq-r1", "ip", "link")."""
    return run(["docker", "exec", f"clab-netmedic-{device}", *cmd])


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