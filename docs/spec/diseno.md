# Diseño — CRM-Compras (MVP)

Este diseño cubre [requisitos.md](requisitos.md). Las reglas D1…D20 están en [CLAUDE.md](../../CLAUDE.md).

## 1. Arquitectura

```
 Red de la empresa                         Nube
┌──────────────────────────┐   HTTPS   ┌─────────────────────────────────┐
│ SQL Server (SAYOERP)     │  saliente │ App FastAPI (web + API)         │
│   ▲ solo SELECT          │ ────────► │   /sync/*  (token)              │
│ Sincronizador (pyodbc)   │           │   páginas Jinja2 + HTMX         │
└──────────────────────────┘           │         │                       │
                                       │   PostgreSQL (base propia)      │
                                       └─────────────────────────────────┘
```

- La nube nunca inicia conexiones hacia la red de la empresa. (D1)
- El sincronizador se ejecuta de forma programada, cada hora en horario laboral, y bajo demanda.

## 2. Módulos

| Módulo | Responsabilidad | I/O |
|---|---|---|
| `dominio/calendario.py` | Semana ISO de una fecha, mes de la semana según su jueves y semanas de cada mes | no |
| `dominio/presupuesto.py` | Repartir el mes en semanas, saldo acumulado y disponible | no |
| `dominio/lector_presupuesto.py` | Convertir las celdas del Excel en partidas, advertencias y errores | recibe celdas, no archivos |
| `dominio/pedido.py` | Entidades, validación de líneas y máquina de estados | no |
| `dominio/precios.py` | Normalizar precios (regla del `020215`) | no |
| `dominio/cargador.py` | Armar las filas y hojas del cargador desde las líneas | no |
| `datos/` | Modelos SQLAlchemy, repositorios y migraciones Alembic | sí |
| `web/` | Rutas, sesión, permisos y plantillas | sí |
| `sincronizador/` | Consultas a Softland y envío a la API | sí |

`openpyxl` solo se usa en `web/` (lectura y escritura del archivo). El dominio recibe y devuelve estructuras de Python, así se prueba sin archivos.

## 3. Modelo de datos (base propia)

```
usuario(id, usuario, nombre, hash_clave, rol, activo)
articulo(codigo PK, descripcion, unidad, activo, sincronizado_en)
centro_costo(codigo PK, descripcion, activo, sincronizado_en)
precio(articulo PK→articulo, precio_unitario int, fecha_compra, orden_compra)
unidad_decimal(unidad PK)
anio_presupuesto(anio PK, cargado_por, cargado_en, archivo)
partida(id, anio, rubro, area, UNIQUE(anio, rubro, area))
asignacion_mensual(partida_id, mes, valor int, semanas int)
jefe_partida(usuario_id, partida_id)
jefe_centro(usuario_id, centro_codigo)
prohibido(usuario_id, articulo_codigo)
pedido(id, jefe_id, estado, creado_en, enviado_en, justificacion_gerencia, motivo)
linea(id, pedido_id, articulo, centro_costo, partida_id, cantidad Numeric(12,2),
      fecha_requerida, comentario, precio_congelado int NULL, valor int NULL,
      bodega int NULL, lote_id NULL)
lote(id, generado_por, generado_en, archivo bytea)
auditoria(id, usuario_id, fecha, entidad, entidad_id, accion, antes jsonb, despues jsonb)
sincronizacion(id, tipo, recibido_en, registros)
```

- El dinero siempre se guarda como `int`. La cantidad se guarda como `Numeric`, porque algunas unidades admiten decimales. (D2, D13)
- `auditoria` solo admite inserciones (D19). Un trigger rechaza UPDATE, DELETE y TRUNCATE con `insufficient_privilege` para cualquier usuario, incluido el dueño de la tabla, porque un REVOKE no lo limita. También se revocan esos permisos a `PUBLIC`. Se escribe solo con `datos/auditoria.registrar`, en la misma transacción del cambio auditado.

## 4. Algoritmos

### 4.1 Calendario (D5)
- `semana_de(fecha)` devuelve `(anio_iso, semana_iso)`.
- `mes_de_semana(anio_iso, semana)` devuelve el mes de su jueves.
- `semanas_del_mes(anio, mes)` devuelve las semanas ISO cuyo jueves cae en ese mes.

