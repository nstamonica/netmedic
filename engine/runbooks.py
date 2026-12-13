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