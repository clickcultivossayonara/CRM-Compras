"""T5.3 · E1: del presupuesto al cargador en un navegador real (R1 a R5).

Se ejecuta con ``uv run --group navegador pytest -m navegador``. Necesita PostgreSQL y Chrome.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from openpyxl import load_workbook
from playwright.sync_api import Browser, Page, expect

from tests.flujo_ficticio import (
    ANIO,
    ARTICULO,
    CENTRO,
    PRESUPUESTO,
    Persona,
    crear_usuario,
    sincronizar,
)
from tests.humo.conftest import USUARIO_HUMO
from tests.presupuesto_ficticio import libro


class Ventanas:
    """Una ventana por persona, cada una con su sesión; junta los errores de JavaScript."""

    def __init__(self, navegador: Browser, servidor: str) -> None:
        self.navegador, self.servidor = navegador, servidor
        self.errores: list[str] = []

    def abrir(self, usuario: str, clave: str) -> Page:
        pagina = self.navegador.new_context(base_url=self.servidor).new_page()
        pagina.on("pageerror", lambda error: self.errores.append(str(error)))
        pagina.goto("/login")
        pagina.get_by_label("Usuario").fill(usuario)
        pagina.get_by_label("Contraseña").fill(clave)
        pagina.get_by_role("button", name="Ingresar").click()
        expect(pagina.get_by_role("heading", name="CRM Compras")).to_be_visible()
        return pagina


@pytest.fixture
def ventanas(navegador: Browser, servidor: str) -> Iterator[Ventanas]:
    abiertas = Ventanas(navegador, servidor)
    yield abiertas
    for contexto in navegador.contexts:
        contexto.close()
    assert abiertas.errores == []


def _cargar_presupuesto(admin: Page) -> None:
    admin.get_by_role("link", name="Presupuesto", exact=True).click()
    admin.get_by_label("Año").fill(str(ANIO))
    archivo = {"name": "presupuesto.xlsx", "mimeType": "", "buffer": libro(PRESUPUESTO)}
    admin.get_by_label("Archivo de Excel").set_input_files(archivo)  # type: ignore[arg-type]
    admin.get_by_role("button", name="Ver vista previa").click()
    admin.get_by_role("button", name="Confirmar y guardar").click()


def _pedir(jefe: Page, cantidad: int) -> str:
    """Arma y envía un pedido usando el buscador y la validación en vivo; devuelve su número."""
    jefe.goto("/pedidos")
    jefe.get_by_role("button", name="Nuevo pedido").click()
    articulo = jefe.get_by_label("Artículo (código o descripción)")
    articulo.press_sequentially("plastico")
    expect(jefe.locator("#articulos option")).to_have_attribute("value", ARTICULO)
    articulo.fill(ARTICULO)
    jefe.get_by_label("Centro de costo").select_option(CENTRO)
    jefe.get_by_label("Cantidad").fill(str(cantidad))
    jefe.get_by_label("Fecha requerida").fill(f"{ANIO}-12-16")
    jefe.get_by_label("Comentario").focus()
    valor = f"Valor de la línea: $ {cantidad * 100}"
    expect(jefe.locator("#revision")).to_contain_text(valor)
    partida = jefe.get_by_label("Partida")
    if not partida.input_value():
        partida.select_option(index=1)
    expect(jefe.locator("#revision")).to_contain_text("La línea está lista para agregar.")
    jefe.get_by_role("button", name="Agregar").click()
    jefe.get_by_role("button", name="Enviar pedido").click()
    expect(jefe.get_by_role("button", name="Enviar pedido")).to_have_count(0)
    return jefe.url.rsplit("/", 1)[1]


def _aprobar(revisor: Page, pedido: str, justificacion: str = "") -> None:
    revisor.goto("/bandeja")
    revisor.get_by_role("link", name=f"Pedido {pedido}", exact=True).click()
    if justificacion:
        expect(revisor.get_by_role("heading", name="Exceso sobre el presupuesto")).to_be_visible()
        revisor.get_by_label("Justificación").fill(justificacion)
    revisor.get_by_role("button", name="Aprobar pedido").click()
    expect(revisor.get_by_role("heading", name="Pedidos por revisar")).to_be_visible()


def test_del_presupuesto_al_cargador(
    ventanas: Ventanas,
    servidor: str,
    clave_humo: str | None,
    token_sync_humo: str,
    tmp_path: Path,
) -> None:
    if clave_humo is None:
        pytest.skip("TEST_DATABASE_URL no está definida")
    sincronizar(servidor, token_sync_humo)
    _cargar_presupuesto(ventanas.abrir(USUARIO_HUMO, clave_humo))
    admin = Persona(servidor, USUARIO_HUMO, clave_humo)
    jefe, gerente, comprador = (
        ventanas.abrir(*crear_usuario(admin, rol)) for rol in ("jefe", "gerente", "comprador")
    )

    # Hay 1.000 pesos: el primer pedido cabe y el segundo necesita a Gerencia.
    normal, excedido = _pedir(jefe, 7), _pedir(jefe, 5)
    _aprobar(gerente, excedido, "Urgente")
    for pedido in (normal, excedido):
        _aprobar(comprador, pedido)

    comprador.goto("/cargador")
    for casilla in comprador.get_by_role("checkbox").all():
        casilla.check()
    for bodega in comprador.get_by_label(re.compile("Bodega de la línea")).all():
        bodega.select_option(label="1 · La Union")
    comprador.get_by_role("button", name="Generar cargador").click()
    with comprador.expect_download() as descarga:
        comprador.get_by_role("link", name=re.compile("Descargar el lote")).click()
    archivo = tmp_path / descarga.value.suggested_filename
    descarga.value.save_as(archivo)
    hoja = load_workbook(archivo)["La Union"]
    assert [fila[4].value for fila in hoja.iter_rows(min_row=2)] == [7, 5]
