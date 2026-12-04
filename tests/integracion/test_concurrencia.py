"""T4.4i · I2: envíos simultáneos contra la misma partida no sobregiran el presupuesto.

Necesita transacciones reales que se ven entre sí, así que guarda datos; al terminar, la base de
pruebas se vuelve a crear (la auditoría no admite borrados).
"""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

from crm_compras.datos import pedidos
from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import Usuario
from crm_compras.dominio.pedido import Estado, LineaPedido
from tests.base_pruebas import url_pruebas
from tests.datos_pedido import FECHA, sembrar

pytestmark = pytest.mark.concurrencia

HOY = date(2099, 1, 2)
ENVIOS = 8


@pytest.fixture
def base(alembic_pruebas: Config) -> Iterator[BaseDatos]:
    base = BaseDatos(url_pruebas())
    yield base
    with base.sesion() as sesion:
        motor = sesion.get_bind()
    assert isinstance(motor, Engine)
    motor.dispose()
    command.downgrade(alembic_pruebas, "base")
    command.upgrade(alembic_pruebas, "head")


def test_envios_simultaneos_contra_la_misma_partida(base: BaseDatos) -> None:
    with base.sesion() as sesion:
        jefe = Usuario(usuario="jefe.i2", nombre="Jefe", hash_clave="x", rol="jefe")
        sesion.add(jefe)
        sesion.flush()
        jefe_id = jefe.id
        partida = sembrar(sesion, jefe_id)["propia"]
        ids = []
        for _ in range(ENVIOS):
            pedido = pedidos.crear(sesion, jefe_id)
            # 4 unidades de 100: en los 1.000 disponibles caben dos pedidos.
            linea = LineaPedido("020093", "513-01-2", partida, Decimal(4), FECHA)
            assert not pedidos.agregar_linea(sesion, jefe_id, pedido.id, linea, HOY).errores
            ids.append(pedido.id)
        sesion.commit()

    salida = Barrier(ENVIOS)

    def enviar(pedido_id: int) -> Estado:
        with base.sesion() as sesion:
            salida.wait(timeout=10)
            estado = pedidos.enviar(sesion, jefe_id, pedido_id, HOY)
            sesion.commit()
            return estado

    with ThreadPoolExecutor(ENVIOS) as hilos:
        estados = list(hilos.map(enviar, ids))
    assert estados.count(Estado.ENVIADO) == 2
    assert estados.count(Estado.PENDIENTE_GERENCIA) == ENVIOS - 2
