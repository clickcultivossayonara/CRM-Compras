"""T4.6 · Lote y descarga del cargador (R5.1 a R5.5), y C2: comparación con la plantilla."""

import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from crm_compras.datos import pedidos
from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import Articulo, Auditoria, Linea, Pedido, Prohibido
from crm_compras.dominio.pedido import LineaPedido
from tests.conftest import Cuenta, Entrar, csrf_de
from tests.datos_pedido import FECHA, sembrar

HOY = date(2099, 1, 2)
# Mismos formatos que la plantilla de Softland, con datos ficticios.
PLANTILLA = Path(__file__).parents[1] / "fixtures" / "plantilla_cargador.xlsx"


class Cargador:
    """Pedidos ficticios aprobados y la sesión de Compras."""

    def __init__(self, cliente: httpx2.Client, bd: BaseDatos, jefe: int) -> None:
        self.cliente, self.bd, self.jefe = cliente, bd, jefe
        with bd.sesion() as sesion:
            self.partida = sembrar(sesion, jefe)["propia"]
            sesion.commit()

    def prohibir(self, *articulos: str) -> None:
        with self.bd.sesion() as sesion:
            sesion.add_all(
                Prohibido(usuario_id=self.jefe, articulo_codigo=codigo) for codigo in articulos
            )
            sesion.commit()

    def aprobado(self, *lineas: tuple[str, str, str]) -> tuple[int, list[int]]:
        """Pedido aprobado con líneas (artículo, cantidad, comentario) y los id de sus líneas."""
        with self.bd.sesion() as sesion:
            pedido = pedidos.crear(sesion, self.jefe)
            for articulo, cantidad, comentario in lineas:
                linea = LineaPedido(
                    articulo, "513-01-2", self.partida, Decimal(cantidad), FECHA, comentario
                )
                assert not pedidos.agregar_linea(sesion, self.jefe, pedido.id, linea, HOY).errores
                sesion.flush()
            pedidos.enviar(sesion, self.jefe, pedido.id, HOY)
            pedido.estado = "aprobado"
            sesion.commit()
            ids = sesion.scalars(
                select(Linea.id).where(Linea.pedido_id == pedido.id).order_by(Linea.id)
            )
            return pedido.id, list(ids)

    def generar(self, *ids: int, bodegas: list[str] | None = None) -> httpx2.Response:
        token = csrf_de(self.cliente.get("/").text)
        datos = {"csrf_token": token, "pedidos": [str(i) for i in ids], "bodegas": bodegas or []}
        return self.cliente.post("/cargador", data=datos, follow_redirects=False)

    def lote_de(self, pedido: int) -> int | None:
        with self.bd.sesion() as sesion:
            return sesion.scalars(select(Linea.lote_id).where(Linea.pedido_id == pedido)).first()

    def estado(self, pedido: int) -> str:
        with self.bd.sesion() as sesion:
            return sesion.get_one(Pedido, pedido).estado

    def descargar(self, lote: int | None) -> bytes:
        respuesta = self.cliente.get(f"/cargador/{lote}")
        assert respuesta.status_code == 200
        assert f'filename="cargador-lote-{lote}.xlsx"' in respuesta.headers["content-disposition"]
        return respuesta.content


