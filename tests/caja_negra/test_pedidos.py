"""T4.4 · Pedidos del jefe por HTTP (R3.1 a R3.10), sobre PostgreSQL. Datos ficticios."""

import time
from datetime import UTC, datetime

import httpx2
import pytest
from sqlalchemy import insert, select

from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import Articulo, Auditoria, Linea, Pedido, Precio, Prohibido
from tests.conftest import Cuenta, Entrar, csrf_de
from tests.datos_pedido import ANIO, FECHA, sembrar


@pytest.fixture
def partidas(bd: BaseDatos, cuentas_bd: dict[str, Cuenta]) -> dict[str, int]:
    with bd.sesion() as sesion:
        resultado = sembrar(sesion, cuentas_bd["jefe"][0].id)
        sesion.commit()
        return resultado


@pytest.fixture
def jefe(cliente_bd: httpx2.Client, entrar_bd: Entrar, partidas: dict[str, int]) -> httpx2.Client:
    entrar_bd(cliente_bd, "jefe")
    return cliente_bd


def enviar(cliente: httpx2.Client, ruta: str, **datos: object) -> httpx2.Response:
    token = csrf_de(cliente.get("/").text)
    return cliente.post(ruta, data={"csrf_token": token, **datos}, follow_redirects=False)


def nuevo(cliente: httpx2.Client) -> str:
    ruta = enviar(cliente, "/pedidos").headers["location"]
    assert ruta.startswith("/pedidos/")
    return ruta


def linea(partida: int | str, **cambios: object) -> dict[str, object]:
    return {
        "articulo": "020093",
        "centro_costo": "513-01-2",
        "partida_id": partida,
        "cantidad": "4",
        "fecha_requerida": FECHA.isoformat(),
        **cambios,
    }


def con_linea(cliente: httpx2.Client, partida: int, **cambios: object) -> str:
    ruta = nuevo(cliente)
    assert enviar(cliente, f"{ruta}/lineas", **linea(partida, **cambios)).status_code == 303
    return ruta


def id_de(ruta: str) -> int:
    return int(ruta.rsplit("/", 1)[1])


def test_armar_y_enviar_un_pedido_congela_el_precio(
    jefe: httpx2.Client, bd: BaseDatos, partidas: dict[str, int]
) -> None:
    ruta = con_linea(jefe, partidas["propia"], comentario="Urgente")
    pagina = jefe.get(ruta).text
    assert "020093 · ABONO FICTICIO" in pagina
    assert "Total antes de IVA: $ 400" in pagina
    assert enviar(jefe, f"{ruta}/enviar").status_code == 303
    with bd.sesion() as sesion:
        sesion.get_one(Precio, "020093").precio_unitario = 999
        sesion.commit()
        guardada = sesion.scalars(select(Linea)).one()
        assert (guardada.precio_congelado, guardada.valor, guardada.bodega) == (100, 400, None)
        registro = sesion.scalars(select(Auditoria).where(Auditoria.accion == "enviar")).one()
        assert registro.antes == {"estado": "borrador"}
        assert registro.despues == {"estado": "enviado", "motivo": None}
    pagina = jefe.get(ruta).text
    assert ": enviado</h1>" in pagina
    assert "Total antes de IVA: $ 400" in pagina
    assert "Agregar línea" not in pagina
    assert f'<a href="{ruta}">' in jefe.get("/pedidos").text


@pytest.mark.parametrize(("cantidad", "estado"), [("10", "enviado"), ("11", "pendiente gerencia")])
def test_lo_que_excede_el_presupuesto_va_a_gerencia(
    jefe: httpx2.Client, partidas: dict[str, int], cantidad: str, estado: str
) -> None:
    ruta = con_linea(jefe, partidas["propia"], cantidad=cantidad)
    enviar(jefe, f"{ruta}/enviar")
    assert f": {estado}</h1>" in jefe.get(ruta).text


def test_anular_libera_el_presupuesto(jefe: httpx2.Client, partidas: dict[str, int]) -> None:
    primero = con_linea(jefe, partidas["propia"], cantidad="10")
    enviar(jefe, f"{primero}/enviar")
    sin_motivo = enviar(jefe, f"{primero}/anular", motivo=" ")
    assert sin_motivo.status_code == 422
    assert "Anular un pedido exige un motivo." in sin_motivo.text
    assert enviar(jefe, f"{primero}/anular", motivo="Ya no se necesita").status_code == 303
    pagina = jefe.get(primero).text
    assert ": anulado</h1>" in pagina
    assert "Motivo: Ya no se necesita" in pagina
    segundo = con_linea(jefe, partidas["propia"], cantidad="10")
    enviar(jefe, f"{segundo}/enviar")
    assert ": enviado</h1>" in jefe.get(segundo).text


