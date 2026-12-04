"""Datos ficticios para probar pedidos: catálogo, presupuesto y asignaciones de un jefe.

El presupuesto es de 2099, así las fechas requeridas siempre son futuras: 1.000 pesos en enero,
que en diciembre siguen disponibles.
"""

from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from crm_compras.datos.modelos import (
    AnioPresupuesto,
    Articulo,
    AsignacionMensual,
    CentroCosto,
    JefeCentro,
    JefePartida,
    Partida,
    Precio,
    UnidadDecimal,
)
from crm_compras.dominio.calendario import semanas_del_mes

ANIO = 2099
FECHA = date(2099, 12, 16)


def sembrar(sesion: Session, jefe_id: int) -> dict[str, int]:
    """Partidas ``propia`` (del jefe) y ``ajena``; artículos 020093, 000001 (LT) y otros."""
    ahora = datetime.now(UTC)
    articulos = [
        ("020093", "ABONO FICTICIO", "UND", True, 100),
        ("000001", "LIQUIDO 100% FICTICIO", "LT", True, 10),
        ("000002", "ABONO INACTIVO", "UND", False, 10),
        ("000003", "SIN COMPRAS", "UND", True, None),
    ]
    for codigo, descripcion, unidad, activo, _ in articulos:
        fila = Articulo(codigo=codigo, descripcion=descripcion, unidad=unidad, activo=activo)
        fila.sincronizado_en = ahora
        sesion.add(fila)
    for codigo, activo in (("513-01-2", True), ("100-01-1", True), ("200-02-2", False)):
        centro = CentroCosto(codigo=codigo, descripcion=f"CENTRO {codigo}", activo=activo)
        centro.sincronizado_en = ahora
        sesion.add(centro)
    if sesion.get(UnidadDecimal, "LT") is None:
        sesion.add(UnidadDecimal(unidad="LT"))
    sesion.add(AnioPresupuesto(anio=ANIO, cargado_por=jefe_id, archivo="f.xlsx"))
    sesion.flush()
    for codigo, *_, valor in articulos:
        if valor is not None:
            precio = Precio(articulo=codigo, precio_unitario=valor, orden_compra="OC-1")
            precio.fecha_compra = date(2026, 1, 2)
            sesion.add(precio)
    propia = Partida(anio=ANIO, rubro="ABONOS", area="POMPON")
    ajena = Partida(anio=ANIO, rubro="ABONOS", area="LA CEJA")
    sesion.add_all([propia, ajena])
    sesion.flush()
    semanas = len(semanas_del_mes(ANIO, 1))
    for partida in (propia, ajena):
        sesion.add(AsignacionMensual(partida_id=partida.id, mes=1, valor=1000, semanas=semanas))
    sesion.add(JefePartida(usuario_id=jefe_id, partida_id=propia.id))
    for codigo in ("513-01-2", "200-02-2"):
        sesion.add(JefeCentro(usuario_id=jefe_id, centro_codigo=codigo))
    sesion.flush()
    return {"propia": propia.id, "ajena": ajena.id}
