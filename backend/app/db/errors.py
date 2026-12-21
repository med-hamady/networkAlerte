"""Classification des erreurs de base de données partagée par les jobs et les services.

Vit ici, et pas dans ``app.tasks.jobs`` où elle est née : un service
(``client_block_service``) en a besoin, et un service ne peut pas importer depuis
``tasks`` (qui importe les services) sans créer un cycle d'imports.
"""
from __future__ import annotations

from sqlalchemy.exc import DBAPIError

# Frames qui prouvent que l'erreur est levée PENDANT l'ouverture de la connexion :
# le pool SQLAlchemy ou le connecteur asyncpg.
DB_CONNECT_FRAMES = ("sqlalchemy/pool/", "asyncpg/connect_utils", "asyncpg/connection")


def is_db_connect_failure(exc: BaseException) -> bool:
    """True si ``exc`` est un échec à l'OUVERTURE d'une connexion à la base.

    Cas vécu (2026-09-26 puis 2026-12-21) : ``socket.gaierror: Temporary failure
    in name resolution`` — le nom ``postgres`` n'a pas été résolu à cet instant,
    Postgres n'a jamais vu la tentative. Rien n'a donc été écrit : rejouer est sûr.

    ⚠️ Un ``OSError`` quelconque NE suffit PAS : les erreurs SSH/réseau vers les
    équipements en sont aussi. Seule la présence d'une frame du pool ou du
    connecteur dans la pile qualifie l'erreur.
    """
    if not isinstance(exc, (OSError, DBAPIError)):
        return False
    tb = exc.__traceback__
    while tb is not None:
        path = tb.tb_frame.f_code.co_filename.replace("\\", "/")
        if any(marker in path for marker in DB_CONNECT_FRAMES):
            return True
        tb = tb.tb_next
    return False