Ejemplo: la semana 2025-W40 va del 29/09 al 05/10. Su jueves es el 02/10, así que pertenece a octubre.

### 4.2 Reparto semanal (D5)
```
base, residuo = divmod(valor_mes, n_semanas)
semanas = [base] * n_semanas;  semanas[-1] += residuo
```
Invariante: la suma de las semanas es igual al valor del mes.

### 4.3 Saldo y disponible (D5, D9)
Para una partida, con *A(w)* = asignado y *C(w)* = consumido en la semana *w*:
```
saldo(s)      = Σ_{w≤s} A(w) − Σ_{w≤s} C(w)
disponible(s) = min_{t ≥ s} saldo(t)
```
Una línea de valor *v* en la semana *s* cabe si `v ≤ disponible(s)`. Así se usa lo acumulado de semanas anteriores (D5) sin dejar en negativo semanas posteriores que ya tienen consumo. Si no cabe, el pedido va a Gerencia (D9).

Varias líneas de la misma partida en un pedido se evalúan juntas: se suman por semana y se recalcula.

### 4.4 Lectura del Excel (R1)
1. Se busca la fila cuyas celdas tienen nombres de meses (ENERO…DICIEMBRE). Esa fila define las columnas válidas.
2. La fila con "Semanas" en la columna A da el número de semanas por mes. Se valida con 4.1.
3. Una fila con una fórmula que suma filas (`SUM(Bx:By)` o `+Bx+By`) es un rubro, y esas filas son sus áreas. Si una de ellas es otra fórmula (por ejemplo, CULTIVOS (CAMPO) dentro de HERRAMIENTAS), sus filas son áreas del mismo rubro con nombre compuesto: `CULTIVOS (CAMPO) - LA CEJA`.
4. El total general es la fórmula que ninguna otra suma y que suma rubros. No necesita llamarse "TOTAL" (en el Excel real es MATERIA PRIMA).
5. Una fila numérica fuera de todo rubro, o sumada directamente por el total, es una partida con área `GENERAL`. Una fila con nombre y sin valores se ignora con advertencia (por ejemplo, PROYECTOS).
6. El dominio recibe las filas como las entrega openpyxl con fórmulas; el año lo indica el Administrador al cargar.
7. Los nombres se normalizan: sin espacios sobrantes, en mayúsculas y conservando las tildes.

### 4.5 Máquina de estados (D16)
```
borrador ──enviar──► enviado ──aprobar(Comprador)──► aprobado ──exportar──► exportado
    │                   │  └─rechazar──► rechazado
    └─enviar(excede)─► pendiente_gerencia ──aprobar(Gerente, justificación)──► enviado
                         └─rechazar──► rechazado
pendiente_gerencia | enviado | aprobado ──anular(motivo)──► anulado
```
Cualquier otra transición genera `TransicionInvalida`.

## 5. Contrato del sincronizador (R6.2)

`POST /sync/{articulos|centros|precios}` con el encabezado `Authorization: Bearer ${SYNC_TOKEN}`. El cuerpo es la lista completa, se reemplaza el contenido anterior y la operación es idempotente.

```json
{"articulos": [{"codigo": "020093", "descripcion": "...", "unidad": "CC", "activo": true}]}
{"centros":   [{"codigo": "513-01-2", "descripcion": "...", "activo": true}]}
{"precios":   [{"articulo": "020093", "precio_unitario": 123, "fecha_compra": "2026-10-20", "orden_compra": "OC-1"}]}
```

