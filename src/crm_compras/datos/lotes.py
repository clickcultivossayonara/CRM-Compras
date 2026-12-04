"""Lotes del cargador: cada línea aprobada se exporta una sola vez (R5.1, R5.4, R5.5)."""

from collections.abc import Callable, Collection, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from crm_compras.datos.modelos import Lote, Pedido, Usuario
from crm_compras.datos.pedidos import LineaGuardada, cambiar_estado, lineas_guardadas
from crm_compras.datos.revision import problemas_de_catalogo
from crm_compras.dominio import pedido as reglas
from crm_compras.dominio.cargador import (
    CargadorError,
    FilaCargador,
    LineaCargador,
    armar_cargador,
    lineas_para_lote,
)
from crm_compras.dominio.pedido import BODEGA_PROHIBIDOS, Estado

Escritor = Callable[[Mapping[str, list[FilaCargador]]], bytes]


def listar(sesion: Session) -> list[Lote]:
    return list(sesion.scalars(select(Lote).order_by(Lote.id.desc())))


def aprobados(sesion: Session) -> list[tuple[Pedido, str, list[LineaGuardada]]]:
    """Pedidos por exportar, con el nombre del jefe y sus líneas."""
    filas = sesion.execute(
        select(Pedido, Usuario.nombre)
        .join(Usuario, Usuario.id == Pedido.jefe_id)
        .where(Pedido.estado == Estado.APROBADO.value)
        .order_by(Pedido.id)
    ).all()
    return [(pedido, jefe, lineas_guardadas(sesion, pedido.id)) for pedido, jefe in filas]


def _a_dominio(guardada: LineaGuardada, bodegas: Mapping[int, int]) -> LineaCargador:
    linea = guardada.linea
    # La bodega 5 quedó fija al enviar el pedido; Compras solo define las demás.
    prohibido = linea.bodega == BODEGA_PROHIBIDOS
    return LineaCargador(
        linea_id=linea.id,
        articulo=linea.articulo,
        descripcion=guardada.articulo.descripcion,
        centro_costo=linea.centro_costo,
        descripcion_centro=guardada.centro.descripcion,
        cantidad=linea.cantidad,
        fecha_requerida=linea.fecha_requerida,
        comentario=linea.comentario,
        prohibido=prohibido,
        bodega=BODEGA_PROHIBIDOS if prohibido else bodegas.get(linea.id),
        lote_id=linea.lote_id,
    )


def generar(
    sesion: Session,
    comprador_id: int,
    pedidos: Collection[int],
    bodegas: Mapping[int, int],
    escribir: Escritor,
) -> Lote:
    """Crea el lote con su archivo y deja los pedidos en ``exportado``.

    Los pedidos se bloquean en orden: si otra persona los exporta a la vez, la segunda recibe un
    error en lugar de repetir las líneas.
    """
    seleccion = sesion.scalars(
        select(Pedido)
        .where(Pedido.id.in_(pedidos))
        .order_by(Pedido.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    estados = [reglas.exportar(Estado(pedido.estado)) for pedido in seleccion]
    guardadas = [g for pedido in seleccion for g in lineas_guardadas(sesion, pedido.id)]
    problemas = problemas_de_catalogo(guardadas)
    if problemas:
        raise CargadorError(problemas)
    lineas = lineas_para_lote([_a_dominio(g, bodegas) for g in guardadas])
    archivo = escribir(armar_cargador(lineas))

    lote = Lote(generado_por=comprador_id, archivo=archivo)
    sesion.add(lote)
    sesion.flush()
    por_id = {linea.linea_id: linea for linea in lineas}
    for guardada in guardadas:
        guardada.linea.bodega = por_id[guardada.linea.id].bodega
        guardada.linea.lote_id = lote.id
    for pedido, nuevo in zip(seleccion, estados, strict=True):
        cambiar_estado(sesion, pedido, nuevo, comprador_id, "exportar")
    return lote
