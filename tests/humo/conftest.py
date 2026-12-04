"""La aplicación como proceso real, para las pruebas de humo."""

import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx2
import psycopg
import pytest
from alembic import command

from crm_compras.web.seguridad import cifrar_clave
from tests.base_pruebas import SEGUNDOS_CONEXION, configuracion_alembic
from tests.fabricas import clave_aleatoria

USUARIO_HUMO = "humo.administrador"


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="package")
def token_sync_humo() -> str:
    return secrets.token_urlsafe(32)


@pytest.fixture(scope="package")
def clave_humo() -> Iterator[str | None]:
    """Con PostgreSQL, clave de un administrador ficticio en una base vacía.

    El servidor es otro proceso y guarda datos de verdad: al terminar, la base se vuelve a crear.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        yield None
        return
    configuracion = configuracion_alembic(url)
    command.downgrade(configuracion, "base")
    command.upgrade(configuracion, "head")
    clave = clave_aleatoria()
    with psycopg.connect(url, connect_timeout=SEGUNDOS_CONEXION) as conexion:
        conexion.execute(
            "INSERT INTO usuario (usuario, nombre, hash_clave, rol) "
            "VALUES (%s, 'Administrador de humo', %s, 'administrador')",
            (USUARIO_HUMO, cifrar_clave(clave)),
        )
    yield clave
    command.downgrade(configuracion, "base")
    command.upgrade(configuracion, "head")


@pytest.fixture(scope="package")
def servidor(clave_humo: str | None, token_sync_humo: str) -> Iterator[str]:
    puerto = _puerto_libre()
    entorno = {
        **os.environ,
        "SECRET_KEY": secrets.token_hex(32),
        "SYNC_TOKEN": token_sync_humo,
        # Por HTTP en local: la cookie Secure no viajaría.
        "CRM_COOKIES_SEGURAS": "0",
    }
    if os.environ.get("TEST_DATABASE_URL"):
        entorno["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    proceso = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "--factory",
            "crm_compras.web.app:crear_app",
            "--host",
            "127.0.0.1",
            "--port",
            str(puerto),
        ],
        env=entorno,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{puerto}"
    try:
        limite = time.monotonic() + 15
        while time.monotonic() < limite:
            try:
                httpx2.get(f"{url}/salud", timeout=1)
                break
            except httpx2.TransportError:
                time.sleep(0.2)
        else:
            pytest.fail("La aplicación no arrancó en 15 segundos")
        yield url
    finally:
        proceso.terminate()
        proceso.wait(timeout=10)
