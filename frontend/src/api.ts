import type {
  AjusteQuincena,
  ConceptoManual,
  ConfigUnidad,
  Empleado,
  Festivo,
  Incoherencia,
  Liquidacion,
  NovedadDia,
  Parametro,
  Periodo,
  PrimaPrevia,
  PrimaSolicitud,
  RegistroAuditoria,
  ReporteImportacion,
  Rol,
  TipoNovedadDia,
  Turno,
  Unidad,
  Usuario,
} from "./tipos";

const BASE = "/api";

/** Se dispara cuando el backend responde 401 (sesión vencida o inexistente). */
export const EVENTO_NO_AUTENTICADO = "nomina:no-autenticado";

async function pedir<T>(ruta: string, init?: RequestInit): Promise<T> {
  // Con FormData el Content-Type lo pone el navegador, porque lleva el boundary
  // del multipart; fijarlo a mano rompe el upload.
  const esFormData = init?.body instanceof FormData;
  const respuesta = await fetch(BASE + ruta, {
    headers: esFormData ? undefined : { "Content-Type": "application/json" },
    ...init,
  });
  if (respuesta.status === 401 && !ruta.startsWith("/auth/")) {
    window.dispatchEvent(new Event(EVENTO_NO_AUTENTICADO));
  }
  if (!respuesta.ok) {
    const cuerpo = await respuesta.json().catch(() => ({ detail: respuesta.statusText }));
    const detalle =
      typeof cuerpo.detail === "string" ? cuerpo.detail : JSON.stringify(cuerpo.detail);
    throw new Error(detalle);
  }
  if (respuesta.status === 204) return undefined as T;
  return respuesta.json();
}

const json = (datos: unknown) => JSON.stringify(datos);

