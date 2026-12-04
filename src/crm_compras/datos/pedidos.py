"""Pedidos del jefe: líneas, validación con datos reales y envío (R3.1 a R3.10)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from crm_compras.datos.auditoria import registrar
from crm_compras.datos.modelos import (
    AnioPresupuesto,
    Articulo,
    CentroCosto,
    JefeCentro,
    JefePartida,
    Linea,
    Partida,
    Pedido,
    Precio,
    Prohibido,
    UnidadDecimal,
)
from crm_compras.datos.saldos import saldos_de
from crm_compras.dominio import pedido as reglas
from crm_compras.dominio.calendario import semana_de
from crm_compras.dominio.pedido import (
    ESTADOS_QUE_COMPROMETEN,
    ContextoValidacion,
    Estado,
    LineaPedido,
    LineaValidada,
    SaldoPartida,
)

MAXIMO_RESULTADOS = 20


class PedidoNoEncontrado(LookupError):  # noqa: N818 (se traduce a un 404)
    """El pedido no existe o es de otro jefe."""


@dataclass(frozen=True)
class LineaGuardada:
    """Línea con las descripciones de Softland, para mostrarla."""

    linea: Linea
    articulo: Articulo
    centro: CentroCosto
    partida: Partida


def listar(sesion: Session, jefe_id: int) -> list[Pedido]:
    consulta = select(Pedido).where(Pedido.jefe_id == jefe_id).order_by(Pedido.id.desc())
    return list(sesion.scalars(consulta))


def crear(sesion: Session, jefe_id: int) -> Pedido:
    pedido = Pedido(jefe_id=jefe_id, estado=Estado.BORRADOR.value)
    sesion.add(pedido)
    sesion.flush()
    return pedido


def obtener(sesion: Session, jefe_id: int, pedido_id: int, *, bloquear: bool = False) -> Pedido:
    """Pedido del jefe. Con ``bloquear`` nadie más lo cambia hasta el final de la transacción."""
    consulta = select(Pedido).where(Pedido.id == pedido_id, Pedido.jefe_id == jefe_id)
    if bloquear:
        consulta = consulta.with_for_update().execution_options(populate_existing=True)
    pedido = sesion.scalars(consulta).first()
    if pedido is None:
        raise PedidoNoEncontrado(f"No existe el pedido {pedido_id}.")
    return pedido


def lineas_guardadas(sesion: Session, pedido_id: int) -> list[LineaGuardada]:
    filas = sesion.execute(
        select(Linea, Articulo, CentroCosto, Partida)
        .join(Articulo, Articulo.codigo == Linea.articulo)
        .join(CentroCosto, CentroCosto.codigo == Linea.centro_costo)
        .join(Partida, Partida.id == Linea.partida_id)
        .where(Linea.pedido_id == pedido_id)
        .order_by(Linea.id)
    )
    return [LineaGuardada(*fila) for fila in filas]


def centros_del_jefe(sesion: Session, jefe_id: int) -> list[CentroCosto]:
    """Centros de costo asignados al jefe que siguen activos en Softland."""
    return list(
        sesion.scalars(
            select(CentroCosto)
            .join(JefeCentro, JefeCentro.centro_codigo == CentroCosto.codigo)
            .where(JefeCentro.usuario_id == jefe_id, CentroCosto.activo)
            .order_by(CentroCosto.codigo)
        )
    )


def buscar_articulos(sesion: Session, texto: str) -> list[Articulo]:
    """Artículos activos cuyo código empieza por el texto o cuya descripción lo contiene."""
    return list(
        sesion.scalars(
            select(Articulo)
            .where(
                Articulo.activo,
                or_(
                    Articulo.codigo.startswith(texto, autoescape=True),
                    Articulo.descripcion.icontains(texto, autoescape=True),
                ),
            )
            .order_by(Articulo.codigo)
            .limit(MAXIMO_RESULTADOS)
        )
    )


def sugerir_partida(sesion: Session, jefe_id: int, linea: LineaPedido) -> int | None:
    """Partida de la última línea con el mismo artículo y centro (R3.4).

    Se busca por rubro y área en el año de la línea, porque cada año tiene sus propias partidas.
    """
    anterior = sesion.execute(
        select(Partida.rubro, Partida.area)
        .join(Linea, Linea.partida_id == Partida.id)
        .where(Linea.articulo == linea.articulo, Linea.centro_costo == linea.centro_costo)
        .order_by(Linea.id.desc())
        .limit(1)
    ).first()
    if anterior is None:
        return None
    return sesion.scalars(
        select(Partida.id)
        .join(JefePartida, JefePartida.partida_id == Partida.id)
        .where(
            JefePartida.usuario_id == jefe_id,
            Partida.anio == reglas.anio_presupuesto(linea.fecha_requerida),
            Partida.rubro == anterior.rubro,
            Partida.area == anterior.area,
        )
    ).first()


def _a_dominio(linea: Linea) -> LineaPedido:
    return LineaPedido(
        articulo=linea.articulo,
        centro_costo=linea.centro_costo,
        partida_id=linea.partida_id,
        cantidad=linea.cantidad,
        fecha_requerida=linea.fecha_requerida,
        comentario=linea.comentario,
    )


def _lineas_del_pedido(sesion: Session, pedido_id: int) -> list[Linea]:
    return list(
        sesion.scalars(select(Linea).where(Linea.pedido_id == pedido_id).order_by(Linea.id))
    )


def _contexto(
    sesion: Session, pedido: Pedido, lineas: Sequence[LineaPedido], hoy: date
) -> ContextoValidacion:
    jefe = pedido.jefe_id
    codigos = {linea.articulo for linea in lineas}
    articulos = sesion.scalars(select(Articulo).where(Articulo.codigo.in_(codigos)))
    precios = sesion.scalars(select(Precio).where(Precio.articulo.in_(codigos)))
    partidas = sesion.execute(
        select(Partida.id, Partida.anio)
        .join(JefePartida, JefePartida.partida_id == Partida.id)
        .where(JefePartida.usuario_id == jefe)
    )
    otros = sesion.execute(
        select(Linea.articulo, Linea.centro_costo, Linea.fecha_requerida)
        .join(Pedido, Pedido.id == Linea.pedido_id)
        .where(
            Linea.articulo.in_(codigos),
            Pedido.id != pedido.id,
            Pedido.estado.in_([e.value for e in ESTADOS_QUE_COMPROMETEN]),
        )
    )
    return ContextoValidacion(
        hoy=hoy,
        articulos={
            a.codigo: reglas.Articulo(a.codigo, a.descripcion, a.unidad, a.activo)
            for a in articulos
        },
        precios={p.articulo: p.precio_unitario for p in precios},
        centros_costo=set(sesion.scalars(select(CentroCosto.codigo).where(CentroCosto.activo))),
        centros_del_jefe={c.codigo for c in centros_del_jefe(sesion, jefe)},
        partidas_del_jefe={partida: anio for partida, anio in partidas},
        anios_con_presupuesto=set(sesion.scalars(select(AnioPresupuesto.anio))),
        prohibidos=set(
            sesion.scalars(select(Prohibido.articulo_codigo).where(Prohibido.usuario_id == jefe))
        ),
        otros_pedidos={(articulo, centro, semana_de(fecha)) for articulo, centro, fecha in otros},
        unidades_decimales=set(sesion.scalars(select(UnidadDecimal.unidad))),
    )


def validar(sesion: Session, pedido: Pedido, hoy: date) -> list[LineaValidada]:
    """Las líneas guardadas, validadas otra vez con los datos de hoy."""
    lineas = [_a_dominio(linea) for linea in _lineas_del_pedido(sesion, pedido.id)]
    return reglas.validar_pedido(lineas, _contexto(sesion, pedido, lineas, hoy))


def validar_nueva(sesion: Session, pedido: Pedido, nueva: LineaPedido, hoy: date) -> LineaValidada:
    """Una línea que todavía no se guarda, comparada también con las demás del pedido."""
    lineas = [_a_dominio(linea) for linea in _lineas_del_pedido(sesion, pedido.id)]
    lineas.append(nueva)
    return reglas.validar_pedido(lineas, _contexto(sesion, pedido, lineas, hoy))[-1]


def agregar_linea(
    sesion: Session, jefe_id: int, pedido_id: int, nueva: LineaPedido, hoy: date
) -> LineaValidada:
    """Guarda la línea si no tiene errores; si los tiene, los devuelve sin guardar nada."""
    pedido = obtener(sesion, jefe_id, pedido_id, bloquear=True)
    reglas.verificar_editable(Estado(pedido.estado))
    validada = validar_nueva(sesion, pedido, nueva, hoy)
    if not validada.errores:
        sesion.add(
            Linea(
                pedido_id=pedido_id,
                articulo=nueva.articulo,
                centro_costo=nueva.centro_costo,
                partida_id=nueva.partida_id,
                cantidad=nueva.cantidad,
                fecha_requerida=nueva.fecha_requerida,
                comentario=nueva.comentario,
            )
        )
    return validada


def quitar_linea(sesion: Session, jefe_id: int, pedido_id: int, linea_id: int) -> None:
    pedido = obtener(sesion, jefe_id, pedido_id, bloquear=True)
    reglas.verificar_editable(Estado(pedido.estado))
    linea = sesion.get(Linea, linea_id)
    if linea is None or linea.pedido_id != pedido_id:
        raise PedidoNoEncontrado(f"No existe la línea {linea_id} en el pedido {pedido_id}.")
    sesion.delete(linea)


def _saldos_bloqueados(sesion: Session, partidas: set[int]) -> dict[int, SaldoPartida]:
    """Saldos de las partidas, sin que otro envío las pueda usar hasta terminar (I2).

    Se bloquea primero el año (una recarga del presupuesto espera) y después las partidas, siempre
    en el mismo orden, para que dos envíos no se bloqueen entre sí.
    """
    anios = select(Partida.anio).where(Partida.id.in_(partidas))
    sesion.scalars(
        select(AnioPresupuesto.anio)
        .where(AnioPresupuesto.anio.in_(anios))
        .order_by(AnioPresupuesto.anio)
        .with_for_update(read=True)
    ).all()
    filas = sesion.execute(
        select(Partida.id, Partida.anio)
        .where(Partida.id.in_(partidas))
        .order_by(Partida.id)
        .with_for_update()
    ).all()
    saldos: dict[int, SaldoPartida] = {}
    for anio in {fila.anio for fila in filas}:
        saldos |= saldos_de(sesion, anio, [fila.id for fila in filas if fila.anio == anio])
    return saldos


def enviar(sesion: Session, jefe_id: int, pedido_id: int, hoy: date) -> Estado:
    """Congela precios y compromete el presupuesto; si excede, queda pendiente de Gerencia."""
    pedido = obtener(sesion, jefe_id, pedido_id, bloquear=True)
    lineas = _lineas_del_pedido(sesion, pedido_id)
    saldos = _saldos_bloqueados(sesion, {linea.partida_id for linea in lineas})
    # Una sola lectura de precios: el congelado y el valor de la línea salen del mismo dato.
    dominio = [_a_dominio(linea) for linea in lineas]
    contexto = _contexto(sesion, pedido, dominio, hoy)
    validadas = reglas.validar_pedido(dominio, contexto)
    nuevo = reglas.enviar(Estado(pedido.estado), validadas, saldos)
    for linea, validada in zip(lineas, validadas, strict=True):
        linea.precio_congelado = contexto.precios[linea.articulo]
        linea.valor = validada.valor
        linea.bodega = validada.bodega
    pedido.enviado_en = datetime.now(UTC)
    cambiar_estado(sesion, pedido, nuevo, jefe_id, "enviar")
    return nuevo


def anular(sesion: Session, jefe_id: int, pedido_id: int, motivo: str) -> None:
    """El jefe anula su pedido ya enviado; así se libera el presupuesto (R3.10)."""
    pedido = obtener(sesion, jefe_id, pedido_id, bloquear=True)
    nuevo = reglas.anular(Estado(pedido.estado), motivo)
    pedido.motivo = motivo.strip()
    cambiar_estado(sesion, pedido, nuevo, jefe_id, "anular")


def cambiar_estado(
    sesion: Session, pedido: Pedido, nuevo: Estado, usuario_id: int, accion: str
) -> None:
    antes = {"estado": pedido.estado}
    pedido.estado = nuevo.value
    despues = {"estado": nuevo.value, "motivo": pedido.motivo}
    if pedido.justificacion_gerencia:
        despues["justificacion"] = pedido.justificacion_gerencia
    registrar(
        sesion,
        usuario_id=usuario_id,
        entidad="pedido",
        entidad_id=pedido.id,
        accion=accion,
        antes=antes,
        despues=despues,
    )