- La respuesta es `200 {"recibidos": n, "inactivados": m}`. En precios, `inactivados` cuenta los precios retirados.
- Un código que no cumple el formato rechaza todo el envío con `422`. También: códigos repetidos en el envío, campos desconocidos, precio con decimales o negativo, y precios de artículos que no existen (primero se sincronizan los artículos).
- Sin token, con token errado o sin `SYNC_TOKEN` configurado en el servidor: `401`. El token se revisa antes que el cuerpo.
- Implementación (T3.1): el contrato está en `crm_compras/contrato_sync.py` y lo comparten la API y el sincronizador (C1). Artículos y centros se insertan o actualizan con un upsert; lo que no llega queda con `activo = false` (R6.3) y vuelve a activarse si llega de nuevo. Las listas de códigos viajan como un solo parámetro de tipo arreglo (`= ANY(:codigos)`) para no superar el límite de 65.535 parámetros de PostgreSQL. Cada envío queda en `sincronizacion`.
- Las consultas de Softland salen de `C:\Apps\Almacen\app.py`. El precio es el de la compra más reciente del artículo con cualquier proveedor, redondeado a pesos enteros.
- Sincronizador (T3.2, paquete `sincronizador/`): `lectura.py` garantiza la solo lectura (SQL fijo, filtro de `SELECT`, `READ UNCOMMITTED`, `ROLLBACK` siempre) y lo comparte con el MCP de desarrollo; `consultas.py` lee artículos, centros (`activo` = `ACEPTA_DATOS = 'S'`) y la última compra desde el 1 de enero del año anterior; `preparar.py` aplica `precios.normalizar` y descarta y reporta las filas que el contrato rechazaría (código mal formado, factor inválido, artículo fuera del catálogo), para que una fila mala no haga rechazar todo el envío. Envía artículos, centros y precios, en ese orden, solo por HTTPS (http solo a `localhost`). Si Softland no devuelve artículos o centros válidos, no envía nada: una lista vacía inactivaría todo el catálogo.
- Ejecución: `uv run python -m sincronizador` en un equipo de la red de la empresa (por ejemplo, con el Programador de tareas de Windows), con `SOFTLAND_*`, `CRM_URL_API` y `SYNC_TOKEN` en variables de entorno. Termina con 0 si todo se envió, 1 si algo falló y 2 si falta configuración, e imprime un resumen con los descartes.
- Primera corrida de X1 contra Softland real (27/11/2026): 4.238 artículos (7 descartados por código que no tiene 6 dígitos), 171 centros (1 descartado) y 2.115 precios (5 descartados por ser de esos artículos).
- Frescura (T3.3, R6.5): la página de inicio muestra la última sincronización en hora de Bogotá. Vale la **más vieja** entre las últimas de artículos, centros y precios (`dominio/sincronizacion.evaluar`), para que un precio viejo no se esconda tras un catálogo al día; si algún tipo nunca llegó o pasaron más de 24 horas, aparece una advertencia.

## 6. Cargador (R5)
- `armar_cargador(lineas) -> dict[nombre_hoja, list[fila]]`, con las filas en el orden de la plantilla.
- Al escribir el archivo se copian los formatos de la plantilla real: A y C guardan texto (solo la A lleva el formato `@`; la C es `General`) y la F es fecha con formato `dd/mm/yyyy`. Un comentario que empieza por `=` se guarda como texto, no como fórmula.
- Una prueba compara el archivo generado con la plantilla `Bodega 5.xlsx`, usando una versión ficticia en `tests/fixtures/plantilla_cargador.xlsx` (C2).
- Lotes (T4.6, `/cargador`, solo Compras): el archivo generado se guarda en el lote, así se descarga idéntico aunque después cambien las descripciones de Softland (R5.4). Los pedidos se bloquean al generar, para que dos personas no exporten lo mismo. No se exporta un pedido con un artículo o centro de costo inactivo.

