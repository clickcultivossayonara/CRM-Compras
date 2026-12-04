"""T5.1 · Del presupuesto al cargador, por HTTP contra la app como proceso real.

Necesita PostgreSQL (TEST_DATABASE_URL); sin ella, se salta. Todos los datos son ficticios.
"""

import io
import re

import httpx2
import pytest
from openpyxl import load_workbook

from crm_compras.dominio.calendario import semanas_del_mes
from tests.conftest import csrf_de
from tests.fabricas import clave_aleatoria
from tests.humo.conftest import USUARIO_HUMO
from tests.presupuesto_ficticio import libro

ANIO = 2099
ARTICULO, CENTRO = "020093", "513-01-2"
PRESUPUESTO: list[list[object]] = [
    ["Semanas", len(semanas_del_mes(ANIO, 1))],
    [None, "ENERO"],
    ["POLIETILENO", 1000],
]
CATALOGO: dict[str, list[dict[str, object]]] = {
    "articulos": [
        {"codigo": ARTICULO, "descripcion": "PLASTICO FICTICIO", "unidad": "UND", "activo": True}
    ],
    "centros": [{"codigo": CENTRO, "descripcion": "CENTRO FICTICIO", "activo": True}],
    "precios": [
        {
            "articulo": ARTICULO,
            "precio_unitario": 100,
            "fecha_compra": "2026-01-02",
            "orden_compra": "OC-1",
        }
    ],
}


class Persona:
    """Alguien con su sesión abierta en la aplicación."""

    def __init__(self, servidor: str, usuario: str, clave: str) -> None:
        self.http = httpx2.Client(base_url=servidor, timeout=10, follow_redirects=True)
        self.hacer("/login", usuario=usuario, clave=clave)

    def ver(self, ruta: str) -> str:
        respuesta = self.http.get(ruta)
        assert respuesta.status_code == 200, respuesta.text
        return respuesta.text

    def hacer(self, accion: str, archivo: bytes | None = None, **datos: object) -> httpx2.Response:
        token = csrf_de(self.ver("/login" if accion == "/login" else "/"))
        archivos = {"archivo": ("presupuesto.xlsx", archivo)} if archivo else None
        respuesta = self.http.post(accion, data={"csrf_token": token, **datos}, files=archivos)
        assert respuesta.status_code == 200, respuesta.text
        return respuesta


def _valor(campo: str, pagina: str) -> str:
    encontrado = re.search(rf'name="{campo}"[^>]*value="([^"]+)"', pagina)
    assert encontrado, f"La página no trae {campo}"
    return encontrado.group(1)


def _cargar_datos(admin: Persona, servidor: str, token: str) -> None:
    for tipo, registros in CATALOGO.items():
        respuesta = httpx2.post(
            f"{servidor}/sync/{tipo}",
            json={tipo: registros},
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        assert respuesta.status_code == 200, respuesta.text
    vista = admin.hacer("/admin/presupuesto/vista-previa", archivo=libro(PRESUPUESTO), anio=ANIO)
    assert f"Vista previa del presupuesto {ANIO}" in vista.text
    admin.hacer("/admin/presupuesto/confirmar", carga=_valor("carga", vista.text))


def _crear_persona(admin: Persona, servidor: str, rol: str) -> Persona:
    clave = clave_aleatoria()
    usuario = f"humo.{rol}"
    ficha = admin.hacer("/admin/usuarios", usuario=usuario, nombre=rol, rol=rol, clave=clave)
    if rol == "jefe":
        partida = _valor("partidas", ficha.text)
        admin.hacer(f"{ficha.url.path}/asignaciones", partidas=partida, centros=CENTRO)
    return Persona(servidor, usuario, clave)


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
    _cargar_datos(admin, servidor, token_sync_humo)
    jefe, gerente, comprador = (
        _crear_persona(admin, servidor, rol) for rol in ("jefe", "gerente", "comprador")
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