export const api = {
  auth: {
    login: (email: string, contrasena: string) =>
      pedir<Usuario>("/auth/login", { method: "POST", body: json({ email, contrasena }) }),
    logout: () => pedir<void>("/auth/logout", { method: "POST" }),
    yo: () => pedir<Usuario>("/auth/yo"),
    cambiarContrasena: (contrasena_actual: string, contrasena_nueva: string) =>
      pedir<void>("/auth/yo/contrasena", {
        method: "PUT",
        body: json({ contrasena_actual, contrasena_nueva }),
      }),
  },
  usuarios: {
    listar: () => pedir<Usuario[]>("/usuarios"),
    crear: (datos: { email: string; contrasena: string; rol: Rol }) =>
      pedir<Usuario>("/usuarios", { method: "POST", body: json(datos) }),
    desactivar: (id: string) =>
      pedir<Usuario>(`/usuarios/${id}/desactivar`, { method: "POST" }),
  },
  auditoria: {
    listar: (limite = 100) => pedir<RegistroAuditoria[]>(`/auditoria?limite=${limite}`),
  },
  unidades: {
    listar: () => pedir<Unidad[]>("/unidades"),
    crear: (datos: {
      nombre: string;
      nit: string;
      descuenta_seguridad_social?: boolean;
      config?: ConfigUnidad;
    }) => pedir<Unidad>("/unidades", { method: "POST", body: json(datos) }),
    actualizar: (
      id: string,
      datos: Partial<{
        nombre: string;
        nit: string;
        activa: boolean;
        descuenta_seguridad_social: boolean;
        config: ConfigUnidad;
      }>,
    ) => pedir<Unidad>(`/unidades/${id}`, { method: "PATCH", body: json(datos) }),
  },
  conceptosManuales: {
    listar: (empleadoId?: string, periodoId?: string) => {
      const q = new URLSearchParams();
      if (empleadoId) q.set("empleado_id", empleadoId);
      if (periodoId) q.set("periodo_id", periodoId);
      const qs = q.toString();
      return pedir<ConceptoManual[]>(`/conceptos-manuales${qs ? `?${qs}` : ""}`);
    },
    crear: (datos: {
      empleado_id: string;
      periodo_id: string;
      tipo: "devengado" | "deduccion";
      nombre: string;
      valor: number;
      salarial: boolean;
    }) => pedir<ConceptoManual>("/conceptos-manuales", { method: "POST", body: json(datos) }),
    eliminar: (id: string) =>
      pedir<void>(`/conceptos-manuales/${id}`, { method: "DELETE" }),
  },
  empleados: {
    listar: (unidadId?: string) =>
      pedir<Empleado[]>(`/empleados${unidadId ? `?unidad_id=${unidadId}` : ""}`),
    crear: (datos: {
      unidad_id: string;
      nombre: string;
      documento: string;
      cargo: string;
      salario_base: number;
      fecha_ingreso?: string | null;
    }) => pedir<Empleado>("/empleados", { method: "POST", body: json(datos) }),
    actualizar: (
      id: string,
      datos: Partial<{
        nombre: string;
        documento: string;
        cargo: string;
        salario_base: number;
        activo: boolean;
        incapacitado: boolean;
        ocasional: boolean;
        fecha_ingreso: string | null;
      }>,
    ) => pedir<Empleado>(`/empleados/${id}`, { method: "PATCH", body: json(datos) }),
    eliminar: (id: string) => pedir<void>(`/empleados/${id}`, { method: "DELETE" }),
  },
  periodos: {
    listar: () => pedir<Periodo[]>("/periodos"),
    crear: (datos: { fecha_inicio: string; fecha_fin: string }) =>
      pedir<Periodo>("/periodos", { method: "POST", body: json(datos) }),
    actualizar: (id: string, datos: Partial<{ fecha_inicio: string; fecha_fin: string }>) =>
      pedir<Periodo>(`/periodos/${id}`, { method: "PATCH", body: json(datos) }),
    reabrir: (id: string) => pedir<Periodo>(`/periodos/${id}/reabrir`, { method: "POST" }),
    marcarLiquidado: (id: string) =>
      pedir<Periodo>(`/periodos/${id}/liquidar-periodo`, { method: "POST" }),
    cerrar: (id: string) => pedir<Periodo>(`/periodos/${id}/cerrar`, { method: "POST" }),
    turnos: (id: string, unidadId?: string) =>
      pedir<Turno[]>(`/periodos/${id}/turnos${unidadId ? `?unidad_id=${unidadId}` : ""}`),
    liquidar: (id: string, unidadId: string, prima?: PrimaSolicitud[]) =>
      pedir<Liquidacion>(`/periodos/${id}/liquidar`, {
        method: "POST",
        body: json(prima ? { unidad_id: unidadId, prima } : { unidad_id: unidadId }),
      }),
    /** Cuadro de la prima de servicios (solo junio y diciembre). No guarda nada. */
    previaPrima: (id: string, unidadId: string) =>
      pedir<PrimaPrevia[]>(`/periodos/${id}/prima/previa?unidad_id=${unidadId}`),
  },
  turnos: {
    registrar: (datos: {
      empleado_id: string;
      fecha: string;
      hora_inicio: string;
      hora_fin: string;
      minutos_jornada_ordinaria?: number | null;
    }) => pedir<Turno>("/turnos", { method: "POST", body: json(datos) }),
    eliminar: (id: string) => pedir<void>(`/turnos/${id}`, { method: "DELETE" }),
    /** Marca (minutos) o desmarca (null) la jornada ordinaria de un turno. */
    jornadaOrdinaria: (id: string, minutos: number | null) =>
      pedir<Turno>(`/turnos/${id}/jornada-ordinaria`, {
        method: "PATCH",
        body: json({ minutos_jornada_ordinaria: minutos }),
      }),
    /** Plantilla de turnos en Excel, ya llena con lo que hay en la base (con
     *  `empleadoId`, solo la hoja de ese empleado). Es un enlace directo: la
     *  descarga la fuerza el backend, igual que el Excel de liquidación. */
    urlPlantilla: (periodoId: string, unidadId: string, empleadoId?: string) =>
      `${BASE}/periodos/${periodoId}/turnos/plantilla?unidad_id=${unidadId}` +
      (empleadoId ? `&empleado_id=${empleadoId}` : ""),
    /** Sube la plantilla. Con `validarSolo` previsualiza sin escribir nada. */
    importar: (periodoId: string, unidadId: string, archivo: File, validarSolo: boolean) => {
      const cuerpo = new FormData();
      cuerpo.append("archivo", archivo);
      return pedir<ReporteImportacion>(
        `/periodos/${periodoId}/turnos/importar` +
          `?unidad_id=${unidadId}&validar_solo=${validarSolo}`,
        { method: "POST", body: cuerpo },
      );
    },
  },
  ajustesQuincena: {
    obtener: (empleadoId: string, periodoId: string) =>
      pedir<AjusteQuincena>(
        `/ajustes-quincena?empleado_id=${empleadoId}&periodo_id=${periodoId}`,
      ),
    marcar: (
      empleadoId: string,
      periodoId: string,
      ajuste: Partial<{
        quincena_incompleta: boolean;
        sin_extras: boolean;
        auxilio_por_dias_laborados: boolean;
        pagar_dia_31: boolean;
        no_devengar_auxilio: boolean;
        no_descontar_seguridad_social: boolean;
        dias_no_remunerados: number;
      }>,
    ) =>
      pedir<AjusteQuincena>(
        `/ajustes-quincena?empleado_id=${empleadoId}&periodo_id=${periodoId}`,
        { method: "PUT", body: json(ajuste) },
      ),
  },
  novedadesDia: {
    deUnidad: (periodoId: string, unidadId: string) =>
      pedir<NovedadDia[]>(`/novedades-dia?periodo_id=${periodoId}&unidad_id=${unidadId}`),
    /** `tipo: null` devuelve el día a descanso. */
    marcar: (empleadoId: string, fecha: string, tipo: TipoNovedadDia | null) =>
      pedir<void>("/novedades-dia", {
        method: "PUT",
        body: json({ empleado_id: empleadoId, fecha, tipo }),
      }),
  },
  parametros: {
    listar: (fecha?: string) =>
      pedir<Parametro[]>(`/parametros${fecha ? `?fecha=${fecha}` : ""}`),
    crear: (datos: { codigo: string; valor: string; vigente_desde: string; norma: string }) =>
      pedir<Parametro>("/parametros", { method: "POST", body: json(datos) }),
    /** Pares de parámetros acoplados descuadrados; lista vacía = todo bien. */
    coherencia: () => pedir<Incoherencia[]>("/parametros/coherencia"),
  },
  festivos: {
    delAnio: (anio: number) => pedir<Festivo[]>(`/festivos/${anio}`),
    ajustar: (datos: { fecha: string; nombre: string; es_festivo: boolean }) =>
      pedir<Festivo>("/festivos", { method: "PUT", body: json(datos) }),
    quitarAjuste: (fecha: string) => pedir<void>(`/festivos/${fecha}`, { method: "DELETE" }),
  },
  liquidaciones: {
    listar: (periodoId?: string) =>
      pedir<Liquidacion[]>(`/liquidaciones${periodoId ? `?periodo_id=${periodoId}` : ""}`),
    eliminar: (id: string) => pedir<void>(`/liquidaciones/${id}`, { method: "DELETE" }),
    urlExcel: (id: string) => `${BASE}/liquidaciones/${id}/excel`,
  },
};
