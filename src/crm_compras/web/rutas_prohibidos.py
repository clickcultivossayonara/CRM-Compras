"""Lista de artículos prohibidos del jefe que inició sesión (R3.7)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from crm_compras.datos import prohibidos
from crm_compras.datos.administracion import AdministracionError, NoEncontrado
from crm_compras.datos.modelos import ARTICULO_FORMATO
from crm_compras.web.dependencias import Jefe, SesionBD
from crm_compras.web.paginas import pagina, volver
from crm_compras.web.seguridad import verificar_csrf

router = APIRouter(prefix="/prohibidos", dependencies=[Depends(verificar_csrf)])


def _lista(
    request: Request, sesion: Session, jefe_id: int, errores: list[str] | None = None
) -> Response:
    contexto: dict[str, object] = {"articulos": prohibidos.listar(sesion, jefe_id)}
    return pagina(request, "prohibidos.html", contexto, errores)


@router.get("", response_class=HTMLResponse)
def lista(request: Request, jefe: Jefe, sesion: SesionBD) -> Response:
    return _lista(request, sesion, jefe.id)


@router.post("", response_class=HTMLResponse)
def agregar(
    request: Request,
    jefe: Jefe,
    sesion: SesionBD,
    articulo: Annotated[str, Form(max_length=20)],
) -> Response:
    try:
        prohibidos.agregar(sesion, jefe.id, articulo)
    except AdministracionError as error:
        return _lista(request, sesion, jefe.id, error.problemas)
    sesion.commit()
    return volver("/prohibidos")


@router.post("/{articulo}/quitar")
def quitar(
    articulo: Annotated[str, Path(pattern=ARTICULO_FORMATO)], jefe: Jefe, sesion: SesionBD
) -> Response:
    try:
        prohibidos.quitar(sesion, jefe.id, articulo)
    except NoEncontrado as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    sesion.commit()
    return volver("/prohibidos")
