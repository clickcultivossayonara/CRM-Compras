"""Carga del presupuesto: subir el Excel, vista previa y confirmar (R1.1 a R1.9).

Entre la vista previa y la confirmación no se guarda nada: lo leído viaja en el formulario,
firmado, atado al administrador que lo subió y con vencimiento.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel
from sqlalchemy.orm import Session

from crm_compras.datos import presupuesto
from crm_compras.dominio.lector_presupuesto import MESES, Lectura, PartidaLeida, leer_presupuesto
from crm_compras.web.dependencias import Administrador, SesionBD
from crm_compras.web.excel import TAMANO_MAXIMO, ArchivoInvalidoError, leer_primera_hoja
from crm_compras.web.paginas import pagina, volver
from crm_compras.web.rutas_sesion import ZONA
from crm_compras.web.seguridad import verificar_csrf

SEGUNDOS_VISTA_PREVIA = 30 * 60
LARGO_ARCHIVO = 255
VENCIDA = "La vista previa venció o no es válida. Suba el archivo de nuevo."

router = APIRouter(prefix="/admin/presupuesto", dependencies=[Depends(verificar_csrf)])


class CargaPendiente(BaseModel):
    usuario_id: int
    anio: int
    archivo: str
    semanas: dict[int, int]
    partidas: list[PartidaLeida]


def _firmador(request: Request) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(request.app.state.clave_secreta, salt="carga-presupuesto")


def _formulario(request: Request, errores: list[str] | None = None) -> Response:
    anio = datetime.now(ZONA).year
    return pagina(request, "admin_presupuesto.html", {"anio": anio}, errores)


@router.get("", response_class=HTMLResponse)
def formulario(request: Request, _admin: Administrador) -> Response:
    return _formulario(request)


@router.post("/vista-previa", response_class=HTMLResponse)
def vista_previa(
    request: Request,
    editor: Administrador,
    sesion: SesionBD,
    anio: Annotated[int, Form(ge=2000, le=2100)],
    archivo: UploadFile,
) -> Response:
    try:
        # Un byte más que el máximo basta para saber que se pasa, sin leerlo completo.
        filas = leer_primera_hoja(archivo.file.read(TAMANO_MAXIMO + 1))
    except ArchivoInvalidoError as error:
        return _formulario(request, [str(error)])
    carga = CargaPendiente(
        usuario_id=editor.id,
        anio=anio,
        archivo=(archivo.filename or "presupuesto.xlsx")[:LARGO_ARCHIVO],
        semanas={},
        partidas=[],
    )
    return _pagina_vista_previa(request, sesion, carga, leer_presupuesto(filas, anio))


def _pagina_vista_previa(
    request: Request, sesion: Session, carga: CargaPendiente, lectura: Lectura
) -> Response:
    errores = lectura.errores + presupuesto.errores_para_guardar(
        sesion, carga.anio, lectura.partidas
    )
    nuevos = presupuesto.totales_leidos(lectura.partidas)
    actuales = presupuesto.totales_guardados(sesion, carga.anio)
    completa = carga.model_copy(update={"semanas": lectura.semanas, "partidas": lectura.partidas})
    firmada = _firmador(request).dumps(completa.model_dump(mode="json"))
    return pagina(
        request,
        "admin_presupuesto_vista.html",
        {
            "carga": completa,
            "advertencias": lectura.advertencias,
            "totales": [
                (MESES[mes - 1], actuales.get(mes, 0), nuevos.get(mes, 0))
                for mes in sorted(actuales.keys() | nuevos.keys())
            ],
            "firmada": "" if errores else firmada,
        },
        errores,
    )


@router.post("/confirmar", response_class=HTMLResponse)
def confirmar(
    request: Request, editor: Administrador, sesion: SesionBD, carga: Annotated[str, Form()]
) -> Response:
    try:
        datos = _firmador(request).loads(carga, max_age=SEGUNDOS_VISTA_PREVIA)
    except BadSignature:
        return _formulario(request, [VENCIDA])
    pendiente = CargaPendiente.model_validate(datos)
    if pendiente.usuario_id != editor.id:
        return _formulario(request, [VENCIDA])
    try:
        presupuesto.guardar(
            sesion,
            editor.id,
            pendiente.anio,
            pendiente.archivo,
            pendiente.semanas,
            pendiente.partidas,
        )
    except presupuesto.PresupuestoError as error:
        sesion.rollback()
        return _formulario(request, error.problemas)
    sesion.commit()
    return volver("/admin/presupuesto")
