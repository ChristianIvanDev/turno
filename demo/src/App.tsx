import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PGlite } from '@electric-sql/pglite';
import { Aviso, abrirDescargo } from './Aviso';
import { HTTP, Rechazo, ZONA, abrir, agenda, apartar, cancelar, carrera, disponibilidad, mover, proximosDias, recursos, sembrar, servicios } from './base';
import type { Carrera, Cita, Hueco, Recurso, Servicio } from './base';

const DIAS = proximosDias(8);
const REPO = 'https://github.com/ChristianIvanDev/turno';
const ABRE = 9, CIERRA = 19;

const fHora = new Intl.DateTimeFormat('es-MX', { timeZone: ZONA, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const hora = (d: Date) => fHora.format(d);
const enHoras = (d: Date) => { const [h, m] = hora(d).split(':').map(Number); return h + m / 60; };
const fecha = (d: string, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('es-MX', { timeZone: 'UTC', ...o }).format(new Date(`${d}T12:00:00Z`));

interface Llamada { n: number; http: string; sql: string; estado: number; detalle: string }

export function App() {
  const [db, setDb] = useState<PGlite | null>(null);
  const [falla, setFalla] = useState('');
  const [servs, setServs] = useState<Servicio[]>([]);
  const [recs, setRecs] = useState<Recurso[]>([]);
  const [servicio, setServicio] = useState(1);
  const [recurso, setRecurso] = useState(1);
  const [dia, setDia] = useState(DIAS[0]);
  const [huecos, setHuecos] = useState<Hueco[] | null>(null);
  const [citas, setCitas] = useState<Cita[]>([]);
  const [elegida, setElegida] = useState<string | null>(null);
  const [moviendo, setMoviendo] = useState(false);
  const [nombre, setNombre] = useState('');
  const [aviso, setAviso] = useState<{ bien: boolean; texto: string } | null>(null);
  const [registro, setRegistro] = useState<Llamada[]>([]);
  const [resultado, setResultado] = useState<Carrera | null>(null);
  const [corriendo, setCorriendo] = useState(false);
  const cuenta = useRef(0);

  useEffect(() => {
    let vivo = true;
    (async () => {
      const base = await abrir();
      await sembrar(base, DIAS);
      const [s, r] = [await servicios(base), await recursos(base)];
      if (!vivo) return void base.close();
      setServs(s);
      setRecs(r);
      setDb(base);
    })().catch((e: Error) => vivo && setFalla(e.message));
    return () => { vivo = false; };
  }, []);

  const refrescar = useCallback(async () => {
    if (!db) return;
    const [h, c] = [await disponibilidad(db, recurso, servicio, dia), await agenda(db, dia)];
    setHuecos(h);
    setCitas(c);
  }, [db, recurso, servicio, dia]);

  useEffect(() => {
    let vigente = true;
    if (db) void Promise.all([disponibilidad(db, recurso, servicio, dia), agenda(db, dia)]).then(([h, c]) => {
      if (!vigente) return;
      setHuecos(h);
      setCitas(c);
    });
    return () => { vigente = false; };
  }, [db, recurso, servicio, dia]);

  const cita = citas.find((c) => c.id === elegida) ?? null;
  const nombreServicio = useMemo(() => new Map(servs.map((s) => [s.id, s.nombre])), [servs]);
  const nombreRecurso = useMemo(() => new Map(recs.map((r) => [r.id, r.nombre])), [recs]);

  /** Corre una regla, la anota en el registro y refresca la agenda. */
  const llamar = async (http: string, sql: string, bien: number, exito: string, tarea: () => Promise<unknown>) => {
    let estado = bien, detalle = exito;
    try {
      await tarea();
    } catch (e) {
      if (!(e instanceof Rechazo)) throw e;
      estado = HTTP[e.codigo];
      detalle = `${e.message} (${e.codigo})`;
    }
    cuenta.current += 1;
    const n = cuenta.current;
    setRegistro((r) => [{ n, http, sql, estado, detalle }, ...r].slice(0, 6));
    setAviso({ bien: estado === bien, texto: estado === bien ? exito : detalle });
    await refrescar();
  };

  const elegirRecurso = (r: Recurso) => {
    setRecurso(r.id);
    if (!r.servicios.includes(servicio)) setServicio(r.servicios[0]);
    dejar();
  };
  const elegirServicio = (s: Servicio) => {
    setServicio(s.id);
    const actual = recs.find((r) => r.id === recurso);
    if (!actual?.servicios.includes(s.id)) setRecurso(recs.find((r) => r.servicios.includes(s.id))!.id);
    dejar();
  };
  const dejar = () => { setElegida(null); setMoviendo(false); setAviso(null); };

  const tocarHueco = (h: Hueco) => {
    if (!db) return;
    const cuando = `${dia} ${hora(h.inicio)}`;
    if (moviendo && cita) {
      setMoviendo(false);
      return void llamar(`PATCH /citas/${cita.id.slice(0, 8)}…`, `SELECT mover('${cita.id.slice(0, 8)}…', '${cuando}')`, 200, `La cita de ${cita.cliente} quedó a las ${hora(h.inicio)}.`, () => mover(db, cita.id, h.inicio));
    }
    const quien = nombre.trim() || 'Persona de prueba';
    void llamar('POST /citas', `SELECT apartar(${recurso}, ${servicio}, '${cuando}', '${quien.replaceAll("'", "''")}', …)`, 201, `Listo: ${hora(h.inicio)} con ${nombreRecurso.get(recurso)}.`, async () => {
      const c = await apartar(db, recurso, servicio, h.inicio, quien);
      setElegida(c.id);
    });
  };

  const tocarCita = (c: Cita) => {
    setElegida(c.id === elegida ? null : c.id);
    setMoviendo(false);
    setAviso(null);
  };
  const empezarMover = (c: Cita) => {
    setRecurso(c.recurso_id);
    setServicio(c.servicio_id);
    setMoviendo(true);
    setAviso(null);
  };

  const probarCarrera = async () => {
    if (!db) return;
    setCorriendo(true);
    try {
      // La siguiente hora libre, en cualquiera de los días a la vista
      for (const d of [dia, ...DIAS]) {
        const [h] = await disponibilidad(db, recurso, servicio, d);
        if (!h) continue;
        setResultado(await carrera(db, recurso, servicio, h, 50));
        setDia(d);
        break;
      }
      await refrescar();
    } finally {
      setCorriendo(false);
    }
  };

  return (
    <div className="app">
      <header className="cabecera">
        <a className="marca" href="./"><img src="favicon.svg" alt="" width="30" height="30" />Turno</a>
        <a className="boton" href={REPO} target="_blank" rel="noopener">Código de la API</a>
      </header>

      <main className="contenido">
        <div className="intro">
          <h1>Una hora, una sola cita.</h1>
          <p>Turno es una API de reservaciones hecha con FastAPI y PostgreSQL. Aunque muchas personas pidan la misma hora a la vez, solo una la aparta. Aquí corren sus mismas reglas en un PostgreSQL dentro de tu navegador.</p>
        </div>

        {falla ? (
          <p className="nota nota--mal" role="alert">No se pudo abrir la base en este navegador: {falla}. El código y las pruebas están en <a href={REPO}>GitHub</a>.</p>
        ) : !db ? (
          <p className="cargando" role="status"><span className="cargando__punto" aria-hidden="true" />Abriendo PostgreSQL en tu navegador (unos 5 MB la primera vez)…</p>
        ) : (
          <>
            <div className="tablero">
              <section className="panel reservar" aria-labelledby="t-reservar">
                <h2 id="t-reservar">{moviendo && cita ? `Mover la cita de ${cita.cliente}` : 'Apartar'}</h2>
                {!moviendo && (
                  <>
                    <Opciones titulo="Servicio" lista={servs} valor={servicio} alElegir={elegirServicio} detalle={(s) => `${s.duracion_min} min${s.margen_min ? ` + ${s.margen_min} de limpieza` : ''}`} />
                    <Opciones titulo="Con" lista={recs.filter((r) => r.servicios.includes(servicio))} valor={recurso} alElegir={elegirRecurso} />
                  </>
                )}
                <fieldset className="grupo">
                  <legend>Día</legend>
                  <div className="dias">
                    {DIAS.map((d) => (
                      <button key={d} type="button" className="dia" aria-pressed={d === dia} onClick={() => { setDia(d); if (!moviendo) dejar(); }}>
                        <span>{fecha(d, { weekday: 'short' })}</span><strong>{fecha(d, { day: 'numeric' })}</strong><span className="oculto">, {fecha(d, { weekday: 'long', day: 'numeric', month: 'long' })}</span>
                      </button>
                    ))}
                  </div>
                </fieldset>
                {!moviendo && (
                  <label className="campo">
                    <span>Nombre ficticio (opcional)</span>
                    <input value={nombre} maxLength={80} placeholder="Persona de prueba" autoComplete="off" onChange={(e) => setNombre(e.target.value)} />
                  </label>
                )}
                <fieldset className="grupo">
                  <legend>{moviendo ? 'Toca la hora nueva' : 'Toca una hora para apartarla'}</legend>
                  {huecos?.length ? (
                    <div className="horas">
                      {huecos.map((h) => <button key={+h.inicio} type="button" className="hora" onClick={() => tocarHueco(h)}>{hora(h.inicio)}</button>)}
                    </div>
                  ) : <p className="tenue">{huecos ? 'No hay horas libres este día.' : ' '}</p>}
                </fieldset>
                {moviendo && <button type="button" className="boton" onClick={() => setMoviendo(false)}>Dejarla como está</button>}
                <p className={`nota ${aviso ? (aviso.bien ? 'nota--bien' : 'nota--mal') : 'nota--vacia'}`} role="status">{aviso?.texto}</p>
              </section>

              <section className="panel" aria-labelledby="t-agenda">
                <div className="panel__cabeza">
                  <h2 id="t-agenda">Agenda del {fecha(dia, { weekday: 'long', day: 'numeric', month: 'long' })}</h2>
                </div>
                <Agenda recs={recs} citas={citas} elegida={elegida} alTocar={tocarCita} nombreServicio={nombreServicio} />
                {cita ? (
                  <div className="ficha">
                    <p><strong>{cita.cliente}</strong> · {nombreServicio.get(cita.servicio_id)} con {nombreRecurso.get(cita.recurso_id)}, {hora(cita.inicio)} a {hora(cita.fin)}</p>
                    <div className="ficha__acciones">
                      <button type="button" className="boton" onClick={() => empezarMover(cita)}>Mover</button>
                      <button type="button" className="boton boton--mal" onClick={() => void llamar(`POST /citas/${cita.id.slice(0, 8)}…/cancelar`, `SELECT cancelar('${cita.id.slice(0, 8)}…')`, 200, `Se canceló la cita de ${cita.cliente}; la hora volvió a quedar libre.`, () => cancelar(db, cita.id))}>Cancelar cita</button>
                    </div>
                  </div>
                ) : <p className="tenue agenda__pista">Toca una cita para moverla o cancelarla.</p>}
              </section>
            </div>

            <section className="panel carrera" aria-labelledby="t-carrera">
              <div className="carrera__texto">
                <h2 id="t-carrera">50 solicitudes para la misma hora</h2>
                <p>El error clásico es preguntar «¿está libre?» y después insertar: entre una cosa y la otra se cuelan las demás. Turno deja que la base decida con una restricción de exclusión.</p>
                <button type="button" className="boton boton--principal" disabled={corriendo} onClick={() => void probarCarrera()}>{corriendo ? 'Enviando…' : resultado ? 'Repetir con otra hora' : 'Enviar las 50'}</button>
              </div>
              <Puntos titulo="Preguntar y luego insertar" lista={resultado?.ingenuo} bienSi={1} />
              <Puntos titulo="Con Turno" lista={resultado?.turno} bienSi={1} />
              <p className="tenue carrera__pie">
                Esta página tiene una sola conexión y PostgreSQL atiende las solicitudes en fila. Con conexiones simultáneas de verdad se comprueba en <a href={`${REPO}/blob/main/pruebas/test_concurrencia.py`} target="_blank" rel="noopener">las pruebas</a>: 50 hilos contra un servidor real, en cada cambio al código.
              </p>
            </section>

            <section className="panel" aria-labelledby="t-registro">
              <h2 id="t-registro">Lo que pasó por dentro</h2>
              {registro.length === 0 ? <p className="tenue">Aparta, mueve o cancela una cita y aquí verás la petición, la función que corrió y su respuesta.</p> : (
                <ol className="registro">
                  {registro.map((l) => (
                    <li key={l.n}>
                      <span className="registro__http">{l.http}</span>
                      <code>{l.sql}</code>
                      <span className={`estado ${l.estado < 300 ? 'estado--bien' : 'estado--mal'}`}>{l.estado}</span>
                      <span className="registro__detalle">{l.detalle}</span>
                    </li>
                  ))}
                </ol>
              )}
              <p className="tenue">El SQL corre aquí de verdad. La petición y el código HTTP son los que daría la API para ese mismo resultado.</p>
            </section>
          </>
        )}
      </main>

      <Aviso
        clave="turno:descargo:v1"
        nombre="Turno"
        fuenteOficial="tus propios horarios y servicios"
        especificos={[<><strong>No escribas datos personales reales.</strong> Lo que captures vive en la memoria de esta pestaña y se borra al cerrarla o recargarla.</>]}
      />
      <footer className="pie">
        <p>Datos ficticios. Nada de lo que escribas sale de tu navegador ni se guarda. <button type="button" className="enlace-descargo" onClick={abrirDescargo}>Descargo de responsabilidad</button>. <a href={REPO} target="_blank" rel="noopener">Código en GitHub</a></p>
      </footer>
    </div>
  );
}

function Opciones<T extends { id: number; nombre: string }>({ titulo, lista, valor, alElegir, detalle }: { titulo: string; lista: T[]; valor: number; alElegir: (x: T) => void; detalle?: (x: T) => string }) {
  return (
    <fieldset className="grupo">
      <legend>{titulo}</legend>
      <div className="opciones">
        {lista.map((x) => (
          <button key={x.id} type="button" className="opcion" aria-pressed={x.id === valor} onClick={() => alElegir(x)}>
            {x.nombre}{detalle && <small>{detalle(x)}</small>}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function Agenda({ recs, citas, elegida, alTocar, nombreServicio }: { recs: Recurso[]; citas: Cita[]; elegida: string | null; alTocar: (c: Cita) => void; nombreServicio: Map<number, string> }) {
  const horas = Array.from({ length: CIERRA - ABRE + 1 }, (_, i) => ABRE + i);
  const lugar = (de: number, a: number) => ({ top: `calc(${de - ABRE} * var(--hora))`, height: `calc(${a - de} * var(--hora))` });
  return (
    <div className="agenda">
      <div className="agenda__horas" aria-hidden="true">{horas.map((h) => <span key={h} style={{ top: `calc(${h - ABRE} * var(--hora))` }}>{h}:00</span>)}</div>
      {recs.map((r) => (
        <div key={r.id} className="columna">
          <h3>{r.nombre}</h3>
          <div className="columna__dia" style={{ height: `calc(${CIERRA - ABRE} * var(--hora))` }}>
            {citas.filter((c) => c.recurso_id === r.id).map((c) => {
              const [de, a, m] = [enHoras(c.inicio), enHoras(c.fin), enHoras(c.margen)];
              return (
                <div key={c.id}>
                  {m > a && <span className="margen" style={lugar(a, m)} aria-hidden="true" />}
                  <button type="button" className={`cita cita--${c.servicio_id} ${a - de < 0.4 ? 'cita--corta' : ''}`} style={lugar(de, a)} aria-pressed={c.id === elegida} aria-label={`${hora(c.inicio)}, ${c.cliente}, ${nombreServicio.get(c.servicio_id)}`} title={`${hora(c.inicio)} ${c.cliente} · ${nombreServicio.get(c.servicio_id)}`} onClick={() => alTocar(c)}>
                    <span>{hora(c.inicio)}</span> {c.cliente}
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function Puntos({ titulo, lista, bienSi }: { titulo: string; lista?: boolean[]; bienSi: number }) {
  const n = lista?.filter(Boolean).length;
  return (
    <div className="puntos">
      <h3>{titulo}</h3>
      <p className={`puntos__total ${n === undefined ? '' : n === bienSi ? 'texto-bien' : 'texto-mal'}`}><strong>{n ?? '–'}</strong> {n === undefined ? 'citas a la misma hora' : n === 1 ? 'cita a esa hora: correcto' : 'citas encimadas'}</p>
      <div className="puntos__rejilla" aria-hidden="true">
        {Array.from({ length: 50 }, (_, i) => <span key={i} className={lista ? (lista[i] ? (n === bienSi ? 'p p--bien' : 'p p--mal') : 'p p--no') : 'p'} />)}
      </div>
    </div>
  );
}
