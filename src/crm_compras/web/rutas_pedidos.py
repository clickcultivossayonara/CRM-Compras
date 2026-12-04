"""Pedidos del jefe: armar, validar en vivo, enviar y anular (R3.1 a R3.10)."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from crm_compras.datos import pedidos
from crm_compras.datos.modelos import Pedido
from crm_compras.datos.saldos import partidas_visibles
from crm_compras.datos.usuarios import UsuarioSesion
from crm_compras.dominio.pedido import (
    ESTADOS_ANULABLES,
    Estado,
    LineaPedido,
    LineaValidada,
    TransicionInvalida,
)
from crm_compras.web.dependencias import Jefe, SesionBD
from crm_compras.web.paginas import pagina, volver
from crm_compras.web.rutas_sesion import ZONA
from crm_compras.web.seguridad import verificar_csrf

LARGO_MINIMO_BUSQUEDA = 2
# Punto decimal, como lo envía un campo numérico del navegador.
_CANTIDAD = re.compile(r"[0-9]{1,8}(\.[0-9]{1,6})?")

router = APIRouter(dependencies=[Depends(verificar_csrf)])


class FormularioLinea(BaseModel):
    """Lo que el jefe va escribiendo: puede venir incompleto, por eso todo es texto."""

    articulo: str = ""
    centro_costo: str = ""
    partida_id: str = ""
    cantidad: str = ""
    fecha_requerida: str = ""
    comentario: str = ""


Formulario = Annotated[FormularioLinea, Form()]


def _hoy() -> date:
    return datetime.now(ZONA).date()


def _limpio(texto: str) -> str:
    """PostgreSQL no admite el carácter nulo en un texto."""
    return texto.replace("\x00", "").strip()


def _leer(formulario: FormularioLinea) -> tuple[LineaPedido, list[str]]:
    """Línea del dominio y los errores de lo que no se pudo leer."""
    errores = []
    try:
        fecha = date.fromisoformat(formulario.fecha_requerida)
    except ValueError:
        errores.append("Falta la fecha requerida.")
        fecha = _hoy()
    partida = formulario.partida_id
    cantidad = formulario.cantidad.strip()
    linea = LineaPedido(
        articulo=_limpio(formulario.articulo),
        centro_costo=_limpio(formulario.centro_costo),
        partida_id=int(partida) if re.fullmatch("[0-9]{1,9}", partida) else None,
        cantidad=Decimal(cantidad if _CANTIDAD.fullmatch(cantidad) else "NaN"),
        fecha_requerida=fecha,
        comentario=_limpio(formulario.comentario)[:500],
    )
    return linea, errores


def _pedido_o_404(sesion: Session, jefe: UsuarioSesion, pedido_id: int) -> Pedido:
    try:
        return pedidos.obtener(sesion, jefe.id, pedido_id)
    except pedidos.PedidoNoEncontrado as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


def _opciones(sesion: Session, jefe: UsuarioSesion) -> dict[str, object]:
    return {
        "centros": pedidos.centros_del_jefe(sesion, jefe.id),
        "partidas": partidas_visibles(sesion, jefe),
    }


def _con_sugerencia(
    sesion: Session, jefe: UsuarioSesion, formulario: FormularioLinea, linea: LineaPedido
) -> FormularioLinea:
    """Propone la partida usada antes; el jefe la puede cambiar (R3.4)."""
    sugerida = None if linea.partida_id else pedidos.sugerir_partida(sesion, jefe.id, linea)
    return formulario.model_copy(update={"partida_id": str(sugerida)}) if sugerida else formulario


def _detalle(
    request: Request,
    sesion: Session,
    jefe: UsuarioSesion,
    pedido_id: int,
    errores: list[str] | None = None,
    formulario: FormularioLinea | None = None,
) -> Response:
    pedido = _pedido_o_404(sesion, jefe, pedido_id)
    editable = pedido.estado == Estado.BORRADOR.value
    guardadas = pedidos.lineas_guardadas(sesion, pedido_id)
    # Enviado el pedido, valen los precios congelados y no se vuelve a validar.
    validadas: list[LineaValidada | None] = [None] * len(guardadas)
    if editable:
        validadas = list(pedidos.validar(sesion, pedido, _hoy()))
    valores = [
        (v.valor if v else g.linea.valor) or 0 for g, v in zip(guardadas, validadas, strict=True)
    ]
    contexto = {
        **_opciones(sesion, jefe),
        "pedido": pedido,
        "editable": editable,
        "anulable": Estado(pedido.estado) in ESTADOS_ANULABLES,
        "lineas": list(zip(guardadas, validadas, valores, strict=True)),
        "total": sum(valores),
        "formulario": formulario or FormularioLinea(),
        "revision": None,
    }
    return pagina(request, "pedido.html", contexto, errores)


@router.get("/articulos", response_class=HTMLResponse)
def articulos(
    request: Request,
    _jefe: Jefe,
    sesion: SesionBD,
    articulo: Annotated[str, Query(max_length=100)] = "",
) -> Response:
    """Opciones para el buscador: artículos activos por código o descripción."""
    texto = _limpio(articulo)
    encontrados = (
        pedidos.buscar_articulos(sesion, texto) if len(texto) >= LARGO_MINIMO_BUSQUEDA else []
    )
    return pagina(request, "_articulos.html", {"articulos": encontrados})


@router.get("/pedidos", response_class=HTMLResponse)
def lista(request: Request, jefe: Jefe, sesion: SesionBD) -> Response:
    return pagina(request, "pedidos.html", {"pedidos": pedidos.listar(sesion, jefe.id)})


@router.post("/pedidos")
def crear(jefe: Jefe, sesion: SesionBD) -> Response:
    pedido = pedidos.crear(sesion, jefe.id)
    sesion.commit()
    return volver(f"/pedidos/{pedido.id}")


@router.get("/pedidos/{pedido_id}", response_class=HTMLResponse)
def detalle(request: Request, pedido_id: int, jefe: Jefe, sesion: SesionBD) -> Response:
    return _detalle(request, sesion, jefe, pedido_id)


@router.post("/pedidos/{pedido_id}/revision", response_class=HTMLResponse)
def revisar(
    request: Request, pedido_id: int, jefe: Jefe, sesion: SesionBD, formulario: Formulario
) -> Response:
    """Validación en vivo mientras se escribe la línea: no guarda nada."""
    pedido = _pedido_o_404(sesion, jefe, pedido_id)
    formulario = _con_sugerencia(sesion, jefe, formulario, _leer(formulario)[0])
    linea, errores = _leer(formulario)
    validada = pedidos.validar_nueva(sesion, pedido, linea, _hoy())
    validada.errores[:0] = errores
    contexto = {**_opciones(sesion, jefe), "formulario": formulario, "revision": validada}
    return pagina(request, "_revision.html", contexto)


@router.post("/pedidos/{pedido_id}/lineas", response_class=HTMLResponse)
def agregar_linea(
    request: Request, pedido_id: int, jefe: Jefe, sesion: SesionBD, formulario: Formulario
) -> Response:
    _pedido_o_404(sesion, jefe, pedido_id)
    linea, errores = _leer(formulario)
    try:
        validada = pedidos.agregar_linea(sesion, jefe.id, pedido_id, linea, _hoy())
        errores += validada.errores
    except TransicionInvalida as error:
        errores = [str(error)]
    if errores:
        sesion.rollback()
        formulario = _con_sugerencia(sesion, jefe, formulario, linea)
        return _detalle(request, sesion, jefe, pedido_id, errores, formulario)
    sesion.commit()
    return volver(f"/pedidos/{pedido_id}")


@router.post("/pedidos/{pedido_id}/lineas/{linea_id}/quitar", response_class=HTMLResponse)
def quitar_linea(
    request: Request, pedido_id: int, linea_id: int, jefe: Jefe, sesion: SesionBD
) -> Response:
    try:
        pedidos.quitar_linea(sesion, jefe.id, pedido_id, linea_id)
    except pedidos.PedidoNoEncontrado as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except TransicionInvalida as error:
        return _detalle(request, sesion, jefe, pedido_id, [str(error)])
    sesion.commit()
    return volver(f"/pedidos/{pedido_id}")


@router.post("/pedidos/{pedido_id}/enviar", response_class=HTMLResponse)
def enviar(request: Request, pedido_id: int, jefe: Jefe, sesion: SesionBD) -> Response:
    _pedido_o_404(sesion, jefe, pedido_id)
    try:
        pedidos.enviar(sesion, jefe.id, pedido_id, _hoy())
    except (TransicionInvalida, ValueError) as error:
        sesion.rollback()
        return _detalle(request, sesion, jefe, pedido_id, [str(error)])
    sesion.commit()
    return volver(f"/pedidos/{pedido_id}")


@router.post("/pedidos/{pedido_id}/anular", response_class=HTMLResponse)
def anular(
    request: Request,
    pedido_id: int,
    jefe: Jefe,
    sesion: SesionBD,
    motivo: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    _pedido_o_404(sesion, jefe, pedido_id)
    try:
        pedidos.anular(sesion, jefe.id, pedido_id, _limpio(motivo))
    except (TransicionInvalida, ValueError) as error:
        sesion.rollback()
        return _detalle(request, sesion, jefe, pedido_id, [str(error)])
    sesion.commit()
    return volver(f"/pedidos/{pedido_id}")
