"""T5.1 · Del presupuesto al cargador, por HTTP contra la app como proceso real.

Necesita PostgreSQL (TEST_DATABASE_URL); sin ella, se salta. Todos los datos son ficticios.
"""

import io
import re

import pytest
from openpyxl import load_workbook

from tests.flujo_ficticio import (
    ANIO,
    ARTICULO,
    CENTRO,
    Persona,
    cargar_presupuesto,
    crear_usuario,
    sincronizar,
)
from tests.humo.conftest import USUARIO_HUMO


def _pedir(jefe: Persona, cantidad: int) -> str:
    """Crea y envía un pedido; devuelve su número."""
    ruta = jefe.hacer("/pedidos").url.path
    revision = jefe.hacer(
        f"{ruta}/revision",
        articulo=ARTICULO,
        centro_costo=CENTRO,
        cantidad=cantidad,
        fecha_requerida=f"{ANIO}-12-16",
    )
    partida = re.search(r'<option value="(\d+)"', revision.text)
    assert partida, revision.text
    jefe.hacer(
        f"{ruta}/lineas",
        articulo=ARTICULO,
        centro_costo=CENTRO,
        partida_id=partida.group(1),
        cantidad=cantidad,
        fecha_requerida=f"{ANIO}-12-16",
    )
    jefe.hacer(f"{ruta}/enviar")
    return ruta.rsplit("/", 1)[1]


def test_del_presupuesto_al_cargador(
    servidor: str, clave_humo: str | None, token_sync_humo: str
) -> None:
    if clave_humo is None:
        pytest.skip("TEST_DATABASE_URL no está definida")
    admin = Persona(servidor, USUARIO_HUMO, clave_humo)
    sincronizar(servidor, token_sync_humo)
    cargar_presupuesto(admin)
    jefe, gerente, comprador = (
        Persona(servidor, *crear_usuario(admin, rol)) for rol in ("jefe", "gerente", "comprador")
    )

    # Hay 1.000 pesos: el primer pedido cabe y el segundo necesita a Gerencia.
    normal, excedido = _pedir(jefe, 7), _pedir(jefe, 5)
    assert f"Pedido {normal}<" not in gerente.ver("/bandeja")
    gerente.hacer(f"/bandeja/{excedido}/aprobar", justificacion="Urgente")
    for pedido in (normal, excedido):
        comprador.hacer(f"/bandeja/{pedido}/aprobar")

    lineas = re.findall(r'<option value="(\d+:1)"', comprador.ver("/cargador"))
    generado = comprador.hacer("/cargador", pedidos=[normal, excedido], bodegas=lineas)
    enlace = re.search(r'href="(/cargador/\d+)"', generado.text)
    assert enlace
    archivo = load_workbook(io.BytesIO(comprador.http.get(enlace.group(1)).content))
    assert archivo.sheetnames == ["La Union"]
    filas = list(archivo["La Union"].iter_rows(min_row=2, max_col=5, values_only=True))
    assert filas == [
        (ARTICULO, "PLASTICO FICTICIO", CENTRO, "CENTRO FICTICIO", cantidad) for cantidad in (7, 5)
    ]
