import streamlit as st
import pandas as pd
import firebase_admin
from firebase_admin import credentials, firestore
import re
import io
import html
import time
import hashlib
import secrets
from itertools import combinations

st.set_page_config(page_title="Feria Educación, Arte, Ciencia y Tecnología", page_icon="🔬", layout="wide")

# Ocultar barra superior de Streamlit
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
# 1. INICIALIZACIÓN Y UTILIDADES DE SEGURIDAD / LIMPIEZA
# ---------------------------------------------------------
SESSION_TIMEOUT_SECONDS = 3600  # 60 minutos de inactividad
ADMIN_BOOTSTRAP_EMAIL = "educacionferia@gmail.com"
ADMIN_BOOTSTRAP_PASS = "admin2026"

INSTANCIAS_ASISTENCIA_OFICIALES = [
    "Capacitación 1 - General",
    "Capacitación 2 - Metodología",
    "Feria de Ciencias - Instancia Exposición / Stand 1",
    "Feria de Ciencias - Instancia Exposición / Stand 2"
]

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
    val = str(mod_raw).strip() if (pd.notna(mod_raw) and str(mod_raw).strip()) else ""
    if not val and isinstance(formulario_dict, dict):
        for k, v in formulario_dict.items():
            if "modalidad" in str(k).lower() and str(v).strip():
                val = str(v).strip()
                break
    return val if val else "Común / Sin Especificar"

def normalizar_lista(val):
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    elif pd.notna(val) and str(val).strip():
        return [str(val).strip()]
    return []

def limpiar_dni(dni_raw):
    if pd.isna(dni_raw) or not str(dni_raw).strip():
        return ""
    solo_digitos = re.sub(r'\D', '', str(dni_raw))
    return solo_digitos if 7 <= len(solo_digitos) <= 9 else ""

def enmascarar_dni(dni_raw: str) -> str:
    d = limpiar_dni(dni_raw)
    if not d:
        return "No informado"
    return f"••••{d[-4:]}"

