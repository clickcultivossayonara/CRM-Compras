"""Datos ficticios y acciones por HTTP para recorrer la aplicación real de punta a punta."""

import re

import httpx2

from crm_compras.dominio.calendario import semanas_del_mes
from tests.conftest import csrf_de
from tests.fabricas import clave_aleatoria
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


def valor(campo: str, pagina: str) -> str:
    encontrado = re.search(rf'name="{campo}"[^>]*value="([^"]+)"', pagina)
    assert encontrado, f"La página no trae {campo}"
    return encontrado.group(1)


def sincronizar(servidor: str, token: str) -> None:
    for tipo, registros in CATALOGO.items():
        respuesta = httpx2.post(
            f"{servidor}/sync/{tipo}",
            json={tipo: registros},
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        assert respuesta.status_code == 200, respuesta.text


def cargar_presupuesto(admin: Persona) -> None:
    vista = admin.hacer("/admin/presupuesto/vista-previa", archivo=libro(PRESUPUESTO), anio=ANIO)
    assert f"Vista previa del presupuesto {ANIO}" in vista.text
    admin.hacer("/admin/presupuesto/confirmar", carga=valor("carga", vista.text))


def crear_usuario(admin: Persona, rol: str) -> tuple[str, str]:
    """Usuario y clave de una cuenta nueva; al jefe se le asignan su partida y su centro."""
    clave = clave_aleatoria()
    usuario = f"humo.{rol}"
    ficha = admin.hacer("/admin/usuarios", usuario=usuario, nombre=rol, rol=rol, clave=clave)
    if rol == "jefe":
        partida = valor("partidas", ficha.text)
        admin.hacer(f"{ficha.url.path}/asignaciones", partidas=partida, centros=CENTRO)
    return usuario, clave