def test_articulo_prohibido_va_a_la_bodega_5(
    jefe: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta], partidas: dict[str, int]
) -> None:
    with bd.sesion() as sesion:
        sesion.add(Prohibido(usuario_id=cuentas_bd["jefe"][0].id, articulo_codigo="020093"))
        sesion.commit()
    ruta = con_linea(jefe, partidas["propia"])
    assert "Bodega 5 (prohibido)." in jefe.get(ruta).text
    enviar(jefe, f"{ruta}/enviar")
    with bd.sesion() as sesion:
        assert sesion.scalars(select(Linea.bodega)).one() == 5
    assert "Bodega 5 (prohibido)." in jefe.get(ruta).text


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        ({"articulo": "abono"}, "no tiene el formato de 6 dígitos."),
        ({"articulo": "020093\x00"}, None),
        ({"articulo": "000002"}, "El artículo 000002 está inactivo en Softland."),
        ({"articulo": "000003"}, "no tiene compras previas y no tiene precio."),
        ({"centro_costo": "100-01-1"}, "El centro de costo 100-01-1 no está asignado al jefe."),
        ({"centro_costo": "200-02-2"}, "El centro de costo 200-02-2 no existe en Softland."),
        ({"partida_id": ""}, "Falta la partida presupuestal."),
        ({"partida_id": "999999"}, "La partida no está asignada al jefe."),
        ({"cantidad": "1.5"}, "La unidad UND solo admite cantidades enteras."),
        ({"cantidad": "1e999999999"}, "La cantidad no es un número válido."),
        ({"cantidad": "-1"}, "La cantidad no es un número válido."),
        ({"fecha_requerida": ""}, "Falta la fecha requerida."),
        ({"fecha_requerida": "2020-01-01"}, "La fecha requerida no puede ser anterior a hoy."),
    ],
)
def test_lineas_que_no_se_guardan(
    jefe: httpx2.Client,
    bd: BaseDatos,
    partidas: dict[str, int],
    cambios: dict[str, str],
    mensaje: str | None,
) -> None:
    ruta = nuevo(jefe)
    respuesta = enviar(jefe, f"{ruta}/lineas", **linea(partidas["propia"], **cambios))
    assert respuesta.status_code == (422 if mensaje else 303)
    assert (mensaje or "") in respuesta.text
    with bd.sesion() as sesion:
        assert len(sesion.scalars(select(Linea)).all()) == (0 if mensaje else 1)


def test_una_partida_ajena_no_se_acepta(jefe: httpx2.Client, partidas: dict[str, int]) -> None:
    respuesta = enviar(jefe, f"{nuevo(jefe)}/lineas", **linea(partidas["ajena"]))
    assert "La partida no está asignada al jefe." in respuesta.text


def test_articulo_y_centro_repetidos(jefe: httpx2.Client, partidas: dict[str, int]) -> None:
    ruta = con_linea(jefe, partidas["propia"])
    respuesta = enviar(jefe, f"{ruta}/lineas", **linea(partidas["propia"]))
    assert respuesta.status_code == 422
    assert "ya está en la línea 1 del pedido." in respuesta.text


def test_quitar_una_linea(jefe: httpx2.Client, bd: BaseDatos, partidas: dict[str, int]) -> None:
    ruta, otra = con_linea(jefe, partidas["propia"]), nuevo(jefe)
    with bd.sesion() as sesion:
        linea_id = sesion.scalars(select(Linea.id)).one()
    assert enviar(jefe, f"{otra}/lineas/{linea_id}/quitar").status_code == 404
    assert enviar(jefe, f"{ruta}/lineas/999999/quitar").status_code == 404
    assert enviar(jefe, f"{ruta}/lineas/{linea_id}/quitar").status_code == 303
    assert "ABONO FICTICIO" not in jefe.get(ruta).text


def test_no_se_envia_vacio_ni_con_lineas_que_dejaron_de_ser_validas(
    jefe: httpx2.Client, bd: BaseDatos, partidas: dict[str, int]
) -> None:
    vacio = enviar(jefe, f"{nuevo(jefe)}/enviar")
    assert vacio.status_code == 422
    assert "El pedido no tiene líneas." in vacio.text
    ruta = con_linea(jefe, partidas["propia"])
    with bd.sesion() as sesion:
        sesion.get_one(Articulo, "020093").activo = False
        sesion.commit()
    respuesta = enviar(jefe, f"{ruta}/enviar")
    assert respuesta.status_code == 422
    assert "El pedido tiene líneas con errores." in respuesta.text
    assert "El artículo 020093 está inactivo en Softland." in respuesta.text


