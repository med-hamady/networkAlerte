"""Appareils derrière un CPE : parsing ARP + baux, fabricant, MAC aléatoire."""

from app.services import lan_devices_service as svc

ARP = """172.16.0.34 70:a7:41:17:a6:9d br1
172.16.0.5 aa:bb:cc:dd:ee:ff br1
172.16.0.20 00:00:00:00:00:00 br1
garbage
"""
LEASES = "1796691096 70:a7:41:17:a6:9d 172.16.0.34 36326622MOHAMED *\n1 aa:bb:cc:dd:ee:ff 172.16.0.5 * *\n"


def test_parse_joins_arp_and_leases():
    devs = svc.parse_lan_devices(ARP, LEASES)
    assert [d["ip"] for d in devs] == ["172.16.0.5", "172.16.0.34"]  # tri numérique, 00:… ignorée
    by_mac = {d["mac"]: d for d in devs}
    assert by_mac["70:A7:41:17:A6:9D"]["hostname"] == "36326622MOHAMED"
    assert by_mac["AA:BB:CC:DD:EE:FF"]["hostname"] is None  # nom « * » = aucun


def test_random_mac_has_no_vendor_and_is_flagged():
    assert svc.is_random_mac("da:a1:19:00:00:01")  # bit local-admin posé
    assert not svc.is_random_mac("70:a7:41:17:a6:9d")
    assert svc.vendor_for("da:a1:19:00:00:01") is None


def test_vendor_comes_from_embedded_oui_table():
    assert "Ubiquiti" in (svc.vendor_for("70:a7:41:17:a6:9d") or "")


def test_ip_sort_is_numeric_not_lexical():
    arp = "172.16.0.100 70:a7:41:00:00:01 br1\n172.16.0.9 70:a7:41:00:00:02 br1\n"
    assert [d["ip"] for d in svc.parse_lan_devices(arp, "")] == ["172.16.0.9", "172.16.0.100"]
