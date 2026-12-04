"""T4.2 · Consulta de saldo por HTTP (R2.1 a R2.5), sobre PostgreSQL. Datos ficticios."""

from datetime import UTC, date, datetime
from decimal import Decimal

import httpx2
import pytest

from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import (
    AnioPresupuesto,
    Articulo,
    AsignacionMensual,
    CentroCosto,
    JefePartida,
    Linea,
    Partida,
    Pedido,
)
from tests.conftest import Cuenta, Entrar


@pytest.fixture
def partidas(bd: BaseDatos, cuentas_bd: dict[str, Cuenta]) -> dict[str, int]:
    """Presupuesto 2026 con una partida del jefe y otra ajena: 500 en enero y 400 en febrero."""
    with bd.sesion() as sesion:
        administrador = cuentas_bd["administrador"][0].id
        sesion.add(AnioPresupuesto(anio=2026, cargado_por=administrador, archivo="f.xlsx"))
        propia = Partida(anio=2026, rubro="ABONOS", area="POMPON")
        ajena = Partida(anio=2026, rubro="ABONOS", area="LA CEJA")
        sesion.add_all([propia, ajena])
        sesion.flush()
        for partida in (propia, ajena):
            for mes, valor, semanas in ((1, 500, 5), (2, 400, 4)):
                sesion.add(
                    AsignacionMensual(partida_id=partida.id, mes=mes, valor=valor, semanas=semanas)
                )
        sesion.add(JefePartida(usuario_id=cuentas_bd["jefe"][0].id, partida_id=propia.id))
        ahora = datetime.now(UTC)
        catalogo = {"descripcion": "X", "activo": True, "sincronizado_en": ahora}
        sesion.add(Articulo(codigo="020093", unidad="UND", **catalogo))
        sesion.add(CentroCosto(codigo="513-01-2", **catalogo))
        sesion.commit()
        return {"propia": propia.id, "ajena": ajena.id}


def pedir(bd: BaseDatos, jefe_id: int, partida_id: int, estado: str, valor: int | None) -> None:
    with bd.sesion() as sesion:
        pedido = Pedido(jefe_id=jefe_id, estado=estado)
        sesion.add(pedido)
        sesion.flush()
        linea = Linea(
            pedido_id=pedido.id,
            articulo="020093",
            centro_costo="513-01-2",
            partida_id=partida_id,
            cantidad=Decimal(1),
            fecha_requerida=date(2026, 1, 14),  # Semana 3.
            valor=valor,
        )
        sesion.add(linea)
        sesion.commit()


def fila(numero: int, desde: str, *valores: int) -> str:
    celdas = "".join(f"<td>$ {v}</td>" for v in valores)
    return f"<td>{numero}</td><td>{desde}</td>{celdas}"


def test_detalle_por_semana(
    cliente_bd: httpx2.Client,
    entrar_bd: Entrar,
    bd: BaseDatos,
    cuentas_bd: dict[str, Cuenta],
    partidas: dict[str, int],
) -> None:
    jefe = cuentas_bd["jefe"][0].id
    for estado in ("pendiente_gerencia", "enviado", "aprobado", "exportado"):
        pedir(bd, jefe, partidas["propia"], estado, 50)
    for estado in ("borrador", "rechazado", "anulado"):
        pedir(bd, jefe, partidas["propia"], estado, 1000)
    pedir(bd, jefe, partidas["propia"], "enviado", None)
    entrar_bd(cliente_bd, "jefe")
    pagina = cliente_bd.get(f"/saldo/{partidas['propia']}").text
    # Asignado, consumido, saldo acumulado y disponible.
    assert fila(1, "29/12/2025", 100, 0, 100, 100) in pagina
    assert fila(2, "05/01/2026", 100, 0, 200, 100) in pagina
    assert fila(3, "12/01/2026", 100, 200, 100, 100) in pagina
    assert fila(4, "19/01/2026", 100, 0, 200, 200) in pagina
    assert fila(53, "28/12/2026", 0, 0, 700, 700) in pagina


def test_el_jefe_solo_ve_sus_partidas(
    cliente_bd: httpx2.Client, entrar_bd: Entrar, partidas: dict[str, int]
) -> None:
    entrar_bd(cliente_bd, "jefe")
    resumen = cliente_bd.get("/saldo?anio=2026").text
    assert "ABONOS / POMPON" in resumen
    assert "ABONOS / LA CEJA" not in resumen
    assert cliente_bd.get(f"/saldo/{partidas['ajena']}").status_code == 404
    assert cliente_bd.get("/saldo/999999").status_code == 404


@pytest.mark.parametrize("cuenta", ["comprador", "gerente", "administrador"])
def test_los_demas_roles_ven_todas(
    cliente_bd: httpx2.Client, entrar_bd: Entrar, partidas: dict[str, int], cuenta: str
) -> None:
    entrar_bd(cliente_bd, cuenta)
    resumen = cliente_bd.get("/saldo").text
    assert "ABONOS / POMPON" in resumen
    assert "ABONOS / LA CEJA" in resumen
    assert cliente_bd.get(f"/saldo/{partidas['ajena']}").status_code == 200


def test_anio_sin_presupuesto(cliente_bd: httpx2.Client, entrar_bd: Entrar) -> None:
    entrar_bd(cliente_bd, "jefe")
    assert "No hay partidas para mostrar en 2030." in cliente_bd.get("/saldo?anio=2030").text
    assert cliente_bd.get("/saldo").status_code == 200
    assert cliente_bd.get("/saldo?anio=99999").status_code == 422
