"""
Renforcement des blocages : deux trous révélés par l'incident DNS du 2026-12-21.

1. **Un échec d'OUVERTURE de connexion à la base faisait SAUTER le client.**
   Mesuré : 8069 `socket.gaierror` en 24 h, ~20 clients sautés par tour, toujours
   les premiers de la liste. Le rejeu de `jobs._timed_job` ne voyait rien :
   `_fan_out` attrape l'exception LR par LR. Désormais le LR est REJOUÉ — et
   seulement sur ce type d'erreur.

2. **Un client dont la coupure n'était plus reconfirmée n'était couvert par
   personne.** Cas `46799282-BOUDOUKAMARA` : port SSH ouvert, chaque session en
   échec, ni « jamais coupé » ni « abandonné » → le routeur ne prenait pas le
   relais, et un reboot du LR lui rendait l'accès. Désormais une confirmation
   plus vieille que `client_block_router_fallback_after_minutes` fait couper par
   le routeur — décidé APRÈS la tentative SSH, pour ne pas poser puis retirer la
   règle dans le même cycle quand le LR répond de nouveau.
"""

import asyncio
import datetime
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import client_block_service

# Une frame dont le fichier ressemble au pool SQLAlchemy : c'est ce que
# `is_db_connect_failure` cherche dans la pile (même procédé que
# tests/test_job_db_connect_retry.py).
_POOL_NS: dict = {}
exec(  # noqa: S102
    compile(
        "def pool_connect():\n"
        "    raise socket.gaierror(-3, 'Temporary failure in name resolution')\n",
        "/usr/local/lib/python3.12/site-packages/sqlalchemy/pool/base.py",
        "exec",
    ),
    {"socket": socket},
    _POOL_NS,
)
_pool_connect = _POOL_NS["pool_connect"]


def _now():
    return datetime.datetime.now(datetime.UTC)


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(client_block_service, "_FANOUT_DB_CONNECT_RETRY_S", (0.0, 0.0))


@pytest.fixture
def fallback_minutes(monkeypatch):
    def _set(value: int):
        monkeypatch.setattr(
            client_block_service.get_settings(),
            "client_block_router_fallback_after_minutes", value,
        )
    _set(30)
    return _set


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _factory():
    return _Session()


# ── 1. Rejeu sur échec de connexion à la base ───────────────────────────────


async def test_un_echec_de_connexion_base_est_rejoue_et_le_client_traite():
    calls = {"n": 0}

    async def worker(_session, _lr_id):
        calls["n"] += 1
        if calls["n"] == 1:
            _pool_connect()
        return 1

    done = await client_block_service._fan_out([42], worker, _factory, "test")
    assert done == 1          # le client a bien été traité…
    assert calls["n"] == 2    # …au second essai


async def test_panne_persistante_abandonne_apres_les_rejeux(caplog):
    calls = {"n": 0}

    async def worker(_session, _lr_id):
        calls["n"] += 1
        _pool_connect()

    done = await client_block_service._fan_out([42], worker, _factory, "test")
    assert done == 0
    assert calls["n"] == 1 + len(client_block_service._FANOUT_DB_CONNECT_RETRY_S)
    assert "échec inattendu" in caplog.text   # une vraie panne doit se voir


async def test_une_autre_erreur_nest_pas_rejouee():
    """Une erreur SSH/réseau vers un équipement n'est PAS un échec de connexion à
    la base : la rejouer referait le SSH pour rien."""
    calls = {"n": 0}

    async def worker(_session, _lr_id):
        calls["n"] += 1
        raise socket.gaierror(-3, "résolution du nom d'un équipement")  # hors pool

    done = await client_block_service._fan_out([42], worker, _factory, "test")
    assert done == 0
    assert calls["n"] == 1


async def test_le_rejeu_dun_client_nempeche_pas_les_autres():
    seen: list[int] = []
    failed_once: set[int] = set()

    async def worker(_session, lr_id):
        if lr_id == 1 and lr_id not in failed_once:
            failed_once.add(lr_id)
            _pool_connect()
        seen.append(lr_id)
        return 1

    done = await client_block_service._fan_out([1, 2, 3], worker, _factory, "test")
    assert done == 3
    assert sorted(seen) == [1, 2, 3]


# ── 2. Relais du routeur quand la coupure n'est plus reconfirmée ────────────


class _FakeLr:
    def __init__(self, **kwargs):
        self.id = 1406
        self.name = "46799282-BOUDOUKAMARA"
        self.mac_address = "d0:21:f9:f6:07:c2"
        self.ip_address = "10.135.5.103"
        self.ssh_username = "ubnt"
        self.ssh_password = "secret"
        self.ssh_port = 22
        self.lan_interface = "eth0"
        self.block_mode = "full"
        self.client_blocked = True
        self.unblock_pending = False
        self.router_blocked = False
        self.router_blocked_at = None
        self.client_block_enforced_at = None
        self.block_unenforceable_reason = None
        self.block_unenforceable_since = None
        self.__dict__.update(kwargs)


