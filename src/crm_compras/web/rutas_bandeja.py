"""Bandejas de Gerencia y Compras: revisar, aprobar, rechazar y anular (R4.1 a R4.5)."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from crm_compras.datos import revision
from crm_compras.datos.modelos import Pedido
from crm_compras.datos.pedidos import PedidoNoEncontrado, lineas_guardadas
from crm_compras.datos.usuarios import UsuarioSesion
from crm_compras.dominio.pedido import (
    ESTADOS_ANULABLES,
    Estado,
    Rol,
    TransicionInvalida,
    puede_revisar,
)
from crm_compras.web.dependencias import Comprador, Revisor, SesionBD
from crm_compras.web.paginas import limpio, pagina, volver
from crm_compras.web.seguridad import verificar_csrf

router = APIRouter(prefix="/bandeja", dependencies=[Depends(verificar_csrf)])
Texto = Annotated[str, Form(max_length=500)]
Accion = Callable[[Session, UsuarioSesion, int, str], None]


def _pedido_o_404(sesion: Session, pedido_id: int) -> Pedido:
    try:
        return revision.obtener(sesion, pedido_id)
    except PedidoNoEncontrado as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


def _detalle(
    request: Request,
    sesion: Session,
    revisor: UsuarioSesion,
    pedido_id: int,
    errores: list[str] | None = None,
) -> Response:
    pedido = _pedido_o_404(sesion, pedido_id)
    estado = Estado(pedido.estado)
    revisable = puede_revisar(estado, revisor.rol)
    contexto: dict[str, object] = {
        "pedido": pedido,
        "lineas": lineas_guardadas(sesion, pedido_id),
        "total": revision.total(sesion, pedido_id),
        "excesos": (
            revision.excesos_de(sesion, pedido_id) if estado is Estado.PENDIENTE_GERENCIA else []
        ),
        "revisable": revisable,
        # Lo que todavía puede rechazar no necesita anularlo.
        "anulable": (
            revisor.rol is Rol.COMPRADOR and not revisable and estado in ESTADOS_ANULABLES
        ),
    }
    return pagina(request, "bandeja_pedido.html", contexto, errores)


def _ejecutar(
    accion: Accion,
    request: Request,
    sesion: Session,
    revisor: UsuarioSesion,
    pedido_id: int,
    texto: str,
) -> Response:
    _pedido_o_404(sesion, pedido_id)
    try:
        accion(sesion, revisor, pedido_id, limpio(texto))
    except (TransicionInvalida, ValueError) as error:
        sesion.rollback()
        return _detalle(request, sesion, revisor, pedido_id, [str(error)])
    sesion.commit()
    return volver("/bandeja")


@router.get("", response_class=HTMLResponse)
def bandeja(request: Request, revisor: Revisor, sesion: SesionBD) -> Response:
    return pagina(request, "bandeja.html", {"pedidos": revision.bandeja(sesion, revisor.rol)})


@router.get("/{pedido_id}", response_class=HTMLResponse)
def detalle(request: Request, pedido_id: int, revisor: Revisor, sesion: SesionBD) -> Response:
    return _detalle(request, sesion, revisor, pedido_id)


@router.post("/{pedido_id}/aprobar", response_class=HTMLResponse)
def aprobar(
    request: Request,
    pedido_id: int,
    revisor: Revisor,
    sesion: SesionBD,
    justificacion: Texto = "",
) -> Response:
    return _ejecutar(revision.aprobar, request, sesion, revisor, pedido_id, justificacion)


@router.post("/{pedido_id}/rechazar", response_class=HTMLResponse)
def rechazar(
    request: Request, pedido_id: int, revisor: Revisor, sesion: SesionBD, motivo: Texto = ""
) -> Response:
    return _ejecutar(revision.rechazar, request, sesion, revisor, pedido_id, motivo)


@router.post("/{pedido_id}/anular", response_class=HTMLResponse)
def anular(
    request: Request, pedido_id: int, comprador: Comprador, sesion: SesionBD, motivo: Texto = ""
) -> Response:
    return _ejecutar(revision.anular, request, sesion, comprador, pedido_id, motivo)
