"""Partidas que ve cada usuario y su asignado y consumido por semana (R2.1 a R2.5)."""

from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crm_compras.datos.modelos import (
    AnioPresupuesto,
    AsignacionMensual,
    JefePartida,
    Linea,
    Partida,
    Pedido,
)
from crm_compras.datos.usuarios import UsuarioSesion
from crm_compras.dominio.calendario import semana_de
from crm_compras.dominio.pedido import ESTADOS_QUE_COMPROMETEN, Rol, SaldoPartida
from crm_compras.dominio.presupuesto import asignado_anual


def anios_cargados(sesion: Session) -> list[int]:
    return list(sesion.scalars(select(AnioPresupuesto.anio).order_by(AnioPresupuesto.anio.desc())))


def partidas_visibles(sesion: Session, usuario: UsuarioSesion) -> list[Partida]:
    """Un jefe solo ve sus partidas; los demás roles ven todas (R2.5)."""
    consulta = select(Partida).order_by(Partida.rubro, Partida.area)
    if usuario.rol is Rol.JEFE:
        consulta = consulta.join(JefePartida, JefePartida.partida_id == Partida.id).where(
            JefePartida.usuario_id == usuario.id
        )
    return list(sesion.scalars(consulta))


def saldos_de(
    sesion: Session, anio: int, partidas: Collection[int], *, sin_pedido: int = 0
) -> dict[int, SaldoPartida]:
    """Asignado y consumido por semana de cada partida; ``sin_pedido`` no cuenta como consumo."""
    valores: dict[int, dict[int, int]] = {partida: {} for partida in partidas}
    asignaciones = sesion.scalars(
        select(AsignacionMensual).where(AsignacionMensual.partida_id.in_(partidas))
    )
    for asignacion in asignaciones:
        valores[asignacion.partida_id][asignacion.mes] = asignacion.valor

    asignado = {partida: asignado_anual(anio, meses) for partida, meses in valores.items()}
    consumido = {partida: [0] * len(semanas) for partida, semanas in asignado.items()}
    consumos = sesion.execute(
        select(Linea.partida_id, Linea.fecha_requerida, func.sum(Linea.valor))
        .join(Pedido, Pedido.id == Linea.pedido_id)
        .where(
            Linea.partida_id.in_(partidas),
            Pedido.id != sin_pedido,
            Pedido.estado.in_([e.value for e in ESTADOS_QUE_COMPROMETEN]),
        )
        .group_by(Linea.partida_id, Linea.fecha_requerida)
    )
    for partida, fecha, valor in consumos:
        consumido[partida][semana_de(fecha).numero - 1] += int(valor or 0)
    return {p: SaldoPartida(asignado[p], consumido[p]) for p in asignado}
