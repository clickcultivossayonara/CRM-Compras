"""Carga del presupuesto anual en la base propia (R1.7 a R1.9)."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from crm_compras.datos.auditoria import registrar
from crm_compras.datos.modelos import (
    AnioPresupuesto,
    AsignacionMensual,
    JefePartida,
    Linea,
    Partida,
    Pedido,
)
from crm_compras.dominio.lector_presupuesto import PartidaLeida
from crm_compras.dominio.pedido import ESTADOS_QUE_COMPROMETEN

LARGO_RUBRO = 120
LARGO_AREA = 160


class PresupuestoError(ValueError):
    """La carga no se guarda; ``problemas`` dice por qué."""

    def __init__(self, problemas: list[str]) -> None:
        super().__init__(" ".join(problemas))
        self.problemas = problemas


def totales_guardados(sesion: Session, anio: int) -> dict[int, int]:
    """Total asignado por mes en el presupuesto que hoy tiene el año."""
    filas = sesion.execute(
        select(AsignacionMensual.mes, func.sum(AsignacionMensual.valor))
        .join(Partida, Partida.id == AsignacionMensual.partida_id)
        .where(Partida.anio == anio)
        .group_by(AsignacionMensual.mes)
        .order_by(AsignacionMensual.mes)
    )
    return {mes: int(total) for mes, total in filas}


def totales_leidos(partidas: Sequence[PartidaLeida]) -> dict[int, int]:
    totales: dict[int, int] = {}
    for partida in partidas:
        for mes, valor in partida.valores.items():
            totales[mes] = totales.get(mes, 0) + valor
    return dict(sorted(totales.items()))


def errores_para_guardar(sesion: Session, anio: int, partidas: Sequence[PartidaLeida]) -> list[str]:
    """Problemas que el lector no ve: nombres muy largos y partidas con consumo que faltan."""
    if not partidas:
        return ["El archivo no tiene partidas."]
    errores = [
        f"Fila {p.fila}: el nombre del rubro o del área es demasiado largo."
        for p in partidas
        if len(p.rubro) > LARGO_RUBRO or len(p.area) > LARGO_AREA
    ]
    con_consumo = sesion.execute(
        select(Partida.rubro, Partida.area)
        .join(Linea, Linea.partida_id == Partida.id)
        .join(Pedido, Pedido.id == Linea.pedido_id)
        .where(Partida.anio == anio, Pedido.estado.in_([e.value for e in ESTADOS_QUE_COMPROMETEN]))
        .distinct()
    )
    nuevas = {(p.rubro, p.area) for p in partidas}
    faltan = sorted({(rubro, area) for rubro, area in con_consumo} - nuevas)
    return errores + [
        f"La partida {rubro} / {area} tiene consumo y no está en el archivo."
        for rubro, area in faltan
    ]


def guardar(
    sesion: Session,
    editor_id: int,
    anio: int,
    archivo: str,
    semanas: Mapping[int, int],
    partidas: Sequence[PartidaLeida],
) -> None:
    """Reemplaza lo asignado en el año. Las partidas conservan su id, y con él su consumo."""
    # El bloqueo del año evita que dos cargas simultáneas se mezclen.
    registro = sesion.get(AnioPresupuesto, anio, with_for_update=True)
    if errores := errores_para_guardar(sesion, anio, partidas):
        raise PresupuestoError(errores)
    antes = (
        {"archivo": registro.archivo, "totales": totales_guardados(sesion, anio)}
        if registro
        else None
    )
    if registro is None:
        registro = AnioPresupuesto(anio=anio)
        sesion.add(registro)
    registro.cargado_por = editor_id
    registro.cargado_en = datetime.now(UTC)
    registro.archivo = archivo
    sesion.flush()

    guardadas = {
        (p.rubro, p.area): p for p in sesion.scalars(select(Partida).where(Partida.anio == anio))
    }
    sesion.execute(
        delete(AsignacionMensual).where(
            AsignacionMensual.partida_id.in_(select(Partida.id).where(Partida.anio == anio))
        )
    )
    _quitar_ausentes(sesion, anio, {(p.rubro, p.area) for p in partidas})
    for leida in partidas:
        clave = (leida.rubro, leida.area)
        if clave not in guardadas:
            guardadas[clave] = Partida(anio=anio, rubro=leida.rubro, area=leida.area)
            sesion.add(guardadas[clave])
    sesion.flush()
    sesion.add_all(
        AsignacionMensual(
            partida_id=guardadas[leida.rubro, leida.area].id,
            mes=mes,
            valor=valor,
            semanas=semanas[mes],
        )
        for leida in partidas
        for mes, valor in leida.valores.items()
    )
    registrar(
        sesion,
        usuario_id=editor_id,
        entidad="presupuesto",
        entidad_id=anio,
        accion="cargar",
        antes=antes,
        despues={"archivo": archivo, "totales": totales_leidos(partidas)},
    )


def _quitar_ausentes(sesion: Session, anio: int, nuevas: set[tuple[str, str]]) -> None:
    """Borra las partidas que ya no están. Si tienen líneas sin consumo (borradores, rechazados
    o anulados) se conservan sin presupuesto, para no perder el historial."""
    sin_lineas = sesion.scalars(
        select(Partida).where(
            Partida.anio == anio, ~select(Linea.id).where(Linea.partida_id == Partida.id).exists()
        )
    ).all()
    borrar = [p.id for p in sin_lineas if (p.rubro, p.area) not in nuevas]
    sesion.execute(delete(JefePartida).where(JefePartida.partida_id.in_(borrar)))
    sesion.execute(delete(Partida).where(Partida.id.in_(borrar)))
