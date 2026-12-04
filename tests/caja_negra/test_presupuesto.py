"""T4.1 · Carga del presupuesto por HTTP (R1.1 a R1.9), sobre PostgreSQL. Datos ficticios."""

import re
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx2
import pytest
from sqlalchemy import func, select

from crm_compras.datos.conexion import BaseDatos
from crm_compras.datos.modelos import (
    AnioPresupuesto,
    Articulo,
    AsignacionMensual,
    Auditoria,
    CentroCosto,
    JefePartida,
    Linea,
    Partida,
    Pedido,
)
from crm_compras.web import rutas_presupuesto
from tests.conftest import Cuenta, Entrar, csrf_de
from tests.presupuesto_ficticio import hoja_ficticia, libro

Hoja = Sequence[Sequence[object]]
CONFIRMAR = "Confirmar y guardar"
VENCIDA = "La vista previa venció o no es válida."


@pytest.fixture
def admin(cliente_bd: httpx2.Client, entrar_bd: Entrar) -> httpx2.Client:
    entrar_bd(cliente_bd, "administrador")
    return cliente_bd


def subir(cliente: httpx2.Client, contenido: bytes, anio: str = "2025") -> httpx2.Response:
    return cliente.post(
        "/admin/presupuesto/vista-previa",
        data={"csrf_token": csrf_de(cliente.get("/").text), "anio": anio},
        files={"archivo": ("presupuesto.xlsx", contenido)},
    )


def firmada(pagina: str) -> str:
    encontrada = re.search(r'name="carga" value="([^"]+)"', pagina)
    assert encontrada, "La vista previa no permite confirmar"
    return encontrada.group(1)


def confirmar(cliente: httpx2.Client, carga: str) -> httpx2.Response:
    datos = {"csrf_token": csrf_de(cliente.get("/").text), "carga": carga}
    return cliente.post("/admin/presupuesto/confirmar", data=datos, follow_redirects=False)


def cargar(cliente: httpx2.Client, hoja: Hoja) -> httpx2.Response:
    return confirmar(cliente, firmada(subir(cliente, libro(hoja)).text))


def sin_fila(nombre: str) -> list[list[object]]:
    """La hoja ficticia con una fila suelta vacía (no corre las demás filas)."""
    return [[] if fila and fila[0] == nombre else fila for fila in hoja_ficticia()]


def contar(bd: BaseDatos, modelo: type) -> int:
    with bd.sesion() as sesion:
        return sesion.scalar(select(func.count()).select_from(modelo)) or 0


def pedir(bd: BaseDatos, jefe_id: int, rubro: str, estado: str) -> int:
    """Pedido ficticio con una línea contra la partida del rubro; devuelve el id de la partida."""
    with bd.sesion() as sesion:
        ahora = datetime.now(UTC)
        articulo = {"descripcion": "A", "unidad": "UND", "activo": True, "sincronizado_en": ahora}
        sesion.add(Articulo(codigo="020093", **articulo))
        sesion.add(
            CentroCosto(codigo="513-01-2", descripcion="C", activo=True, sincronizado_en=ahora)
        )
        pedido = Pedido(jefe_id=jefe_id, estado=estado)
        sesion.add(pedido)
        partida = sesion.scalars(select(Partida).where(Partida.rubro == rubro)).one()
        sesion.add(JefePartida(usuario_id=jefe_id, partida_id=partida.id))
        sesion.flush()
        linea = Linea(
            pedido_id=pedido.id,
            articulo="020093",
            centro_costo="513-01-2",
            partida_id=partida.id,
            cantidad=Decimal(1),
            fecha_requerida=date(2025, 10, 15),
            valor=100,
        )
        sesion.add(linea)
        sesion.commit()
        return partida.id


