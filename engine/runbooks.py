import ipaddress

from engine import checks

# How HQ reaches each branch (from your IP plan)
WAN = {
    "bra": {"interface": "eth2", "neighbor": "10.255.0.2", "prefix": "10.2.0.0/16"},
    "brb": {"interface": "eth3", "neighbor": "10.255.0.6", "prefix": "10.3.0.0/16"},
}


def diagnose_site_unreachable(site):
    """Return (cause, evidence) for a SiteUnreachable alert."""
    evidence = []

    # 0. Check HQ's own OSPF first: the monitor sits behind hq-sw1,
    #    so a break here makes every branch look down.
    ospf_problem, ospf_evidence = check_hq_ospf()
    evidence += ospf_evidence
    if ospf_problem:
        return ospf_problem, evidence

    link = WAN[site]
    ifname = link["interface"]

    # 1. Check the interface
    iface = checks.interface("hq-r1", ifname)
    evidence.append(f"hq-r1 {ifname}: {iface}")

    # 2. Check BGP
    bgp = checks.bgp_neighbor("hq-r1", link["neighbor"])
    evidence.append(f"BGP to {link['neighbor']}: {bgp}")

    # 3. Check the firewall on hq-r1
    drops = checks.firewall_drops("hq-r1")
    evidence.append(f"hq-r1 firewall drops: {drops}")

    # 4. Decide, lowest layer first (cause before symptom)
    if not iface["admin_up"]:
        return f"link down: hq-r1 {ifname} was shut", evidence
    elif iface["oper"] != "UP":
        return f"link down: hq-r1 {ifname} has no signal (cable or far end)", evidence
    elif bgp["admin_shutdown"]:
        return f"BGP peer to {site} was shut by an admin (neighbor {link['neighbor']} shutdown)", evidence
    elif bgp["state"] != "Established":
        return f"BGP session to {site} down ({bgp['state']}, last reset: {bgp['last_reset']})", evidence
    # new: routing works, but a firewall rule drops everything going to the site
    elif any(ipaddress.ip_network(link["prefix"]).subnet_of(ipaddress.ip_network(r["dest"]))
             for r in drops):
        rule = next(r["rule"] for r in drops
                    if ipaddress.ip_network(link["prefix"]).subnet_of(ipaddress.ip_network(r["dest"])))
        return f"firewall on hq-r1 drops all traffic to {site} ({rule})", evidence
    else:
        return "unknown", evidence

def diagnose_app_down():
    """Return (cause, evidence) for an AppDown alert."""
    evidence = []
    api = checks.pods("api-")
    web = checks.pods("web-")
    code = checks.app_http_code()

    evidence.append(f"api pods: {api}")
    evidence.append(f"web pods: {web}")
    evidence.append(f"HTTP from hq-pc1: {code}")
    dns = checks.coredns()
    evidence.append(f"CoreDNS: {dns}")
    disks = checks.api_disk()
    evidence.append(f"api disk: {disks}")

    # Decide: causes (pods) before symptoms (HTTP code)
    if not api:
        return "no api pods exist (deployment scaled to 0 or deleted?)", evidence
    elif dns["ready"] == 0:
        return "cluster DNS (CoreDNS) is down: pods can't look up each other, so nginx can't find the api", evidence
    # new: the image can't be downloaded, so the code never even starts
    elif any(p["waiting"] in ("ErrImagePull", "ImagePullBackOff") for p in api):
        image = api[0]["image"]
        return f"api can't start: image {image} can't be pulled (typo in the tag?)", evidence
    elif any(p["waiting"] == "CrashLoopBackOff" for p in api):
        restarts = max(p["restarts"] for p in api)
        return f"api pods crash-looping ({restarts} restarts)", evidence
    elif not any(p["ready"] for p in web):
        return "web (nginx) pod not ready", evidence
    elif code == "500" and any(d.get("used_pct", 0) >= 95 for d in disks):
        full = next(d for d in disks if d.get("used_pct", 0) >= 95)
        return (f"api disk full: /data at {full['used_pct']}% on {full['pod']} "
                f"(biggest file: {full['biggest_file']}, {full['biggest_mib']} MiB)"), evidence
    elif code == "000":
        return "app unreachable: pods healthy, check the network path (hq-sw1 / VLAN 20)", evidence
    else:
        return "unknown", evidence

def check_hq_ospf():
    """Is OSPF between hq-r1 and hq-sw1 working? Returns (problem or None, evidence)."""
    r1 = checks.ospf_interface("hq-r1", "eth1")
    sw1 = checks.ospf_interface("hq-sw1", "eth1")
    evidence = [f"hq-r1 eth1 OSPF: {r1}", f"hq-sw1 eth1 OSPF: {sw1}"]

    if r1["neighbors_full"] > 0:
        return None, evidence  # OSPF is fine
    elif r1["hello_s"] != sw1["hello_s"]:
        return f"OSPF down: hello timer mismatch on hq-r1 eth1 ({r1['hello_s']}s vs hq-sw1 {sw1['hello_s']}s)", evidence
    elif r1["dead_s"] != sw1["dead_s"]:
        return f"OSPF down: dead timer mismatch on hq-r1 eth1 ({r1['dead_s']}s vs hq-sw1 {sw1['dead_s']}s)", evidence
    elif r1["mtu"] != sw1["mtu"]:
        return f"OSPF stuck in ExStart: MTU mismatch on hq-r1 eth1 ({r1['mtu']} vs hq-sw1 {sw1['mtu']})", evidence
    else:
        return "OSPF down between hq-r1 and hq-sw1 (timers match, cause unknown)", evidence