## 7. Seguridad
- Secretos por variables de entorno: `DATABASE_URL`, `SECRET_KEY`, `SYNC_TOKEN`, `SOFTLAND_SERVIDOR`, `SOFTLAND_BASE`, `SOFTLAND_USUARIO`, `SOFTLAND_CLAVE`.
- Formularios con protección CSRF. Cookies `HttpOnly`, `Secure` y `SameSite=Lax`.
- Sesión (T2.3): cookie firmada `crm_sesion` con `SECRET_KEY` (mínimo 32 caracteres), vence a las 8 horas y guarda solo el id del usuario; el usuario se relee en cada petición, así que una baja o un cambio de rol aplican de inmediato. Contraseñas con argon2id; si el usuario no existe se verifica contra un hash de relleno y el mensaje es el mismo para usuario inexistente, clave errada o inactivo.
- CSRF: token en la sesión, renovado al iniciar sesión; todo POST del router web lo exige en el campo `csrf_token` o en el encabezado `X-CSRF-Token` (HTMX).
- Rutas: `requiere_roles(...)` en cada una. Sin sesión → 303 al login; rol sin permiso → 403. La matriz S1 de las pruebas declara los roles de cada ruta y falla si aparece una ruta sin declarar.
- La app se arranca con `uvicorn --factory crm_compras.web.app:crear_app`: la configuración se lee al crear la app, no al importar. `CRM_COOKIES_SEGURAS=0` solo para pruebas locales por HTTP.
- Administración (T2.4, solo el rol Administrador, en `/admin/...`): usuarios, asignación de partidas y centros a cada jefe y unidades con decimales. Reglas: los usuarios nunca se borran, solo se desactivan; un administrador no puede quitarse su rol ni desactivarse; contraseñas de 12 a 128 caracteres; solo a un Jefe se le asignan partidas y centros. Todo cambio queda en la auditoría, sin el hash de la clave.
- Carga del presupuesto (T4.1, `/admin/presupuesto`): subir el `.xlsx`, vista previa y confirmar. Entre los dos pasos no se guarda nada: lo leído viaja en el formulario firmado con `SECRET_KEY`, atado al administrador que lo subió y con vencimiento de 30 minutos. El archivo admite 5 MB (50 MB descomprimido) y se lee con `defusedxml`. Al recargar un año se reemplazan los valores y cada partida conserva su id. Una partida que ya no está en el archivo: si tiene consumo, la carga se rechaza (R1.8); si solo tiene líneas en borrador, rechazadas o anuladas, se conserva sin presupuesto; si no tiene líneas, se borra.
- Pedidos (T4.4, `/pedidos`, solo el Jefe): una línea con errores no se guarda, y al enviar se valida todo otra vez con los datos del momento. La revisión en vivo (`/pedidos/{id}/revision`, HTMX) no guarda nada y propone la partida usada antes, buscada por rubro y área en el año de la línea. HTMX 2.0.4 se sirve desde la app (`web/estaticos/`).
- Envíos simultáneos (I2): al enviar se bloquean el pedido, el año del presupuesto y sus partidas, siempre en ese orden. Así dos pedidos no usan el mismo saldo, y una recarga del presupuesto espera.
- Bandejas (T4.5, `/bandeja`): Gerencia ve los pendientes y Compras los enviados y aprobados; los dos pueden consultar cualquier pedido que ya no sea borrador. El exceso de R4.1 compara lo que pide cada semana con lo disponible sin contar ese pedido. Al aprobar se comprueba que artículos y centros de costo sigan activos (R4.3). Compras puede anular un pedido que ya no puede rechazar, por ejemplo uno aprobado.
- Primer administrador: `DATABASE_URL=… uv run python -m crm_compras.crear_administrador <usuario> "<nombre>"`; pide la contraseña sin mostrarla y deja el alta en la auditoría.
- El usuario de SQL Server disponible es el mismo de Almacen y tiene permisos de **sysadmin** (decisión del responsable: no se crea otro). Por eso la solo lectura se garantiza en el código: solo `SELECT` fijos con parámetros, filtro que rechaza instrucciones de escritura, `ROLLBACK` al terminar y `READ UNCOMMITTED` para no bloquear el ERP.
- Tablas confirmadas en Softland: `SAYONARA.ARTICULO` (`ACTIVO` = `S`/`N`, `UNIDAD_ALMACEN`), `SAYONARA.CENTRO_COSTO` (`CENTRO_COSTO`, `DESCRIPCION`, `ACEPTA_DATOS`), `SAYONARA.BODEGA` y `SAYONARA.ORDEN_COMPRA_LINEA` (incluye `CENTRO_COSTO`, útil para sugerir partidas).

## 8. Propiedades para pruebas de propiedad (opcionales)
- **P1** La suma del reparto semanal es igual al valor del mes, y ninguna semana es negativa.
- **P2** `disponible(s) ≤ saldo(s)`, y `disponible` nunca aumenta al agregar consumo.
- **P3** Si toda línea aceptada cumple `v ≤ disponible(s)`, ningún `saldo(t)` queda negativo.
- **P4** Cada año ISO tiene 52 o 53 semanas, y cada semana pertenece a un solo mes.
- **P5** Cualquier secuencia de transiciones válidas termina en un estado del diagrama, y las inválidas siempre fallan.
- **P6** Los códigos del cargador conservan su texto exacto (ceros a la izquierda) para cualquier código de 6 dígitos.