@pytest.fixture
def cargador(
    cliente_bd: httpx2.Client, entrar_bd: Entrar, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> Cargador:
    entrar_bd(cliente_bd, "comprador")
    return Cargador(cliente_bd, bd, cuentas_bd["jefe"][0].id)


def libro(contenido: bytes) -> Workbook:
    return load_workbook(io.BytesIO(contenido))


def celdas(archivo: Workbook) -> dict[str, list[tuple[object, ...]]]:
    """Valor, tipo, formato y negrita de cada celda, y el ancho de cada columna."""
    return {
        hoja.title: [
            (c.coordinate, c.value, c.data_type, c.number_format, c.font.b)
            for fila in hoja.iter_rows()
            for c in fila
        ]
        + [(letra, round(hoja.column_dimensions[letra].width, 2)) for letra in "ABCDEFG"]
        for hoja in archivo
    }


def test_c2_el_cargador_es_igual_a_la_plantilla(cargador: Cargador) -> None:
    cargador.prohibir("020093", "000001")
    pedido, _ = cargador.aprobado(("020093", "4", "Urgente"), ("000001", "2.5", ""))
    assert cargador.generar(pedido).status_code == 303
    archivo = libro(cargador.descargar(cargador.lote_de(pedido)))
    assert celdas(archivo) == celdas(load_workbook(PLANTILLA))


def test_una_hoja_por_bodega(cargador: Cargador) -> None:
    cargador.prohibir("000001")
    uno, (a, _) = cargador.aprobado(("020093", "1", ""), ("000001", "1", ""))
    dos, (b,) = cargador.aprobado(("020093", "2", ""))
    assert "5 · Prohibidos" in cargador.cliente.get("/cargador").text
    assert cargador.generar(uno, dos, bodegas=[f"{a}:2", f"{b}:1"]).status_code == 303
    archivo = libro(cargador.descargar(cargador.lote_de(uno)))
    assert archivo.sheetnames == ["La Union", "La Ceja", "Prohibidos"]
    assert archivo["La Union"]["E2"].value == 2
    assert cargador.lote_de(uno) == cargador.lote_de(dos)


def test_sin_bodega_no_se_genera_y_se_conserva_lo_elegido(cargador: Cargador) -> None:
    pedido, (a, b) = cargador.aprobado(("020093", "1", ""), ("000001", "1", ""))
    respuesta = cargador.generar(pedido, bodegas=[f"{a}:2", ""])
    assert respuesta.status_code == 422
    assert f"Línea {b}: falta asignar la bodega." in respuesta.text
    assert f'value="{a}:2" selected' in respuesta.text
    assert f'value="{pedido}" checked' in respuesta.text
    assert cargador.estado(pedido) == "aprobado"
    assert cargador.lote_de(pedido) is None


def test_una_linea_se_exporta_una_sola_vez(
    cargador: Cargador, cuentas_bd: dict[str, Cuenta]
) -> None:
    pedido, (a,) = cargador.aprobado(("020093", "1", ""))
    assert cargador.generar(pedido, bodegas=[f"{a}:1"]).status_code == 303
    lote = cargador.lote_de(pedido)
    assert cargador.estado(pedido) == "exportado"
    repetido = cargador.generar(pedido, bodegas=[f"{a}:1"])
    assert repetido.status_code == 422
    assert "Solo se exportan pedidos aprobados" in repetido.text
    assert cargador.lote_de(pedido) == lote
    with cargador.bd.sesion() as sesion:
        registro = sesion.scalars(select(Auditoria).where(Auditoria.accion == "exportar")).one()
        assert registro.usuario_id == cuentas_bd["comprador"][0].id
        assert registro.antes == {"estado": "aprobado"}


def test_el_lote_se_descarga_identico_aunque_cambie_softland(cargador: Cargador) -> None:
    pedido, (a,) = cargador.aprobado(("020093", "1", ""))
    cargador.generar(pedido, bodegas=[f"{a}:1"])
    primera = cargador.descargar(cargador.lote_de(pedido))
    with cargador.bd.sesion() as sesion:
        sesion.get_one(Articulo, "020093").descripcion = "OTRA DESCRIPCION"
        sesion.commit()
    assert cargador.descargar(cargador.lote_de(pedido)) == primera


def test_un_comentario_no_se_vuelve_formula(cargador: Cargador) -> None:
    pedido, (a,) = cargador.aprobado(("020093", "1", "=1+1\x0b"))
    assert cargador.generar(pedido, bodegas=[f"{a}:1"]).status_code == 303
    celda = libro(cargador.descargar(cargador.lote_de(pedido)))["La Union"]["G2"]
    assert (celda.value, celda.data_type) == ("=1+1", "s")


def test_no_se_exporta_un_articulo_inactivo(cargador: Cargador) -> None:
    pedido, (a,) = cargador.aprobado(("020093", "1", ""))
    with cargador.bd.sesion() as sesion:
        sesion.get_one(Articulo, "020093").activo = False
        sesion.commit()
    respuesta = cargador.generar(pedido, bodegas=[f"{a}:1"])
    assert respuesta.status_code == 422
    assert "El artículo 020093 quedó inactivo en Softland." in respuesta.text


def test_sin_pedidos_no_hay_cargador(cargador: Cargador) -> None:
    respuesta = cargador.generar()
    assert respuesta.status_code == 422
    assert "No hay líneas para exportar." in respuesta.text


def test_entradas_invalidas(cargador: Cargador) -> None:
    pedido, (a,) = cargador.aprobado(("020093", "1", ""))
    assert cargador.generar(pedido, bodegas=["x:1"]).status_code == 422
    fuera_de_rango = cargador.generar(pedido, bodegas=[f"{a}:7"])
    assert "la bodega 7 no es 1 ni 2" in fuera_de_rango.text
    assert cargador.cliente.get("/cargador/999999").status_code == 404
