"""Consulta de saldo por partida y semana (R2.1 a R2.5)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response

from crm_compras.datos import saldos
from crm_compras.dominio.calendario import Semana, lunes_de
from crm_compras.dominio.presupuesto import disponibles, posicion_de_hoy
from crm_compras.dominio.presupuesto import saldos as saldos_acumulados
from crm_compras.web.dependencias import SesionBD
from crm_compras.web.paginas import pagina
from crm_compras.web.rutas_sesion import ZONA, CualquierRol

router = APIRouter(prefix="/saldo")


@router.get("", response_class=HTMLResponse)
def resumen(
    request: Request,
    usuario: CualquierRol,
    sesion: SesionBD,
    anio: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Saldo y disponible de cada partida en la semana actual."""
    hoy = datetime.now(ZONA).date()
    anios = saldos.anios_cargados(sesion)
    if anio is None:
        anio = hoy.year if hoy.year in anios or not anios else anios[0]
    partidas = [p for p in saldos.partidas_visibles(sesion, usuario) if p.anio == anio]
    por_partida = saldos.saldos_de(sesion, anio, [p.id for p in partidas])
    semana = posicion_de_hoy(anio, hoy)
    filas = [
        {
            "partida": p,
            "saldo": saldos_acumulados(s.asignado, s.consumido)[semana],
            "disponible": disponibles(s.asignado, s.consumido)[semana],
        }
        for p in partidas
        for s in [por_partida[p.id]]
    ]
    contexto = {"anio": anio, "anios": anios, "semana": semana + 1, "filas": filas}
    return pagina(request, "saldo.html", contexto)


@router.get("/{partida_id}", response_class=HTMLResponse)
def detalle(request: Request, partida_id: int, usuario: CualquierRol, sesion: SesionBD) -> Response:
    """Las semanas del año de una partida. Una partida ajena responde como si no existiera."""
    visibles = {p.id: p for p in saldos.partidas_visibles(sesion, usuario)}
    if partida_id not in visibles:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No existe la partida.")
    partida = visibles[partida_id]
    saldo = saldos.saldos_de(sesion, partida.anio, [partida_id])[partida_id]
    semanas = zip(
        saldo.asignado,
        saldo.consumido,
        saldos_acumulados(saldo.asignado, saldo.consumido),
        disponibles(saldo.asignado, saldo.consumido),
        strict=True,
    )
    filas = [
        (numero, lunes_de(Semana(partida.anio, numero)).strftime("%d/%m/%Y"), *valores)
        for numero, valores in enumerate(semanas, start=1)
    ]
    hoy = posicion_de_hoy(partida.anio, datetime.now(ZONA).date()) + 1
    return pagina(
        request, "saldo_partida.html", {"partida": partida, "filas": filas, "semana": hoy}
    )
