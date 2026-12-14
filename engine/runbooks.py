from engine import checks

# How HQ reaches each branch (from your IP plan)
WAN = {
    "bra": {"interface": "eth2", "neighbor": "10.255.0.2"},
    "brb": {"interface": "eth3", "neighbor": "10.255.0.6"},
}


def diagnose_site_unreachable(site):
    """Return (cause, evidence) for a SiteUnreachable alert."""
    evidence = []
    link = WAN[site]
    ifname = link["interface"]

    # 1. Check the interface
    iface = checks.interface("hq-r1", ifname)
    evidence.append(f"hq-r1 {ifname}: {iface}")

    # 2. Check BGP
    bgp = checks.bgp_state("hq-r1", link["neighbor"])  # fixed: no "ifname="
    evidence.append(f"BGP to {link['neighbor']}: {bgp}")

    # 3. Decide, lowest layer first (cause before symptom)
    if not iface["admin_up"]:
        return f"link down: hq-r1 {ifname} was shut", evidence
    elif iface["oper"] != "UP":  # added: turned on but no signal
        return f"link down: hq-r1 {ifname} has no signal (cable or far end)", evidence
    elif bgp != "Established":  # fixed: BGP says "Established", not "UP"
        return f"BGP session to {site} down ({bgp})", evidence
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

    # Decide: causes (pods) before symptoms (HTTP code)
    if not api:
        return "no api pods exist (deployment scaled to 0 or deleted?)", evidence
    elif any(p["waiting"] == "CrashLoopBackOff" for p in api):
        restarts = max(p["restarts"] for p in api)
        return f"api pods crash-looping ({restarts} restarts)", evidence
    elif not any(p["ready"] for p in web):
        return "web (nginx) pod not ready", evidence
    elif code == "000":
        return "app unreachable: pods healthy, check the network path (hq-sw1 / VLAN 20)", evidence
    else:
        return "unknown", evidence