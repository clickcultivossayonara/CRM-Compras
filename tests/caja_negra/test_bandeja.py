"""T4.5 · Bandejas de Gerencia y Compras por HTTP (R4.1 a R4.5), sobre PostgreSQL."""

from datetime import date
from decimal import Decimal

import httpx2
import pytest
from sqlalchemy import select

from crm_compras.datos import pedidos
from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import Articulo, Auditoria, CentroCosto, Pedido
from crm_compras.dominio.pedido import LineaPedido
from tests.conftest import Cuenta, Entrar, csrf_de
from tests.datos_pedido import FECHA, sembrar

HOY = date(2099, 1, 2)


class Bandeja:
    """Pedidos ficticios de un jefe y la sesión de quien los revisa."""

    def __init__(self, cliente: httpx2.Client, entrar: Entrar, bd: BaseDatos, jefe: int) -> None:
        self.cliente, self._entrar, self.bd, self.jefe = cliente, entrar, bd, jefe
        with bd.sesion() as sesion:
            self.partida = sembrar(sesion, jefe)["propia"]
            sesion.commit()

    def pedir(self, cantidad: int) -> int:
        """Pedido enviado de ``cantidad`` x 100 pesos; hay 1.000 disponibles."""
        linea = LineaPedido("020093", "513-01-2", self.partida, Decimal(cantidad), FECHA)
        with self.bd.sesion() as sesion:
            pedido = pedidos.crear(sesion, self.jefe)
            pedidos.agregar_linea(sesion, self.jefe, pedido.id, linea, HOY)
            sesion.flush()
            pedidos.enviar(sesion, self.jefe, pedido.id, HOY)
            sesion.commit()
            return pedido.id

    def entrar(self, cuenta: str) -> None:
        self.cliente.cookies.clear()
        self._entrar(self.cliente, cuenta)

    def ver(self, pedido: int | None = None) -> str:
        return self.cliente.get("/bandeja" + (f"/{pedido}" if pedido else "")).text

    def accion(self, pedido: int, accion: str, **datos: str) -> httpx2.Response:
        token = csrf_de(self.cliente.get("/").text)
        ruta = f"/bandeja/{pedido}/{accion}"
        return self.cliente.post(ruta, data={"csrf_token": token, **datos}, follow_redirects=False)

    def estado(self, pedido: int) -> str:
        with self.bd.sesion() as sesion:
            return sesion.get_one(Pedido, pedido).estado


@pytest.fixture
def bandeja(
    cliente_bd: httpx2.Client, entrar_bd: Entrar, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> Bandeja:
    return Bandeja(cliente_bd, entrar_bd, bd, cuentas_bd["jefe"][0].id)


def test_cada_rol_ve_lo_que_tiene_por_atender(bandeja: Bandeja) -> None:
    enviado, pendiente = bandeja.pedir(4), bandeja.pedir(7)
    bandeja.entrar("gerente")
    assert f"Pedido {pendiente}</a>" in bandeja.ver()
    assert f"Pedido {enviado}</a>" not in bandeja.ver()
    bandeja.entrar("comprador")
    assert f"Pedido {enviado}</a>" in bandeja.ver()
    assert f"Pedido {pendiente}</a>" not in bandeja.ver()


def test_gerencia_ve_el_exceso_y_aprueba_con_justificacion(
    bandeja: Bandeja, cuentas_bd: dict[str, Cuenta]
) -> None:
    bandeja.pedir(4)
    pendiente = bandeja.pedir(7)
    bandeja.entrar("gerente")
    # Pide 700 y quedaban 600 sin contar este pedido.
    exceso = "<td>2099-W51</td><td>$ 700</td><td>$ 600</td><td>$ 100</td>"
    assert exceso in bandeja.ver(pendiente)
    sin_justificar = bandeja.accion(pendiente, "aprobar", justificacion=" ")
    assert sin_justificar.status_code == 422
    assert "exige una justificación" in sin_justificar.text
    assert bandeja.accion(pendiente, "aprobar", justificacion="Plaga").status_code == 303
    assert bandeja.estado(pendiente) == "enviado"
    assert "Justificación de Gerencia: Plaga" in bandeja.ver(pendiente)
    with bandeja.bd.sesion() as sesion:
        registro = sesion.scalars(select(Auditoria).where(Auditoria.accion == "aprobar")).one()
        assert registro.usuario_id == cuentas_bd["gerente"][0].id
        assert registro.antes == {"estado": "pendiente_gerencia"}
        assert registro.despues == {"estado": "enviado", "motivo": None, "justificacion": "Plaga"}


def test_compras_aprueba_y_puede_anular_lo_aprobado(bandeja: Bandeja) -> None:
    pedido = bandeja.pedir(4)
    bandeja.entrar("comprador")
    assert "Aprobar pedido" in bandeja.ver(pedido)
    assert "Anular pedido" not in bandeja.ver(pedido)
    assert bandeja.accion(pedido, "aprobar").status_code == 303
    assert bandeja.estado(pedido) == "aprobado"
    assert "Anular pedido" in bandeja.ver(pedido)
    assert bandeja.accion(pedido, "anular", motivo="").status_code == 422
    assert bandeja.accion(pedido, "anular", motivo="Error").status_code == 303
    assert bandeja.estado(pedido) == "anulado"


@pytest.mark.parametrize(("cuenta", "cantidad"), [("gerente", 11), ("comprador", 10)])
def test_rechazar_exige_motivo_y_libera_el_presupuesto(
    bandeja: Bandeja, cuenta: str, cantidad: int
) -> None:
    pedido = bandeja.pedir(cantidad)
    bandeja.entrar(cuenta)
    assert bandeja.accion(pedido, "rechazar", motivo=" ").status_code == 422
    assert bandeja.accion(pedido, "rechazar", motivo="No procede").status_code == 303
    assert bandeja.estado(pedido) == "rechazado"
    assert "Motivo: No procede" in bandeja.ver(pedido)
    assert bandeja.estado(bandeja.pedir(10)) == "enviado"


def test_no_se_aprueba_si_softland_inactivo_algo(bandeja: Bandeja) -> None:
    pedido = bandeja.pedir(4)
    with bandeja.bd.sesion() as sesion:
        sesion.get_one(Articulo, "020093").activo = False
        sesion.get_one(CentroCosto, "513-01-2").activo = False
        sesion.commit()
    bandeja.entrar("comprador")
    respuesta = bandeja.accion(pedido, "aprobar")
    assert respuesta.status_code == 422
    assert "El artículo 020093 quedó inactivo en Softland." in respuesta.text
    assert "El centro de costo 513-01-2 quedó inactivo en Softland." in respuesta.text
    assert bandeja.estado(pedido) == "enviado"


def test_un_rol_no_decide_por_el_otro(bandeja: Bandeja) -> None:
    pedido = bandeja.pedir(4)
    bandeja.entrar("gerente")
    assert "Aprobar pedido" not in bandeja.ver(pedido)
    respuesta = bandeja.accion(pedido, "aprobar", justificacion="x")
    assert respuesta.status_code == 422
    assert "Solo el rol comprador puede aprobar" in respuesta.text
    assert bandeja.estado(pedido) == "enviado"


def test_un_borrador_no_se_ve_en_la_bandeja(bandeja: Bandeja) -> None:
    with bandeja.bd.sesion() as sesion:
        borrador = pedidos.crear(sesion, bandeja.jefe).id
        sesion.commit()
    bandeja.entrar("comprador")
    assert bandeja.cliente.get(f"/bandeja/{borrador}").status_code == 404
    assert bandeja.accion(borrador, "aprobar").status_code == 404
