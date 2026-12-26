<img src="demo/public/favicon.svg" width="72" height="72" alt="">

# Turno

**Una hora, una sola cita.** Turno es una API de reservaciones hecha con FastAPI y PostgreSQL. Aunque cincuenta personas pidan la misma hora en el mismo instante, solo una la aparta. Sirve para un consultorio, un taller, una sala de juntas o cualquier cosa que se reserve por hora.

**Prueba sus reglas:** https://christianivandev.github.io/turno/

La demostración corre un PostgreSQL dentro de tu navegador con **los mismos archivos SQL** que usa la API.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/principal-oscuro.png">
  <img alt="Demostración de Turno: a la izquierda se elige servicio, persona, día y hora; a la derecha, la agenda del día con las citas de dos dentistas y una sala de rayos X" src="docs/principal-claro.png">
</picture>

## El problema

La forma más común de hacerlo tiene un error que no se nota hasta que hay gente:

```python
if esta_libre(hora):  # dos peticiones preguntan a la vez, y a las dos les dice que sí
    guardar(hora)  # las dos guardan
```

Turno deja que decida la base de datos, con una restricción de exclusión sobre rangos de tiempo:

```sql
CONSTRAINT ocupaciones_sin_empalmes EXCLUDE USING gist (
  recurso_id WITH =,
  apartado WITH &&
) WHERE (estado = 'activa')
```

PostgreSQL no acepta dos apartados activos que se crucen en el mismo recurso, sin importar cuántas conexiones lo intenten ni desde qué programa. Las citas y los bloqueos (vacaciones, comidas) viven en la misma tabla, así que la misma restricción cubre los dos.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/carrera-oscuro.png">
  <img alt="Cincuenta solicitudes para la misma hora: preguntar y luego insertar deja 50 citas encimadas; con Turno queda una" src="docs/carrera-claro.png">
</picture>

## Correrlo

Necesitas Docker.

```sh
cp .env.example .env     # y cambia las dos claves
docker compose up --build
```

La API queda en http://localhost:8000 y su documentación interactiva en http://localhost:8000/docs. El ejemplo carga un consultorio ficticio.

```sh
curl "localhost:8000/recursos/1/disponibilidad?servicio_id=1&fecha=2027-01-18"

curl -X POST localhost:8000/citas \
  -H "Content-Type: application/json" -H "Idempotency-Key: pedido-0001" \
  -d '{"recurso_id":1,"servicio_id":1,"inicio":"2027-01-18T10:00:00-06:00","cliente":"Ana","contacto":"ana@ejemplo.test"}'
```

## La API

| Ruta | Qué hace |
| --- | --- |
| `GET /servicios`, `GET /recursos` | Lo que se puede apartar y con quién |
| `GET /recursos/{id}/disponibilidad` | Horas libres de un día para un servicio |
| `POST /citas` | Aparta una hora. Con `Idempotency-Key`, un reintento devuelve la misma cita |
| `GET /citas/{id}` | Consulta una cita |
| `PATCH /citas/{id}` | La mueve. Si la hora nueva está ocupada, se queda como estaba |
| `POST /citas/{id}/cancelar` | La cancela y libera la hora |
| `POST /admin/servicios`, `POST /admin/recursos` | Da de alta servicios, y recursos con su horario |
| `POST /admin/bloqueos`, `DELETE /admin/bloqueos/{id}` | Cierra o reabre un periodo |
| `GET /admin/agenda` | Citas y bloqueos entre dos fechas |

Las rutas de administración piden la cabecera `X-Clave-Admin`. Todos los errores tienen la misma forma: `{"codigo": "horario_ocupado", "mensaje": "Ese horario ya está ocupado."}`.

## Cómo está hecho

- **Las reglas viven en funciones de PostgreSQL** ([`db/migraciones/002_reglas.sql`](db/migraciones/002_reglas.sql)). Cada rechazo lleva su propio SQLSTATE y la API lo traduce a un código HTTP. Por eso la demostración puede usar exactamente las mismas.
- **Sin bloqueos cruzados.** Cada reservación toma primero la fila del recurso: las de un mismo recurso pasan de una en una y las de otros no esperan.
- **Zonas horarias.** El horario se guarda en la hora local de cada recurso y las citas en UTC. En Tijuana, el día que se adelanta el reloj no se ofrecen horas que no existen.
- **Margen entre citas.** Un servicio puede dejar tiempo de limpieza o traslado que ocupa el lugar sin alargar la cita.
- **Migraciones** en SQL, en orden y con candado, para que dos copias de la API puedan arrancar juntas.

### Un error que encontraron las pruebas

La primera versión entregaba la conexión con una dependencia de FastAPI. Funcionaba, hasta que 50 peticiones llegaron juntas: 33 recibieron un «503». Pedir la conexión y usarla ocurrían en hilos distintos, y con todos los hilos esperando conexión, quien ya la tenía se quedaba sin hilo para seguir. Ahora cada petición abre, consulta y confirma en el mismo hilo.

## Cuánta gente aguanta

En una máquina con 4 núcleos atendía bien hasta a 80 personas nuevas por segundo; ahora, hasta a 160 con cuatro procesos. La medición completa, con lo que se rompió primero, está en [Marea](https://github.com/ChristianIvanDev/marea).

- `PROCESOS`: cada uno aprovecha un núcleo. No pongas más que los núcleos que tengas libres.
- `EN_CURSO_MAX`: cuántas peticiones atiende a la vez cada proceso. A las demás les contesta 503 al momento, en vez de formarlas hasta que todas tarden. Primero rechaza a quien llega y al final a quien ya está apartando.

## Pruebas

43 pruebas contra un PostgreSQL real, sin simularlo. Las de [concurrencia](pruebas/test_concurrencia.py) lanzan hilos que arrancan al mismo tiempo:

- 50 personas por la misma hora: una cita y 49 rechazos;
- 20 reintentos simultáneos con la misma clave: una sola cita;
- dos citas que intentan intercambiar lugares, sin trabarse;
- 20 personas que apartan, mueven y cancelan al azar: ningún empalme y ningún error 500;
- `INSERT` directos que se saltan la API: la restricción también los detiene.

El CI corre además la API con Docker y pide dos veces la misma hora.

```sh
pip install -r requirements-dev.txt
docker run --rm -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:17-alpine
pytest
```

Para la demostración: `cd demo && npm install && npm run dev`.

## Qué no hace

- No manda correos ni mensajes, no cobra y no tiene cuentas de usuario. Quien tiene el identificador de la cita (un UUID al azar) puede verla, moverla o cancelarla.
- La administración usa una sola clave compartida, sin usuarios ni permisos por persona.
- El tope de peticiones por IP vive en la memoria de cada proceso. Con varias copias, o detrás de un proxy, el tope va en el proxy.
- No trae HTTPS: `compose.yaml` solo la publica en tu equipo.

Si la usas con personas reales, guardas su nombre y contacto: necesitas tu propio aviso de privacidad.

## Descargo de responsabilidad

Se ofrece tal cual, sin garantía. Pruébala con tus horarios antes de usarla en un negocio. La demostración usa datos ficticios y pide aceptar este descargo al abrirla.

## Licencia

MIT. La demostración usa [PGlite](https://pglite.dev) (Apache 2.0 y licencia PostgreSQL).
