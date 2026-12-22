import { useEffect, useRef, useState, type ReactNode } from 'react';
import './aviso.css';

/**
 * Descargo de responsabilidad que hay que aceptar antes de usar la herramienta.
 * La aceptación se guarda en este navegador (localStorage) con una versión: si el texto cambia
 * de fondo, se sube la versión y se vuelve a pedir. Si el navegador no deja guardar, se pide en
 * cada visita.
 */

const EVENTO = 'abrir-descargo';

export const abrirDescargo = () => window.dispatchEvent(new Event(EVENTO));

function leer(clave: string): string | null {
  try {
    return localStorage.getItem(clave);
  } catch {
    return null;
  }
}

function guardar(clave: string, valor: string) {
  try {
    localStorage.setItem(clave, valor);
  } catch {
    /* sin almacenamiento: se volverá a pedir */
  }
}

interface Props {
  /** Clave y versión, p. ej. «migra:descargo:v1». */
  clave: string;
  nombre: string;
  /** Lo propio de esta herramienta: qué no hace o dónde confirmar. */
  especificos: ReactNode[];
  /** Con qué probar antes de usarlo en serio. */
  fuenteOficial: string;
}

export function Aviso({ clave, nombre, especificos, fuenteOficial }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [aceptadoEl, setAceptadoEl] = useState(() => leer(clave));
  const [abierto, setAbierto] = useState(() => !leer(clave));
  const [marcado, setMarcado] = useState(false);

  useEffect(() => {
    const abrir = () => setAbierto(true);
    window.addEventListener(EVENTO, abrir);
    return () => window.removeEventListener(EVENTO, abrir);
  }, []);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (abierto && !d.open) d.showModal();
    if (!abierto && d.open) d.close();
  }, [abierto]);

  const pendiente = !aceptadoEl;

  const aceptar = () => {
    const hoy = new Date().toLocaleDateString('sv'); // AAAA-MM-DD en hora local
    guardar(clave, hoy);
    setAceptadoEl(hoy);
    setAbierto(false);
  };

  return (
    <dialog
      ref={ref}
      className="descargo"
      aria-labelledby="descargo-titulo"
      // Mientras no se acepte, Escape no lo cierra.
      onCancel={(e) => { if (pendiente) e.preventDefault(); else setAbierto(false); }}
      // Chrome deja cerrar con Escape aunque se cancele el evento si aún no hubo clic en la
      // página; si se cierra sin aceptar, se vuelve a abrir.
      onClose={() => {
        if (!pendiente) setAbierto(false);
        else requestAnimationFrame(() => { const d = ref.current; if (d && !d.open) d.showModal(); });
      }}
    >
      <div className="descargo__cuerpo">
        <p className="descargo__etiqueta">Antes de usar {nombre}</p>
        <h2 id="descargo-titulo">Descargo de responsabilidad</h2>
        <ul className="descargo__lista">
          <li><strong>Es una demostración.</strong> Las personas, los servicios y las citas son ficticios, y aquí no se aparta nada de verdad.</li>
          {especificos.map((e, i) => <li key={i}>{e}</li>)}
          <li><strong>El código se ofrece tal cual, sin garantía.</strong> Si lo usas en un negocio, pruébalo antes con {fuenteOficial}. El autor no responde por citas perdidas, empalmes, daños ni decisiones tomadas con base en estos resultados.</li>
        </ul>
        {pendiente ? (
          <>
            <label className="descargo__casilla">
              <input type="checkbox" checked={marcado} onChange={(e) => setMarcado(e.target.checked)} />
              <span>Entiendo que es una demostración con datos ficticios y acepto usar {nombre} bajo mi responsabilidad.</span>
            </label>
            <div className="descargo__acciones">
              <button type="button" className="descargo__boton" disabled={!marcado} onClick={aceptar}>Acepto y continúo</button>
            </div>
            <p className="descargo__nota">Tu aceptación solo se guarda en este navegador.</p>
          </>
        ) : (
          <div className="descargo__acciones">
            <p className="descargo__nota">Lo aceptaste el {aceptadoEl}.</p>
            <button type="button" className="descargo__boton" onClick={() => setAbierto(false)}>Cerrar</button>
          </div>
        )}
      </div>
    </dialog>
  );
}
