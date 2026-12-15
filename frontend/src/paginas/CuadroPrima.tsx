import { useMemo, useState } from "react";
import type { Liquidacion, PrimaPrevia, PrimaSolicitud } from "../tipos";

const pesos = new Intl.NumberFormat("es-CO");

interface Fila {
  previa: PrimaPrevia;
  incluir: boolean;
  diasDescontar: string;
  base: string;
}

/**
 * Cuadro de la prima de servicios (junio / diciembre), antes de liquidar.
 *
 * Por empleado: días del semestre, días a descontar (licencias no remuneradas y
 * suspensiones; las vacaciones e incapacidades NO se descuentan), base mensual
 * (promedio del semestre, editable) y valor. Si la unidad ya tenía prima liquidada
 * en esta quincena, se precarga con lo de esa liquidación.
 */
export function CuadroPrima({
  previa,
  anterior,
  enviando,
  alConfirmar,
  alCancelar,
}: {
  previa: PrimaPrevia[];
  anterior: Liquidacion | undefined;
  enviando: boolean;
  alConfirmar: (prima: PrimaSolicitud[]) => void;
  alCancelar: () => void;
}) {
  const [filas, setFilas] = useState<Fila[]>(() => {
    const primasAnteriores = new Map(
      (anterior?.empleados ?? []).flatMap((emp) => {
        const c = emp.conceptos.find((x) => x.codigo === "prima_servicios");
        return c ? [[emp.empleado_id, c] as const] : [];
      }),
    );
    return previa.map((p) => {
      const c = primasAnteriores.get(p.empleado_id);
      return {
        previa: p,
        // Sin prima previa en la unidad: todos marcados. Con prima previa: los mismos.
        incluir: primasAnteriores.size === 0 || c !== undefined,
        diasDescontar: c ? String(Number(c.componentes.dias_descontados ?? 0)) : String(p.dias_descontar),
        base: c ? String(Number(c.componentes.base_mensual ?? p.base_mensual)) : String(p.base_mensual),
      };
    });
  });

  const calculadas = useMemo(
    () =>
      filas.map((f) => {
        const descontar = Math.max(0, Math.trunc(Number(f.diasDescontar) || 0));
        const dias = Math.max(0, f.previa.dias_semestre - descontar);
        const base = Math.max(0, Math.round(Number(f.base) || 0));
        const valor = Math.round(base * dias * Number(f.previa.factor_diario));
        return { descontar, dias, base, valor };
      }),
    [filas],
  );

  const total = calculadas.reduce((t, c, i) => t + (filas[i].incluir ? c.valor : 0), 0);
  const invalido = filas.some((f, i) => f.incluir && calculadas[i].base <= 0);

  function cambiar(i: number, cambios: Partial<Fila>) {
    setFilas((fs) => fs.map((f, j) => (j === i ? { ...f, ...cambios } : f)));
  }

  function confirmar() {
    alConfirmar(
      filas.flatMap((f, i) =>
        f.incluir
          ? [{
              empleado_id: f.previa.empleado_id,
              dias_descontar: calculadas[i].descontar,
              base_mensual: calculadas[i].base,
            }]
          : [],
      ),
    );
  }

  const semestre = previa[0];

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.4)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 100,
      }}
      onClick={(e) => e.target === e.currentTarget && !enviando && alCancelar()}
    >
      <div className="tarjeta modal-prima">
        <h3 style={{ marginTop: 0 }}>Prima de servicios</h3>
        {semestre && (
          <p className="pista" style={{ marginTop: 0 }}>
            Semestre del {semestre.semestre_desde} al {semestre.semestre_hasta}.
            Prima = base mensual × días ÷ 360. La base es el promedio de lo devengado en las
            quincenas liquidadas del semestre (salario, recargos, extras y auxilio); si no
            hay ninguna, salario + auxilio. <b>Días a descontar</b>: solo licencias no
            remuneradas y suspensiones — las vacaciones y las incapacidades no se descuentan.
          </p>
        )}
        <div className="previa-scroll">
          <table className="datos">
            <thead>
              <tr>
                <th></th>
                <th>Empleado</th>
                <th className="numero">Días semestre</th>
                <th className="numero">Días a descontar</th>
                <th className="numero">Días</th>
                <th className="numero">Base mensual</th>
                <th className="numero">Prima</th>
              </tr>
            </thead>
            <tbody>
              {filas.map((f, i) => (
                <tr key={f.previa.empleado_id} className={f.incluir ? "" : "inactivo"}>
                  <td>
                    <input
                      type="checkbox"
                      checked={f.incluir}
                      onChange={(e) => cambiar(i, { incluir: e.target.checked })}
                    />
                  </td>
                  <td>
                    {f.previa.nombre}
                    {f.previa.fecha_ingreso && f.previa.dias_semestre < 180 && (
                      <div className="pista">Ingresó el {f.previa.fecha_ingreso}</div>
                    )}
                  </td>
                  <td className="numero">{f.previa.dias_semestre}</td>
                  <td className="numero">
                    <input
                      type="number"
                      min={0}
                      max={180}
                      style={{ width: 70 }}
                      value={f.diasDescontar}
                      disabled={!f.incluir}
                      onChange={(e) => cambiar(i, { diasDescontar: e.target.value })}
                    />
                  </td>
                  <td className="numero">{calculadas[i].dias}</td>
                  <td className="numero">
                    <input
                      type="number"
                      min={1}
                      style={{ width: 120 }}
                      value={f.base}
                      disabled={!f.incluir}
                      onChange={(e) => cambiar(i, { base: e.target.value })}
                    />
                    <div className="pista">
                      {f.previa.quincenas_promediadas > 0
                        ? `promedio de ${f.previa.quincenas_promediadas} quincena(s)`
                        : "sin quincenas: salario + auxilio"}
                    </div>
                  </td>
                  <td className="numero">
                    {f.incluir ? `$ ${pesos.format(calculadas[i].valor)}` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="fila" style={{ justifyContent: "space-between", marginTop: 12 }}>
          <b>Total prima: $ {pesos.format(total)}</b>
          <div>
            <button className="secundario" disabled={enviando} onClick={alCancelar}>
              Cancelar
            </button>{" "}
            <button className="principal" disabled={enviando || invalido} onClick={confirmar}>
              {enviando ? "Liquidando…" : "Liquidar quincena con prima"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