def test_la_vista_previa_no_guarda_nada(admin: httpx2.Client, bd: BaseDatos) -> None:
    respuesta = subir(admin, libro(hoja_ficticia()))
    assert respuesta.status_code == 200
    assert "10 partidas" in respuesta.text
    assert "Fila 22 (PROYECTOS) no tiene valores; se ignora." in respuesta.text
    # Octubre: 1500 + 2500 + 3500 + 400 + 500 + 600 + 700 + 800 + 900 + 100.
    assert "<td>OCTUBRE</td><td>$ 0</td><td>$ 11.500</td>" in respuesta.text
    assert CONFIRMAR in respuesta.text
    assert contar(bd, Partida) == 0


def test_confirmar_guarda_y_audita(
    admin: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    assert cargar(admin, hoja_ficticia()).status_code == 303
    with bd.sesion() as sesion:
        anio = sesion.get(AnioPresupuesto, 2025)
        assert anio is not None
        assert (anio.archivo, anio.cargado_por) == (
            "presupuesto.xlsx",
            cuentas_bd["administrador"][0].id,
        )
        consulta = (
            select(AsignacionMensual.valor, AsignacionMensual.semanas)
            .join(Partida, Partida.id == AsignacionMensual.partida_id)
            .where(Partida.rubro == "ABONOS Y FERTILIZANTES", Partida.area == "POMPON")
            .order_by(AsignacionMensual.mes)
        )
        assert [tuple(f) for f in sesion.execute(consulta)] == [
            (1000, 4),
            (1001, 4),
            (1500, 5),
            (1000, 4),
            (1000, 4),
        ]
        registro = sesion.scalars(select(Auditoria).where(Auditoria.accion == "cargar")).one()
        assert registro.antes is None
        assert registro.despues is not None
        assert registro.despues["totales"]["10"] == 11500


def test_recargar_reemplaza_valores_y_conserva_partidas_con_consumo(
    admin: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    cargar(admin, hoja_ficticia())
    partida_id = pedir(bd, cuentas_bd["jefe"][0].id, "POLIETILENO", "enviado")
    hoja = hoja_ficticia()
    hoja[19] = ["POLIETILENO", *[5000] * 5]
    vista = subir(admin, libro(hoja)).text
    assert "<td>OCTUBRE</td><td>$ 11.500</td><td>$ 15.600</td>" in vista
    assert confirmar(admin, firmada(vista)).status_code == 303
    with bd.sesion() as sesion:
        valores = sesion.scalars(
            select(AsignacionMensual.valor).where(AsignacionMensual.partida_id == partida_id)
        ).all()
        assert valores == [5000] * 5
        assert sesion.scalars(select(Linea.partida_id)).one() == partida_id
        ultima = sesion.scalars(select(Auditoria).order_by(Auditoria.id.desc())).first()
        assert ultima is not None
        assert ultima.antes is not None
        assert ultima.antes["totales"]["10"] == 11500
    assert contar(bd, Partida) == 10


def test_no_se_confirma_si_desaparece_una_partida_con_consumo(
    admin: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    cargar(admin, hoja_ficticia())
    # La vista previa se generó antes de que la partida tuviera consumo.
    previa = firmada(subir(admin, libro(sin_fila("POLIETILENO"))).text)
    pedir(bd, cuentas_bd["jefe"][0].id, "POLIETILENO", "pendiente_gerencia")
    mensaje = "La partida POLIETILENO / GENERAL tiene consumo y no está en el archivo."
    respuesta = confirmar(admin, previa)
    assert respuesta.status_code == 422
    assert mensaje in respuesta.text
    vista = subir(admin, libro(sin_fila("POLIETILENO")))
    assert vista.status_code == 422
    assert mensaje in vista.text
    assert CONFIRMAR not in vista.text
    assert contar(bd, Partida) == 10


@pytest.mark.parametrize("estado", ["borrador", "rechazado", "anulado"])
def test_partida_ausente_con_lineas_sin_consumo_queda_sin_presupuesto(
    admin: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta], estado: str
) -> None:
    cargar(admin, hoja_ficticia())
    partida_id = pedir(bd, cuentas_bd["jefe"][0].id, "POLIETILENO", estado)
    assert cargar(admin, sin_fila("POLIETILENO")).status_code == 303
    with bd.sesion() as sesion:
        assert sesion.get(Partida, partida_id) is not None
        asignadas = select(AsignacionMensual).where(AsignacionMensual.partida_id == partida_id)
        assert sesion.scalars(asignadas).all() == []


def test_partida_ausente_sin_lineas_se_borra_con_su_asignacion(
    admin: httpx2.Client, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    cargar(admin, hoja_ficticia())
    with bd.sesion() as sesion:
        partida = sesion.scalars(select(Partida).where(Partida.rubro == "POLIETILENO")).one()
        sesion.add(JefePartida(usuario_id=cuentas_bd["jefe"][0].id, partida_id=partida.id))
        sesion.commit()
    assert cargar(admin, sin_fila("POLIETILENO")).status_code == 303
    assert (contar(bd, Partida), contar(bd, JefePartida)) == (9, 0)


def test_errores_del_archivo_impiden_confirmar(admin: httpx2.Client) -> None:
    hoja = hoja_ficticia()
    hoja[8][2] = -1
    hoja[20][0] = "X" * 121
    respuesta = subir(admin, libro(hoja))
    assert respuesta.status_code == 422
    assert "Fila 9, columna C: el valor es negativo." in respuesta.text
    assert "Fila 21: el nombre del rubro o del área es demasiado largo." in respuesta.text
    assert CONFIRMAR not in respuesta.text


def test_semanas_de_otro_anio(admin: httpx2.Client) -> None:
    respuesta = subir(admin, libro(hoja_ficticia()), anio="2026")
    assert respuesta.status_code == 422
    assert "semanas, no" in respuesta.text


@pytest.mark.parametrize(
    ("contenido", "mensaje"),
    [
        (b"no es un excel", "El archivo no es un Excel .xlsx válido."),
        (b"x" * (5 * 1024 * 1024 + 1), "El archivo supera el máximo de 5 MB."),
        (libro([["vacío"]]), "El archivo no tiene partidas."),
    ],
)
def test_archivo_invalido(admin: httpx2.Client, contenido: bytes, mensaje: str) -> None:
    respuesta = subir(admin, contenido)
    assert respuesta.status_code == 422
    assert mensaje in respuesta.text


def test_carga_alterada_o_vencida(
    admin: httpx2.Client, bd: BaseDatos, monkeypatch: pytest.MonkeyPatch
) -> None:
    carga = firmada(subir(admin, libro(hoja_ficticia())).text)
    alterada = confirmar(admin, "x" + carga)
    monkeypatch.setattr(rutas_presupuesto, "SEGUNDOS_VISTA_PREVIA", -1)
    vencida = confirmar(admin, carga)
    for respuesta in (alterada, vencida):
        assert respuesta.status_code == 422
        assert VENCIDA in respuesta.text
    assert contar(bd, Partida) == 0


def test_no_se_confirma_la_vista_previa_de_otro_administrador(
    admin: httpx2.Client, entrar_bd: Entrar, bd: BaseDatos, cuentas_bd: dict[str, Cuenta]
) -> None:
    carga = firmada(subir(admin, libro(hoja_ficticia())).text)
    otro = cuentas_bd["gerente"][0]
    datos = {"nombre": otro.nombre, "rol": "administrador", "activo": "true"}
    token = csrf_de(admin.get("/").text)
    admin.post(f"/admin/usuarios/{otro.id}", data={"csrf_token": token, **datos})
    admin.cookies.clear()
    entrar_bd(admin, "gerente")
    respuesta = confirmar(admin, carga)
    assert respuesta.status_code == 422
    assert VENCIDA in respuesta.text
    assert contar(bd, Partida) == 0


@pytest.mark.rendimiento
def test_cargar_500_partidas_toma_menos_de_5_segundos(admin: httpx2.Client, bd: BaseDatos) -> None:
    hoja = [*hoja_ficticia()[:6], *([f"RUBRO {n}", *[1000] * 5] for n in range(500))]
    inicio = time.perf_counter()
    assert cargar(admin, hoja).status_code == 303
    assert time.perf_counter() - inicio < 5
    assert contar(bd, Partida) == 500
