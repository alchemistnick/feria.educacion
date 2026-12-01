import streamlit as st
import pandas as pd
import firebase_admin
from firebase_admin import credentials, firestore
import re
import io
import hashlib
import secrets
from itertools import combinations

st.set_page_config(page_title="Feria Educación, Arte, Ciencia y Tecnología", page_icon="🔬", layout="wide")

# Ocultar barra superior de Streamlit (incluye acceso a GitHub, Share/Fork y menú)
st.markdown("""
    <style>
        #MainMenu {visibility: hidden;}
        header[data-testid="stHeader"] {visibility: hidden; height: 0%;}
        .stDeployButton {display: none !important;}
        footer {visibility: hidden;}
        .ficha-badge {
            display: inline-block;
            padding: 3px 10px;
            border-radius: 12px;
            font-size: 0.82rem;
            font-weight: 600;
            margin-right: 6px;
            margin-bottom: 6px;
        }
        .badge-cod { background-color: #e8f0fe; color: #1967d2; border: 1px solid #d2e3fc; }
        .badge-niv { background-color: #f3e8fd; color: #7627bb; border: 1px solid #e9d2fd; }
        .badge-mod { background-color: #e6f4ea; color: #137333; border: 1px solid #ceead6; }
        .badge-est-ok { background-color: #e6f4ea; color: #137333; }
        .badge-est-asig { background-color: #fef7e0; color: #b06000; }
        .badge-est-pend { background-color: #f1f3f4; color: #5f6368; }
    </style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# 1. INICIALIZACIÓN Y CACHÉ OPTIMIZADO
# ---------------------------------------------------------
@st.cache_resource
def init_firebase():
    if not firebase_admin._apps:
        key_dict = dict(st.secrets["textkey"])
        cred = credentials.Certificate(key_dict)
        firebase_admin.initialize_app(cred)
    return firestore.client()

db = init_firebase()

DICCIONARIO_ESCUELAS = {
    "eet 1": "Escuela Técnica N° 1",
    "e.e.t. n°1": "Escuela Técnica N° 1",
    "otto krause": "Escuela Técnica N° 1 Otto Krause",
    "cfp 7": "Centro de Formación Profesional N° 7"
}

def normalizar_escuela(nombre_raw):
    if pd.isna(nombre_raw) or not str(nombre_raw).strip():
        return "Sin Especificar"
    clean = str(nombre_raw).strip().lower()
    return DICCIONARIO_ESCUELAS.get(clean, str(nombre_raw).strip())

def agrupar_nivel(nivel_raw):
    if pd.isna(nivel_raw):
        return "OTRO"
    n = str(nivel_raw).upper()
    if "INICIAL" in n:
        return "INICIAL"
    elif "PRIMARIO" in n or "PRIMARIA" in n:
        return "PRIMARIA"
    elif "SECUNDARIO" in n or "SECUNDARIA" in n or "SUPERIOR" in n or "PROFESORADO" in n or "DOCENTE" in n or "CENTES" in n:
        return "SECUNDARIA / SUPERIOR"
    return "OTRO"

def normalizar_modalidad(mod_raw, formulario_dict=None):
    """Extrae y estandariza la modalidad del proyecto."""
    val = str(mod_raw).strip() if (pd.notna(mod_raw) and str(mod_raw).strip()) else ""
    if not val and isinstance(formulario_dict, dict):
        for k, v in formulario_dict.items():
            if "modalidad" in str(k).lower() and str(v).strip():
                val = str(v).strip()
                break
    return val if val else "Común / Sin Especificar"

def normalizar_lista(val):
    if isinstance(val, list):
        return [str(x) for x in val if x]
    elif pd.notna(val) and val:
        return [str(val)]
    return []

def limpiar_dni(dni_raw):
    if pd.isna(dni_raw) or not str(dni_raw).strip():
        return ""
    solo_digitos = re.sub(r'\D', '', str(dni_raw))
    return solo_digitos if solo_digitos else str(dni_raw).strip()

def generar_codigo_corto(doc_id: str, anio_edicion: str) -> str:
    clean_anio = str(anio_edicion).strip()
    sufijo_anio = clean_anio[-2:] if len(clean_anio) >= 2 else "26"
    m = re.search(r'(\d+)$', str(doc_id))
    num = m.group(1) if m else "000"
    return f"F{sufijo_anio}-{num}"

def normalizar_codigo_match(codigo_raw: str) -> str:
    if pd.isna(codigo_raw):
        return ""
    s = str(codigo_raw).strip().upper()
    s = re.sub(r'[\s_]+', '-', s)
    m = re.match(r'^(F\d{2})(\d+)$', s)
    if m:
        s = f"{m.group(1)}-{m.group(2)}"
    return s

def limpiar_clave_firestore(texto):
    clean = str(texto).replace("\n", " ").replace("\r", " ")
    clean = re.sub(r'[.~*/\[\]#$]', '_', clean)
    return clean.strip()[:150]

def hashear_password(password_plano: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac('sha256', password_plano.strip().encode('utf-8'), salt.encode('utf-8'), 100_000)
    return f"pbkdf2${salt}${dk.hex()}"

def verificar_password(password_plano: str, password_guardada: str) -> tuple[bool, bool]:
    if not password_guardada:
        return False, False
    if password_guardada.startswith("pbkdf2$"):
        try:
            _, salt, hash_hex = password_guardada.split("$")
            dk = hashlib.pbkdf2_hmac('sha256', password_plano.strip().encode('utf-8'), salt.encode('utf-8'), 100_000)
            return secrets.compare_digest(dk.hex(), hash_hex), False
        except ValueError:
            return False, False
    else:
        valida = (password_plano.strip() == password_guardada.strip())
        return valida, valida

# ---------------------------------------------------------
# 2. FUNCIONES DE CONSULTA, ALERTAS Y GESTIÓN
# ---------------------------------------------------------
@st.cache_data(ttl=120)
def obtener_proyectos_cached():
    docs = db.collection("proyectos").stream()
    data = []
    for doc in docs:
        d = doc.to_dict() | {"id_doc": doc.id}
        d["evaluadores_asignados"] = normalizar_lista(d.get("evaluadores_asignados"))
        anio = str(d.get("anio_edicion", "2026")).strip()
        d["anio_edicion"] = anio
        if not d.get("codigo_corto"):
            d["codigo_corto"] = generar_codigo_corto(doc.id, anio)
        d["modalidad"] = normalizar_modalidad(d.get("modalidad", ""), d.get("formulario_respuestas_completas"))
        data.append(d)
        
    df = pd.DataFrame(data)
    if not df.empty:
        if "nivel_agrupado" not in df.columns:
            df["nivel_agrupado"] = df["nivel_raw"].apply(agrupar_nivel) if "nivel_raw" in df.columns else "Sin Agrupar"
        if "escuela_estandarizada" not in df.columns:
            df["escuela_estandarizada"] = "Sin Especificar"
        if "modalidad" not in df.columns:
            df["modalidad"] = "Común / Sin Especificar"
    return df

@st.cache_data(ttl=120)
def obtener_usuarios_cached():
    docs = db.collection("Usuarios").stream()
    data = []
    for doc in docs:
        d = doc.to_dict() | {"id_doc": doc.id}
        d.pop("password", None)
        data.append(d)
    df = pd.DataFrame(data)
    
    if not df.empty:
        if "estado_cuenta" not in df.columns:
            df["estado_cuenta"] = "Activo"
        else:
            df["estado_cuenta"] = df["estado_cuenta"].fillna("Activo")
            
        if "rol" not in df.columns:
            df["rol"] = "evaluador"
            
        if "nombre_completo" not in df.columns:
            df["nombre_completo"] = df["email"]
            
        if "cv_url" not in df.columns:
            df["cv_url"] = ""
    return df

@st.cache_data(ttl=60)
def obtener_asistencias_cached():
    asist_docs = db.collection("asistencias").stream()
    df = pd.DataFrame([a.to_dict() for a in asist_docs])
    if not df.empty:
        if "anio_edicion" not in df.columns:
            df["anio_edicion"] = "2026"
        if "docente_dni" not in df.columns:
            df["docente_dni"] = ""
    return df

@st.cache_data(ttl=120)
def obtener_config_edicion(anio_edicion):
    clean_anio = str(anio_edicion).strip()
    doc = db.collection("configuracion_ediciones").document(clean_anio).get()
    if doc.exists:
        data = doc.to_dict()
        return {
            "req_capacitaciones": int(data.get("req_capacitaciones", 2)),
            "req_instancias_feria": int(data.get("req_instancias_feria", 1))
        }
    return {"req_capacitaciones": 2, "req_instancias_feria": 1}

def guardar_config_edicion(anio_edicion, req_caps, req_feria, usuario_email):
    clean_anio = str(anio_edicion).strip()
    db.collection("configuracion_ediciones").document(clean_anio).set({
        "anio_edicion": clean_anio,
        "req_capacitaciones": int(req_caps),
        "req_instancias_feria": int(req_feria),
        "actualizado_por": usuario_email,
        "fecha_actualizacion": firestore.SERVER_TIMESTAMP
    }, merge=True)
    st.cache_data.clear()

def obtener_proyectos_evaluador(email):
    docs = db.collection("proyectos").where("evaluadores_asignados", "array_contains", email).stream()
    proys = []
    for doc in docs:
        d = doc.to_dict() | {"id_doc": doc.id}
        d["evaluadores_asignados"] = normalizar_lista(d.get("evaluadores_asignados"))
        anio = str(d.get("anio_edicion", "2026")).strip()
        d["anio_edicion"] = anio
        if not d.get("codigo_corto"):
            d["codigo_corto"] = generar_codigo_corto(doc.id, anio)
        d["modalidad"] = normalizar_modalidad(d.get("modalidad", ""), d.get("formulario_respuestas_completas"))
        proys.append(d)
    return proys

def extraer_alertas_inscripcion(df_proyectos):
    """
    Escanea todas las respuestas del formulario de inscripción de cada proyecto
    en busca de restricciones alimenticias, alergias, salud, accesibilidad
    u observaciones importantes de estudiantes/docentes.
    """
    kw_col_alimentacion = [
        "aliment", "celiac", "celíac", "tacc", "alerg", "intoleran",
        "dieta", "vianda", "comida", "restricci", "vegano", "vegetariano", "diabetes"
    ]
    kw_col_salud = [
        "salud", "medic", "enfermedad", "discapacidad", "cud", "accesibilidad",
        "movilidad", "acompañante", "acompanante", "cuidado", "condición", "condicion"
    ]
    kw_col_observaciones = [
        "observaci", "aclaraci", "importante", "considerar", "requerimiento",
        "necesidad", "comentario", "detalle adicional"
    ]
    kw_val_alerta = [
        "celiac", "celíac", "sin tacc", "alerg", "alérg", "intoleran", "diabet",
        "hipertens", "asma", "epilep", "vegetari", "vegano", "discapacidad",
        "silla de ruedas", "cud", "medicaci", "medicación", "restricci", "intolerancia",
        "lactosa", "frutos secos", "gluten", "insulina", "hipoacus", "ciego", "baja visión"
    ]
    respuestas_vacias = {
        "", "no", "ninguno", "ninguna", "nada", "sin observaciones",
        "no aplica", "n/a", "-", "--", "sin novedades", "ningún", "ningun", "no posee", "no tiene"
    }

    registros_alertas = []
    if df_proyectos.empty:
        return pd.DataFrame()

    for _, p in df_proyectos.iterrows():
        form_resp = p.get("formulario_respuestas_completas")
        if not isinstance(form_resp, dict):
            continue

        cod_c = p.get("codigo_corto", p.get("id_doc"))
        titulo = p.get("titulo", "Sin Título")
        escuela = p.get("escuela_estandarizada", "N/A")
        nivel = p.get("nivel_agrupado", "N/A")
        modalidad = p.get("modalidad", "N/A")
        docente = p.get("docente_cargo") or p.get("docente_email") or "N/A"
        dni_doc = p.get("docente_dni", "")

        for pregunta, respuesta in form_resp.items():
            preg_str = str(pregunta).strip()
            resp_str = str(respuesta).strip() if pd.notna(respuesta) else ""
            resp_lower = resp_str.lower()
            preg_lower = preg_str.lower()

            if not resp_str or resp_lower in respuestas_vacias:
                continue

            categoria = None
            if any(k in preg_lower for k in kw_col_alimentacion):
                categoria = "🍽️ Alimentación / Alergias"
            elif any(k in preg_lower for k in kw_col_salud):
                categoria = "🏥 Salud / Accesibilidad"
            elif any(k in preg_lower for k in kw_col_observaciones):
                categoria = "📌 Observación Importante"
            elif any(k in resp_lower for k in kw_val_alerta):
                # Detectado por contenido aunque el nombre de la columna sea genérico
                if any(k in resp_lower for k in ["celiac", "celíac", "tacc", "alerg", "alérg", "vegetari", "vegano", "lactosa", "gluten", "frutos secos", "diabet"]):
                    categoria = "🍽️ Alimentación / Alergias"
                else:
                    categoria = "🏥 Salud / Accesibilidad"

            if categoria:
                registros_alertas.append({
                    "Categoría": categoria,
                    "Código": cod_c,
                    "Proyecto": titulo,
                    "Nivel": nivel,
                    "Modalidad": modalidad,
                    "Escuela": escuela,
                    "Docente (DNI)": f"{docente} ({dni_doc})" if dni_doc else docente,
                    "Campo del Formulario": preg_str,
                    "Detalle Declarado": resp_str
                })

    return pd.DataFrame(registros_alertas)

def autorregistro_usuario(email, password, nombre):
    clean_email = email.strip().lower()
    if len(password.strip()) < 6:
        return False, "La contraseña debe tener al menos 6 caracteres."
        
    doc_id = clean_email.replace("@", "_at_").replace(".", "_")
    doc_ref = db.collection("Usuarios").document(doc_id)
    
    if doc_ref.get().exists:
        return False, "El correo electrónico ya se encuentra registrado."
    
    doc_ref.set({
        "email": clean_email,
        "password": hashear_password(password),
        "nombre_completo": nombre.strip(),
        "rol": "evaluador",
        "estado_cuenta": "Pendiente",
        "nivel_especialidad": "Sin Definir",
        "dias_disponibles": [],
        "cv_url": "",
        "comentarios_interanuales": []
    })
    st.cache_data.clear()
    return True, "Solicitud enviada. Un administrador activará su cuenta en breve."

def revalidar_sesion_usuario(doc_id):
    if not doc_id:
        return None
    doc = db.collection("Usuarios").document(doc_id).get()
    if not doc.exists:
        return None
    data = doc.to_dict()
    if data.get("estado_cuenta", "Activo") != "Activo":
        return None
    return data

def aprobar_usuario(doc_id, rol, nivel_especialidad, dias_disponibles):
    if rol not in ["evaluador", "referente", "admin"]:
        raise ValueError("Rol no válido.")
    db.collection("Usuarios").document(doc_id).update({
        "rol": rol,
        "estado_cuenta": "Activo",
        "nivel_especialidad": nivel_especialidad,
        "dias_disponibles": dias_disponibles
    })
    st.cache_data.clear()

def eliminar_usuario_firestore(doc_id):
    db.collection("Usuarios").document(doc_id).delete()
    st.cache_data.clear()

def desasignar_evaluador_de_proyectos(email, anio_edicion):
    docs = (
        db.collection("proyectos")
        .where("evaluadores_asignados", "array_contains", email)
        .where("anio_edicion", "==", str(anio_edicion).strip())
        .stream()
    )
    batch = db.batch()
    cont = 0
    for doc in docs:
        d = doc.to_dict()
        actuales = d.get("evaluadores_asignados", [])
        nuevos = [e for e in actuales if e != email]
        batch.update(doc.reference, {
            "evaluadores_asignados": nuevos,
            "estado_evaluacion": "Asignado" if nuevos else "Pendiente"
        })
        cont += 1
        if cont % 400 == 0:
            batch.commit()
            batch = db.batch()
            
    if cont % 400 != 0:
        batch.commit()
        
    st.cache_data.clear()
    return cont

def actualizar_dias_evaluador(doc_id, nuevos_dias):
    db.collection("Usuarios").document(doc_id).update({
        "dias_disponibles": nuevos_dias
    })
    st.cache_data.clear()

def guardar_cv_evaluador(doc_id, cv_link):
    db.collection("Usuarios").document(doc_id).update({
        "cv_url": cv_link.strip()
    })
    st.cache_data.clear()

def agregar_comentario_evaluador(doc_id, comentario_texto, autor, anio_edicion):
    doc_ref = db.collection("Usuarios").document(doc_id)
    nuevo_item = {
        "fecha": pd.Timestamp.now().strftime("%Y-%m-%d"),
        "anio_edicion": str(anio_edicion).strip(),
        "autor": autor,
        "texto": comentario_texto
    }
    doc_ref.update({"comentarios_interanuales": firestore.ArrayUnion([nuevo_item])})
    st.cache_data.clear()

def guardar_asistencia(proyecto_id, docente_nombre, docente_dni, capacitacion, presente, anio_edicion):
    dni_norm = limpiar_dni(docente_dni)
    etiqueta_docente = f"{docente_nombre.strip()} (DNI: {dni_norm})" if dni_norm else docente_nombre.strip()
    db.collection("asistencias").add({
        "proyecto_id": proyecto_id,
        "docente": etiqueta_docente,
        "docente_nombre": docente_nombre.strip(),
        "docente_dni": dni_norm,
        "capacitacion": capacitacion,
        "presente": presente,
        "anio_edicion": str(anio_edicion).strip(),
        "fecha": firestore.SERVER_TIMESTAMP
    })
    st.cache_data.clear()

def asignar_evaluadores_manual(proyecto_id, lista_evaluadores):
    db.collection("proyectos").document(proyecto_id).update({
        "evaluadores_asignados": lista_evaluadores,
        "estado_evaluacion": "Asignado" if lista_evaluadores else "Pendiente"
    })
    st.cache_data.clear()

def guardar_devolucion_evaluador(proyecto_id, eval_doc_id, eval_email, texto_devolucion):
    doc_ref = db.collection("proyectos").document(proyecto_id)
    doc_snap = doc_ref.get()
    if not doc_snap.exists:
        return
    data = doc_snap.to_dict()
    devs_map = data.get("devoluciones_por_evaluador", {})
    if not isinstance(devs_map, dict):
        devs_map = {}

    devs_map[eval_doc_id] = {
        "email": eval_email,
        "texto": texto_devolucion.strip(),
        "fecha": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
    }

    partes = [
        f"[{v.get('email', k)}]: {v.get('texto', '')}"
        for k, v in devs_map.items()
        if str(v.get("texto", "")).strip()
    ]
    devolucion_consolidada = "\n\n".join(partes)

    doc_ref.update({
        f"devoluciones_por_evaluador.{eval_doc_id}": devs_map[eval_doc_id],
        "devolucion": devolucion_consolidada,
        "estado_evaluacion": "Evaluado" if devolucion_consolidada else "Asignado"
    })
    st.cache_data.clear()

def asignacion_automatica_equilibrada(tamano_grupo, filtro_nivel, filtro_dia, anio_edicion, solo_sin_asignar=True):
    df_p = obtener_proyectos_cached()
    df_u = obtener_usuarios_cached()
    clean_anio = str(anio_edicion).strip()

    if df_p.empty or df_u.empty:
        return 0, "No hay proyectos o evaluadores cargados."

    evaluadores = df_u[(df_u["rol"] == "evaluador") & (df_u["estado_cuenta"] == "Activo")].to_dict('records')
    eval_filtrados = [
        e for e in evaluadores
        if e.get("nivel_especialidad") == filtro_nivel
        and filtro_dia in e.get("dias_disponibles", [])
    ]

    if len(eval_filtrados) < tamano_grupo:
        return 0, f"Insuficientes evaluadores habilitados ({len(eval_filtrados)}) para formar equipos de {tamano_grupo} el día {filtro_dia}."

    df_edicion = df_p[df_p["anio_edicion"] == clean_anio]
    df_target = df_edicion[df_edicion["nivel_agrupado"] == filtro_nivel].copy()

    if solo_sin_asignar:
        df_target = df_target[df_target["evaluadores_asignados"].apply(lambda x: len(normalizar_lista(x)) == 0)]

    proyectos_target = df_target.to_dict('records')
    if not proyectos_target:
        return 0, f"No hay proyectos {'pendientes de asignación' if solo_sin_asignar else 'disponibles'} en {filtro_nivel} ({clean_anio})."

    ids_target = {p["id_doc"] for p in proyectos_target}
    carga_eval = {e["email"]: 0 for e in eval_filtrados}
    pares_usados = {}

    for _, row in df_edicion.iterrows():
        if row["id_doc"] in ids_target:
            continue
        asignados = normalizar_lista(row.get("evaluadores_asignados"))
        for em in asignados:
            if em in carga_eval:
                carga_eval[em] += 1
        for a, b in combinations(sorted(set(asignados)), 2):
            pares_usados[(a, b)] = pares_usados.get((a, b), 0) + 1

    emails_disponibles = [e["email"] for e in eval_filtrados]
    todas_combinaciones = list(combinations(sorted(emails_disponibles), tamano_grupo))

    asig_count = 0
    batch = db.batch()

    for p in proyectos_target:
        mejor_equipo = min(
            todas_combinaciones,
            key=lambda equipo: (
                max(carga_eval[em] for em in equipo),
                sum(carga_eval[em] for em in equipo),
                sum(pares_usados.get((a, b), 0) for a, b in combinations(equipo, 2))
            )
        )

        seleccionados = list(mejor_equipo)
        for em in seleccionados:
            carga_eval[em] += 1
        for a, b in combinations(mejor_equipo, 2):
            pares_usados[(a, b)] = pares_usados.get((a, b), 0) + 1

        doc_ref = db.collection("proyectos").document(p["id_doc"])
        batch.update(doc_ref, {
            "evaluadores_asignados": seleccionados,
            "estado_evaluacion": "Asignado",
            "dia_evaluacion": filtro_dia
        })
        asig_count += 1
        if asig_count % 400 == 0:
            batch.commit()
            batch = db.batch()

    if asig_count % 400 != 0:
        batch.commit()

    st.cache_data.clear()
    min_c = min(carga_eval.values())
    max_c = max(carga_eval.values())
    return asig_count, f"Se asignaron {asig_count} proyectos de {filtro_nivel} ({filtro_dia}). Carga por evaluador: entre {min_c} y {max_c} proyectos."

def preparar_datos_csv(df, anio_edicion):
    clean_anio = str(anio_edicion).strip()
    df_existentes = obtener_proyectos_cached()
    ids_existentes = set(df_existentes["id_doc"].tolist()) if not df_existentes.empty else set()
    
    def col_search(keywords):
        for c in df.columns:
            if any(k in str(c).lower() for k in keywords):
                return c
        return None

    c_titulo = col_search(['título del proyecto', 'titulo'])
    c_escuela = col_search(['nombre completo del establecimiento', 'escuela', 'establecimiento'])
    c_distrito = col_search(['distrito escolar', 'distrito'])
    c_cue = col_search(['cue'])
    c_nivel = col_search(['nivel educativo', 'nivel'])
    c_modalidad = col_search(['modalidad', 'orientación', 'orientacion', 'área temática', 'area tematica'])
    c_docente = col_search(['docente a cargo del proyecto', 'docente', 'nombre'])
    c_dni_docente = col_search(['dni - docente', 'dni docente', 'dni'])
    c_email = col_search(['correo electrónico - docente', 'email', 'correo'])
    c_resumen = col_search(['resumen del proyecto', 'resumen'])
    c_pdf = col_search(['subí el proyecto', 'pdf'])
    c_youtube = col_search(['link de video de youtube', 'youtube'])

    registros = []
    for idx, row in df.iterrows():
        doc_id = f"PROY-{clean_anio}-{idx+1:03d}"
        cod_corto = generar_codigo_corto(doc_id, clean_anio)
        escuela_raw = row.get(c_escuela, "") if c_escuela else ""
        nivel_raw = row.get(c_nivel, "") if c_nivel else ""
        mod_raw = row.get(c_modalidad, "") if c_modalidad else ""
        
        datos_completos_excel = {
            limpiar_clave_firestore(col): ("" if pd.isna(row.get(col)) else str(row.get(col)).strip()) 
            for col in df.columns
        }

        base_data = {
            "codigo_corto": cod_corto,
            "titulo": str(row.get(c_titulo, "")).strip() if c_titulo else "Sin Título",
            "escuela_raw": str(escuela_raw),
            "escuela_estandarizada": normalizar_escuela(escuela_raw),
            "distrito": str(row.get(c_distrito, "")) if c_distrito else "",
            "cue": str(row.get(c_cue, "")) if c_cue else "",
            "nivel_raw": str(nivel_raw),
            "nivel_agrupado": agrupar_nivel(nivel_raw),
            "modalidad": normalizar_modalidad(mod_raw, datos_completos_excel),
            "docente_cargo": str(row.get(c_docente, "")).strip() if c_docente else "",
            "docente_dni": limpiar_dni(row.get(c_dni_docente, "")) if c_dni_docente else "",
            "docente_email": str(row.get(c_email, "")).strip() if c_email else "",
            "resumen": str(row.get(c_resumen, "")) if c_resumen else "",
            "drive_pdf": str(row.get(c_pdf, "")) if c_pdf else "",
            "youtube_url": str(row.get(c_youtube, "")) if c_youtube else "",
            "anio_edicion": clean_anio,
            "formulario_respuestas_completas": datos_completos_excel
        }
        registros.append({
            "doc_id": doc_id,
            "codigo_corto": cod_corto,
            "existe": doc_id in ids_existentes,
            "base_data": base_data
        })
    return registros

def ejecutar_importacion_csv(registros, modo_importacion):
    batch = db.batch()
    operaciones = 0
    nuevos_cnt = 0
    actualizados_cnt = 0

    for reg in registros:
        doc_ref = db.collection("proyectos").document(reg["doc_id"])
        existe = reg["existe"]
        data = reg["base_data"].copy()

        if modo_importacion == "solo_nuevos":
            if existe:
                continue
            data.update({
                "evaluadores_asignados": [],
                "estado_evaluacion": "Pendiente",
                "devolucion": "",
                "devoluciones_por_evaluador": {},
                "dia_evaluacion": ""
            })
            batch.set(doc_ref, data)
            nuevos_cnt += 1
            operaciones += 1

        elif modo_importacion == "actualizar_seguro":
            if existe:
                batch.update(doc_ref, data)
                actualizados_cnt += 1
            else:
                data.update({
                    "evaluadores_asignados": [],
                    "estado_evaluacion": "Pendiente",
                    "devolucion": "",
                    "devoluciones_por_evaluador": {},
                    "dia_evaluacion": ""
                })
                batch.set(doc_ref, data)
                nuevos_cnt += 1
            operaciones += 1

        elif modo_importacion == "sobrescribir_todo":
            data.update({
                "evaluadores_asignados": [],
                "estado_evaluacion": "Pendiente",
                "devolucion": "",
                "devoluciones_por_evaluador": {},
                "dia_evaluacion": ""
            })
            batch.set(doc_ref, data)
            if existe:
                actualizados_cnt += 1
            else:
                nuevos_cnt += 1
            operaciones += 1

        if operaciones > 0 and operaciones % 400 == 0:
            batch.commit()
            batch = db.batch()

    if operaciones % 400 != 0:
        batch.commit()

    st.cache_data.clear()
    return nuevos_cnt, actualizados_cnt

def procesar_match_evaluaciones_forms(df_eval_csv, col_codigo, cols_devolucion, col_evaluador, df_proyectos_edicion):
    mapa_codigo_a_proy = {}
    for _, p in df_proyectos_edicion.iterrows():
        cod = normalizar_codigo_match(p.get("codigo_corto", ""))
        id_full = str(p.get("id_doc", "")).strip().upper()
        if cod:
            mapa_codigo_a_proy[cod] = p.to_dict()
        if id_full:
            mapa_codigo_a_proy[id_full] = p.to_dict()

    agrupado_por_doc = {}
    resultados_preview = []

    for idx, row in df_eval_csv.iterrows():
        cod_raw = row.get(col_codigo, "")
        cod_norm = normalizar_codigo_match(cod_raw)
        eval_autor = str(row.get(col_evaluador, "")).strip() if (col_evaluador and col_evaluador != "(Ninguna)") else "Evaluador Forms"

        textos_campos = []
        for c_dev in cols_devolucion:
            val = row.get(c_dev, "")
            if pd.notna(val) and str(val).strip():
                if len(cols_devolucion) > 1:
                    textos_campos.append(f"**{c_dev}:** {str(val).strip()}")
                else:
                    textos_campos.append(str(val).strip())
        texto_final_fila = "\n".join(textos_campos)

        respuestas_raw = {
            limpiar_clave_firestore(col): ("" if pd.isna(row.get(col)) else str(row.get(col)).strip())
            for col in df_eval_csv.columns
        }

        proy_match = mapa_codigo_a_proy.get(cod_norm)
        if proy_match:
            doc_id = proy_match["id_doc"]
            if doc_id not in agrupado_por_doc:
                agrupado_por_doc[doc_id] = {
                    "doc_id": doc_id,
                    "codigo_corto": proy_match.get("codigo_corto", cod_norm),
                    "titulo": proy_match.get("titulo", ""),
                    "estado_anterior": proy_match.get("estado_evaluacion", "Pendiente"),
                    "entradas": []
                }
            agrupado_por_doc[doc_id]["entradas"].append({
                "autor": eval_autor,
                "texto": texto_final_fila,
                "respuestas_forms": respuestas_raw
            })
            resultados_preview.append({
                "Fila CSV": idx + 1,
                "Código Ingresado": str(cod_raw).strip(),
                "Match": "✅ Encontrado",
                "ID Proyecto": doc_id,
                "Título Proyecto": proy_match.get("titulo", ""),
                "Evaluador": eval_autor,
                "Estado Nuevo": "Evaluado"
            })
        else:
            resultados_preview.append({
                "Fila CSV": idx + 1,
                "Código Ingresado": str(cod_raw).strip(),
                "Match": "❌ No coincide",
                "ID Proyecto": "-",
                "Título Proyecto": "Código no hallado en esta edición",
                "Evaluador": eval_autor,
                "Estado Nuevo": "-"
            })

    return agrupado_por_doc, pd.DataFrame(resultados_preview)

def aplicar_match_evaluaciones_firestore(agrupado_por_doc):
    batch = db.batch()
    ops = 0
    for doc_id, info in agrupado_por_doc.items():
        doc_ref = db.collection("proyectos").document(doc_id)
        partes_dev = []
        respuestas_lista = []
        for ent in info["entradas"]:
            if ent["texto"]:
                partes_dev.append(f"[{ent['autor']}]: {ent['texto']}")
            respuestas_lista.append(ent["respuestas_forms"])

        dev_consolidada = "\n\n".join(partes_dev) if partes_dev else "Evaluación recibida vía Forms."
        batch.update(doc_ref, {
            "devolucion": dev_consolidada,
            "estado_evaluacion": "Evaluado",
            "evaluacion_forms_respuestas": respuestas_lista
        })
        ops += 1
        if ops % 400 == 0:
            batch.commit()
            batch = db.batch()

    if ops % 400 != 0:
        batch.commit()

    st.cache_data.clear()
    return ops

def calcular_acreditacion_docentes_y_proyectos(df_proyectos, df_asist_edicion, req_caps, req_feria):
    asist_validas = df_asist_edicion[df_asist_edicion["presente"] == True].copy() if not df_asist_edicion.empty else pd.DataFrame()

    mapa_proy_meta = {}
    for _, p_row in df_proyectos.iterrows():
        mapa_proy_meta[p_row.get("id_doc")] = {
            "codigo_corto": p_row.get("codigo_corto", ""),
            "titulo": p_row.get("titulo", ""),
            "escuela": p_row.get("escuela_estandarizada", ""),
            "docente_cargo": str(p_row.get("docente_cargo", "")).strip(),
            "docente_dni": limpiar_dni(p_row.get("docente_dni", "")),
            "docente_email": str(p_row.get("docente_email", "")).strip()
        }

    docentes_index = {}
    for p_id, meta in mapa_proy_meta.items():
        dni = meta["docente_dni"]
        nombre = meta["docente_cargo"] or meta["docente_email"] or "Sin Nombre"
        clave = dni if dni else f"NOM_{nombre.lower()}"
        if clave not in docentes_index:
            docentes_index[clave] = {
                "DNI": dni if dni else "No informado",
                "Docente": nombre,
                "Proyectos Asociados": set([meta["codigo_corto"] or p_id]),
                "Escuelas": set([meta["escuela"]]),
                "caps_set": set(),
                "feria_set": set()
            }
        else:
            docentes_index[clave]["Proyectos Asociados"].add(meta["codigo_corto"] or p_id)
            docentes_index[clave]["Escuelas"].add(meta["escuela"])

    if not asist_validas.empty:
        for _, a_row in asist_validas.iterrows():
            p_id = a_row.get("proyecto_id", "")
            meta = mapa_proy_meta.get(p_id, {})
            dni_asist = limpiar_dni(a_row.get("docente_dni", ""))
            if not dni_asist:
                m = re.search(r'DNI:\s*(\d+)', str(a_row.get("docente", "")))
                dni_asist = m.group(1) if m else meta.get("docente_dni", "")

            nombre_asist = str(a_row.get("docente_nombre", "")).strip()
            if not nombre_asist:
                nombre_asist = re.sub(r'\s*-?\s*DNI:.*', '', str(a_row.get("docente", ""))).strip() or meta.get("docente_cargo", "Sin Nombre")

            clave = dni_asist if dni_asist else f"NOM_{nombre_asist.lower()}"
            etiqueta_p = meta.get("codigo_corto") or p_id
            if clave not in docentes_index:
                docentes_index[clave] = {
                    "DNI": dni_asist if dni_asist else "No informado",
                    "Docente": nombre_asist,
                    "Proyectos Asociados": set([etiqueta_p]) if etiqueta_p else set(),
                    "Escuelas": set([meta.get("escuela", "")]) if meta.get("escuela") else set(),
                    "caps_set": set(),
                    "feria_set": set()
                }
            else:
                if etiqueta_p:
                    docentes_index[clave]["Proyectos Asociados"].add(etiqueta_p)
                if meta.get("escuela"):
                    docentes_index[clave]["Escuelas"].add(meta.get("escuela"))

            cap_txt = str(a_row.get("capacitacion", ""))
            if "Capacitación" in cap_txt:
                docentes_index[clave]["caps_set"].add(cap_txt)
            elif "Feria" in cap_txt:
                docentes_index[clave]["feria_set"].add(cap_txt)

    filas_docentes = []
    for info in docentes_index.values():
        c_cnt = len(info["caps_set"])
        f_cnt = len(info["feria_set"])
        acredita = "SÍ" if (c_cnt >= req_caps and f_cnt >= req_feria) else "NO"
        filas_docentes.append({
            "DNI": info["DNI"],
            "Docente": info["Docente"],
            "Escuela(s)": ", ".join(sorted(e for e in info["Escuelas"] if e)),
            "Proyectos": ", ".join(sorted(p for p in info["Proyectos Asociados"] if p)),
            "Capacitaciones": f"{c_cnt}/{req_caps}",
            "Instancias Feria": f"{f_cnt}/{req_feria}",
            "Acredita Puntaje": acredita
        })
    df_cert_docentes = pd.DataFrame(filas_docentes)

    filas_proyectos = []
    for _, p_row in df_proyectos.iterrows():
        p_id = p_row.get("id_doc")
        sub_a = asist_validas[asist_validas["proyecto_id"] == p_id] if not asist_validas.empty else pd.DataFrame()
        caps_asistidas = len(sub_a[sub_a["capacitacion"].str.contains("Capacitación", na=False)]["capacitacion"].unique()) if not sub_a.empty else 0
        feria_asistida = len(sub_a[sub_a["capacitacion"].str.contains("Feria", na=False)]["capacitacion"].unique()) if not sub_a.empty else 0

        otorgar_puntaje = "SÍ" if (caps_asistidas >= req_caps and feria_asistida >= req_feria) else "NO"
        docente_display = str(p_row.get("docente_cargo", "")).strip() or str(p_row.get("docente_email", "")).strip()
        if p_row.get("docente_dni"):
            docente_display += f" (DNI: {p_row.get('docente_dni')})"

        filas_proyectos.append({
            "Código": p_row.get("codigo_corto", p_id),
            "ID Interno": p_id,
            "Título": p_row.get("titulo"),
            "Escuela": p_row.get("escuela_estandarizada"),
            "Docente Titular": docente_display,
            "Capacitaciones": f"{caps_asistidas}/{req_caps}",
            "Instancias Feria": f"{feria_asistida}/{req_feria}",
            "Acredita Puntaje": otorgar_puntaje
        })
    df_cert_proyectos = pd.DataFrame(filas_proyectos)

    return df_cert_docentes, df_cert_proyectos

def renderizar_ficha_proyecto_integrada(p, rol_usuario):
    """
    Renderiza una ficha visual limpia e integrada dentro del diseño,
    adaptada a los permisos de cada rol.
    """
    cod_c = p.get('codigo_corto', p.get('id_doc'))
    est_ev = p.get('estado_evaluacion', 'Pendiente')
    nivel_p = p.get('nivel_agrupado', 'N/A')
    mod_p = p.get('modalidad', 'Común / Sin Especificar')

    clase_est = "badge-est-ok" if est_ev == "Evaluado" else ("badge-est-asig" if est_ev == "Asignado" else "badge-est-pend")

    # Cabecera visual integrada con badges
    st.markdown(
        f"""
        <div>
            <span class="ficha-badge badge-cod">🔑 Código: {cod_c}</span>
            <span class="ficha-badge badge-niv">🎓 {nivel_p}</span>
            <span class="ficha-badge badge-mod">🧭 Modalidad: {mod_p}</span>
            <span class="ficha-badge {clase_est}">● {est_ev}</span>
        </div>
        """,
        unsafe_allow_html=True
    )

    # Organización por pestañas internas limpias
    if rol_usuario == "admin":
        t_sintesis, t_inst, t_form, t_eval = st.tabs([
            "📄 Síntesis y Materiales",
            "🏫 Escuela y Equipo",
            "📋 Datos de Inscripción",
            "💬 Devolución Pedagógica"
        ])
    else:
        # Referente y Evaluador no ven pestaña administrativa interna ni crudos innecesarios
        t_sintesis, t_inst, t_form = st.tabs([
            "📄 Síntesis y Materiales",
            "🏫 Escuela y Docente",
            "📋 Datos de Inscripción"
        ])
        t_eval = None

    with t_sintesis:
        st.markdown("**Resumen del Proyecto:**")
        st.info(p.get('resumen') or "Sin resumen cargado.")

        c_links1, c_links2, c_links3 = st.columns(3)
        with c_links1:
            if p.get('drive_pdf'):
                st.link_button("📄 Abrir Documento PDF", p.get('drive_pdf'), use_container_width=True)
            else:
                st.caption("Sin PDF adjunto")
        with c_links2:
            if p.get('youtube_url'):
                st.link_button("🎬 Ver Video en YouTube", p.get('youtube_url'), use_container_width=True)
            else:
                st.caption("Sin video adjunto")
        with c_links3:
            st.caption(f"ID Interno: `{p.get('id_doc')}`")

    with t_inst:
        col_i1, col_i2 = st.columns(2)
        with col_i1:
            st.markdown(f"**Establecimiento:** {p.get('escuela_estandarizada', 'N/A')}")
            st.markdown(f"**Nivel Original:** {p.get('nivel_raw', nivel_p)}")
            st.markdown(f"**Modalidad:** {mod_p}")
            st.markdown(f"**Distrito Escolar:** {p.get('distrito') or 'N/A'}  |  **CUE:** {p.get('cue') or 'N/A'}")
        with col_i2:
            docente_txt = p.get('docente_cargo') or p.get('docente_email') or 'N/A'
            st.markdown(f"**Docente a Cargo:** {docente_txt}")
            st.markdown(f"**DNI Docente:** {p.get('docente_dni') or 'N/A'}")
            st.markdown(f"**Email Docente:** {p.get('docente_email') or 'N/A'}")
            if rol_usuario in ["admin", "evaluador"]:
                evals = normalizar_lista(p.get('evaluadores_asignados'))
                st.markdown(f"**Evaluadores Asignados:** {', '.join(evals) if evals else '⚠️ Sin Asignar'}")

    with t_form:
        resp_form = p.get('formulario_respuestas_completas')
        if isinstance(resp_form, dict) and resp_form:
            filtro_campo = st.text_input(
                "Filtrar pregunta o dato dentro de esta ficha:",
                key=f"f_resp_{rol_usuario}_{p.get('id_doc')}"
            )
            filas_form = [
                {"Campo / Pregunta": k, "Respuesta": v}
                for k, v in resp_form.items()
                if str(v).strip() and (
                    not filtro_campo or filtro_campo.lower() in str(k).lower() or filtro_campo.lower() in str(v).lower()
                )
            ]
            if filas_form:
                st.dataframe(pd.DataFrame(filas_form), use_container_width=True, hide_index=True, height=260)
            else:
                st.caption("No se encontraron campos con ese filtro.")
        else:
            st.caption("No hay respuestas extendidas registradas para este proyecto.")

    if t_eval is not None:
        with t_eval:
            if p.get('devolucion'):
                st.success(p.get('devolucion'))
            else:
                st.info("Este proyecto aún no tiene devolución pedagógica registrada.")

# ---------------------------------------------------------
# 3. AUTENTICACIÓN Y AUTORREGISTRO
# ---------------------------------------------------------
if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False

if not st.session_state["logged_in"]:
    st.sidebar.title("🔬 Portal Feria de Ciencias")
    modo_acceso = st.sidebar.radio("Acceso", ["Iniciar Sesión", "Registrarse (Nuevo Evaluador)"])
    
    if modo_acceso == "Iniciar Sesión":
        email = st.sidebar.text_input("Correo electrónico")
        password = st.sidebar.text_input("Contraseña", type="password")
        
        if st.sidebar.button("Entrar", type="primary"):
            clean_email = email.strip().lower()
            users = db.collection("Usuarios").where("email", "==", clean_email).limit(1).get()
            if users:
                u_doc = users[0]
                u_data = u_doc.to_dict()
                es_valida, migrar_hash = verificar_password(password, u_data.get("password", ""))
                
                if es_valida:
                    if migrar_hash:
                        db.collection("Usuarios").document(u_doc.id).update({
                            "password": hashear_password(password)
                        })
                        
                    estado = u_data.get("estado_cuenta", "Activo")
                    if estado == "Pendiente":
                        st.sidebar.warning("Su cuenta aún está pendiente de activación por un Administrador.")
                    else:
                        st.session_state["logged_in"] = True
                        st.session_state["user_email"] = u_data["email"]
                        st.session_state["user_role"] = u_data.get("rol", "evaluador")
                        st.session_state["user_doc_id"] = u_doc.id
                        st.rerun()
                else:
                    st.sidebar.error("Credenciales incorrectas")
            else:
                st.sidebar.error("Credenciales incorrectas")
    else:
        st.sidebar.subheader("➕ Solicitud de Registro")
        reg_nombre = st.sidebar.text_input("Nombre y Apellido")
        reg_email = st.sidebar.text_input("Correo electrónico")
        reg_pass = st.sidebar.text_input("Contraseña deseada (mín. 6 caracteres)", type="password")
        
        if st.sidebar.button("Enviar Registro"):
            if reg_email and reg_pass and reg_nombre:
                exito, msg = autorregistro_usuario(reg_email, reg_pass, reg_nombre)
                if exito:
                    st.sidebar.success(msg)
                else:
                    st.sidebar.error(msg)
            else:
                st.sidebar.warning("Complete todos los campos.")
                
    st.info("Por favor, ingrese sus credenciales para acceder al sistema.")
    st.stop()

# ---------------------------------------------------------
# 4. REVALIDACIÓN DE SESIÓN, ROLES, EDICIÓN Y VISTAS
# ---------------------------------------------------------
user_doc_id = st.session_state.get("user_doc_id", "")
usuario_actual_db = revalidar_sesion_usuario(user_doc_id)

if not usuario_actual_db:
    st.session_state["logged_in"] = False
    st.error("Tu sesión expiró o la cuenta fue desactivada. Por favor, volvé a iniciar sesión.")
    st.stop()

rol = usuario_actual_db.get("rol", "evaluador")
user_email = usuario_actual_db.get("email", "")
st.session_state["user_role"] = rol

st.sidebar.write(f"Usuario: **{user_email}**")
st.sidebar.write(f"Rol Actual: **{rol.upper()}**")

st.sidebar.divider()
anio_input_raw = st.sidebar.text_input("🗓️ Escribir Año / Edición", value="2026")
anio_edicion_actual = str(anio_input_raw).strip() if anio_input_raw.strip() else "2026"

if st.sidebar.button("Cerrar Sesión"):
    st.session_state["logged_in"] = False
    st.rerun()

# ---------------------------------------------------------
# 5. VISTAS SEGÚN PERFIL Y ROL (ADMIN / REFERENTE / EVALUADOR)
# ---------------------------------------------------------

# =========================================================
# PERFIL 1: ADMINISTRADOR (ACCESO COMPLETO)
# =========================================================
if rol == "admin":
    st.title(f"📊 Feria de Ciencias ({anio_edicion_actual}) - Panel Administrador")
    df_all_proyectos = obtener_proyectos_cached()
    df_proyectos = df_all_proyectos[df_all_proyectos["anio_edicion"] == anio_edicion_actual] if not df_all_proyectos.empty else pd.DataFrame()
    df_users_all = obtener_usuarios_cached()
    df_alertas_edicion = extraer_alertas_inscripcion(df_proyectos)

    # Tablero de Indicadores Generales (Admin)
    total_proys = len(df_proyectos)
    asignados_proys = len(df_proyectos[df_proyectos["evaluadores_asignados"].apply(lambda x: len(normalizar_lista(x)) > 0)]) if total_proys > 0 else 0
    evaluados_proys = len(df_proyectos[df_proyectos["estado_evaluacion"] == "Evaluado"]) if (total_proys > 0 and "estado_evaluacion" in df_proyectos.columns) else 0
    alertas_cnt = len(df_alertas_edicion)

    pct_asig = round((asignados_proys / total_proys) * 100) if total_proys > 0 else 0
    pct_eval = round((evaluados_proys / total_proys) * 100) if total_proys > 0 else 0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Proyectos ({anio_edicion_actual})", total_proys)
    m2.metric("Con Equipo Asignado", f"{asignados_proys} ({pct_asig}%)")
    m3.metric("Evaluados (Forms / App)", f"{evaluados_proys} ({pct_eval}%)")
    m4.metric("Alertas Estudiantes / Cuidados", alertas_cnt)

    if total_proys > 0:
        with st.expander("📈 Ver avance desglosado por Nivel Educativo y Modalidad"):
            c_des1, c_des2 = st.columns(2)
            with c_des1:
                resumen_niveles = []
                for niv in sorted(df_proyectos["nivel_agrupado"].unique()):
                    sub_n = df_proyectos[df_proyectos["nivel_agrupado"] == niv]
                    asig_n = len(sub_n[sub_n["evaluadores_asignados"].apply(lambda x: len(normalizar_lista(x)) > 0)])
                    eval_n = len(sub_n[sub_n["estado_evaluacion"] == "Evaluado"]) if "estado_evaluacion" in sub_n.columns else 0
                    resumen_niveles.append({
                        "Nivel": niv,
                        "Proyectos": len(sub_n),
                        "Asignados": asig_n,
                        "Evaluados": eval_n
                    })
                st.dataframe(pd.DataFrame(resumen_niveles), use_container_width=True, hide_index=True)
            with c_des2:
                resumen_mods = []
                for mod in sorted(df_proyectos["modalidad"].unique()):
                    sub_m = df_proyectos[df_proyectos["modalidad"] == mod]
                    eval_m = len(sub_m[sub_m["estado_evaluacion"] == "Evaluado"]) if "estado_evaluacion" in sub_m.columns else 0
                    resumen_mods.append({
                        "Modalidad": mod,
                        "Proyectos": len(sub_m),
                        "Evaluados": eval_m
                    })
                st.dataframe(pd.DataFrame(resumen_mods), use_container_width=True, hide_index=True)

    st.divider()

    tabs = st.tabs([
        "📤 Cargar Proyectos / Evaluaciones", 
        "📌 Fichas de Proyectos", 
        "🚨 Alertas y Cuidados (Estudiantes)",
        "🎟️ Asistencia y Certificados", 
        "👥 Asignación y Duplas", 
        "📊 Reportes Personalizados",
        "🏅 Ficha Evaluadores & Historial",
        "👤 Solicitudes & Usuarios"
    ])

    # --- TAB 0: CARGA MASIVA DE PROYECTOS Y MATCH DE EVALUACIONES FORMS ---
    with tabs[0]:
        subtab_proys, subtab_evals = st.tabs([
            "1️⃣ Cargar Proyectos Inscriptos (Forms Inscripción)",
            "2️⃣ Importar Evaluaciones por Código (Forms Evaluadores)"
        ])

        with subtab_proys:
            st.subheader(f"Carga Masiva de Proyectos Inscriptos - Edición {anio_edicion_actual}")
            st.caption(f"Cada proyecto recibirá automáticamente un código corto único (ej: `F{anio_edicion_actual[-2:]}-001`) para identificarlo en los formularios de evaluación.")
            archivo_subido = st.file_uploader("Seleccionar archivo CSV o Excel de Proyectos", type=["csv", "xlsx"], key="up_proyectos")
            if archivo_subido is not None:
                try:
                    df_raw = pd.read_csv(archivo_subido) if archivo_subido.name.endswith('.csv') else pd.read_excel(archivo_subido)
                    registros_prep = preparar_datos_csv(df_raw, anio_edicion_actual)
                    
                    total_filas = len(registros_prep)
                    existentes_cnt = sum(1 for r in registros_prep if r["existe"])
                    nuevos_cnt = total_filas - existentes_cnt

                    st.info(
                        f"📁 **Archivo:** `{archivo_subido.name}` | **Total filas:** {total_filas} "
                        f"(🆕 **{nuevos_cnt}** nuevos | 🔄 **{existentes_cnt}** ya existen en edición {anio_edicion_actual})"
                    )

                    df_preview = pd.DataFrame([
                        {
                            "Código Corto": r["codigo_corto"],
                            "Estado en DB": "🔄 Ya existe" if r["existe"] else "🆕 Nuevo",
                            "Título": r["base_data"]["titulo"],
                            "Nivel": r["base_data"]["nivel_agrupado"],
                            "Modalidad": r["base_data"]["modalidad"],
                            "Escuela": r["base_data"]["escuela_estandarizada"],
                            "Docente": r["base_data"]["docente_cargo"]
                        }
                        for r in registros_prep
                    ])
                    st.dataframe(df_preview.head(15), use_container_width=True, hide_index=True)

                    opciones_modo = {
                        "solo_nuevos": "➕ Agregar solo proyectos nuevos (ignorar los ya existentes)",
                        "actualizar_seguro": "🔄 Actualizar datos básicos de existentes SIN borrar evaluadores ni devoluciones + agregar nuevos",
                        "sobrescribir_todo": "⚠️ Sobrescribir todo desde cero (borra asignaciones y devoluciones previas)"
                    }
                    modo_sel = st.radio(
                        "Seleccionar comportamiento de importación:",
                        options=list(opciones_modo.keys()),
                        format_func=lambda k: opciones_modo[k],
                        index=1 if existentes_cnt > 0 else 0
                    )

                    confirmar_sobrescritura = True
                    if modo_sel == "sobrescribir_todo" and existentes_cnt > 0:
                        confirmar_sobrescritura = st.checkbox(
                            f"Confirmo que deseo reiniciar los {existentes_cnt} proyectos existentes y perder sus evaluaciones previas."
                        )

                    if st.button(f"🚀 Ejecutar Importación de Proyectos ({anio_edicion_actual})", type="primary", disabled=not confirmar_sobrescritura):
                        with st.spinner("Importando proyectos en lotes seguros..."):
                            ins, upd = ejecutar_importacion_csv(registros_prep, modo_sel)
                            st.toast(f"✅ Importación finalizada: {ins} nuevos, {upd} actualizados.", icon="🎉")
                            st.rerun()
                except Exception as e:
                    st.error(f"Error al procesar el archivo: {e}")

        with subtab_evals:
            st.subheader(f"Cruzar Evaluaciones del Forms Externo - Edición {anio_edicion_actual}")
            st.markdown(
                f"Subí el Excel/CSV descargado del Google Forms de evaluadores. El sistema cruzará cada fila usando el **Código del Proyecto** (ej: `F{anio_edicion_actual[-2:]}-001`) y pasará el proyecto a estado **Evaluado**."
            )

            if df_proyectos.empty:
                st.warning(f"Primero debés cargar los proyectos de la edición {anio_edicion_actual} para poder hacer el cruce.")
            else:
                archivo_evals = st.file_uploader("Seleccionar CSV o Excel de Respuestas de Evaluadores", type=["csv", "xlsx"], key="up_evals_forms")
                if archivo_evals is not None:
                    try:
                        df_ev_raw = pd.read_csv(archivo_evals) if archivo_evals.name.endswith('.csv') else pd.read_excel(archivo_evals)
                        st.write(f"📄 **Respuestas leídas:** {len(df_ev_raw)} filas.")
                        columnas_csv = list(df_ev_raw.columns)

                        idx_cod_default = next((i for i, c in enumerate(columnas_csv) if any(k in str(c).lower() for k in ["código", "codigo", "id"])), 0)
                        idx_eval_default = next((i + 1 for i, c in enumerate(columnas_csv) if any(k in str(c).lower() for k in ["evaluador", "correo", "email", "nombre"])), 0)
                        cols_dev_default = [c for c in columnas_csv if any(k in str(c).lower() for k in ["devolución", "devolucion", "observacion", "observación", "retroalimentacion", "comentario"])]
                        if not cols_dev_default and len(columnas_csv) > 1:
                            cols_dev_default = [columnas_csv[-1]]

                        c_map1, c_map2 = st.columns(2)
                        with c_map1:
                            col_codigo_sel = st.selectbox(
                                "Columna con el Código del Proyecto (ej: F26-001):",
                                options=columnas_csv,
                                index=idx_cod_default
                            )
                        with c_map2:
                            col_eval_sel = st.selectbox(
                                "Columna con Nombre o Email del Evaluador (opcional):",
                                options=["(Ninguna)"] + columnas_csv,
                                index=idx_eval_default
                            )

                        cols_dev_sel = st.multiselect(
                            "Columna(s) que conforman la Devolución Pedagógica:",
                            options=columnas_csv,
                            default=cols_dev_default
                        )

                        if col_codigo_sel and cols_dev_sel:
                            agrupado_match, df_prev_match = procesar_match_evaluaciones_forms(
                                df_ev_raw, col_codigo_sel, cols_dev_sel, col_eval_sel, df_proyectos
                            )

                            ok_cnt = len(agrupado_match)
                            sin_match_cnt = len(df_prev_match[df_prev_match["Match"] == "❌ No coincide"])

                            st.info(f"🔍 **Resultado del cruce:** ✅ **{ok_cnt}** proyectos únicos listos para pasar a **Evaluado** | ❌ **{sin_match_cnt}** filas sin coincidencia.")
                            st.dataframe(df_prev_match, use_container_width=True, hide_index=True)

                            if ok_cnt > 0:
                                if st.button(f"✅ Confirmar Match y Marcar {ok_cnt} Proyectos como Evaluados", type="primary"):
                                    with st.spinner("Actualizando estados y devoluciones en Firebase..."):
                                        actualizados = aplicar_match_evaluaciones_firestore(agrupado_match)
                                        st.toast(f"🎉 ¡{actualizados} proyectos actualizados a EVALUADO!", icon="✅")
                                        st.rerun()
                        else:
                            st.warning("Seleccioná la columna de código y al menos una columna de devolución.")
                    except Exception as e:
                        st.error(f"Error al leer el archivo de evaluaciones: {e}")

    # --- TAB 1: FICHAS DE PROYECTOS INTEGRADAS (ADMIN) ---
    with tabs[1]:
        st.subheader(f"Fichas de Proyectos ({anio_edicion_actual})")
        if not df_proyectos.empty:
            col_f1, col_f2, col_f3, col_f4, col_f5 = st.columns([1, 1, 1, 1, 1.2])
            with col_f1:
                niveles_opts = ["TODOS"] + sorted(df_proyectos['nivel_agrupado'].unique().tolist())
                filtro_grupo_nivel = st.selectbox("Nivel Educativo", niveles_opts, key="adm_f_niv")
            with col_f2:
                modalidades_opts = ["TODAS"] + sorted(df_proyectos['modalidad'].unique().tolist())
                filtro_modalidad = st.selectbox("Modalidad", modalidades_opts, key="adm_f_mod")
            with col_f3:
                escuelas_opts = ["TODAS"] + sorted(df_proyectos['escuela_estandarizada'].unique().tolist())
                filtro_escuela = st.selectbox("Escuela", escuelas_opts, key="adm_f_esc")
            with col_f4:
                filtro_estado = st.selectbox("Estado", ["TODOS", "Pendiente", "Asignado", "Evaluado"], key="adm_f_est")
            with col_f5:
                busqueda_txt = st.text_input("Buscar por código o título", key="adm_f_busq")

            df_cards = df_proyectos.copy()
            if filtro_grupo_nivel != "TODOS":
                df_cards = df_cards[df_cards['nivel_agrupado'] == filtro_grupo_nivel]
            if filtro_modalidad != "TODAS":
                df_cards = df_cards[df_cards['modalidad'] == filtro_modalidad]
            if filtro_escuela != "TODAS":
                df_cards = df_cards[df_cards['escuela_estandarizada'] == filtro_escuela]
            if filtro_estado != "TODOS" and "estado_evaluacion" in df_cards.columns:
                df_cards = df_cards[df_cards['estado_evaluacion'] == filtro_estado]
            if busqueda_txt:
                df_cards = df_cards[
                    df_cards['titulo'].astype(str).str.contains(busqueda_txt, case=False, na=False) |
                    df_cards['codigo_corto'].astype(str).str.contains(busqueda_txt, case=False, na=False) |
                    df_cards['id_doc'].astype(str).str.contains(busqueda_txt, case=False, na=False)
                ]

            st.caption(f"Mostrando **{len(df_cards)}** de {len(df_proyectos)} proyectos de la edición {anio_edicion_actual}")

            for idx, p in df_cards.iterrows():
                cod_c = p.get('codigo_corto', p.get('id_doc'))
                est_ev = p.get('estado_evaluacion', 'Pendiente')
                icono_est = "✅" if est_ev == "Evaluado" else ("🟡" if est_ev == "Asignado" else "⚪")
                with st.expander(f"{icono_est} [{cod_c}] {p.get('titulo', 'Sin Título')}  —  {p.get('nivel_agrupado', 'N/A')} | {p.get('modalidad', '')}"):
                    renderizar_ficha_proyecto_integrada(p, rol_usuario="admin")
        else:
            st.info(f"No hay proyectos cargados para la edición {anio_edicion_actual}.")

    # --- TAB 2: CONSOLIDADO DE ALERTAS ALIMENTICIAS / SALUD / OBSERVACIONES (ADMIN) ---
    with tabs[2]:
        st.subheader(f"🚨 Consolidado de Cuidados, Alimentación y Observaciones ({anio_edicion_actual})")
        st.markdown(
            "Detección automática sobre todas las respuestas de inscripción de estudiantes y delegaciones con **restricciones alimenticias (celiaquía, alergias, viandas)**, **condiciones de salud/accesibilidad** u **observaciones importantes**."
        )

        if not df_alertas_edicion.empty:
            c_al1, c_al2, c_al3 = st.columns(3)
            alim_cnt = len(df_alertas_edicion[df_alertas_edicion["Categoría"].str.contains("Alimentación")])
            salud_cnt = len(df_alertas_edicion[df_alertas_edicion["Categoría"].str.contains("Salud")])
            obs_cnt = len(df_alertas_edicion[df_alertas_edicion["Categoría"].str.contains("Observación")])

            c_al1.metric("🍽️ Alimentación / Alergias", alim_cnt)
            c_al2.metric("🏥 Salud / Accesibilidad", salud_cnt)
            c_al3.metric("📌 Otras Observaciones", obs_cnt)

            st.divider()

            col_fa1, col_fa2, col_fa3 = st.columns([1, 1, 1.2])
            with col_fa1:
                cat_opts = ["TODAS"] + sorted(df_alertas_edicion["Categoría"].unique().tolist())
                filtro_cat_al = st.selectbox("Filtrar por Categoría:", cat_opts)
            with col_fa2:
                niv_al_opts = ["TODOS"] + sorted(df_alertas_edicion["Nivel"].unique().tolist())
                filtro_niv_al = st.selectbox("Filtrar por Nivel:", niv_al_opts)
            with col_fa3:
                busq_al = st.text_input("Buscar palabra clave (ej: celíaco, alergia, TACC, escuela):")

            df_al_view = df_alertas_edicion.copy()
            if filtro_cat_al != "TODAS":
                df_al_view = df_al_view[df_al_view["Categoría"] == filtro_cat_al]
            if filtro_niv_al != "TODOS":
                df_al_view = df_al_view[df_al_view["Nivel"] == filtro_niv_al]
            if busq_al:
                mask_al = df_al_view.apply(lambda r: busq_al.lower() in " ".join(r.astype(str)).lower(), axis=1)
                df_al_view = df_al_view[mask_al]

            st.dataframe(df_al_view, use_container_width=True, hide_index=True)

            output_al = io.BytesIO()
            with pd.ExcelWriter(output_al, engine='xlsxwriter') as writer_al:
                df_al_view.to_excel(writer_al, sheet_name='Alertas_Estudiantes', index=False)

            st.download_button(
                label=f"📥 Descargar Consolidado de Alertas y Alimentación ({anio_edicion_actual}).xlsx",
                data=output_al.getvalue(),
                file_name=f"Consolidado_Alertas_Estudiantes_{anio_edicion_actual}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        else:
            st.success(f"No se detectaron alertas alimenticias, de salud ni observaciones especiales en los formularios de la edición {anio_edicion_actual}.")

    # --- TAB 3: ASISTENCIA Y CERTIFICADOS (ADMIN) ---
    with tabs[3]:
        st.subheader(f"Registro de Asistencia y Acreditación de Puntaje ({anio_edicion_actual})")
        config_edicion = obtener_config_edicion(anio_edicion_actual)

        if not df_proyectos.empty:
            st.markdown("##### 🔍 Búsqueda Avanzada de Proyectos / Docentes")
            opciones_busqueda = []
            mapa_proyectos = {}
            
            for idx, p in df_proyectos.iterrows():
                cod_c = str(p.get("codigo_corto", p.get("id_doc", "")))
                p_tit = str(p.get("titulo", "Sin Título"))
                p_doc = str(p.get("docente_cargo", "")) if str(p.get("docente_cargo", "")).strip() else str(p.get("docente_email", ""))
                p_dni = str(p.get("docente_dni", ""))
                
                label = f"{cod_c} | {p_tit[:40]}... | Docente: {p_doc} (DNI: {p_dni})"
                opciones_busqueda.append(label)
                mapa_proyectos[label] = p
                
            seleccion_label = st.selectbox(
                f"Buscar Proyecto ({anio_edicion_actual}) por Código, Nombre o DNI de Docente:",
                options=opciones_busqueda
            )
            proyecto_sel = mapa_proyectos[seleccion_label]
            
            st.divider()
            col_regist, col_cond = st.columns([1, 1.2])
            
            with col_regist:
                st.markdown("##### 🎟️ Registrar Asistencia Puntual")
                doc_nombre_default = str(proyecto_sel.get('docente_cargo') or proyecto_sel.get('docente_email') or "").strip()
                doc_dni_default = limpiar_dni(proyecto_sel.get('docente_dni', ''))
                st.write(f"**Proyecto:** `{proyecto_sel.get('codigo_corto')}` - {proyecto_sel.get('titulo')}")
                st.write(f"**Docente Inscrito:** {doc_nombre_default} (DNI: {doc_dni_default})")
                
                c_doc1, c_doc2 = st.columns([1.4, 1])
                with c_doc1:
                    docente_asistente_nom = st.text_input("Nombre del Docente Asistente", value=doc_nombre_default)
                with c_doc2:
                    docente_asistente_dni = st.text_input("DNI del Docente (sin puntos)", value=doc_dni_default)

                cap_nom = st.selectbox("Instancia de Evaluación / Asistencia", [
                    "Capacitación 1 - General", 
                    "Capacitación 2 - Metodología", 
                    "Feria de Ciencias - Instancia Exposición / Stand 1",
                    "Feria de Ciencias - Instancia Exposición / Stand 2"
                ])
                pres = st.checkbox("Presente", value=True)
                
                if st.button("Guardar Registro de Asistencia", type="primary"):
                    if docente_asistente_nom.strip():
                        guardar_asistencia(
                            proyecto_sel.get('id_doc'),
                            docente_asistente_nom,
                            docente_asistente_dni,
                            cap_nom,
                            pres,
                            anio_edicion_actual
                        )
                        st.toast("✅ Asistencia registrada", icon="💾")
                        st.rerun()
                    else:
                        st.warning("Ingresá el nombre del docente asistente.")

            with col_cond:
                st.markdown(f"##### 📜 Parámetros de Acreditación ({anio_edicion_actual})")
                c_req1, c_req2 = st.columns(2)
                with c_req1:
                    req_capacitaciones = st.number_input(
                        "Capacitaciones obligatorias",
                        min_value=0,
                        max_value=5,
                        value=config_edicion["req_capacitaciones"]
                    )
                with c_req2:
                    req_instancias_feria = st.number_input(
                        "Instancias de Feria requeridas",
                        min_value=0,
                        max_value=5,
                        value=config_edicion["req_instancias_feria"]
                    )
                    
                if st.button(f"💾 Guardar Parámetros para Edición {anio_edicion_actual}"):
                    guardar_config_edicion(anio_edicion_actual, req_capacitaciones, req_instancias_feria, user_email)
                    st.toast(f"✅ Parámetros guardados para {anio_edicion_actual}", icon="⚙️")
                    st.rerun()

                df_asist_all = obtener_asistencias_cached()
                df_asist_edicion = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()
                
                if not df_asist_edicion.empty and "proyecto_id" in df_asist_edicion.columns:
                    st.markdown(f"**Historial del Proyecto `{proyecto_sel.get('codigo_corto')}`:**")
                    asist_proy = df_asist_edicion[df_asist_edicion["proyecto_id"] == proyecto_sel.get('id_doc')]
                    if not asist_proy.empty:
                        cols_hist = [c for c in ["capacitacion", "docente", "presente", "fecha"] if c in asist_proy.columns]
                        st.dataframe(asist_proy[cols_hist], use_container_width=True, hide_index=True)
                    else:
                        st.info("Sin registros de asistencia acumulados para este proyecto.")
            
            st.divider()
            st.markdown("##### 📊 Reporte Global de Acreditación y Certificados de Puntaje")
            
            df_asist_all = obtener_asistencias_cached()
            df_asist_edicion = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()
            
            df_cert_docentes, df_cert_proyectos = calcular_acreditacion_docentes_y_proyectos(
                df_proyectos, df_asist_edicion, req_capacitaciones, req_instancias_feria
            )

            vista_acred = st.radio(
                "Visualizar acreditación:",
                ["👤 Individual por Docente (DNI)", "📌 Consolidado por Proyecto"],
                horizontal=True
            )

            if vista_acred.startswith("👤"):
                st.dataframe(df_cert_docentes, use_container_width=True, hide_index=True)
            else:
                st.dataframe(df_cert_proyectos, use_container_width=True, hide_index=True)

            output_cert = io.BytesIO()
            with pd.ExcelWriter(output_cert, engine='xlsxwriter') as writer_c:
                df_cert_docentes.to_excel(writer_c, sheet_name='Por_Docente_DNI', index=False)
                df_cert_proyectos.to_excel(writer_c, sheet_name='Por_Proyecto', index=False)
                
            st.download_button(
                label=f"📥 Descargar Reporte Oficial de Acreditación (Docentes + Proyectos {anio_edicion_actual}).xlsx",
                data=output_cert.getvalue(),
                file_name=f"Reporte_Certificacion_Puntaje_{anio_edicion_actual}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

    # --- TAB 4: ASIGNACIÓN Y DUPLAS (ADMIN) ---
    with tabs[4]:
        st.subheader(f"Asignación / Desasignación de Evaluadores ({anio_edicion_actual})")
        st.markdown("#### ⚡ Asignación Automática Equilibrada")
        col_a1, col_a2, col_a3, col_a4 = st.columns(4)
        with col_a1:
            modo_grupo = st.radio("Formato", ["Duplas (2)", "Triejas (3)"])
            tamano = 2 if "Duplas" in modo_grupo else 3
        with col_a2:
            auto_nivel = st.selectbox("Nivel", ["INICIAL", "PRIMARIA", "SECUNDARIA / SUPERIOR"])
        with col_a3:
            auto_dia = st.selectbox("Día", ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"])
        with col_a4:
            alcance_asig = st.radio(
                "Proyectos a procesar",
                ["Solo sin asignar", "Reasignar todos del nivel"],
                index=0
            )
            solo_sin = (alcance_asig == "Solo sin asignar")

        confirmar_reasig = True
        if not solo_sin:
            confirmar_reasig = st.checkbox(
                f"⚠️ Confirmo que deseo sobrescribir las asignaciones existentes en {auto_nivel} ({anio_edicion_actual})."
            )

        if st.button("🎯 Generar y Asignar Equilibradamente", type="primary", disabled=not confirmar_reasig):
            cant, msg = asignacion_automatica_equilibrada(tamano, auto_nivel, auto_dia, anio_edicion_actual, solo_sin_asignar=solo_sin)
            if cant > 0:
                st.toast(f"✅ {msg}", icon="🎯")
                st.rerun()
            else:
                st.error(msg)

        st.divider()
        st.markdown("#### 🛠️ Asignación / Desasignación Manual por Proyecto")
        if not df_proyectos.empty:
            col_m1, col_m2 = st.columns(2)
            with col_m1:
                opciones_proy_manual = {f"[{r['codigo_corto']}] {r['titulo'][:50]}": r['id_doc'] for _, r in df_proyectos.iterrows()}
                label_sel_m = st.selectbox("Seleccionar Proyecto", list(opciones_proy_manual.keys()), key="asig_manual")
                proj_id_asig = opciones_proy_manual[label_sel_m]
                p_selected = df_proyectos[df_proyectos['id_doc'] == proj_id_asig].iloc[0]
                st.caption(f"Nivel: **{p_selected.get('nivel_agrupado')}** | Modalidad: **{p_selected.get('modalidad')}** | Escuela: **{p_selected.get('escuela_estandarizada')}**")
            
            with col_m2:
                evaluadores_list = df_users_all[(df_users_all["rol"] == "evaluador") & (df_users_all["estado_cuenta"] == "Activo")]["email"].tolist() if not df_users_all.empty else []
                evals_actuales = normalizar_lista(p_selected.get('evaluadores_asignados'))

                evals_seleccionados = st.multiselect(
                    "Evaluadores Asignados (Borre del cuadro para desasignar):", 
                    options=evaluadores_list, 
                    default=[e for e in evals_actuales if e in evaluadores_list]
                )

            col_b1, col_b2 = st.columns(2)
            with col_b1:
                if st.button("💾 Guardar Cambios de Asignación"):
                    asignar_evaluadores_manual(proj_id_asig, evals_seleccionados)
                    st.toast("✅ Asignación actualizada", icon="💾")
                    st.rerun()
            with col_b2:
                if st.button("❌ Quitar Todos los Evaluadores de este Proyecto"):
                    asignar_evaluadores_manual(proj_id_asig, [])
                    st.toast("🚫 Proyecto desasignado por completo", icon="🧹")
                    st.rerun()

    # --- TAB 5: REPORTES PERSONALIZADOS (ADMIN) ---
    with tabs[5]:
        st.subheader(f"Reportes Excel - Edición {anio_edicion_actual}")
        tipo_reporte = st.selectbox("Tipo de Reporte", [
            "Reporte Consolidado General",
            "Reporte por Nivel Educativo (Inicial / Primaria / Secundaria)",
            "Reporte por Modalidad",
            "Reporte de Asignación de Evaluadores y Duplas",
            "Reporte de Asistencia a Capacitación o Día Específico"
        ])
        
        if not df_proyectos.empty:
            df_rep = df_proyectos.copy()
            output = io.BytesIO()
            listo_descargar = True
            with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
                if tipo_reporte == "Reporte Consolidado General":
                    df_rep.to_excel(writer, sheet_name='Proyectos_General', index=False)
                elif tipo_reporte == "Reporte por Nivel Educativo (Inicial / Primaria / Secundaria)":
                    for n in ["INICIAL", "PRIMARIA", "SECUNDARIA / SUPERIOR"]:
                        sub_df = df_rep[df_rep['nivel_agrupado'] == n]
                        sub_df.to_excel(writer, sheet_name=n.replace(" / ", "_"), index=False)
                elif tipo_reporte == "Reporte por Modalidad":
                    for mod in df_rep['modalidad'].unique():
                        sub_df = df_rep[df_rep['modalidad'] == mod]
                        hoja = re.sub(r'[\\/*?:\[\]]', '_', str(mod))[:31] or "Modalidad"
                        sub_df.to_excel(writer, sheet_name=hoja, index=False)
                elif tipo_reporte == "Reporte de Asignación de Evaluadores y Duplas":
                    cols_eval = ["codigo_corto", "id_doc", "titulo", "nivel_agrupado", "modalidad", "escuela_estandarizada", "evaluadores_asignados", "dia_evaluacion", "estado_evaluacion"]
                    cols_exist = [c for c in cols_eval if c in df_rep.columns]
                    df_rep[cols_exist].to_excel(writer, sheet_name='Asignaciones', index=False)
                elif tipo_reporte == "Reporte de Asistencia a Capacitación o Día Específico":
                    df_asist_all = obtener_asistencias_cached()
                    df_asist = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()
                    if not df_asist.empty:
                        eventos_disponibles = ["TODOS LOS EVENTOS"] + df_asist["capacitacion"].unique().tolist()
                        evento_filtro = st.selectbox("Filtrar por Capacitación o Día de Feria:", eventos_disponibles)
                        
                        if evento_filtro != "TODOS LOS EVENTOS":
                            df_asist = df_asist[df_asist["capacitacion"] == evento_filtro]
                        
                        df_asist.to_excel(writer, sheet_name='Asistencias_Filtradas', index=False)
                    else:
                        listo_descargar = False
                        st.info(f"No hay asistencias registradas para la edición {anio_edicion_actual}.")

            if listo_descargar:
                st.download_button(
                    label=f"📥 Descargar {tipo_reporte} ({anio_edicion_actual}).xlsx",
                    data=output.getvalue(),
                    file_name=f"{tipo_reporte.replace(' ', '_')}_{anio_edicion_actual}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )

    # --- TAB 6: FICHA DE EVALUADORES (ADMIN) ---
    with tabs[6]:
        st.subheader("🏅 Ficha de Desempeño, Días, CV y Desasignaciones")
        if not df_users_all.empty:
            df_evals = df_users_all[df_users_all["rol"] == "evaluador"]
            if not df_evals.empty:
                with st.expander(f"📊 Resumen Global de Carga de Evaluadores ({anio_edicion_actual})", expanded=True):
                    resumen_evals = []
                    for _, ev_row in df_evals.iterrows():
                        em = ev_row["email"]
                        proys_ev = df_proyectos[df_proyectos["evaluadores_asignados"].apply(lambda x: em in x)] if not df_proyectos.empty else pd.DataFrame()
                        tot_ev = len(proys_ev)
                        eval_done = len(proys_ev[proys_ev["estado_evaluacion"] == "Evaluado"]) if (tot_ev > 0 and "estado_evaluacion" in proys_ev.columns) else 0
                        resumen_evals.append({
                            "Evaluador": ev_row.get("nombre_completo", em),
                            "Email": em,
                            "Especialidad": ev_row.get("nivel_especialidad", "N/A"),
                            "Días": ", ".join(ev_row.get("dias_disponibles", [])) if isinstance(ev_row.get("dias_disponibles"), list) else "",
                            "Asignados": tot_ev,
                            "Evaluados": eval_done,
                            "Pendientes": tot_ev - eval_done
                        })
                    st.dataframe(pd.DataFrame(resumen_evals), use_container_width=True, hide_index=True)

                eval_sel_email = st.selectbox("Seleccionar Evaluador para ver Ficha Individual:", df_evals["email"].tolist())
                eval_data = df_evals[df_evals["email"] == eval_sel_email].iloc[0]
                eval_id = eval_data["id_doc"]
                
                st.divider()
                st.markdown(f"### 📋 Legajo de Evaluador: `{eval_data.get('nombre_completo', eval_sel_email)}`")
                
                col_info1, col_info2, col_info3 = st.columns(3)
                with col_info1:
                    st.write(f"**Email:** {eval_sel_email}")
                    st.write(f"**Estado:** `{eval_data.get('estado_cuenta', 'Activo')}`")
                    if eval_data.get('cv_url'):
                        st.markdown(f"📄 [Abrir CV del Evaluador]({eval_data.get('cv_url')})")
                    else:
                        st.info("Sin CV adjunto.")
                with col_info2:
                    st.write(f"**Especialidad:** {eval_data.get('nivel_especialidad', 'N/A')}")
                    dias_actuales = eval_data.get('dias_disponibles', [])
                    if not isinstance(dias_actuales, list):
                        dias_actuales = []
                    st.write(f"**Días Actuales:** {', '.join(dias_actuales)}")
                with col_info3:
                    cant_evals_actual = len(df_proyectos[df_proyectos["evaluadores_asignados"].apply(lambda x: eval_sel_email in x)]) if not df_proyectos.empty else 0
                    st.metric(f"Proyectos Asignados ({anio_edicion_actual})", cant_evals_actual)

                if cant_evals_actual > 0:
                    if st.button(f"🚫 Desasignar a {eval_sel_email} de TODOS los proyectos de {anio_edicion_actual}"):
                        cant_desasig = desasignar_evaluador_de_proyectos(eval_sel_email, anio_edicion_actual)
                        st.toast(f"✅ Se quitó al evaluador de {cant_desasig} proyectos", icon="🧹")
                        st.rerun()

                st.markdown("#### ✏️ Modificar Días Disponibles del Evaluador")
                dias_editados = st.multiselect(
                    "Seleccionar días de disponibilidad:",
                    options=["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"],
                    default=[d for d in dias_actuales if d in ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]],
                    key=f"edit_dias_{eval_id}"
                )
                
                if st.button("Actualizar Días en Ficha", key=f"btn_save_dias_{eval_id}"):
                    actualizar_dias_evaluador(eval_id, dias_editados)
                    st.toast("✅ Días actualizados en legajo", icon="📅")
                    st.rerun()

                st.markdown("#### 📜 Historial Interanual de Proyectos Evaluados")
                proys_evaluador = df_all_proyectos[df_all_proyectos["evaluadores_asignados"].apply(lambda x: eval_sel_email in x)] if not df_all_proyectos.empty else pd.DataFrame()
                if not proys_evaluador.empty:
                    cols_m = [c for c in ["codigo_corto", "anio_edicion", "titulo", "nivel_agrupado", "modalidad", "escuela_estandarizada", "estado_evaluacion"] if c in proys_evaluador.columns]
                    st.dataframe(proys_evaluador[cols_m], use_container_width=True, hide_index=True)
                else:
                    st.info("Sin registros de proyectos evaluados aún.")

                st.divider()
                st.markdown("#### 💬 Bitácora / Comentarios de Desempeño Interanual")
                comentarios = eval_data.get("comentarios_interanuales", [])
                if isinstance(comentarios, list) and comentarios:
                    for c in comentarios:
                        st.write(f"📌 **[{c.get('fecha')}] Edición {c.get('anio_edicion', '2026')} ({c.get('autor')}):** {c.get('texto')}")
                else:
                    st.info("No hay comentarios asentados aún para este evaluador.")
                    
                with st.form(key=f"form_comentario_{eval_id}"):
                    nuevo_comentario = st.text_area(f"Agregar observación sobre el desempeño para la edición {anio_edicion_actual}:")
                    submit_com = st.form_submit_button("Guardar Comentario en Ficha")
                    if submit_com and nuevo_comentario:
                        agregar_comentario_evaluador(eval_id, nuevo_comentario, user_email, anio_edicion_actual)
                        st.toast("✅ Comentario guardado en legajo", icon="📝")
                        st.rerun()

    # --- TAB 7: SOLICITUDES Y USUARIOS (ADMIN) ---
    with tabs[7]:
        st.subheader("👤 Solicitudes de Registro y Control de Usuarios")
        if not df_users_all.empty:
            pendientes = df_users_all[df_users_all["estado_cuenta"] == "Pendiente"]
            st.markdown("##### ⏳ Solicitudes Pendientes de Aprobación")
            if not pendientes.empty:
                for idx, u in pendientes.iterrows():
                    with st.expander(f"👤 Solicitud: {u.get('nombre_completo', 'Sin Nombre')} ({u.get('email')})"):
                        col_p1, col_p2, col_p3 = st.columns(3)
                        with col_p1:
                            rol_aprob = st.selectbox("Asignar Rol", ["evaluador", "referente", "admin"], key=f"r_{u['id_doc']}")
                        with col_p2:
                            nivel_aprob = st.selectbox("Especialidad Nivel", ["INICIAL", "PRIMARIA", "SECUNDARIA / SUPERIOR"], key=f"n_{u['id_doc']}")
                        with col_p3:
                            dias_aprob = st.multiselect("Días Disponibles", ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"], default=["Lunes"], key=f"d_{u['id_doc']}")
                            
                        if st.button("✅ Habilitar y Activar Cuenta", key=f"btn_ap_{u['id_doc']}", type="primary"):
                            aprobar_usuario(u['id_doc'], rol_aprob, nivel_aprob, dias_aprob)
                            st.toast(f"✅ Cuenta activada para {u.get('email')}", icon="🎉")
                            st.rerun()
            else:
                st.success("No hay solicitudes de registro pendientes.")
            
            st.divider()
            st.markdown("##### 📋 Todos los Usuarios Registrados")
            cols_u = [c for c in ["id_doc", "email", "nombre_completo", "rol", "estado_cuenta", "nivel_especialidad"] if c in df_users_all.columns]
            st.dataframe(df_users_all[cols_u], use_container_width=True, hide_index=True)

            st.divider()
            st.markdown("##### 🗑️ Eliminar Cuenta de Usuario")
            usuarios_eliminables = df_users_all[df_users_all["email"] != user_email]["email"].tolist()
            if usuarios_eliminables:
                user_del_email = st.selectbox("Seleccionar cuenta a eliminar:", usuarios_eliminables, key="sel_del_user")
                u_del_data = df_users_all[df_users_all["email"] == user_del_email].iloc[0]
                
                st.warning(f"⚠️ **Atención:** Se eliminará de forma permanente el usuario `{user_del_email}` ({u_del_data.get('nombre_completo')}).")
                
                if st.button(f"🗑️ Confirmar Eliminar Cuenta `{user_del_email}`", type="primary"):
                    eliminar_usuario_firestore(u_del_data["id_doc"])
                    st.toast("✅ Usuario eliminado correctamente", icon="🗑️")
                    st.rerun()


# =========================================================
# PERFIL 2: REFERENTE (SOLO PROYECTOS CON FILTROS Y ASISTENCIA)
# =========================================================
elif rol == "referente":
    st.title(f"📋 Feria de Ciencias ({anio_edicion_actual}) - Portal Referente")
    df_all_proyectos = obtener_proyectos_cached()
    df_proyectos = df_all_proyectos[df_all_proyectos["anio_edicion"] == anio_edicion_actual] if not df_all_proyectos.empty else pd.DataFrame()

    tab_ref_proys, tab_ref_asist = st.tabs([
        "📌 Proyectos Inscriptos",
        "🎟️ Carga de Asistencia"
    ])

    with tab_ref_proys:
        st.subheader(f"Fichas de Proyectos ({anio_edicion_actual})")
        if not df_proyectos.empty:
            col_f1, col_f2, col_f3, col_f4 = st.columns([1, 1, 1, 1.2])
            with col_f1:
                niveles_opts = ["TODOS"] + sorted(df_proyectos['nivel_agrupado'].unique().tolist())
                filtro_grupo_nivel = st.selectbox("Nivel Educativo", niveles_opts, key="ref_f_niv")
            with col_f2:
                modalidades_opts = ["TODAS"] + sorted(df_proyectos['modalidad'].unique().tolist())
                filtro_modalidad = st.selectbox("Modalidad", modalidades_opts, key="ref_f_mod")
            with col_f3:
                escuelas_opts = ["TODAS"] + sorted(df_proyectos['escuela_estandarizada'].unique().tolist())
                filtro_escuela = st.selectbox("Escuela", escuelas_opts, key="ref_f_esc")
            with col_f4:
                busqueda_txt = st.text_input("Buscar por código (ej: F26-001) o título", key="ref_f_busq")

            df_cards = df_proyectos.copy()
            if filtro_grupo_nivel != "TODOS":
                df_cards = df_cards[df_cards['nivel_agrupado'] == filtro_grupo_nivel]
            if filtro_modalidad != "TODAS":
                df_cards = df_cards[df_cards['modalidad'] == filtro_modalidad]
            if filtro_escuela != "TODAS":
                df_cards = df_cards[df_cards['escuela_estandarizada'] == filtro_escuela]
            if busqueda_txt:
                df_cards = df_cards[
                    df_cards['titulo'].astype(str).str.contains(busqueda_txt, case=False, na=False) |
                    df_cards['codigo_corto'].astype(str).str.contains(busqueda_txt, case=False, na=False)
                ]

            st.caption(f"Mostrando **{len(df_cards)}** de {len(df_proyectos)} proyectos de la edición {anio_edicion_actual}")

            for idx, p in df_cards.iterrows():
                cod_c = p.get('codigo_corto', p.get('id_doc'))
                with st.expander(f"🏷️ [{cod_c}] {p.get('titulo', 'Sin Título')}  —  {p.get('nivel_agrupado', 'N/A')} | {p.get('modalidad', '')}"):
                    renderizar_ficha_proyecto_integrada(p, rol_usuario="referente")
        else:
            st.info(f"No hay proyectos cargados para la edición {anio_edicion_actual}.")

    with tab_ref_asist:
        st.subheader(f"Registro de Asistencia ({anio_edicion_actual})")
        if not df_proyectos.empty:
            opciones_busqueda = []
            mapa_proyectos = {}
            for idx, p in df_proyectos.iterrows():
                cod_c = str(p.get("codigo_corto", p.get("id_doc", "")))
                p_tit = str(p.get("titulo", "Sin Título"))
                p_doc = str(p.get("docente_cargo", "")) if str(p.get("docente_cargo", "")).strip() else str(p.get("docente_email", ""))
                p_dni = str(p.get("docente_dni", ""))
                
                label = f"{cod_c} | {p_tit[:40]}... | Docente: {p_doc} (DNI: {p_dni})"
                opciones_busqueda.append(label)
                mapa_proyectos[label] = p
                
            seleccion_label = st.selectbox(
                f"Buscar Proyecto ({anio_edicion_actual}) por Código, Nombre o DNI de Docente:",
                options=opciones_busqueda
            )
            proyecto_sel = mapa_proyectos[seleccion_label]
            
            st.divider()
            col_regist, col_hist = st.columns([1, 1.2])
            
            with col_regist:
                st.markdown("##### 🎟️ Registrar Asistencia")
                doc_nombre_default = str(proyecto_sel.get('docente_cargo') or proyecto_sel.get('docente_email') or "").strip()
                doc_dni_default = limpiar_dni(proyecto_sel.get('docente_dni', ''))
                st.write(f"**Proyecto:** `{proyecto_sel.get('codigo_corto')}` - {proyecto_sel.get('titulo')}")
                st.write(f"**Docente Inscrito:** {doc_nombre_default} (DNI: {doc_dni_default})")
                
                c_doc1, c_doc2 = st.columns([1.4, 1])
                with c_doc1:
                    docente_asistente_nom = st.text_input("Nombre del Docente Asistente", value=doc_nombre_default)
                with c_doc2:
                    docente_asistente_dni = st.text_input("DNI del Docente (sin puntos)", value=doc_dni_default)

                cap_nom = st.selectbox("Instancia de Asistencia", [
                    "Capacitación 1 - General", 
                    "Capacitación 2 - Metodología", 
                    "Feria de Ciencias - Instancia Exposición / Stand 1",
                    "Feria de Ciencias - Instancia Exposición / Stand 2"
                ])
                pres = st.checkbox("Presente", value=True)
                
                if st.button("Guardar Registro de Asistencia", type="primary"):
                    if docente_asistente_nom.strip():
                        guardar_asistencia(
                            proyecto_sel.get('id_doc'),
                            docente_asistente_nom,
                            docente_asistente_dni,
                            cap_nom,
                            pres,
                            anio_edicion_actual
                        )
                        st.toast("✅ Asistencia registrada", icon="💾")
                        st.rerun()
                    else:
                        st.warning("Ingresá el nombre del docente asistente.")

            with col_hist:
                st.markdown(f"##### 📋 Asistencias Registradas (`{proyecto_sel.get('codigo_corto')}`)")
                df_asist_all = obtener_asistencias_cached()
                df_asist_edicion = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()
                
                if not df_asist_edicion.empty and "proyecto_id" in df_asist_edicion.columns:
                    asist_proy = df_asist_edicion[df_asist_edicion["proyecto_id"] == proyecto_sel.get('id_doc')]
                    if not asist_proy.empty:
                        cols_hist = [c for c in ["capacitacion", "docente", "presente", "fecha"] if c in asist_proy.columns]
                        st.dataframe(asist_proy[cols_hist], use_container_width=True, hide_index=True)
                    else:
                        st.info("Sin registros de asistencia acumulados para este proyecto.")
                else:
                    st.info("Sin registros de asistencia en esta edición aún.")
        else:
            st.info(f"No hay proyectos cargados para la edición {anio_edicion_actual}.")


# =========================================================
# PERFIL 3: EVALUADOR
# =========================================================
elif rol == "evaluador":
    st.title(f"📝 Portal de Evaluación Pedagógica ({anio_edicion_actual})")
    
    with st.sidebar.expander("📄 Mi Curriculum Vitae (CV)"):
        cv_link_input = st.text_input("Enlace a CV (Google Drive / Dropbox):", value=usuario_actual_db.get("cv_url", ""))
        if st.button("Guardar Enlace CV"):
            if cv_link_input:
                if cv_link_input.strip().startswith(("http://", "https://")):
                    guardar_cv_evaluador(user_doc_id, cv_link_input)
                    st.toast("✅ Enlace de CV guardado", icon="📄")
                    st.rerun()
                else:
                    st.warning("Ingresá una URL válida (que comience con http:// o https://).")

    proyectos = obtener_proyectos_evaluador(user_email)
    proyectos_anio = [p for p in proyectos if p.get("anio_edicion", "2026") == anio_edicion_actual]
    
    if proyectos_anio:
        st.info(f"Tenés **{len(proyectos_anio)}** proyecto(s) asignado(s) para la edición {anio_edicion_actual}. Usá el **Código del Proyecto** para completar el Formulario de Evaluación.")
        for p in proyectos_anio:
            cod_c = p.get('codigo_corto', p.get('id_doc'))
            est_ev = p.get('estado_evaluacion', 'Asignado')
            icono_ev = "✅" if est_ev == "Evaluado" else "⏳"
            with st.expander(f"{icono_ev} [{cod_c}] {p.get('titulo', 'Sin Título')} ({est_ev})"):
                st.success(f"🔑 **Código del Proyecto para el Formulario de Evaluación:** `{cod_c}`")
                renderizar_ficha_proyecto_integrada(p, rol_usuario="evaluador")
                
                st.divider()
                st.subheader("Devolución Pedagógica Cualitativa (Opcional / Respaldo en App)")

                devs_map = p.get("devoluciones_por_evaluador", {})
                if isinstance(devs_map, dict):
                    otros_aportes = [
                        v for k, v in devs_map.items()
                        if k != user_doc_id and str(v.get("texto", "")).strip()
                    ]
                    if otros_aportes:
                        st.markdown("**Aportes de otros integrantes del equipo evaluador:**")
                        for ap in otros_aportes:
                            st.caption(f"👤 **{ap.get('email')}** ({ap.get('fecha', '')}): {ap.get('texto')}")

                mi_dev_guardada = ""
                if isinstance(devs_map, dict) and user_doc_id in devs_map:
                    mi_dev_guardada = devs_map[user_doc_id].get("texto", "")
                elif p.get("devolucion"):
                    mi_dev_guardada = str(p.get("devolucion", ""))

                devolucion = st.text_area(
                    "Observaciones y retroalimentación pedagógica (si no lo cargaste por el Forms externo):", 
                    value=mi_dev_guardada, 
                    key=f"d_{p['id_doc']}"
                )
                
                if st.button("Guardar Devolución en Portal", key=f"btn_{p['id_doc']}"):
                    guardar_devolucion_evaluador(p['id_doc'], user_doc_id, user_email, devolucion)
                    st.toast("✅ Devolución guardada", icon="💾")
                    st.rerun()
    else:
        st.info(f"No tenés proyectos asignados para la edición {anio_edicion_actual}.")