def test_un_pedido_enviado_no_se_edita(
    jefe: httpx2.Client, bd: BaseDatos, partidas: dict[str, int]
) -> None:
    ruta = con_linea(jefe, partidas["propia"])
    enviar(jefe, f"{ruta}/enviar")
    with bd.sesion() as sesion:
        linea_id = sesion.scalars(select(Linea.id)).one()
    acciones = [
        enviar(jefe, f"{ruta}/lineas", **linea(partidas["propia"], articulo="000001")),
        enviar(jefe, f"{ruta}/lineas/{linea_id}/quitar"),
        enviar(jefe, f"{ruta}/enviar"),
    ]
    for respuesta in acciones:
        assert respuesta.status_code == 422
        assert "Un pedido en enviado no se puede editar." in respuesta.text


def test_un_jefe_no_ve_ni_cambia_pedidos_de_otro(
    jefe: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta], partidas: dict[str, int]
) -> None:
    with bd.sesion() as sesion:
        ajeno = Pedido(jefe_id=cuentas_bd["inactivo"][0].id)
        sesion.add(ajeno)
        sesion.commit()
        ruta = f"/pedidos/{ajeno.id}"
    assert jefe.get(ruta).status_code == 404
    for accion in ("revision", "lineas", "lineas/1/quitar", "enviar", "anular"):
        datos = linea(partidas["propia"])
        assert enviar(jefe, f"{ruta}/{accion}", **datos).status_code == 404


def test_revision_en_vivo_no_guarda_y_sugiere_la_partida(
    jefe: httpx2.Client, bd: BaseDatos, partidas: dict[str, int]
) -> None:
    ruta = nuevo(jefe)
    incompleta = enviar(jefe, f"{ruta}/revision", articulo="020093", cantidad="4")
    assert incompleta.status_code == 200
    for mensaje in ("Falta la fecha requerida.", "Falta la partida", "Valor de la línea: $ 400"):
        assert mensaje in incompleta.text

    enviar(jefe, f"{con_linea(jefe, partidas['propia'])}/enviar")
    revision = enviar(jefe, f"{ruta}/revision", **linea("")).text
    assert f'<option value="{partidas["propia"]}" selected>' in revision
    assert "La línea está lista para agregar." in revision
    assert "ya está en otro pedido de la misma semana." in revision
    # La sugerencia no se impone: sin partida, la línea no se guarda.
    assert enviar(jefe, f"{ruta}/lineas", **linea("")).status_code == 422
    with bd.sesion() as sesion:
        assert len(sesion.scalars(select(Linea)).all()) == 1


def test_buscar_articulos_activos(jefe: httpx2.Client) -> None:
    def buscar(texto: str) -> str:
        return jefe.get("/articulos", params={"articulo": texto}).text

    assert 'value="020093"' in buscar("0200")
    abonos = buscar("abono")
    assert "ABONO FICTICIO (UND)" in abonos
    assert "ABONO INACTIVO" not in abonos
    assert 'value="000001"' in buscar("100%")
    assert "option" not in buscar("%%")
    assert "option" not in buscar("a")


def test_htmx_se_sirve_desde_la_app(jefe: httpx2.Client) -> None:
    assert "/estaticos/htmx-2.0.4.min.js" in jefe.get("/pedidos").text
    assert jefe.get("/estaticos/htmx-2.0.4.min.js").status_code == 200


@pytest.mark.rendimiento
def test_buscar_entre_20000_articulos_toma_menos_de_300_ms(
    jefe: httpx2.Client, bd: BaseDatos
) -> None:
    ahora = datetime.now(UTC)
    filas = [
        {
            "codigo": f"{n:06d}",
            "descripcion": f"PRODUCTO DE PRUEBA NUMERO {n}",
            "unidad": "UND",
            "activo": True,
            "sincronizado_en": ahora,
        }
        for n in range(100_000, 120_000)
    ]
    with bd.sesion() as sesion:
        sesion.execute(insert(Articulo), filas)
        sesion.commit()
    tiempos = []
    for _ in range(3):
        inicio = time.perf_counter()
        pagina = jefe.get("/articulos", params={"articulo": "numero 119999"}).text
        tiempos.append(time.perf_counter() - inicio)
        assert 'value="119999"' in pagina
    assert min(tiempos) < 0.3


def test_sin_presupuesto_para_el_anio(jefe: httpx2.Client, partidas: dict[str, int]) -> None:
    fecha = FECHA.replace(year=ANIO - 1).isoformat()
    datos = linea(partidas["propia"], fecha_requerida=fecha)
    respuesta = enviar(jefe, f"{nuevo(jefe)}/lineas", **datos)
    assert f"No hay presupuesto cargado para {ANIO - 1}." in respuesta.text
