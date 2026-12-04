"""T4.3 · Lista de artículos prohibidos del jefe (R3.7, D14, D19), sobre PostgreSQL."""

from datetime import UTC, datetime

import httpx2
import pytest
from sqlalchemy import select

from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import Articulo, Auditoria, Prohibido
from tests.conftest import Cuenta, Entrar, csrf_de


@pytest.fixture
def jefe(cliente_bd: httpx2.Client, entrar_bd: Entrar, bd: BaseDatos) -> httpx2.Client:
    """Sesión del jefe, con dos artículos ficticios en el catálogo (uno inactivo)."""
    ahora = datetime.now(UTC)
    with bd.sesion() as sesion:
        for codigo, activo in (("020093", True), ("000001", False)):
            articulo = Articulo(codigo=codigo, descripcion=f"FICTICIO {codigo}", unidad="UND")
            articulo.activo, articulo.sincronizado_en = activo, ahora
            sesion.add(articulo)
        sesion.commit()
    entrar_bd(cliente_bd, "jefe")
    return cliente_bd


def enviar(cliente: httpx2.Client, ruta: str, **datos: str) -> httpx2.Response:
    token = csrf_de(cliente.get("/").text)
    return cliente.post(ruta, data={"csrf_token": token, **datos}, follow_redirects=False)


def test_agregar_y_quitar_queda_en_la_auditoria(
    jefe: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    assert "Todavía no hay artículos en la lista." in jefe.get("/prohibidos").text
    assert enviar(jefe, "/prohibidos", articulo=" 020093 ").status_code == 303
    assert enviar(jefe, "/prohibidos", articulo="000001").status_code == 303
    pagina = jefe.get("/prohibidos").text
    assert "020093 · FICTICIO 020093" in pagina
    assert "000001 · FICTICIO 000001 (inactivo en Softland)" in pagina

    assert enviar(jefe, "/prohibidos/020093/quitar").status_code == 303
    assert "FICTICIO 020093" not in jefe.get("/prohibidos").text
    with bd.sesion() as sesion:
        registros = sesion.scalars(
            select(Auditoria).where(Auditoria.entidad == "prohibido").order_by(Auditoria.id)
        ).all()
        assert [(r.accion, r.entidad_id, r.usuario_id) for r in registros] == [
            ("agregar", "020093", cuentas_bd["jefe"][0].id),
            ("agregar", "000001", cuentas_bd["jefe"][0].id),
            ("quitar", "020093", cuentas_bd["jefe"][0].id),
        ]


@pytest.mark.parametrize(
    ("codigo", "mensaje"),
    [
        ("20093", "El código del artículo debe tener 6 dígitos."),
        ("999999", "El artículo 999999 no existe en Softland."),
        ("020093", "El artículo 020093 ya está en su lista."),
    ],
)
def test_articulo_que_no_se_puede_agregar(jefe: httpx2.Client, codigo: str, mensaje: str) -> None:
    enviar(jefe, "/prohibidos", articulo="020093")
    respuesta = enviar(jefe, "/prohibidos", articulo=codigo)
    assert respuesta.status_code == 422
    assert mensaje in respuesta.text


def test_cada_jefe_solo_ve_y_cambia_su_lista(
    jefe: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    otro = cuentas_bd["inactivo"][0]  # También es jefe.
    with bd.sesion() as sesion:
        sesion.add(Prohibido(usuario_id=otro.id, articulo_codigo="020093"))
        sesion.commit()
    assert "FICTICIO 020093" not in jefe.get("/prohibidos").text
    assert enviar(jefe, "/prohibidos/020093/quitar").status_code == 404
    with bd.sesion() as sesion:
        assert sesion.get(Prohibido, (otro.id, "020093")) is not None


def test_quitar_con_un_codigo_mal_formado(jefe: httpx2.Client) -> None:
    assert enviar(jefe, "/prohibidos/abc/quitar").status_code == 422