def validar_email_formato(email_str: str) -> bool:
    return bool(re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', str(email_str).strip()))

def validar_complejidad_password(password_plano: str) -> tuple[bool, str]:
    p = password_plano.strip()
    if len(p) < 8:
        return False, "La contraseña debe tener al menos 8 caracteres."
    if not re.search(r'[A-Za-z]', p) or not re.search(r'\d', p):
        return False, "La contraseña debe incluir al menos una letra y un número."
    return True, ""

def validar_url_segura(url_raw: str) -> str:
    if pd.isna(url_raw):
        return ""
    u = str(url_raw).strip()
    if u.lower().startswith(("http://", "https://")):
        return u
    return ""

def generar_id_y_codigo_estable(anio_edicion: str, marca_temporal: str, cue: str, titulo: str, dni_docente: str, fallback_idx: int) -> tuple[str, str]:
    clean_anio = str(anio_edicion).strip()
    sufijo_anio = clean_anio[-2:] if len(clean_anio) >= 2 else "26"

    semilla_partes = [
        clean_anio,
        str(marca_temporal).strip(),
        re.sub(r'\s+', ' ', str(cue).strip().upper()),
        re.sub(r'\s+', ' ', str(titulo).strip().upper()),
        limpiar_dni(dni_docente)
    ]
    semilla = "|".join(semilla_partes)
    if semilla.replace("|", "") == clean_anio:
        semilla = f"{clean_anio}|ROW_{fallback_idx}_{secrets.token_hex(3)}"

    digest = hashlib.sha256(semilla.encode("utf-8")).hexdigest()[:10].upper()
    doc_id = f"PROY-{clean_anio}-{digest}"
    codigo_corto = f"F{sufijo_anio}-{digest[:6]}"
    return doc_id, codigo_corto

def deducir_codigo_corto_legacy(doc_id: str, anio_edicion: str) -> str:
    clean_anio = str(anio_edicion).strip()
    sufijo_anio = clean_anio[-2:] if len(clean_anio) >= 2 else "26"
    m = re.search(r'-([A-Z0-9]+)$', str(doc_id).upper())
    suf = m.group(1)[:6] if m else "000000"
    return f"F{sufijo_anio}-{suf}"

def normalizar_codigo_match(codigo_raw: str) -> str:
    if pd.isna(codigo_raw):
        return ""
    s = str(codigo_raw).strip().upper()
    s = re.sub(r'[\s_]+', '-', s)
    m = re.match(r'^(F\d{2})([A-Z0-9]+)$', s)
    if m:
        s = f"{m.group(1)}-{m.group(2)}"
    return s

def normalizar_rol_asistencia(rol_raw: str) -> str:
    if pd.isna(rol_raw) or not str(rol_raw).strip():
        return ""
    s = str(rol_raw).strip().upper()
    if "DOC" in s:
        return "DOCENTE"
    if "EVAL" in s:
        return "EVALUADOR"
    return ""

def normalizar_instancia_asistencia(inst_raw: str) -> str:
    if pd.isna(inst_raw) or not str(inst_raw).strip():
        return ""
    s = str(inst_raw).strip()
    for oficial in INSTANCIAS_ASISTENCIA_OFICIALES:
        if s.lower() == oficial.lower():
            return oficial
    sl = s.lower()
    if "cap" in sl and ("1" in sl or "general" in sl):
        return INSTANCIAS_ASISTENCIA_OFICIALES[0]
    if "cap" in sl and ("2" in sl or "metod" in sl):
        return INSTANCIAS_ASISTENCIA_OFICIALES[1]
    if ("feria" in sl or "stand" in sl or "expos" in sl) and "2" in sl:
        return INSTANCIAS_ASISTENCIA_OFICIALES[3]
    if "feria" in sl or "stand" in sl or "expos" in sl:
        return INSTANCIAS_ASISTENCIA_OFICIALES[2]
    return ""

def limpiar_clave_firestore(texto):
    clean = str(texto).replace("\n", " ").replace("\r", " ")
    clean = re.sub(r'[.~*/\[\]#$]', '_', clean)
    return clean.strip()[:150]

def hashear_password(password_plano: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac('sha256', password_plano.strip().encode('utf-8'), salt.encode('utf-8'), 120_000)
    return f"pbkdf2${salt}${dk.hex()}"

def verificar_password(password_plano: str, password_guardada: str) -> tuple[bool, bool]:
    if not password_guardada:
        return False, False
    if password_guardada.startswith("pbkdf2$"):
        try:
            _, salt, hash_hex = password_guardada.split("$")
            dk = hashlib.pbkdf2_hmac('sha256', password_plano.strip().encode('utf-8'), salt.encode('utf-8'), 120_000)
            return secrets.compare_digest(dk.hex(), hash_hex), False
        except ValueError:
            return False, False
    else:
        valida = (password_plano.strip() == password_guardada.strip())
        return valida, valida

def generar_clave_temporal() -> str:
    return f"Feria{secrets.randbelow(9000) + 1000}{secrets.token_hex(2).upper()}"

def tiene_conflicto_interes(evaluador_dict: dict, proyecto_dict: dict) -> tuple[bool, str]:
    conflictos_raw = normalizar_lista(evaluador_dict.get("conflictos_interes", []))
    if not conflictos_raw:
        return False, ""

    esc_proy = str(proyecto_dict.get("escuela_estandarizada", "")).strip().lower()
    esc_raw_proy = str(proyecto_dict.get("escuela_raw", "")).strip().lower()
    cue_proy = re.sub(r'\D', '', str(proyecto_dict.get("cue", "")))

    for conf in conflictos_raw:
        c_clean = conf.strip().lower()
        if not c_clean:
            continue
        c_digits = re.sub(r'\D', '', c_clean)
        if c_digits and len(c_digits) >= 5 and cue_proy and c_digits == cue_proy:
            return True, f"Coincidencia de CUE ({cue_proy})"
        if len(c_clean) >= 4 and (c_clean in esc_proy or esc_proy in c_clean or c_clean in esc_raw_proy):
            return True, f"Coincidencia de establecimiento ({conf})"

    return False, ""

# ---------------------------------------------------------
# 2. CONSULTAS, ALERTAS, AUDITORÍA Y GESTIÓN EN FIRESTORE
# ---------------------------------------------------------
@st.cache_data(ttl=120)
def obtener_proyectos_cached():
    docs = db.collection("proyectos").stream()
    data = []
    for doc in docs:
        d = doc.to_dict() | {"id_doc": doc.id}
        d["evaluadores_asignados"] = normalizar_lista(d.get("evaluadores_asignados"))
        d["docentes_autorizados_dni"] = normalizar_lista(d.get("docentes_autorizados_dni"))
        anio = str(d.get("anio_edicion", "2026")).strip()
        d["anio_edicion"] = anio
        if not d.get("codigo_corto"):
            d["codigo_corto"] = deducir_codigo_corto_legacy(doc.id, anio)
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
        d["conflictos_interes"] = normalizar_lista(d.get("conflictos_interes"))
        d["dni"] = limpiar_dni(d.get("dni", ""))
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
    rows = []
    for a in asist_docs:
        d = a.to_dict() | {"id_asist": a.id}
        rows.append(d)
    df = pd.DataFrame(rows)
    if not df.empty:
        if "anio_edicion" not in df.columns:
            df["anio_edicion"] = "2026"
        if "docente_dni" not in df.columns:
            df["docente_dni"] = ""
        if "rol_asistente" not in df.columns:
            df["rol_asistente"] = "DOCENTE"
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

def registrar_bitacora_admin(accion: str, detalle: str, usuario_email: str, anio_edicion: str):
    try:
        db.collection("bitacora_auditoria").add({
            "accion": accion,
            "detalle": detalle,
            "usuario": usuario_email,
            "anio_edicion": str(anio_edicion).strip(),
            "fecha": firestore.SERVER_TIMESTAMP
        })
    except Exception:
        pass

def guardar_config_edicion(anio_edicion, req_caps, req_feria, usuario_email):
    clean_anio = str(anio_edicion).strip()
    db.collection("configuracion_ediciones").document(clean_anio).set({
        "anio_edicion": clean_anio,
        "req_capacitaciones": int(req_caps),
        "req_instancias_feria": int(req_feria),
        "actualizado_por": usuario_email,
        "fecha_actualizacion": firestore.SERVER_TIMESTAMP
    }, merge=True)
    registrar_bitacora_admin("Configuración Acreditación", f"Caps={req_caps}, Feria={req_feria}", usuario_email, clean_anio)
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
            d["codigo_corto"] = deducir_codigo_corto_legacy(doc.id, anio)
        d["modalidad"] = normalizar_modalidad(d.get("modalidad", ""), d.get("formulario_respuestas_completas"))
        proys.append(d)
    return proys

def extraer_alertas_inscripcion(df_proyectos):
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

def autorregistro_usuario(email, password, nombre, dni="", escuela_origen=""):
    clean_email = email.strip().lower()
    if not validar_email_formato(clean_email):
        return False, "Ingresá un correo electrónico con formato válido."
    dni_limpio = limpiar_dni(dni)
    if not dni_limpio:
        return False, "Ingresá un DNI numérico válido (7 a 9 dígitos) para poder acreditar asistencias."
    ok_pw, msg_pw = validar_complejidad_password(password)
    if not ok_pw:
        return False, msg_pw
        
    doc_id = clean_email.replace("@", "_at_").replace(".", "_")
    doc_ref = db.collection("Usuarios").document(doc_id)
    
    if doc_ref.get().exists:
        return False, "El correo electrónico ya se encuentra registrado."
    
    conflictos_init = [escuela_origen.strip()] if escuela_origen.strip() else []
    doc_ref.set({
        "email": clean_email,
        "password": hashear_password(password),
        "debe_cambiar_password": False,
        "nombre_completo": nombre.strip(),
        "dni": dni_limpio,
        "rol": "evaluador",
        "estado_cuenta": "Pendiente",
        "nivel_especialidad": "Sin Definir",
        "dias_disponibles": [],
        "conflictos_interes": conflictos_init,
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
    if data.get("estado_cuenta") != "Activo":
        return None
    return data

def aprobar_usuario(doc_id, rol, nivel_especialidad, dias_disponibles, admin_email):
    if rol not in ["evaluador", "referente", "admin"]:
        raise ValueError("Rol no válido.")
    db.collection("Usuarios").document(doc_id).update({
        "rol": rol,
        "estado_cuenta": "Activo",
        "nivel_especialidad": nivel_especialidad,
        "dias_disponibles": dias_disponibles
    })
    registrar_bitacora_admin("Aprobación Usuario", f"{doc_id} -> rol={rol}", admin_email, "-")
    st.cache_data.clear()

def blanquear_password_usuario(doc_id, admin_email):
    clave_temp = generar_clave_temporal()
    db.collection("Usuarios").document(doc_id).update({
        "password": hashear_password(clave_temp),
        "debe_cambiar_password": True
    })
    registrar_bitacora_admin("Blanqueo Contraseña", f"Usuario {doc_id}", admin_email, "-")
    st.cache_data.clear()
    return clave_temp

def actualizar_password_propia(doc_id, nueva_password):
    ok_pw, msg_pw = validar_complejidad_password(nueva_password)
    if not ok_pw:
        return False, msg_pw
    db.collection("Usuarios").document(doc_id).update({
        "password": hashear_password(nueva_password),
        "debe_cambiar_password": False
    })
    st.cache_data.clear()
    return True, "Contraseña actualizada correctamente."

def eliminar_usuario_firestore(doc_id, email_usuario, admin_email):
    docs = db.collection("proyectos").where("evaluadores_asignados", "array_contains", email_usuario).stream()
    batch = db.batch()
    ops = 0
    for doc in docs:
        d = doc.to_dict()
        nuevos = [e for e in normalizar_lista(d.get("evaluadores_asignados")) if e != email_usuario]
        nuevo_est = "Evaluado" if d.get("estado_evaluacion") == "Evaluado" else ("Asignado" if nuevos else "Pendiente")
        batch.update(doc.reference, {
            "evaluadores_asignados": nuevos,
            "estado_evaluacion": nuevo_est
        })
        ops += 1
        if ops % 400 == 0:
            batch.commit()
            batch = db.batch()
    if ops % 400 != 0:
        batch.commit()

    db.collection("Usuarios").document(doc_id).delete()
    registrar_bitacora_admin("Eliminación Usuario", f"{email_usuario} (desasignado de {ops} proyectos)", admin_email, "-")
    st.cache_data.clear()
    return ops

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
        nuevo_est = "Evaluado" if d.get("estado_evaluacion") == "Evaluado" else ("Asignado" if nuevos else "Pendiente")
        batch.update(doc.reference, {
            "evaluadores_asignados": nuevos,
            "estado_evaluacion": nuevo_est
        })
        cont += 1
        if cont % 400 == 0:
            batch.commit()
            batch = db.batch()
            
    if cont % 400 != 0:
        batch.commit()
        
    st.cache_data.clear()
    return cont

def actualizar_legajo_evaluador(doc_id, nuevos_dias, conflictos_lista, dni_eval=""):
    payload = {
        "dias_disponibles": nuevos_dias,
        "conflictos_interes": [c.strip() for c in conflictos_lista if c.strip()]
    }
    if dni_eval.strip():
        dni_ok = limpiar_dni(dni_eval)
        if not dni_ok:
            return False, "El DNI debe tener entre 7 y 9 dígitos numéricos."
        payload["dni"] = dni_ok
    db.collection("Usuarios").document(doc_id).update(payload)
    st.cache_data.clear()
    return True, "Legajo actualizado correctamente."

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

def autorizar_docente_en_proyecto(proyecto_id, nuevo_dni, admin_email, anio_edicion):
    dni_norm = limpiar_dni(nuevo_dni)
    if not dni_norm:
        return False, "Ingresá un DNI numérico válido (7 a 9 dígitos)."
    db.collection("proyectos").document(proyecto_id).update({
        "docentes_autorizados_dni": firestore.ArrayUnion([dni_norm])
    })
    registrar_bitacora_admin("Co-Docente Autorizado", f"{proyecto_id} -> DNI {dni_norm}", admin_email, anio_edicion)
    st.cache_data.clear()
    return True, f"DNI {dni_norm} habilitado para acreditar puntaje en este proyecto."

def guardar_asistencia(proyecto_dict, docente_nombre, docente_dni, capacitacion, presente, anio_edicion, registrado_por, rol_asistente="DOCENTE"):
    dni_norm = limpiar_dni(docente_dni)
    if not dni_norm:
        return False, "El DNI debe ser numérico y válido (7 a 9 dígitos)."

    proyecto_id = proyecto_dict.get("id_doc", "") if isinstance(proyecto_dict, dict) else ""
    if rol_asistente == "DOCENTE" and isinstance(proyecto_dict, dict):
        dni_titular = limpiar_dni(proyecto_dict.get("docente_dni", ""))
        dnis_autorizados = set(normalizar_lista(proyecto_dict.get("docentes_autorizados_dni")))
        if dni_titular:
            dnis_autorizados.add(dni_titular)

        if dnis_autorizados and dni_norm not in dnis_autorizados:
            return False, f"El DNI {dni_norm} no figura como docente titular ni co-docente autorizado de este proyecto. Un administrador debe autorizarlo primero si corresponde."

    clean_anio = str(anio_edicion).strip()
    existentes = (
        db.collection("asistencias")
        .where("anio_edicion", "==", clean_anio)
        .where("rol_asistente", "==", rol_asistente)
        .where("docente_dni", "==", dni_norm)
        .where("capacitacion", "==", capacitacion)
        .limit(1)
        .get()
    )
    if existentes:
        return False, f"Ya existe una asistencia registrada para el DNI {dni_norm} ({rol_asistente}) en '{capacitacion}'."

    etiqueta = f"{docente_nombre.strip()} (DNI: {dni_norm})"
    db.collection("asistencias").add({
        "proyecto_id": proyecto_id,
        "rol_asistente": rol_asistente,
        "docente": etiqueta,
        "docente_nombre": docente_nombre.strip(),
        "docente_dni": dni_norm,
        "capacitacion": capacitacion,
        "presente": bool(presente),
        "anio_edicion": clean_anio,
        "registrado_por": registrado_por,
        "fecha": firestore.SERVER_TIMESTAMP
    })
    st.cache_data.clear()
    return True, "Asistencia registrada correctamente."

def preparar_asistencia_masiva_csv(df_asist_csv, df_proyectos_edicion, df_usuarios_all, df_asist_existentes, anio_edicion):
    def col_search(keywords):
        for c in df_asist_csv.columns:
            if any(k in str(c).lower() for k in keywords):
                return c
        return None

    c_rol = col_search(["rol"])
    c_nom = col_search(["nombre", "apellido"])
    c_dni = col_search(["dni", "documento"])
    c_inst = col_search(["instancia", "capacitacion", "capacitación", "evento"])

    faltantes = []
    if not c_rol:
        faltantes.append("ROL")
    if not c_nom:
        faltantes.append("NOMBRE APELLIDO")
    if not c_dni:
        faltantes.append("DNI")
    if not c_inst:
        faltantes.append("INSTANCIA")
    if faltantes:
        return False, faltantes, [], pd.DataFrame()

    mapa_dni_proyectos = {}
    if not df_proyectos_edicion.empty:
        for _, p in df_proyectos_edicion.iterrows():
            p_dict = p.to_dict()
            dnis_p = set(normalizar_lista(p_dict.get("docentes_autorizados_dni")))
            dni_tit = limpiar_dni(p_dict.get("docente_dni", ""))
            if dni_tit:
                dnis_p.add(dni_tit)
            for d in dnis_p:
                mapa_dni_proyectos.setdefault(d, []).append(p_dict)

    mapa_dni_evaluadores = {}
    if not df_usuarios_all.empty and "dni" in df_usuarios_all.columns:
        df_ev_act = df_usuarios_all[df_usuarios_all["rol"] == "evaluador"]
        for _, u in df_ev_act.iterrows():
            d_u = limpiar_dni(u.get("dni", ""))
            if d_u:
                mapa_dni_evaluadores[d_u] = u.to_dict()

    claves_existentes_db = set()
    if not df_asist_existentes.empty:
        for _, r_ex in df_asist_existentes.iterrows():
            claves_existentes_db.add((
                str(r_ex.get("rol_asistente", "DOCENTE")).strip().upper(),
                limpiar_dni(r_ex.get("docente_dni", "")),
                str(r_ex.get("capacitacion", "")).strip()
            ))

    claves_vistas_archivo = set()
    registros_validos = []
    filas_preview = []

    for idx, row in df_asist_csv.iterrows():
        rol_norm = normalizar_rol_asistencia(row.get(c_rol, ""))
        nom_raw = str(row.get(c_nom, "")).strip() if pd.notna(row.get(c_nom)) else ""
        dni_norm = limpiar_dni(row.get(c_dni, ""))
        inst_oficial = normalizar_instancia_asistencia(row.get(c_inst, ""))

        motivo_error = ""
        proyecto_id_vinculado = ""
        detalle_destino = ""

        if not rol_norm:
            motivo_error = f"ROL inválido: '{row.get(c_rol, '')}' (debe ser DOCENTE o EVALUADOR)"
        elif not dni_norm:
            motivo_error = f"DNI inválido: '{row.get(c_dni, '')}' (7 a 9 dígitos)"
        elif not inst_oficial:
            motivo_error = f"INSTANCIA no reconocida: '{row.get(c_inst, '')}'"
        else:
            clave_unica = (rol_norm, dni_norm, inst_oficial)
            if clave_unica in claves_existentes_db:
                motivo_error = "Asistencia ya registrada previamente en el sistema"
            elif clave_unica in claves_vistas_archivo:
                motivo_error = "Fila duplicada dentro del mismo archivo"
            elif rol_norm == "DOCENTE":
                proys_doc = mapa_dni_proyectos.get(dni_norm, [])
                if not proys_doc:
                    motivo_error = f"DNI {dni_norm} no figura como docente inscripto/autorizado en ningún proyecto de {anio_edicion}"
                else:
                    proyecto_id_vinculado = proys_doc[0]["id_doc"]
                    cods = ", ".join(p.get("codigo_corto", p["id_doc"]) for p in proys_doc)
                    detalle_destino = f"Proyecto(s): {cods}"
                    claves_vistas_archivo.add(clave_unica)
            elif rol_norm == "EVALUADOR":
                ev_obj = mapa_dni_evaluadores.get(dni_norm)
                if not ev_obj:
                    motivo_error = f"DNI {dni_norm} no coincide con ningún evaluador registrado (verificá su DNI en Ficha Evaluadores)"
                else:
                    proyecto_id_vinculado = f"EVAL-{ev_obj.get('id_doc', dni_norm)}"
                    detalle_destino = f"Evaluador: {ev_obj.get('email', '')}"
                    claves_vistas_archivo.add(clave_unica)

        if motivo_error:
            filas_preview.append({
                "Fila": idx + 1,
                "Estado": "⚠️ Omitido",
                "ROL": rol_norm or str(row.get(c_rol, "")),
                "NOMBRE APELLIDO": nom_raw or "-",
                "DNI": dni_norm or str(row.get(c_dni, "")),
                "INSTANCIA": inst_oficial or str(row.get(c_inst, "")),
                "Vinculación / Motivo": motivo_error
            })
        else:
            nombre_final = nom_raw or f"{rol_norm.title()} DNI {dni_norm}"
            registros_validos.append({
                "proyecto_id": proyecto_id_vinculado,
                "rol_asistente": rol_norm,
                "docente": f"{nombre_final} (DNI: {dni_norm})",
                "docente_nombre": nombre_final,
                "docente_dni": dni_norm,
                "capacitacion": inst_oficial,
                "presente": True,
                "anio_edicion": str(anio_edicion).strip()
            })
            filas_preview.append({
                "Fila": idx + 1,
                "Estado": "✅ Válido",
                "ROL": rol_norm,
                "NOMBRE APELLIDO": nombre_final,
                "DNI": dni_norm,
                "INSTANCIA": inst_oficial,
                "Vinculación / Motivo": detalle_destino
            })

    return True, [], registros_validos, pd.DataFrame(filas_preview)

def ejecutar_importacion_asistencia_masiva(registros_validos, usuario_email, anio_edicion):
    batch = db.batch()
    ops = 0
    for reg in registros_validos:
        doc_ref = db.collection("asistencias").document()
        payload = reg.copy()
        payload["registrado_por"] = f"{usuario_email} (Backup CSV)"
        payload["fecha"] = firestore.SERVER_TIMESTAMP
        batch.set(doc_ref, payload)
        ops += 1
        if ops % 400 == 0:
            batch.commit()
            batch = db.batch()

    if ops % 400 != 0:
        batch.commit()

    registrar_bitacora_admin("Importación Backup Asistencia", f"{ops} registros cargados por CSV/Excel", usuario_email, anio_edicion)
    st.cache_data.clear()
    return ops

def generar_plantilla_backup_asistencia() -> bytes:
    df_modelo = pd.DataFrame([
        {
            "ROL": "DOCENTE",
            "NOMBRE APELLIDO": "María Gómez",
            "DNI": "30123456",
            "INSTANCIA": INSTANCIAS_ASISTENCIA_OFICIALES[0]
        },
        {
            "ROL": "EVALUADOR",
            "NOMBRE APELLIDO": "Carlos Ruiz",
            "DNI": "27987654",
            "INSTANCIA": INSTANCIAS_ASISTENCIA_OFICIALES[2]
        }
    ])
    roles_validos = ["DOCENTE", "EVALUADOR"]
    max_len = max(len(roles_validos), len(INSTANCIAS_ASISTENCIA_OFICIALES))

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter") as writer:
        df_modelo.to_excel(writer, sheet_name="Backup_Asistencia", index=False)
        pd.DataFrame({
            "Roles_Validos": roles_validos + [""] * (max_len - len(roles_validos)),
            "Instancias_Validas": INSTANCIAS_ASISTENCIA_OFICIALES + [""] * (max_len - len(INSTANCIAS_ASISTENCIA_OFICIALES))
        }).to_excel(writer, sheet_name="Valores_Permitidos", index=False)
    return buf.getvalue()

def actualizar_registro_asistencia(id_asist, nuevo_estado_presente, usuario_email, anio_edicion):
    db.collection("asistencias").document(id_asist).update({
        "presente": bool(nuevo_estado_presente),
        "modificado_por": usuario_email,
        "fecha_modificacion": firestore.SERVER_TIMESTAMP
    })
    registrar_bitacora_admin("Edición Asistencia", f"ID={id_asist} -> presente={nuevo_estado_presente}", usuario_email, anio_edicion)
    st.cache_data.clear()

def eliminar_registro_asistencia(id_asist, usuario_email, anio_edicion):
    db.collection("asistencias").document(id_asist).delete()
    registrar_bitacora_admin("Eliminación Asistencia", f"ID={id_asist}", usuario_email, anio_edicion)
    st.cache_data.clear()

def asignar_evaluadores_manual(proyecto_id, lista_evaluadores, admin_email, anio_edicion):
    doc_ref = db.collection("proyectos").document(proyecto_id)
    snap = doc_ref.get()
    estado_actual = snap.to_dict().get("estado_evaluacion", "Pendiente") if snap.exists else "Pendiente"
    nuevo_estado = "Evaluado" if estado_actual == "Evaluado" else ("Asignado" if lista_evaluadores else "Pendiente")
    doc_ref.update({
        "evaluadores_asignados": lista_evaluadores,
        "estado_evaluacion": nuevo_estado
    })
    registrar_bitacora_admin("Asignación Manual", f"{proyecto_id} -> {lista_evaluadores}", admin_email, anio_edicion)
    st.cache_data.clear()

def _reconstruir_devolucion_consolidada(devs_map: dict) -> str:
    partes = []
    for k in sorted(devs_map.keys()):
        v = devs_map[k]
        if isinstance(v, dict) and str(v.get("texto", "")).strip():
            autor = v.get("email") or v.get("autor") or k
            partes.append(f"[{autor}]: {str(v.get('texto')).strip()}")
    return "\n\n".join(partes)

@firestore.transactional
def _transaccion_devolucion(transaction, doc_ref, clave_eval, entrada_eval):
    snapshot = doc_ref.get(transaction=transaction)
    if not snapshot.exists:
        return
    data = snapshot.to_dict()
    devs_map = data.get("devoluciones_por_evaluador", {})
    if not isinstance(devs_map, dict):
        devs_map = {}

    devs_map[clave_eval] = entrada_eval
    devolucion_consolidada = _reconstruir_devolucion_consolidada(devs_map)

    tiene_evaluacion = bool(devolucion_consolidada.strip()) or bool(data.get("evaluacion_forms_respuestas"))
    nuevo_estado = "Evaluado" if tiene_evaluacion else ("Asignado" if normalizar_lista(data.get("evaluadores_asignados")) else "Pendiente")

    transaction.update(doc_ref, {
        f"devoluciones_por_evaluador.{clave_eval}": entrada_eval,
        "devolucion": devolucion_consolidada,
        "estado_evaluacion": nuevo_estado
    })

def guardar_devolucion_evaluador(proyecto_id, eval_doc_id, eval_email, texto_devolucion):
    doc_ref = db.collection("proyectos").document(proyecto_id)
    clave_limpia = limpiar_clave_firestore(eval_doc_id)
    entrada = {
        "email": eval_email,
        "origen": "Portal",
        "texto": texto_devolucion.strip(),
        "fecha": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
    }
    transaction = db.transaction()
    _transaccion_devolucion(transaction, doc_ref, clave_limpia, entrada)
    st.cache_data.clear()

def asignacion_automatica_equilibrada(tamano_grupo, filtro_nivel, filtro_dia, anio_edicion, solo_sin_asignar=True, admin_email=""):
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
    mapa_eval_obj = {e["email"]: e for e in eval_filtrados}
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

    emails_disponibles = sorted(mapa_eval_obj.keys())
    todas_combinaciones = list(combinations(emails_disponibles, tamano_grupo))

    proyectos_ordenados = sorted(
        proyectos_target,
        key=lambda p: sum(1 for em in emails_disponibles if tiene_conflicto_interes(mapa_eval_obj[em], p)[0]),
        reverse=True
    )

    asignaciones_plan = []
    sin_equipo_valido = []

    for p in proyectos_ordenados:
        combinaciones_validas = [
            eq for eq in todas_combinaciones
            if not any(tiene_conflicto_interes(mapa_eval_obj[em], p)[0] for em in eq)
        ]
        if not combinaciones_validas:
            sin_equipo_valido.append(p.get("codigo_corto", p["id_doc"]))
            continue

        mejor_equipo = min(
            combinaciones_validas,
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

        asignaciones_plan.append((p, seleccionados))

    if not asignaciones_plan:
        return 0, "No se pudieron formar equipos sin conflictos de interés para los proyectos seleccionados."

    for _ in range(30):
        em_max = max(carga_eval, key=carga_eval.get)
        em_min = min(carga_eval, key=carga_eval.get)
        if carga_eval[em_max] - carga_eval[em_min] <= 1:
            break
        intercambiado = False
        for idx_plan, (p_item, eq_actual) in enumerate(asignaciones_plan):
            if em_max in eq_actual and em_min not in eq_actual:
                if not tiene_conflicto_interes(mapa_eval_obj[em_min], p_item)[0]:
                    nuevo_eq = [em_min if x == em_max else x for x in eq_actual]
                    asignaciones_plan[idx_plan] = (p_item, nuevo_eq)
                    carga_eval[em_max] -= 1
                    carga_eval[em_min] += 1
                    intercambiado = True
                    break
        if not intercambiado:
            break

    batch = db.batch()
    asig_count = 0
    for p, seleccionados in asignaciones_plan:
        doc_ref = db.collection("proyectos").document(p["id_doc"])
        nuevo_est = "Evaluado" if p.get("estado_evaluacion") == "Evaluado" else "Asignado"
        batch.update(doc_ref, {
            "evaluadores_asignados": seleccionados,
            "estado_evaluacion": nuevo_est,
            "dia_evaluacion": filtro_dia
        })
        asig_count += 1
        if asig_count % 400 == 0:
            batch.commit()
            batch = db.batch()

    if asig_count % 400 != 0:
        batch.commit()

    registrar_bitacora_admin("Asignación Automática", f"{asig_count} proyectos ({filtro_nivel} - {filtro_dia})", admin_email, clean_anio)
    st.cache_data.clear()
    min_c = min(carga_eval.values())
    max_c = max(carga_eval.values())
    aviso_conf = f" (⚠️ {len(sin_equipo_valido)} omitidos por conflicto de interés)" if sin_equipo_valido else ""
    return asig_count, f"Se asignaron {asig_count} proyectos de {filtro_nivel} ({filtro_dia}). Carga por evaluador: entre {min_c} y {max_c} proyectos.{aviso_conf}"

def validar_columnas_importacion_proyectos(df: pd.DataFrame) -> tuple[bool, list[str], dict]:
    def col_search(keywords):
        for c in df.columns:
            if any(k in str(c).lower() for k in keywords):
                return c
        return None

    mapeo = {
        "timestamp": col_search(['marca temporal', 'timestamp', 'id de respuesta', 'id']),
        "titulo": col_search(['título del proyecto', 'titulo']),
        "escuela": col_search(['nombre completo del establecimiento', 'escuela', 'establecimiento']),
        "distrito": col_search(['distrito escolar', 'distrito']),
        "cue": col_search(['cue']),
        "nivel": col_search(['nivel educativo', 'nivel']),
        "modalidad": col_search(['modalidad', 'orientación', 'orientacion', 'área temática', 'area tematica']),
        "docente": col_search(['docente a cargo del proyecto', 'docente', 'nombre']),
        "dni_docente": col_search(['dni - docente', 'dni docente', 'dni']),
        "email": col_search(['correo electrónico - docente', 'email', 'correo']),
        "resumen": col_search(['resumen del proyecto', 'resumen']),
        "pdf": col_search(['subí el proyecto', 'pdf']),
        "youtube": col_search(['link de video de youtube', 'youtube'])
    }

    faltantes = []
    if not mapeo["titulo"]:
        faltantes.append("Título del proyecto")
    if not mapeo["escuela"]:
        faltantes.append("Establecimiento / Escuela")
    if not mapeo["nivel"]:
        faltantes.append("Nivel educativo")
    if not mapeo["docente"] and not mapeo["email"]:
        faltantes.append("Docente a cargo o Correo electrónico")

    return len(faltantes) == 0, faltantes, mapeo

def preparar_datos_csv(df, anio_edicion, mapeo_cols):
    clean_anio = str(anio_edicion).strip()
    df_existentes = obtener_proyectos_cached()
    ids_existentes = set(df_existentes["id_doc"].tolist()) if not df_existentes.empty else set()

    c_timestamp = mapeo_cols["timestamp"]
    c_titulo = mapeo_cols["titulo"]
    c_escuela = mapeo_cols["escuela"]
    c_distrito = mapeo_cols["distrito"]
    c_cue = mapeo_cols["cue"]
    c_nivel = mapeo_cols["nivel"]
    c_modalidad = mapeo_cols["modalidad"]
    c_docente = mapeo_cols["docente"]
    c_dni_docente = mapeo_cols["dni_docente"]
    c_email = mapeo_cols["email"]
    c_resumen = mapeo_cols["resumen"]
    c_pdf = mapeo_cols["pdf"]
    c_youtube = mapeo_cols["youtube"]

    registros = []
    ids_vistos_en_archivo = set()

    for idx, row in df.iterrows():
        marca_val = str(row.get(c_timestamp, "")).strip() if c_timestamp else ""
        titulo_val = str(row.get(c_titulo, "")).strip() if c_titulo else ""
        if not titulo_val or titulo_val.lower() == "nan":
            titulo_val = f"Proyecto Sin Título (Fila {idx+1})"

        cue_val = str(row.get(c_cue, "")).strip() if c_cue else ""
        dni_val = limpiar_dni(row.get(c_dni_docente, "")) if c_dni_docente else ""

        doc_id, cod_corto = generar_id_y_codigo_estable(
            clean_anio, marca_val, cue_val, titulo_val, dni_val, idx + 1
        )
        duplicado_en_csv = doc_id in ids_vistos_en_archivo
        ids_vistos_en_archivo.add(doc_id)

        escuela_raw = row.get(c_escuela, "") if c_escuela else ""
        nivel_raw = row.get(c_nivel, "") if c_nivel else ""
        mod_raw = row.get(c_modalidad, "") if c_modalidad else ""
        
        datos_completos_excel = {
            limpiar_clave_firestore(col): ("" if pd.isna(row.get(col)) else str(row.get(col)).strip()) 
            for col in df.columns
        }

        base_data = {
            "codigo_corto": cod_corto,
            "titulo": titulo_val,
            "escuela_raw": str(escuela_raw),
            "escuela_estandarizada": normalizar_escuela(escuela_raw),
            "distrito": str(row.get(c_distrito, "")) if c_distrito else "",
            "cue": cue_val,
            "nivel_raw": str(nivel_raw),
            "nivel_agrupado": agrupar_nivel(nivel_raw),
            "modalidad": normalizar_modalidad(mod_raw, datos_completos_excel),
            "docente_cargo": str(row.get(c_docente, "")).strip() if c_docente else "",
            "docente_dni": dni_val,
            "docentes_autorizados_dni": [dni_val] if dni_val else [],
            "docente_email": str(row.get(c_email, "")).strip() if c_email else "",
            "resumen": str(row.get(c_resumen, "")) if c_resumen else "",
            "drive_pdf": validar_url_segura(row.get(c_pdf, "")) if c_pdf else "",
            "youtube_url": validar_url_segura(row.get(c_youtube, "")) if c_youtube else "",
            "anio_edicion": clean_anio,
            "formulario_respuestas_completas": datos_completos_excel
        }
        registros.append({
            "doc_id": doc_id,
            "codigo_corto": cod_corto,
            "existe": doc_id in ids_existentes,
            "duplicado_en_csv": duplicado_en_csv,
            "base_data": base_data
        })
    return registros

def ejecutar_importacion_csv(registros, modo_importacion, admin_email, anio_edicion):
    batch = db.batch()
    operaciones = 0
    nuevos_cnt = 0
    actualizados_cnt = 0
    omitidos_dup = 0

    for reg in registros:
        if reg["duplicado_en_csv"]:
            omitidos_dup += 1
            continue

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
                data.pop("docentes_autorizados_dni", None)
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

    registrar_bitacora_admin("Importación Proyectos CSV", f"Modo={modo_importacion}, Nuevos={nuevos_cnt}, Actualizados={actualizados_cnt}, DupsOmitidos={omitidos_dup}", admin_email, anio_edicion)
    st.cache_data.clear()
    return nuevos_cnt, actualizados_cnt, omitidos_dup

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
    pares_vistos = set()

    for idx, row in df_eval_csv.iterrows():
        cod_raw = row.get(col_codigo, "")
        cod_norm = normalizar_codigo_match(cod_raw)
        eval_autor = str(row.get(col_evaluador, "")).strip() if (col_evaluador and col_evaluador != "(Ninguna)") else f"Evaluador_Fila_{idx+1}"

        clave_dedup = (cod_norm, eval_autor.lower())
        es_repetido = clave_dedup in pares_vistos
        pares_vistos.add(clave_dedup)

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
            ya_evaluado = proy_match.get("estado_evaluacion") == "Evaluado"
            if doc_id not in agrupado_por_doc:
                agrupado_por_doc[doc_id] = {
                    "doc_id": doc_id,
                    "codigo_corto": proy_match.get("codigo_corto", cod_norm),
                    "titulo": proy_match.get("titulo", ""),
                    "devs_previas_map": proy_match.get("devoluciones_por_evaluador", {}) if isinstance(proy_match.get("devoluciones_por_evaluador"), dict) else {},
                    "entradas_por_clave": {}
                }

            clave_entrada = limpiar_clave_firestore(f"FORMS_{eval_autor.lower()}")
            agrupado_por_doc[doc_id]["entradas_por_clave"][clave_entrada] = {
                "email": eval_autor,
                "origen": "Forms Externo",
                "texto": texto_final_fila,
                "fecha": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
                "respuestas_forms": respuestas_raw
            }
            resultados_preview.append({
                "Fila CSV": idx + 1,
                "Código Ingresado": str(cod_raw).strip(),
                "Match": "✅ Encontrado" + (" (🔄 Reemplaza envío duplicado)" if es_repetido else ""),
                "Acción": "🔄 Actualizará evaluación previa" if ya_evaluado else "🆕 Pasará a Evaluado",
                "Título Proyecto": proy_match.get("titulo", ""),
                "Evaluador": eval_autor
            })
        else:
            resultados_preview.append({
                "Fila CSV": idx + 1,
                "Código Ingresado": str(cod_raw).strip(),
                "Match": "❌ No coincide",
                "Acción": "Ignorado",
                "Título Proyecto": "Código no hallado en esta edición",
                "Evaluador": eval_autor
            })

    return agrupado_por_doc, pd.DataFrame(resultados_preview)

def aplicar_match_evaluaciones_firestore(agrupado_por_doc, conservar_previas, admin_email, anio_edicion):
    batch = db.batch()
    ops = 0
    for doc_id, info in agrupado_por_doc.items():
        doc_ref = db.collection("proyectos").document(doc_id)

        devs_final_map = dict(info["devs_previas_map"]) if conservar_previas else {}
        respuestas_lista = []

        for clave_ent, ent in info["entradas_por_clave"].items():
            devs_final_map[clave_ent] = {
                "email": ent["email"],
                "origen": ent["origen"],
                "texto": ent["texto"],
                "fecha": ent["fecha"]
            }
            respuestas_lista.append(ent["respuestas_forms"])

        dev_consolidada = _reconstruir_devolucion_consolidada(devs_final_map) or "Evaluación recibida vía Forms."
        update_payload = {
            "devoluciones_por_evaluador": devs_final_map,
            "devolucion": dev_consolidada,
            "estado_evaluacion": "Evaluado"
        }
        if conservar_previas:
            update_payload["evaluacion_forms_respuestas"] = firestore.ArrayUnion(respuestas_lista)
        else:
            update_payload["evaluacion_forms_respuestas"] = respuestas_lista

        batch.update(doc_ref, update_payload)
        ops += 1
        if ops % 400 == 0:
            batch.commit()
            batch = db.batch()

    if ops % 400 != 0:
        batch.commit()

    registrar_bitacora_admin("Importación Evaluaciones Forms", f"{ops} proyectos marcados como Evaluado (conservar_previas={conservar_previas})", admin_email, anio_edicion)
    st.cache_data.clear()
    return ops

def calcular_acreditacion_individual_por_dni(df_proyectos, df_users_all, df_asist_edicion, req_caps, req_feria):
    asist_validas = df_asist_edicion[df_asist_edicion["presente"] == True].copy() if not df_asist_edicion.empty else pd.DataFrame()

    mapa_proy_meta = {}
    for _, p_row in df_proyectos.iterrows():
        dni_tit = limpiar_dni(p_row.get("docente_dni", ""))
        aut_set = set(normalizar_lista(p_row.get("docentes_autorizados_dni")))
        if dni_tit:
            aut_set.add(dni_tit)

        mapa_proy_meta[p_row.get("id_doc")] = {
            "codigo_corto": p_row.get("codigo_corto", ""),
            "titulo": p_row.get("titulo", ""),
            "escuela": p_row.get("escuela_estandarizada", ""),
            "docente_cargo": str(p_row.get("docente_cargo", "")).strip(),
            "docente_dni": dni_tit,
            "dnis_habilitados": aut_set,
            "docente_email": str(p_row.get("docente_email", "")).strip()
        }

    personas_por_clave = {}
    sin_dni_list = []

    for p_id, meta in mapa_proy_meta.items():
        dni = meta["docente_dni"]
        nombre = meta["docente_cargo"] or meta["docente_email"] or "Sin Nombre"
        etiqueta_p = meta["codigo_corto"] or p_id

        if not dni:
            sin_dni_list.append({
                "Proyecto": etiqueta_p,
                "Título": meta["titulo"],
                "Docente": nombre,
                "Escuela": meta["escuela"]
            })
            continue

        clave = ("DOCENTE", dni)
        if clave not in personas_por_clave:
            personas_por_clave[clave] = {
                "ROL": "DOCENTE",
                "DNI": dni,
                "Nombre": nombre,
                "Detalle": {etiqueta_p},
                "Escuelas": {meta["escuela"]} if meta["escuela"] else set(),
                "caps_set": set(),
                "feria_set": set()
            }
        else:
            personas_por_clave[clave]["Detalle"].add(etiqueta_p)
            if meta["escuela"]:
                personas_por_clave[clave]["Escuelas"].add(meta["escuela"])

    if not df_users_all.empty and "dni" in df_users_all.columns:
        df_ev_act = df_users_all[(df_users_all["rol"] == "evaluador") & (df_users_all["estado_cuenta"] == "Activo")]
        for _, u_row in df_ev_act.iterrows():
            dni_ev = limpiar_dni(u_row.get("dni", ""))
            if not dni_ev:
                continue
            clave = ("EVALUADOR", dni_ev)
            if clave not in personas_por_clave:
                personas_por_clave[clave] = {
                    "ROL": "EVALUADOR",
                    "DNI": dni_ev,
                    "Nombre": str(u_row.get("nombre_completo") or u_row.get("email", "")).strip(),
                    "Detalle": {f"Nivel: {u_row.get('nivel_especialidad', 'N/A')}"},
                    "Escuelas": {u_row.get("email", "")},
                    "caps_set": set(),
                    "feria_set": set()
                }

    if not asist_validas.empty:
        for _, a_row in asist_validas.iterrows():
            rol_a = normalizar_rol_asistencia(a_row.get("rol_asistente", "DOCENTE")) or "DOCENTE"
            p_id = a_row.get("proyecto_id", "")
            meta = mapa_proy_meta.get(p_id, {})
            dni_asist = limpiar_dni(a_row.get("docente_dni", ""))
            if not dni_asist:
                m = re.search(r'DNI:\s*(\d+)', str(a_row.get("docente", "")))
                dni_asist = limpiar_dni(m.group(1)) if m else ""

            if not dni_asist:
                continue

            if rol_a == "DOCENTE":
                habilitados = meta.get("dnis_habilitados", set())
                if habilitados and dni_asist not in habilitados:
                    continue

            nombre_asist = str(a_row.get("docente_nombre", "")).strip()
            if not nombre_asist:
                nombre_asist = re.sub(r'\s*-?\s*DNI:.*', '', str(a_row.get("docente", ""))).strip() or "Sin Nombre"

            clave = (rol_a, dni_asist)
            etiqueta_p = meta.get("codigo_corto") or p_id
            if clave not in personas_por_clave:
                personas_por_clave[clave] = {
                    "ROL": rol_a,
                    "DNI": dni_asist,
                    "Nombre": nombre_asist,
                    "Detalle": {etiqueta_p} if etiqueta_p else set(),
                    "Escuelas": {meta.get("escuela", "")} if meta.get("escuela") else set(),
                    "caps_set": set(),
                    "feria_set": set()
                }
            else:
                if etiqueta_p and rol_a == "DOCENTE":
                    personas_por_clave[clave]["Detalle"].add(etiqueta_p)
                if meta.get("escuela") and rol_a == "DOCENTE":
                    personas_por_clave[clave]["Escuelas"].add(meta.get("escuela"))

            cap_txt = str(a_row.get("capacitacion", ""))
            if "Capacitación" in cap_txt:
                personas_por_clave[clave]["caps_set"].add(cap_txt)
            elif "Feria" in cap_txt:
                personas_por_clave[clave]["feria_set"].add(cap_txt)

    filas_padron = []
    for (_, dni), info in sorted(personas_por_clave.items(), key=lambda x: (x[1]["ROL"], x[1]["Nombre"].lower())):
        c_cnt = len(info["caps_set"])
        f_cnt = len(info["feria_set"])
        acredita = "SÍ" if (c_cnt >= req_caps and f_cnt >= req_feria) else "NO"
        filas_padron.append({
            "ROL": info["ROL"],
            "DNI Único": info["DNI"],
            "Nombre y Apellido": info["Nombre"],
            "Escuela / Email": ", ".join(sorted(e for e in info["Escuelas"] if e)),
            "Proyectos / Especialidad": ", ".join(sorted(p for p in info["Detalle"] if p)),
            "Capacitaciones": f"{c_cnt}/{req_caps}",
            "Instancias Feria": f"{f_cnt}/{req_feria}",
            "Acredita Puntaje": acredita
        })

    return pd.DataFrame(filas_padron), pd.DataFrame(sin_dni_list)

def renderizar_ficha_proyecto_integrada(p, rol_usuario):
    cod_safe = html.escape(str(p.get('codigo_corto', p.get('id_doc', ''))))
    niv_safe = html.escape(str(p.get('nivel_agrupado', 'N/A')))
    mod_safe = html.escape(str(p.get('modalidad', 'Común / Sin Especificar')))
    est_raw = str(p.get('estado_evaluacion', 'Pendiente'))
    est_safe = html.escape(est_raw)

    clase_est = "badge-est-ok" if est_raw == "Evaluado" else ("badge-est-asig" if est_raw == "Asignado" else "badge-est-pend")

    st.markdown(
        f"""
        <div>
            <span class="ficha-badge badge-cod">🔑 Código: {cod_safe}</span>
            <span class="ficha-badge badge-niv">🎓 {niv_safe}</span>
            <span class="ficha-badge badge-mod">🧭 Modalidad: {mod_safe}</span>
            <span class="ficha-badge {clase_est}">● {est_safe}</span>
        </div>
        """,
        unsafe_allow_html=True
    )

    if rol_usuario == "admin":
        t_sintesis, t_inst, t_form, t_eval = st.tabs([
            "📄 Síntesis y Materiales",
            "🏫 Escuela y Equipo",
            "📋 Datos de Inscripción (Solo Admin)",
            "💬 Devolución Pedagógica"
        ])
    else:
        t_sintesis, t_inst = st.tabs([
            "📄 Síntesis y Materiales",
            "🏫 Escuela y Referencia"
        ])
        t_form = None
        t_eval = None

    with t_sintesis:
        st.markdown("**Resumen del Proyecto:**")
        st.info(p.get('resumen') or "Sin resumen cargado.")

        c_links1, c_links2, c_links3 = st.columns(3)
        pdf_url = validar_url_segura(p.get('drive_pdf', ''))
        yt_url = validar_url_segura(p.get('youtube_url', ''))

        with c_links1:
            if pdf_url:
                st.link_button("📄 Abrir Documento PDF", pdf_url, use_container_width=True)
            else:
                st.caption("Sin PDF adjunto")
        with c_links2:
            if yt_url:
                st.link_button("🎬 Ver Video en YouTube", yt_url, use_container_width=True)
            else:
                st.caption("Sin video adjunto")
        with c_links3:
            if rol_usuario == "admin":
                st.caption(f"ID Interno: `{p.get('id_doc')}`")

    with t_inst:
        col_i1, col_i2 = st.columns(2)
        with col_i1:
            st.markdown(f"**Establecimiento:** {p.get('escuela_estandarizada', 'N/A')}")
            st.markdown(f"**Nivel Original:** {p.get('nivel_raw', p.get('nivel_agrupado', 'N/A'))}")
            st.markdown(f"**Modalidad:** {p.get('modalidad', 'Común / Sin Especificar')}")
            st.markdown(f"**Distrito Escolar:** {p.get('distrito') or 'N/A'}  |  **CUE:** {p.get('cue') or 'N/A'}")
        with col_i2:
            docente_txt = p.get('docente_cargo') or 'Docente Inscripto'
            st.markdown(f"**Docente a Cargo:** {docente_txt}")
            if rol_usuario == "admin":
                st.markdown(f"**DNI Docente:** {p.get('docente_dni') or 'N/A'}")
                st.markdown(f"**Email Docente:** {p.get('docente_email') or 'N/A'}")
                auts = normalizar_lista(p.get('docentes_autorizados_dni'))
                if len(auts) > 1:
                    st.markdown(f"**DNIs Co-docentes Habilitados:** {', '.join(auts)}")
            elif rol_usuario == "referente":
                st.markdown(f"**DNI Docente (verificación):** `{enmascarar_dni(p.get('docente_dni', ''))}`")

            if rol_usuario in ["admin", "evaluador"]:
                evals = normalizar_lista(p.get('evaluadores_asignados'))
                st.markdown(f"**Evaluadores Asignados:** {', '.join(evals) if evals else '⚠️ Sin Asignar'}")

    if t_form is not None and rol_usuario == "admin":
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

    if t_eval is not None and rol_usuario == "admin":
        with t_eval:
            if p.get('devolucion'):
                st.success(p.get('devolucion'))
            else:
                st.info("Este proyecto aún no tiene devolución pedagógica registrada.")

def renderizar_panel_asistencia(df_proyectos, df_users_all, anio_edicion_actual, user_email, rol_usuario):
    tab_puntual, tab_backup = st.tabs([
        "🎟️ Carga Puntual y Corrección",
        "📤 Carga Masiva / Backup (Excel o CSV)"
    ])

    df_asist_all = obtener_asistencias_cached()
    df_asist_edicion = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()

    with tab_puntual:
        opciones_busqueda = []
        mapa_proyectos = {}
        for idx, p in df_proyectos.iterrows():
            cod_c = str(p.get("codigo_corto", p.get("id_doc", "")))
            p_tit = str(p.get("titulo", "Sin Título"))
            p_doc = str(p.get("docente_cargo", "")) if str(p.get("docente_cargo", "")).strip() else "Docente Inscripto"
            p_dni_disp = str(p.get("docente_dni", "")) if rol_usuario == "admin" else enmascarar_dni(p.get("docente_dni", ""))
            
            label = f"{cod_c} | {p_tit[:40]}... | Docente: {p_doc} (DNI: {p_dni_disp})"
            opciones_busqueda.append(label)
            mapa_proyectos[label] = p
            
        seleccion_label = st.selectbox(
            f"Buscar Proyecto ({anio_edicion_actual}) por Código, Nombre o Docente:",
            options=opciones_busqueda,
            key=f"sel_proy_asist_{rol_usuario}"
        )
        proyecto_sel = mapa_proyectos[seleccion_label]
        
        st.divider()
        col_regist, col_hist = st.columns([1, 1.25])
        
        with col_regist:
            st.markdown("##### 🎟️ Registrar Asistencia")
            doc_nombre_default = str(proyecto_sel.get('docente_cargo') or "").strip()
            doc_dni_default = limpiar_dni(proyecto_sel.get('docente_dni', ''))
            st.write(f"**Proyecto:** `{proyecto_sel.get('codigo_corto')}` - {proyecto_sel.get('titulo')}")
            st.write(f"**Docente Titular:** {doc_nombre_default or 'No informado'}")
            
            c_doc1, c_doc2 = st.columns([1.4, 1])
            with c_doc1:
                docente_asistente_nom = st.text_input("Nombre y Apellido", value=doc_nombre_default, key=f"nom_as_{rol_usuario}")
            with c_doc2:
                docente_asistente_dni = st.text_input(
                    "DNI (sin puntos)",
                    value=doc_dni_default if rol_usuario == "admin" else "",
                    placeholder="Ingresar DNI",
                    key=f"dni_as_{rol_usuario}"
                )

            cap_nom = st.selectbox(
                "Instancia de Asistencia",
                INSTANCIAS_ASISTENCIA_OFICIALES,
                key=f"cap_as_{rol_usuario}"
            )
            pres = st.checkbox("Presente", value=True, key=f"pres_as_{rol_usuario}")
            
            if st.button("Guardar Registro de Asistencia", type="primary", key=f"btn_save_as_{rol_usuario}"):
                if docente_asistente_nom.strip() and limpiar_dni(docente_asistente_dni):
                    ok_as, msg_as = guardar_asistencia(
                        proyecto_sel,
                        docente_asistente_nom,
                        docente_asistente_dni,
                        cap_nom,
                        pres,
                        anio_edicion_actual,
                        user_email,
                        rol_asistente="DOCENTE"
                    )
                    if ok_as:
                        st.toast(f"✅ {msg_as}", icon="💾")
                        st.rerun()
                    else:
                        st.warning(msg_as)
                else:
                    st.warning("Ingresá tanto el nombre y apellido como un DNI numérico válido (7 a 9 dígitos).")

            if rol_usuario == "admin":
                with st.expander("➕ Habilitar Co-Docente Autorizado en este Proyecto"):
                    nuevo_codoc_dni = st.text_input("DNI del co-docente a autorizar:", key=f"codoc_{proyecto_sel.get('id_doc')}")
                    if st.button("Autorizar DNI en Proyecto", key=f"btn_codoc_{proyecto_sel.get('id_doc')}"):
                        ok_cd, msg_cd = autorizar_docente_en_proyecto(proyecto_sel.get('id_doc'), nuevo_codoc_dni, user_email, anio_edicion_actual)
                        if ok_cd:
                            st.toast(f"✅ {msg_cd}", icon="🪪")
                            st.rerun()
                        else:
                            st.warning(msg_cd)

        with col_hist:
            st.markdown(f"##### 📋 Asistencias Registradas y Corrección (`{proyecto_sel.get('codigo_corto')}`)")
            if not df_asist_edicion.empty and "proyecto_id" in df_asist_edicion.columns:
                asist_proy = df_asist_edicion[df_asist_edicion["proyecto_id"] == proyecto_sel.get('id_doc')]
                if not asist_proy.empty:
                    for _, row_a in asist_proy.iterrows():
                        id_a = row_a.get("id_asist", "")
                        dni_show = row_a.get("docente_dni", "") if rol_usuario == "admin" else enmascarar_dni(row_a.get("docente_dni", ""))
                        nom_show = row_a.get("docente_nombre") or row_a.get("docente", "")
                        est_actual = bool(row_a.get("presente", True))
                        badge_p = "✅ Presente" if est_actual else "❌ Ausente"

                        with st.container(border=True):
                            c_ed1, c_ed2, c_ed3 = st.columns([2.2, 1.1, 0.9])
                            with c_ed1:
                                st.markdown(f"**{row_a.get('capacitacion')}**")
                                st.caption(f"{nom_show} | DNI: `{dni_show}` — Estado: **{badge_p}**")
                            with c_ed2:
                                nuevo_p = st.checkbox("Presente", value=est_actual, key=f"chk_ed_{rol_usuario}_{id_a}")
                                if nuevo_p != est_actual:
                                    if st.button("Guardar", key=f"sv_ed_{rol_usuario}_{id_a}"):
                                        actualizar_registro_asistencia(id_a, nuevo_p, user_email, anio_edicion_actual)
                                        st.toast("✅ Asistencia corregida", icon="✏️")
                                        st.rerun()
                            with c_ed3:
                                if st.button("🗑️ Borrar", key=f"del_ed_{rol_usuario}_{id_a}"):
                                    eliminar_registro_asistencia(id_a, user_email, anio_edicion_actual)
                                    st.toast("🗑️ Registro eliminado", icon="🧹")
                                    st.rerun()
                else:
                    st.info("Sin registros de asistencia acumulados para este proyecto.")
            else:
                st.info("Sin registros de asistencia en esta edición aún.")

    with tab_backup:
        st.markdown(f"##### 📤 Importación Masiva / Backup de Asistencias ({anio_edicion_actual})")
        st.caption(
            "Subí el Excel o CSV de backup con exactamente estas 4 columnas: "
            "**`ROL`** (`DOCENTE` o `EVALUADOR`), **`NOMBRE APELLIDO`**, **`DNI`** e **`INSTANCIA`**. "
            "El sistema cruza automáticamente cada DNI con su proyecto o legajo de evaluador."
        )

        col_tpl1, col_tpl2 = st.columns([1.4, 2])
        with col_tpl1:
            st.download_button(
                label="📥 Descargar Planilla Modelo (.xlsx)",
                data=generar_plantilla_backup_asistencia(),
                file_name=f"Plantilla_Backup_Asistencia_{anio_edicion_actual}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"dl_tpl_asist_{rol_usuario}"
            )
        with col_tpl2:
            st.markdown(
                "**Columnas del archivo:** `ROL` | `NOMBRE APELLIDO` | `DNI` | `INSTANCIA`"
            )

        archivo_asist_backup = st.file_uploader(
            "Seleccionar archivo Excel (.xlsx) o CSV (.csv) de Asistencia",
            type=["csv", "xlsx"],
            key=f"up_asist_backup_{rol_usuario}"
        )

        if archivo_asist_backup is not None:
            try:
                df_bkp_raw = pd.read_csv(archivo_asist_backup) if archivo_asist_backup.name.endswith(".csv") else pd.read_excel(archivo_asist_backup)
                esquema_ok, cols_faltantes, regs_validos, df_prev_asist = preparar_asistencia_masiva_csv(
                    df_bkp_raw, df_proyectos, df_users_all, df_asist_edicion, anio_edicion_actual
                )

                if not esquema_ok:
                    st.error(f"❌ Faltan columnas obligatorias en el archivo: **{', '.join(cols_faltantes)}**.")
                else:
                    validos_cnt = len(regs_validos)
                    omitidos_cnt = len(df_prev_asist) - validos_cnt
                    st.info(
                        f"📋 **Resultado de validación:** ✅ **{validos_cnt}** registros listos para importar | "
                        f"⚠️ **{omitidos_cnt}** filas omitidas (duplicados, DNI no hallado o instancia inválida)."
                    )
                    st.dataframe(df_prev_asist, use_container_width=True, hide_index=True)

                    if validos_cnt > 0:
                        if st.button(
                            f"🚀 Importar {validos_cnt} Asistencias Válidas ({anio_edicion_actual})",
                            type="primary",
                            key=f"btn_exec_bkp_asist_{rol_usuario}"
                        ):
                            with st.spinner("Guardando registros de asistencia en lotes..."):
                                cargados = ejecutar_importacion_asistencia_masiva(regs_validos, user_email, anio_edicion_actual)
                                st.toast(f"✅ Se importaron {cargados} asistencias correctamente.", icon="🎉")
                                st.rerun()
            except Exception as e:
                st.error(f"Error al leer el archivo de asistencia: {e}")

# ---------------------------------------------------------
# 3. AUTENTICACIÓN CON CONTROL DE INTENTOS Y AUTORREGISTRO
# ---------------------------------------------------------
if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False
if "login_intentos" not in st.session_state:
    st.session_state["login_intentos"] = 0
if "login_bloqueado_hasta" not in st.session_state:
    st.session_state["login_bloqueado_hasta"] = 0.0

if not st.session_state["logged_in"]:
    st.sidebar.title("🔬 Portal Feria de Ciencias")
    modo_acceso = st.sidebar.radio("Acceso", ["Iniciar Sesión", "Registrarse (Nuevo Evaluador)"])
    
    if modo_acceso == "Iniciar Sesión":
        ahora = time.time()
        bloqueado = ahora < st.session_state["login_bloqueado_hasta"]
        if bloqueado:
            segs_rest = int(st.session_state["login_bloqueado_hasta"] - ahora)
            st.sidebar.error(f"Demasiados intentos fallidos. Esperá {segs_rest} segundos para volver a intentar.")

        email = st.sidebar.text_input("Correo electrónico", disabled=bloqueado)
        password = st.sidebar.text_input("Contraseña", type="password", disabled=bloqueado)
        
        if st.sidebar.button("Entrar", type="primary", disabled=bloqueado):
            clean_email = email.strip().lower()
            clean_pass = password.strip()

            # Bootstrap / recuperación automática del administrador principal
            if clean_email == ADMIN_BOOTSTRAP_EMAIL and clean_pass == ADMIN_BOOTSTRAP_PASS:
                admin_doc_id = clean_email.replace("@", "_at_").replace(".", "_")
                admin_ref = db.collection("Usuarios").document(admin_doc_id)
                admin_snap = admin_ref.get()
                if not admin_snap.exists:
                    admin_ref.set({
                        "email": clean_email,
                        "password": hashear_password(clean_pass),
                        "debe_cambiar_password": False,
                        "nombre_completo": "Administrador Feria",
                        "dni": "",
                        "rol": "admin",
                        "estado_cuenta": "Activo",
                        "nivel_especialidad": "SECUNDARIA / SUPERIOR",
                        "dias_disponibles": ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"],
                        "conflictos_interes": [],
                        "cv_url": "",
                        "comentarios_interanuales": []
                    })
                else:
                    admin_ref.update({
                        "email": clean_email,
                        "rol": "admin",
                        "estado_cuenta": "Activo"
                    })
                st.session_state["login_intentos"] = 0
                st.session_state["logged_in"] = True
                st.session_state["last_activity"] = time.time()
                st.session_state["user_email"] = clean_email
                st.session_state["user_role"] = "admin"
                st.session_state["user_doc_id"] = admin_doc_id
                st.rerun()

            users = db.collection("Usuarios").where("email", "==", clean_email).limit(1).get()
            if users:
                u_doc = users[0]
                u_data = u_doc.to_dict()
                es_valida, migrar_hash = verificar_password(clean_pass, u_data.get("password", ""))
                
                if es_valida:
                    estado = u_data.get("estado_cuenta")
                    if estado != "Activo":
                        st.sidebar.warning(f"Su cuenta no está activa (Estado actual: {estado or 'Pendiente'}). Contacte a un Administrador.")
                    else:
                        if migrar_hash:
                            db.collection("Usuarios").document(u_doc.id).update({
                                "password": hashear_password(clean_pass)
                            })
                        st.session_state["login_intentos"] = 0
                        st.session_state["logged_in"] = True
                        st.session_state["last_activity"] = time.time()
                        st.session_state["user_email"] = u_data["email"]
                        st.session_state["user_role"] = u_data.get("rol", "evaluador")
                        st.session_state["user_doc_id"] = u_doc.id
                        st.rerun()
                else:
                    st.session_state["login_intentos"] += 1
                    if st.session_state["login_intentos"] >= 5:
                        st.session_state["login_bloqueado_hasta"] = time.time() + 300
                        st.sidebar.error("Cuenta bloqueada temporalmente por 5 minutos tras 5 intentos fallidos.")
                    else:
                        st.sidebar.error("Credenciales incorrectas.")
            else:
                st.session_state["login_intentos"] += 1
                if st.session_state["login_intentos"] >= 5:
                    st.session_state["login_bloqueado_hasta"] = time.time() + 300
                st.sidebar.error("Credenciales incorrectas.")
    else:
        st.sidebar.subheader("➕ Solicitud de Registro")
        reg_nombre = st.sidebar.text_input("Nombre y Apellido")
        reg_dni = st.sidebar.text_input("DNI (sin puntos)")
        reg_email = st.sidebar.text_input("Correo electrónico")
        reg_escuela = st.sidebar.text_input("Escuela / Institución donde trabaja (para evitar conflictos de interés)")
        reg_pass = st.sidebar.text_input("Contraseña deseada (mín. 8 caracteres, letras y números)", type="password")
        
        if st.sidebar.button("Enviar Registro"):
            if reg_email and reg_pass and reg_nombre and reg_dni:
                exito, msg = autorregistro_usuario(reg_email, reg_pass, reg_nombre, reg_dni, reg_escuela)
                if exito:
                    st.sidebar.success(msg)
                else:
                    st.sidebar.error(msg)
            else:
                st.sidebar.warning("Complete nombre, DNI, correo y contraseña.")
                
    st.info("Por favor, ingrese sus credenciales para acceder al sistema.")
    st.stop()

# ---------------------------------------------------------
# 4. REVALIDACIÓN DE SESIÓN, TIMEOUT Y CAMBIO DE CLAVE
# ---------------------------------------------------------
ahora_sesion = time.time()
ultima_actividad = st.session_state.get("last_activity", ahora_sesion)
if (ahora_sesion - ultima_actividad) > SESSION_TIMEOUT_SECONDS:
    st.session_state["logged_in"] = False
    st.warning("⏱️ Tu sesión expiró por inactividad (60 minutos). Volvé a iniciar sesión.")
    st.stop()
st.session_state["last_activity"] = ahora_sesion

user_doc_id = st.session_state.get("user_doc_id", "")
usuario_actual_db = revalidar_sesion_usuario(user_doc_id)

if not usuario_actual_db:
    st.session_state["logged_in"] = False
    st.error("Tu sesión expiró o la cuenta fue desactivada. Por favor, volvé a iniciar sesión.")
    st.stop()

if usuario_actual_db.get("debe_cambiar_password", False):
    st.warning("🔐 **Cambio de contraseña requerido:** Un administrador blanqueó tu clave. Definí una nueva contraseña personal (mínimo 8 caracteres, con letras y números) para continuar.")
    with st.form("form_cambio_clave_obligatorio"):
        nueva_p1 = st.text_input("Nueva contraseña", type="password")
        nueva_p2 = st.text_input("Repetir nueva contraseña", type="password")
        if st.form_submit_button("Guardar nueva contraseña", type="primary"):
            if nueva_p1 != nueva_p2:
                st.error("Las contraseñas no coinciden.")
            else:
                ok_p, msg_p = actualizar_password_propia(user_doc_id, nueva_p1)
                if ok_p:
                    st.success(msg_p)
                    st.rerun()
                else:
                    st.error(msg_p)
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
        "🎟️ Asistencia y Acreditación", 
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
            st.caption(f"Cada proyecto recibe un ID único de 40 bits y código corto inmutable (ej: `F{anio_edicion_actual[-2:]}-A8F3C1`) derivado de su huella de inscripción.")
            archivo_subido = st.file_uploader("Seleccionar archivo CSV o Excel de Proyectos", type=["csv", "xlsx"], key="up_proyectos")
            if archivo_subido is not None:
                try:
                    df_raw = pd.read_csv(archivo_subido) if archivo_subido.name.endswith('.csv') else pd.read_excel(archivo_subido)
                    esquema_ok, cols_faltantes, mapeo_cols = validar_columnas_importacion_proyectos(df_raw)

                    if not esquema_ok:
                        st.error(f"❌ El archivo no contiene las columnas obligatorias esperadas: **{', '.join(cols_faltantes)}**.")
                    else:
                        registros_prep = preparar_datos_csv(df_raw, anio_edicion_actual, mapeo_cols)
                        
                        total_filas = len(registros_prep)
                        existentes_cnt = sum(1 for r in registros_prep if r["existe"])
                        dups_csv_cnt = sum(1 for r in registros_prep if r["duplicado_en_csv"])
                        nuevos_cnt = total_filas - existentes_cnt - dups_csv_cnt

                        st.info(
                            f"📁 **Archivo:** `{archivo_subido.name}` | **Total filas:** {total_filas} "
                            f"(🆕 **{max(0, nuevos_cnt)}** nuevos | 🔄 **{existentes_cnt}** ya existen | 🚫 **{dups_csv_cnt}** duplicados bloqueados)"
                        )
                        if dups_csv_cnt > 0:
                            st.warning(f"⚠️ Se detectaron **{dups_csv_cnt}** filas duplicadas dentro del mismo archivo; serán omitidas automáticamente para proteger la integridad.")

                        df_preview = pd.DataFrame([
                            {
                                "Código Corto": r["codigo_corto"],
                                "ID Estable": r["doc_id"],
                                "Estado": "🚫 Duplicado en archivo" if r["duplicado_en_csv"] else ("🔄 Ya existe" if r["existe"] else "🆕 Nuevo"),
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
                                ins, upd, omit = ejecutar_importacion_csv(registros_prep, modo_sel, user_email, anio_edicion_actual)
                                st.toast(f"✅ Importación finalizada: {ins} nuevos, {upd} actualizados, {omit} duplicados omitidos.", icon="🎉")
                                st.rerun()
                except Exception as e:
                    st.error(f"Error al procesar el archivo: {e}")

        with subtab_evals:
            st.subheader(f"Cruzar Evaluaciones del Forms Externo - Edición {anio_edicion_actual}")
            st.markdown(
                f"Subí el Excel/CSV descargado del Google Forms de evaluadores. El sistema deduplica por `(código, evaluador)` y pasa el proyecto a estado **Evaluado**."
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
                                "Columna con el Código del Proyecto:",
                                options=columnas_csv,
                                index=idx_cod_default
                            )
                        with c_map2:
                            col_eval_sel = st.selectbox(
                                "Columna con Nombre o Email del Evaluador (recomendado para evitar duplicados):",
                                options=["(Ninguna)"] + columnas_csv,
                                index=idx_eval_default
                            )

                        cols_dev_sel = st.multiselect(
                            "Columna(s) que conforman la Devolución Pedagógica:",
                            options=columnas_csv,
                            default=cols_dev_default
                        )

                        conservar_previas = st.checkbox(
                            "Conservar devoluciones previas de otros evaluadores si el proyecto ya tenía evaluaciones cargadas",
                            value=True
                        )

                        if col_codigo_sel and cols_dev_sel:
                            agrupado_match, df_prev_match = procesar_match_evaluaciones_forms(
                                df_ev_raw, col_codigo_sel, cols_dev_sel, col_eval_sel, df_proyectos
                            )

                            ok_cnt = len(agrupado_match)
                            sin_match_cnt = len(df_prev_match[df_prev_match["Match"] == "❌ No coincide"])

                            st.info(f"🔍 **Resultado del cruce:** ✅ **{ok_cnt}** proyectos únicos listos para estado **Evaluado** | ❌ **{sin_match_cnt}** filas sin coincidencia.")
                            st.dataframe(df_prev_match, use_container_width=True, hide_index=True)

                            if ok_cnt > 0:
                                if st.button(f"✅ Confirmar Match y Marcar {ok_cnt} Proyectos como Evaluados", type="primary"):
                                    with st.spinner("Actualizando estados y devoluciones en Firebase..."):
                                        actualizados = aplicar_match_evaluaciones_firestore(agrupado_match, conservar_previas, user_email, anio_edicion_actual)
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
            "Acceso restringido exclusivamente a Administración. Detección automática sobre las respuestas de inscripción con **restricciones alimenticias (celiaquía, alergias, viandas)**, **condiciones de salud/accesibilidad** u **observaciones importantes**."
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

    # --- TAB 3: ASISTENCIA Y ACREDITACIÓN INDIVIDUAL POR DNI (ADMIN) ---
    with tabs[3]:
        st.subheader(f"Registro de Asistencia, Backup y Acreditación ({anio_edicion_actual})")
        st.caption("El puntaje se acredita de forma estrictamente individual por DNI único para Docentes y Evaluadores.")
        config_edicion = obtener_config_edicion(anio_edicion_actual)

        if not df_proyectos.empty:
            renderizar_panel_asistencia(df_proyectos, df_users_all, anio_edicion_actual, user_email, rol_usuario="admin")

            st.divider()
            st.markdown(f"##### 📜 Parámetros de Acreditación ({anio_edicion_actual})")
            c_req1, c_req2, c_req3 = st.columns([1, 1, 1.2])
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
            with c_req3:
                st.write("")
                st.write("")
                if st.button(f"💾 Guardar Parámetros ({anio_edicion_actual})"):
                    guardar_config_edicion(anio_edicion_actual, req_capacitaciones, req_instancias_feria, user_email)
                    st.toast(f"✅ Parámetros guardados para {anio_edicion_actual}", icon="⚙️")
                    st.rerun()

            st.divider()
            st.markdown("##### 🏅 Padrón Oficial de Acreditación Individual por DNI Único")
            
            df_asist_all = obtener_asistencias_cached()
            df_asist_edicion = df_asist_all[df_asist_all["anio_edicion"] == anio_edicion_actual] if not df_asist_all.empty else pd.DataFrame()
            
            df_cert_padron, df_sin_dni = calcular_acreditacion_individual_por_dni(
                df_proyectos, df_users_all, df_asist_edicion, req_capacitaciones, req_instancias_feria
            )

            if not df_sin_dni.empty:
                st.warning(f"⚠️ Hay **{len(df_sin_dni)}** proyecto(s) inscripto(s) sin DNI válido del docente. No ingresan al padrón hasta registrar su DNI.")
                with st.expander("Ver proyectos sin DNI válido de docente"):
                    st.dataframe(df_sin_dni, use_container_width=True, hide_index=True)

            if not df_cert_padron.empty:
                c_pf1, c_pf2 = st.columns(2)
                with c_pf1:
                    filtro_rol_padron = st.radio(
                        "Filtrar por Rol:",
                        ["Todos", "DOCENTE", "EVALUADOR"],
                        horizontal=True
                    )
                with c_pf2:
                    filtro_acred = st.radio(
                        "Filtrar por Estado:",
                        ["Todos", "Solo Acreditan (SÍ)", "No Acreditan aún (NO)"],
                        horizontal=True
                    )

                df_cert_view = df_cert_padron.copy()
                if filtro_rol_padron != "Todos":
                    df_cert_view = df_cert_view[df_cert_view["ROL"] == filtro_rol_padron]
                if filtro_acred == "Solo Acreditan (SÍ)":
                    df_cert_view = df_cert_view[df_cert_view["Acredita Puntaje"] == "SÍ"]
                elif filtro_acred == "No Acreditan aún (NO)":
                    df_cert_view = df_cert_view[df_cert_view["Acredita Puntaje"] == "NO"]

                st.dataframe(df_cert_view, use_container_width=True, hide_index=True)

                output_cert = io.BytesIO()
                with pd.ExcelWriter(output_cert, engine='xlsxwriter') as writer_c:
                    df_cert_padron[df_cert_padron["ROL"] == "DOCENTE"].to_excel(writer_c, sheet_name='Acreditacion_Docentes', index=False)
                    df_cert_padron[df_cert_padron["ROL"] == "EVALUADOR"].to_excel(writer_c, sheet_name='Acreditacion_Evaluadores', index=False)
                    if not df_sin_dni.empty:
                        df_sin_dni.to_excel(writer_c, sheet_name='Pendientes_DNI', index=False)
                    
                st.download_button(
                    label=f"📥 Descargar Padrón Oficial de Acreditación ({anio_edicion_actual}).xlsx",
                    data=output_cert.getvalue(),
                    file_name=f"Padron_Acreditacion_{anio_edicion_actual}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )
            else:
                st.info("No hay personas con DNI registrados para calcular acreditación aún.")

    # --- TAB 4: ASIGNACIÓN Y DUPLAS (ADMIN) ---
    with tabs[4]:
        st.subheader(f"Asignación / Desasignación de Evaluadores ({anio_edicion_actual})")
        st.markdown("#### ⚡ Asignación Automática Equilibrada (con Control de Conflictos de Interés)")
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
            cant, msg = asignacion_automatica_equilibrada(tamano, auto_nivel, auto_dia, anio_edicion_actual, solo_sin_asignar=solo_sin, admin_email=user_email)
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
                df_evals_activos = df_users_all[(df_users_all["rol"] == "evaluador") & (df_users_all["estado_cuenta"] == "Activo")] if not df_users_all.empty else pd.DataFrame()
                evaluadores_list = df_evals_activos["email"].tolist() if not df_evals_activos.empty else []
                evals_actuales = normalizar_lista(p_selected.get('evaluadores_asignados'))

                evals_seleccionados = st.multiselect(
                    "Evaluadores Asignados (Borre del cuadro para desasignar):", 
                    options=evaluadores_list, 
                    default=[e for e in evals_actuales if e in evaluadores_list]
                )

                if not df_evals_activos.empty and evals_seleccionados:
                    niv_proy = p_selected.get('nivel_agrupado')
                    desalineados = []
                    conflictivos = []
                    p_dict_sel = p_selected.to_dict()
                    for em in evals_seleccionados:
                        ev_obj = df_evals_activos[df_evals_activos["email"] == em].iloc[0].to_dict()
                        if ev_obj.get("nivel_especialidad") != niv_proy:
                            desalineados.append(em)
                        hay_c, motivo_c = tiene_conflicto_interes(ev_obj, p_dict_sel)
                        if hay_c:
                            conflictivos.append(f"{em} ({motivo_c})")

                    if desalineados:
                        st.warning(f"⚠️ Especialidad distinta a {niv_proy}: {', '.join(desalineados)}")
                    if conflictivos:
                        st.error(f"🚫 **Conflicto de interés detectado:** {'; '.join(conflictivos)}")

            col_b1, col_b2 = st.columns(2)
            with col_b1:
                if st.button("💾 Guardar Cambios de Asignación"):
                    asignar_evaluadores_manual(proj_id_asig, evals_seleccionados, user_email, anio_edicion_actual)
                    st.toast("✅ Asignación actualizada", icon="💾")
                    st.rerun()
            with col_b2:
                if st.button("❌ Quitar Todos los Evaluadores de este Proyecto"):
                    asignar_evaluadores_manual(proj_id_asig, [], user_email, anio_edicion_actual)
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
        st.subheader("🏅 Ficha de Desempeño, DNI, Días, Conflictos de Interés y CV")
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
                            "DNI": ev_row.get("dni") or "⚠️ Sin DNI",
                            "Email": em,
                            "Especialidad": ev_row.get("nivel_especialidad", "N/A"),
                            "Días": ", ".join(ev_row.get("dias_disponibles", [])) if isinstance(ev_row.get("dias_disponibles"), list) else "",
                            "Conflictos Interés": ", ".join(ev_row.get("conflictos_interes", [])),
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
                    st.write(f"**DNI:** `{eval_data.get('dni') or 'No cargado'}`")
                    st.write(f"**Estado:** `{eval_data.get('estado_cuenta', 'Activo')}`")
                    cv_seguro = validar_url_segura(eval_data.get('cv_url', ''))
                    if cv_seguro:
                        st.markdown(f"📄 [Abrir CV del Evaluador]({cv_seguro})")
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

                st.markdown("#### ✏️ Editar DNI, Días Disponibles y Conflictos de Interés")
                c_leg0, c_leg1, c_leg2 = st.columns([0.8, 1.1, 1.3])
                with c_leg0:
                    dni_editado = st.text_input(
                        "DNI del Evaluador:",
                        value=eval_data.get("dni", ""),
                        key=f"edit_dni_{eval_id}"
                    )
                with c_leg1:
                    dias_editados = st.multiselect(
                        "Días de disponibilidad:",
                        options=["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"],
                        default=[d for d in dias_actuales if d in ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]],
                        key=f"edit_dias_{eval_id}"
                    )
                with c_leg2:
                    conflictos_actuales_str = ", ".join(eval_data.get("conflictos_interes", []))
                    conflictos_editados_str = st.text_input(
                        "Escuelas o CUE con conflicto de interés (separados por coma):",
                        value=conflictos_actuales_str,
                        placeholder="Ej: Escuela Técnica N° 1, 020045600",
                        key=f"edit_conf_{eval_id}"
                    )
                
                if st.button("Actualizar Legajo del Evaluador", key=f"btn_save_dias_{eval_id}"):
                    lista_conf = [x.strip() for x in conflictos_editados_str.split(",") if x.strip()]
                    ok_leg, msg_leg = actualizar_legajo_evaluador(eval_id, dias_editados, lista_conf, dni_editado)
                    if ok_leg:
                        st.toast(f"✅ {msg_leg}", icon="📅")
                        st.rerun()
                    else:
                        st.warning(msg_leg)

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

    # --- TAB 7: SOLICITUDES, BLANQUEO DE CLAVE Y USUARIOS (ADMIN) ---
    with tabs[7]:
        st.subheader("👤 Solicitudes de Registro, Contraseñas y Control de Usuarios")
        if not df_users_all.empty:
            pendientes = df_users_all[df_users_all["estado_cuenta"] == "Pendiente"]
            st.markdown("##### ⏳ Solicitudes Pendientes de Aprobación")
            if not pendientes.empty:
                for idx, u in pendientes.iterrows():
                    with st.expander(f"👤 Solicitud: {u.get('nombre_completo', 'Sin Nombre')} | DNI: {u.get('dni') or 'N/A'} ({u.get('email')})"):
                        if u.get("conflictos_interes"):
                            st.caption(f"Institución declarada al registrarse: **{', '.join(u.get('conflictos_interes'))}**")
                        col_p1, col_p2, col_p3 = st.columns(3)
                        with col_p1:
                            rol_aprob = st.selectbox("Asignar Rol", ["evaluador", "referente", "admin"], key=f"r_{u['id_doc']}")
                        with col_p2:
                            nivel_aprob = st.selectbox("Especialidad Nivel", ["INICIAL", "PRIMARIA", "SECUNDARIA / SUPERIOR"], key=f"n_{u['id_doc']}")
                        with col_p3:
                            dias_aprob = st.multiselect("Días Disponibles", ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"], default=["Lunes"], key=f"d_{u['id_doc']}")
                            
                        if st.button("✅ Habilitar y Activar Cuenta", key=f"btn_ap_{u['id_doc']}", type="primary"):
                            aprobar_usuario(u['id_doc'], rol_aprob, nivel_aprob, dias_aprob, user_email)
                            st.toast(f"✅ Cuenta activada para {u.get('email')}", icon="🎉")
                            st.rerun()
            else:
                st.success("No hay solicitudes de registro pendientes.")
            
            st.divider()
            st.markdown("##### 📋 Todos los Usuarios Registrados")
            cols_u = [c for c in ["id_doc", "email", "nombre_completo", "dni", "rol", "estado_cuenta", "nivel_especialidad"] if c in df_users_all.columns]
            st.dataframe(df_users_all[cols_u], use_container_width=True, hide_index=True)

            st.divider()
            col_u_reset, col_u_del = st.columns(2)

            with col_u_reset:
                st.markdown("##### 🔐 Blanquear Contraseña (Clave Temporal)")
                usuarios_reset = df_users_all["email"].tolist()
                user_reset_email = st.selectbox("Seleccionar usuario para generar clave temporal:", usuarios_reset, key="sel_reset_user")
                u_reset_data = df_users_all[df_users_all["email"] == user_reset_email].iloc[0]

                if st.button("🔑 Generar Clave Temporal de Único Uso"):
                    clave_generada = blanquear_password_usuario(u_reset_data["id_doc"], user_email)
                    st.success(f"Clave temporal generada para `{user_reset_email}`: **{clave_generada}**")
                    st.caption("Copiá y enviá esta clave al usuario. Al iniciar sesión, el sistema le pedirá cambiarla obligatoriamente.")

            with col_u_del:
                st.markdown("##### 🗑️ Eliminar Cuenta de Usuario")
                usuarios_eliminables = df_users_all[df_users_all["email"] != user_email]["email"].tolist()
                if usuarios_eliminables:
                    user_del_email = st.selectbox("Seleccionar cuenta a eliminar:", usuarios_eliminables, key="sel_del_user")
                    u_del_data = df_users_all[df_users_all["email"] == user_del_email].iloc[0]
                    
                    st.warning(f"⚠️ Se eliminará `{user_del_email}` y se lo desasignará automáticamente de sus proyectos.")
                    
                    if st.button(f"🗑️ Confirmar Eliminar `{user_del_email}`", type="primary"):
                        cant_lib = eliminar_usuario_firestore(u_del_data["id_doc"], user_del_email, user_email)
                        st.toast(f"✅ Usuario eliminado (liberado de {cant_lib} proyectos)", icon="🗑️")
                        st.rerun()


# =========================================================
# PERFIL 2: REFERENTE (PROYECTOS CON PRIVACIDAD Y ASISTENCIA)
# =========================================================
elif rol == "referente":
    st.title(f"📋 Feria de Ciencias ({anio_edicion_actual}) - Portal Referente")
    df_all_proyectos = obtener_proyectos_cached()
    df_proyectos = df_all_proyectos[df_all_proyectos["anio_edicion"] == anio_edicion_actual] if not df_all_proyectos.empty else pd.DataFrame()
    df_users_all = obtener_usuarios_cached()

    tab_ref_proys, tab_ref_asist = st.tabs([
        "📌 Proyectos Inscriptos",
        "🎟️ Carga, Backup y Corrección de Asistencia"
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
                busqueda_txt = st.text_input("Buscar por código o título", key="ref_f_busq")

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
        st.subheader(f"Registro, Backup y Corrección de Asistencia ({anio_edicion_actual})")
        if not df_proyectos.empty:
            renderizar_panel_asistencia(df_proyectos, df_users_all, anio_edicion_actual, user_email, rol_usuario="referente")
        else:
            st.info(f"No hay proyectos cargados para la edición {anio_edicion_actual}.")


# =========================================================
# PERFIL 3: EVALUADOR (MÍNIMA EXPOSICIÓN DE DATOS PERSONALES)
# =========================================================
elif rol == "evaluador":
    st.title(f"📝 Portal de Evaluación Pedagógica ({anio_edicion_actual})")
    
    with st.sidebar.expander("📄 Mi Curriculum Vitae (CV)"):
        cv_link_input = st.text_input("Enlace a CV (Google Drive / Dropbox):", value=usuario_actual_db.get("cv_url", ""))
        if st.button("Guardar Enlace CV"):
            if validar_url_segura(cv_link_input):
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
                        if k != limpiar_clave_firestore(user_doc_id) and isinstance(v, dict) and str(v.get("texto", "")).strip()
                    ]
                    if otros_aportes:
                        st.markdown("**Aportes de otros integrantes del equipo evaluador:**")
                        for ap in otros_aportes:
                            st.caption(f"👤 **{ap.get('email')}** ({ap.get('fecha', '')}): {ap.get('texto')}")

                mi_dev_guardada = ""
                clave_mia = limpiar_clave_firestore(user_doc_id)
                if isinstance(devs_map, dict) and clave_mia in devs_map:
                    mi_dev_guardada = devs_map[clave_mia].get("texto", "")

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