def _router():
    block = AsyncMock(return_value=(True, "ok"))
    unblock = AsyncMock(return_value=(True, "ok"))
    ctx = patch.multiple(
        "app.services.mikrotik_service",
        is_enabled=lambda: True, block_by_mac=block, unblock_by_mac=unblock,
    )
    return ctx, block, unblock


def test_confirmation_perimee_fait_couper_par_le_routeur(fallback_minutes):
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(minutes=31))
    assert client_block_service.desired_router_block(lr) is True


def test_confirmation_recente_se_passe_du_routeur(fallback_minutes):
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(minutes=5))
    assert client_block_service.desired_router_block(lr) is False


def test_reglage_a_zero_desactive_le_relais(fallback_minutes):
    fallback_minutes(0)
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(days=30))
    assert client_block_service.desired_router_block(lr) is False


def test_un_client_debloque_nest_jamais_coupe_meme_perime(fallback_minutes):
    lr = _FakeLr(
        client_blocked=False,
        client_block_enforced_at=_now() - datetime.timedelta(days=3),
    )
    assert client_block_service.desired_router_block(lr) is False


async def test_avant_le_ssh_la_pose_pour_peremption_est_differee(fallback_minutes):
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(hours=2))
    ctx, block, unblock = _router()
    with ctx:
        await client_block_service._reconcile_router(lr, defer_stale_block=True)
    assert block.await_count == 0
    assert unblock.await_count == 0
    assert lr.router_blocked is False


async def test_le_differe_ne_retire_jamais_une_regle_deja_posee(fallback_minutes):
    """Sinon un LR instable verrait sa règle retirée à CHAQUE début de cycle."""
    lr = _FakeLr(
        client_block_enforced_at=_now() - datetime.timedelta(hours=2),
        router_blocked=True,
    )
    ctx, block, unblock = _router()
    with ctx:
        await client_block_service._reconcile_router(lr, defer_stale_block=True)
    assert unblock.await_count == 0
    assert lr.router_blocked is True


async def test_le_differe_ne_retarde_pas_les_deux_regles_historiques(fallback_minutes):
    """« Jamais coupé » et « abandonné » restent posés AVANT le SSH, comme avant."""
    lr = _FakeLr(client_block_enforced_at=None)
    ctx, block, _unblock = _router()
    with ctx:
        await client_block_service._reconcile_router(lr, defer_stale_block=True)
    assert block.await_count == 1


# ── De bout en bout dans le renforcement ────────────────────────────────────


class _Result:
    def __init__(self, ids):
        self._ids = ids

    def scalars(self):
        return self

    def all(self):
        return list(self._ids)


class _WorldSession:
    def __init__(self, lrs):
        self.lrs = lrs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _stmt):
        return _Result(sorted(self.lrs))

    async def get(self, _model, lr_id):
        return self.lrs.get(lr_id)

    async def commit(self):
        pass


async def _enforce(lr, ssh_ok: bool, ssh_msg: str = "timed out"):
    lrs = {lr.id: lr}
    ctx, block, unblock = _router()
    fake_ssh = AsyncMock(return_value=(ssh_ok, "ok" if ssh_ok else ssh_msg, None))
    with ctx, patch.object(client_block_service, "_assert_block", fake_ssh), \
            patch.object(client_block_service.fai_audit, "log_action", MagicMock()):
        done = await asyncio.wait_for(
            client_block_service.enforce_blocked_clients(lambda: _WorldSession(lrs)),
            timeout=10,
        )
    return done, block, unblock


async def test_cas_boudoukamara_le_routeur_prend_le_relais(fallback_minutes):
    """Coupure confirmée il y a 1 h 41, SSH qui échoue : coupé par le routeur."""
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(minutes=101))
    done, block, _unblock = await _enforce(lr, ssh_ok=False, ssh_msg="No existing session")
    assert done == 0
    assert block.await_count == 1
    assert lr.router_blocked is True


async def test_lr_qui_repond_de_nouveau_aucun_aller_retour_routeur(fallback_minutes):
    """Confirmation périmée mais SSH qui réussit : la règle n'est même pas posée."""
    lr = _FakeLr(client_block_enforced_at=_now() - datetime.timedelta(minutes=101))
    done, block, unblock = await _enforce(lr, ssh_ok=True)
    assert done == 1
    assert block.await_count == 0
    assert unblock.await_count == 0
    assert lr.router_blocked is False


async def test_regle_de_peremption_retiree_des_que_la_coupure_lr_est_reconfirmee(
    fallback_minutes,
):
    lr = _FakeLr(
        client_block_enforced_at=_now() - datetime.timedelta(minutes=101),
        router_blocked=True,
    )
    done, block, unblock = await _enforce(lr, ssh_ok=True)
    assert done == 1
    assert unblock.await_count == 1
    assert lr.router_blocked is False


async def test_lr_sans_ip_et_perime_est_couvert_par_le_routeur(fallback_minutes):
    """Pas de tentative SSH possible : la péremption tranche dans cette branche."""
    lr = _FakeLr(
        ip_address=None,
        client_block_enforced_at=_now() - datetime.timedelta(hours=5),
    )
    _done, block, _unblock = await _enforce(lr, ssh_ok=True)
    assert block.await_count == 1
    assert lr.router_blocked is True
