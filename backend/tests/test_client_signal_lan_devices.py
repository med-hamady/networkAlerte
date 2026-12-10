"""GET /client-signal — champ AJOUTÉ `lan_devices` (appareils sur le LAN du CPE).

Le contrat existant d'un tiers ne doit pas bouger : le champ est ajouté **en fin**
de réponse, et sa lecture ne peut ni faire échouer ni modifier le reste.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.schemas.client_signal import ClientSignalResponse
from app.services import client_signal_service as svc

# Champs de la réponse AVANT l'ajout — un tiers en dépend, ils ne bougent pas.
_EXISTING_FIELDS = [
    "mac", "lr_id", "lr_name", "status", "signal_dbm", "quality", "message",
    "measured_at", "latency_avg_ms", "latency_quality", "latency_message",
    "latency_target", "latency_packets_sent", "latency_packet_size_bytes",
    "rocket", "site_name", "site_status", "rocket_name", "rocket_status",
]


def test_existing_fields_keep_their_name_and_order_and_lan_devices_is_last():
    fields = list(ClientSignalResponse.model_fields)
    assert fields[: len(_EXISTING_FIELDS)] == _EXISTING_FIELDS
    assert fields[len(_EXISTING_FIELDS):] == ["lan_devices"]


def _lr():
    return SimpleNamespace(id=7, name="x", status="up", mac_address="aa:bb:cc:00:00:01")


async def test_lan_read_passes_the_devices_through(monkeypatch):
    payload = {"ok": True, "message": "OK", "devices": [
        {"ip": "172.16.0.34", "mac": "70:A7:41:17:A6:9D", "vendor": "Ubiquiti Inc",
         "random_mac": False, "hostname": "h"},
    ]}

    async def fake(_lr):
        return payload

    monkeypatch.setattr(svc.lan_devices_service, "get_lan_devices", fake)
    out = await svc._read_lan_devices(_lr())
    assert out.ok and out.devices[0].mac == "70:A7:41:17:A6:9D"


async def test_lan_read_never_raises_on_failure(monkeypatch):
    async def boom(_lr):
        raise RuntimeError("ssh")

    monkeypatch.setattr(svc.lan_devices_service, "get_lan_devices", boom)
    out = await svc._read_lan_devices(_lr())
    assert out.ok is False and out.devices == []


async def test_lan_read_is_bounded_in_time(monkeypatch):
    async def slow(_lr):
        await asyncio.sleep(5)

    monkeypatch.setattr(svc.lan_devices_service, "get_lan_devices", slow)
    monkeypatch.setattr(svc, "_LAN_READ_TIMEOUT_S", 0.05)
    out = await svc._read_lan_devices(_lr())
    assert out.ok is False and "délai" in out.message


def _stub_everything(monkeypatch, lr, lan):
    async def find(_db, _mac):
        return "aa:bb:cc:00:00:01", lr

    async def sig(_db, _id):
        return -60.0, None

    async def lat(_db, _lr, _s):
        return 40.0, None

    async def site(_db, _name):
        return "up"

    monkeypatch.setattr(svc, "_find_lr", find)
    monkeypatch.setattr(svc, "_latest_signal", sig)
    monkeypatch.setattr(svc, "_measure_latency_live", lat)
    monkeypatch.setattr(svc.site_status_service, "get_site_status", site)
    monkeypatch.setattr(svc, "_read_lan_devices", lan)


def _full_lr():
    return SimpleNamespace(
        id=7, name="x", status="up", rocket=None, uisp_ap_name=None,
        site="A2 CT1", uisp_site_name=None, mac_address="aa:bb:cc:00:00:01",
    )


async def test_endpoint_result_keeps_existing_values_and_adds_lan(monkeypatch):
    from app.schemas.device import LanDevicesRead

    async def lan(_lr):
        return LanDevicesRead(ok=True, message="OK", devices=[])

    _stub_everything(monkeypatch, _full_lr(), lan)
    out = await svc.get_client_signal(None, "aa:bb:cc:00:00:01")
    assert out.quality == "excellent" and out.latency_avg_ms == 40.0
    assert out.site_status == "up"
    assert out.lan_devices.ok is True


async def test_failed_latency_cancels_the_lan_read(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def lan(_lr):
        started.set()
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    _stub_everything(monkeypatch, _full_lr(), lan)

    async def lat_fail(_db, _lr, _s):
        await started.wait()
        raise RuntimeError("latence")

    monkeypatch.setattr(svc, "_measure_latency_live", lat_fail)
    with pytest.raises(RuntimeError):
        await svc.get_client_signal(None, "aa:bb:cc:00:00:01")
    await asyncio.sleep(0)
    assert cancelled.is_set()
