"""Cargador consolidado para Softland: generar el lote y descargarlo (R5.1 a R5.5)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from crm_compras.datos import lotes
from crm_compras.datos.modelos import Lote
from crm_compras.dominio.cargador import BODEGAS_DE_COMPRAS, HOJAS, CargadorError
from crm_compras.dominio.pedido import BODEGA_PROHIBIDOS, TransicionInvalida
from crm_compras.web.dependencias import Comprador, SesionBD
from crm_compras.web.excel import escribir_cargador
from crm_compras.web.paginas import pagina, volver
from crm_compras.web.rutas_sesion import ZONA
from crm_compras.web.seguridad import verificar_csrf

router = APIRouter(prefix="/cargador", dependencies=[Depends(verificar_csrf)])
TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Un solo campo por línea ("línea:bodega"); vacío si Compras todavía no la define.
BodegaDeLinea = Annotated[str, Form(pattern=r"^([0-9]{1,9}:[0-9])?$")]


def _pagina(
    request: Request,
    sesion: Session,
    errores: list[str] | None = None,
    marcados: list[int] | None = None,
    elegidas: dict[int, int] | None = None,
) -> Response:
    contexto: dict[str, object] = {
        "pedidos": lotes.aprobados(sesion),
        "lotes": [(lote.id, lote.generado_en.astimezone(ZONA)) for lote in lotes.listar(sesion)],
        "bodegas": {b: HOJAS[b] for b in sorted(BODEGAS_DE_COMPRAS)},
        "bodega_prohibidos": BODEGA_PROHIBIDOS,
        "marcados": marcados or [],
        "elegidas": elegidas or {},
    }
    return pagina(request, "cargador.html", contexto, errores)


@router.get("", response_class=HTMLResponse)
def cargador(request: Request, _comprador: Comprador, sesion: SesionBD) -> Response:
    return _pagina(request, sesion)


@router.post("", response_class=HTMLResponse)
def generar(
    request: Request,
    comprador: Comprador,
    sesion: SesionBD,
    pedidos: Annotated[list[int] | None, Form()] = None,
    bodegas: Annotated[list[BodegaDeLinea] | None, Form()] = None,
) -> Response:
    marcados = pedidos or []
    pares = [valor.split(":") for valor in bodegas or [] if valor]
    elegidas = {int(linea): int(bodega) for linea, bodega in pares}
    try:
        lotes.generar(sesion, comprador.id, marcados, elegidas, escribir_cargador)
    except (CargadorError, TransicionInvalida) as error:
        sesion.rollback()
        errores = error.problemas if isinstance(error, CargadorError) else [str(error)]
        return _pagina(request, sesion, errores, marcados, elegidas)
    sesion.commit()
    return volver("/cargador")


@router.get("/{lote_id}")
def descargar(lote_id: int, _comprador: Comprador, sesion: SesionBD) -> Response:
    lote = sesion.get(Lote, lote_id)
    if lote is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No existe el lote {lote_id}.")
    nombre = f"cargador-lote-{lote.id}.xlsx"
    return Response(
        lote.archivo,
        media_type=TIPO_XLSX,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )
