import os
import shutil
import re
import json
import time
import threading
import requests
from flask import Flask, request, jsonify, send_from_directory, session, redirect, send_file
import pandas as pd
from datetime import datetime
from io import BytesIO

# Importamos la lógica de IA que ya creamos
from procesar_boletas import procesar_imagen_con_ia, inicializar_excel, ARCHIVO_EXCEL, CARPETA_BOLETAS, CARPETA_PROCESADAS

app = Flask(__name__, static_folder='landing_page', template_folder='landing_page')
app.secret_key = 'super_secret_bento_key_2026'

CLIENTES_EXCEL = "cumpleanos.xlsx"

# Factor de conversión de puntos (1.0 = 1 punto por cada S/. 1.00)
FACTOR_PUNTOS_POR_SOL = float(os.getenv("FACTOR_PUNTOS_POR_SOL", "1.0"))
WHATSAPP_API_URL = os.getenv("WHATSAPP_API_URL", "http://127.0.0.1:3000").rstrip("/")

def normalizar_numero_wsp(telefono):
    num_wsp = "".join(c for c in str(telefono or "").strip() if c.isdigit() or c == "+")
    if not num_wsp:
        return ""
    if not num_wsp.startswith("+"):
        if len(num_wsp) == 9:
            num_wsp = "+51" + num_wsp
        else:
            num_wsp = "+" + num_wsp
    return num_wsp

def enviar_whatsapp(telefono, mensaje, timeout=20):
    num_wsp = normalizar_numero_wsp(telefono)
    if not num_wsp:
        return False, "Número de teléfono inválido", ""
    try:
        resp = requests.post(
            f"{WHATSAPP_API_URL}/send",
            json={"numero": num_wsp, "mensaje": mensaje},
            timeout=timeout
        )
        try:
            body = resp.json()
        except Exception:
            body = {}
        if resp.status_code == 200 and body.get("success"):
            return True, "", num_wsp
        err_detail = body.get("error") or resp.text or f"HTTP {resp.status_code}"
        return False, err_detail, num_wsp
    except requests.exceptions.ConnectionError:
        return False, "Servicio WhatsApp apagado (puerto 3000)", num_wsp
    except requests.exceptions.Timeout:
        return False, "Tiempo de espera agotado en WhatsApp", num_wsp
    except Exception as e:
        return False, str(e), num_wsp

os.makedirs(CARPETA_BOLETAS, exist_ok=True)
os.makedirs(CARPETA_PROCESADAS, exist_ok=True)

def parse_monto_total(total_val):
    if pd.isna(total_val) or total_val is None:
        return 0.0
    s = str(total_val).replace('S/', '').replace('S/.', '').replace('$', '').replace(',', '').strip()
    match = re.search(r'(\d+(?:\.\d+)?)', s)
    return float(match.group(1)) if match else 0.0

def generar_detalle_items(df):
    if df.empty or 'Items comprados' not in df.columns:
        return pd.DataFrame(columns=[
            'Código identificador de boleta', 'Fecha de emisión', 'Identificador de comercio',
            'Nombres', 'Apellidos', 'DNI / CE', 'Celular / WhatsApp',
            'Cantidad', 'Producto / Item', 'Precio', 'Item Completo', 'Total compra'
        ])
    
    registros_detalle = []
    for _, row in df.iterrows():
        items_str = str(row.get('Items comprados', ''))
        if not items_str or items_str.lower() in ['nan', 'none', 'ninguno', '']:
            continue
            
        items_lista = [it.strip() for it in items_str.split(',') if it.strip()]
        for it in items_lista:
            cantidad = '1'
            precio = ''
            producto = it
            
            m_qty = re.match(r'^(\d+)\s*[xX]\s*(.*)$', producto)
            if m_qty:
                cantidad = m_qty.group(1)
                producto = m_qty.group(2).strip()
                
            m_price = re.search(r'\s*-\s*(?:S/?\.?\s*)?([\d\.,]+)$', producto)
            if m_price:
                precio = m_price.group(1)
                producto = producto[:m_price.start()].strip()
                
            registros_detalle.append({
                'Código identificador de boleta': row.get('Código identificador de boleta', ''),
                'Fecha de emisión': row.get('Fecha de emisión', ''),
                'Identificador de comercio': row.get('Identificador de comercio', ''),
                'Nombres': row.get('Nombres', ''),
                'Apellidos': row.get('Apellidos', ''),
                'DNI / CE': row.get('DNI / CE', ''),
                'Celular / WhatsApp': row.get('Celular / WhatsApp', ''),
                'Cantidad': cantidad,
                'Producto / Item': producto,
                'Precio': precio,
                'Item Completo': it,
                'Total compra': row.get('Total compra', '')
            })
            
    return pd.DataFrame(registros_detalle)

def autoajustar_columnas(writer):
    for sheetname in writer.sheets:
        ws = writer.sheets[sheetname]
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = col[0].column_letter
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 55)

def obtener_metricas_clientes(df):
    if df.empty or 'DNI / CE' not in df.columns:
        return []

    clientes_dict = {}
    hoy = datetime.now()

    for _, row in df.iterrows():
        dni = str(row.get('DNI / CE', '')).strip()
        if not dni or dni.lower() in ['nan', 'none', '']:
            continue

        monto = parse_monto_total(row.get('Total compra', 0))
        pts = row.get('Puntos Ganados')
        if pd.isna(pts) or pts is None or pts == '':
            pts = int(round(monto * FACTOR_PUNTOS_POR_SOL))
        else:
            try:
                pts = int(round(float(pts)))
            except:
                pts = int(round(monto * FACTOR_PUNTOS_POR_SOL))

        fecha_str = str(row.get('Fecha de emisión', '')).strip()
        fecha_obj = None
        for fmt in ('%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d', '%d/%m/%y'):
            try:
                fecha_obj = datetime.strptime(fecha_str, fmt)
                break
            except:
                pass

        if dni not in clientes_dict:
            clientes_dict[dni] = {
                'dni': dni,
                'nombres': str(row.get('Nombres', '')).strip(),
                'apellidos': str(row.get('Apellidos', '')).strip(),
                'nombre_completo': f"{row.get('Nombres', '')} {row.get('Apellidos', '')}".strip() or 'Cliente',
                'celular': str(row.get('Celular / WhatsApp', '')).strip(),
                'correo': str(row.get('Correo Electrónico', '')).strip(),
                'cumpleanos': str(row.get('Fecha de nacimiento', '')).strip(),
                'comercio': str(row.get('Identificador de comercio', '')).strip(),
                'total_compras': 0,
                'total_gastado': 0.0,
                'puntos_totales': 0,
                'items_list': [],
                'fechas': [],
                'ultima_fecha_obj': None
            }

        c = clientes_dict[dni]
        c['total_compras'] += 1
        c['total_gastado'] += monto
        c['puntos_totales'] += pts

        raw_items = str(row.get('Items comprados', '')).strip()
        if raw_items and raw_items.lower() not in ['nan', 'ninguno', 'none']:
            for it in raw_items.split(','):
                it_clean = it.strip()
                if it_clean:
                    dish = re.sub(r'^\d+\s*[xX]\s*', '', it_clean)
                    dish = re.sub(r'\s*-\s*(?:S/?\.?\s*)?[\d\.,]+$', '', dish).strip()
                    c['items_list'].append(dish or it_clean)

        if fecha_obj:
            c['fechas'].append(fecha_obj)
            if c['ultima_fecha_obj'] is None or fecha_obj > c['ultima_fecha_obj']:
                c['ultima_fecha_obj'] = fecha_obj

    resultado = []
    for dni, c in clientes_dict.items():
        plato_fav = 'Variado'
        if c['items_list']:
            from collections import Counter
            plato_fav = Counter(c['items_list']).most_common(1)[0][0]

        dias_inactivo = 0
        ultima_visita_str = 'Reciente'
        if c['ultima_fecha_obj']:
            dias_inactivo = max(0, (hoy - c['ultima_fecha_obj']).days)
            ultima_visita_str = c['ultima_fecha_obj'].strftime('%d/%m/%Y')

        resultado.append({
            'dni': c['dni'],
            'nombres': c['nombres'],
            'apellidos': c['apellidos'],
            'cliente': c['nombre_completo'],
            'celular': c['celular'],
            'correo': c['correo'],
            'cumpleanos': c['cumpleanos'],
            'comercio': c['comercio'],
            'total_compras': c['total_compras'],
            'total_gastado': round(c['total_gastado'], 2),
            'puntos': c['puntos_totales'],
            'plato_favorito': plato_fav,
            'ultima_visita': ultima_visita_str,
            'dias_inactivo': dias_inactivo
        })

    return resultado

# Estado en memoria para envíos de campaña masiva
campana_estado = {
    "activa": False,
    "total": 0,
    "enviados": 0,
    "errores": 0,
    "progreso": 0,
    "detalles": [],
    "mensaje_actual": "Inactivo"
}

# Usuarios multi-empresa. El key es el usuario y el value es la contraseña.
# El 'username' se usará para buscar dentro del "Identificador de comercio" de la boleta.
# 'admin' es el superusuario que ve todo.
USUARIOS_SISTEMA = {
    'bentobox': 'bento123',
    'kfc': 'kfc123',
    'starbucks': 'starbucks123',
    'admin': 'admin123'
}

SOLICITUDES_EXCEL = "solicitudes_demo.xlsx"
CONTACTO_RATE_LIMIT = {}
CLIENT_LOGOS_DIR = os.path.join('landing_page', 'uploads', 'logos')
CLIENT_BRANDING_FILE = "client_branding.json"
ALLOWED_LOGO_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.svg'}
os.makedirs(CLIENT_LOGOS_DIR, exist_ok=True)

def _get_active_client_key():
    username = (session.get('username') or 'bentobox').lower().strip()
    return 'bentobox' if username == 'admin' else username

def _load_branding():
    if os.path.exists(CLIENT_BRANDING_FILE):
        try:
            with open(CLIENT_BRANDING_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def _save_branding(data):
    with open(CLIENT_BRANDING_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

@app.route('/uploads/logos/<path:filename>')
def serve_client_logo(filename):
    return send_from_directory(CLIENT_LOGOS_DIR, filename)

@app.route('/api/client-logo', methods=['GET', 'POST', 'DELETE'])
def api_client_logo():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401

    client_key = _get_active_client_key()
    branding = _load_branding()

    if request.method == 'GET':
        info = branding.get(client_key, {})
        logo_file = info.get('logo_file')
        logo_url = None
        if logo_file and os.path.exists(os.path.join(CLIENT_LOGOS_DIR, logo_file)):
            logo_url = f"/uploads/logos/{logo_file}"
        return jsonify({
            "client_key": client_key,
            "client_name": info.get('client_name', 'BentoBox' if client_key == 'bentobox' else client_key.title()),
            "logo_url": logo_url
        })

    if request.method == 'DELETE':
        info = branding.get(client_key, {})
        old_file = info.get('logo_file')
        if old_file:
            old_path = os.path.join(CLIENT_LOGOS_DIR, old_file)
            if os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except Exception:
                    pass
            info.pop('logo_file', None)
            branding[client_key] = info
            _save_branding(branding)
        return jsonify({"success": True, "logo_url": None})

    # POST: subir nuevo logo del cliente
    file = request.files.get('logo')
    if not file or not file.filename:
        return jsonify({"error": "No se seleccionó ningún archivo de imagen."}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in ALLOWED_LOGO_EXTS:
        return jsonify({"error": "Formato no permitido. Usa PNG, JPG, WEBP o SVG."}), 400

    file_bytes = file.read()
    if len(file_bytes) > 5 * 1024 * 1024:
        return jsonify({"error": "El archivo supera el límite máximo de 5 MB."}), 400

    # Eliminar logo anterior del cliente si existía
    old_file = branding.get(client_key, {}).get('logo_file')
    if old_file:
        old_path = os.path.join(CLIENT_LOGOS_DIR, old_file)
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except Exception:
                pass

    safe_key = re.sub(r'[^a-z0-9_-]', '', client_key) or 'cliente'
    new_filename = f"{safe_key}_{int(time.time())}{ext}"
    save_path = os.path.join(CLIENT_LOGOS_DIR, new_filename)
    with open(save_path, 'wb') as out_f:
        out_f.write(file_bytes)

    branding[client_key] = {
        "client_name": branding.get(client_key, {}).get('client_name', 'BentoBox' if client_key == 'bentobox' else client_key.title()),
        "logo_file": new_filename
    }
    _save_branding(branding)

    return jsonify({
        "success": True,
        "logo_url": f"/uploads/logos/{new_filename}",
        "message": "Logo del cliente actualizado correctamente."
    })

@app.route('/')
def index():
    return send_from_directory('temanyo', 'index.html')

@app.route('/temanyo-assets/<path:filename>')
def temanyo_assets(filename):
    return send_from_directory(os.path.join('temanyo', 'assets'), filename)

@app.route('/privacidad')
def temanyo_privacidad():
    return send_from_directory('temanyo', 'privacidad.html')

@app.route('/terminos-temanyo')
def temanyo_terminos():
    return send_from_directory('temanyo', 'terminos.html')

@app.route('/bentobox')
def bentobox_landing():
    return send_from_directory('landing_page', 'index.html')

@app.route('/terminos')
@app.route('/aviso-de-privacidad')
def terminos():
    return send_from_directory('landing_page', 'terminos.html')

@app.route('/api/contacto', methods=['POST'])
def api_contacto():
    try:
        data = request.get_json(silent=True) or {}

        # Protección anti-spam (honeypot)
        if str(data.get('website_url', '')).strip():
            return jsonify({"success": True, "message": "Solicitud recibida."}), 200

        # Protección básica contra envíos repetidos desde la misma IP
        client_ip = request.headers.get('X-Forwarded-For', request.remote_addr or 'local').split(',')[0].strip()
        now_ts = time.time()
        recent = [t for t in CONTACTO_RATE_LIMIT.get(client_ip, []) if now_ts - t < 600]
        if len(recent) >= 5:
            return jsonify({"error": "Has enviado demasiadas solicitudes en pocos minutos. Intenta nuevamente más tarde."}), 429
        recent.append(now_ts)
        CONTACTO_RATE_LIMIT[client_ip] = recent

        nombre = str(data.get('nombre', '')).strip()
        negocio = str(data.get('negocio', '')).strip()
        rubro = str(data.get('rubro', '')).strip()
        correo = str(data.get('correo', '')).strip()
        telefono = str(data.get('telefono', '')).strip()
        mensaje = str(data.get('mensaje', '')).strip()
        privacidad = bool(data.get('privacidad', False))

        if len(nombre) < 2 or len(negocio) < 2 or not rubro:
            return jsonify({"error": "Completa tu nombre, nombre del negocio y rubro."}), 400
        if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]{2,}$', correo):
            return jsonify({"error": "Ingresa un correo electrónico válido."}), 400
        if len(re.sub(r'\D', '', telefono)) < 7:
            return jsonify({"error": "Ingresa un número de teléfono o WhatsApp válido."}), 400
        if not privacidad:
            return jsonify({"error": "Debes aceptar la política de privacidad para enviar tu solicitud."}), 400

        nuevo_lead = {
            "Fecha y hora": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
            "Nombre y apellido": nombre,
            "Nombre del negocio": negocio,
            "Rubro del negocio": rubro,
            "Correo electrónico": correo,
            "Teléfono / WhatsApp": telefono,
            "Mensaje": mensaje or "-",
            "Aceptó privacidad": "Sí"
        }

        if os.path.exists(SOLICITUDES_EXCEL):
            df_leads = pd.read_excel(SOLICITUDES_EXCEL)
        else:
            df_leads = pd.DataFrame(columns=list(nuevo_lead.keys()))

        df_leads = pd.concat([df_leads, pd.DataFrame([nuevo_lead])], ignore_index=True)
        with pd.ExcelWriter(SOLICITUDES_EXCEL, engine='openpyxl') as writer:
            df_leads.to_excel(writer, sheet_name='Solicitudes_Demo', index=False)
            autoajustar_columnas(writer)

        return jsonify({
            "success": True,
            "message": f"¡Gracias, {nombre.split()[0]}! Recibimos tu solicitud para {negocio}. Nuestro equipo se pondrá en contacto contigo muy pronto."
        }), 200
    except Exception as e:
        print(f"[ERROR /api/contacto]: {e}")
        return jsonify({"error": "Ocurrió un error interno al guardar tu solicitud. Intenta nuevamente."}), 500

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username').lower().strip()
        password = request.form.get('password')
        
        if username in USUARIOS_SISTEMA and USUARIOS_SISTEMA[username] == password:
            session['logged_in'] = True
            session['username'] = username
            return redirect('/admin')
        else:
            return redirect('/login?error=1')
    return send_from_directory('landing_page', 'login.html')

@app.route('/admin')
def admin():
    if not session.get('logged_in'):
        return redirect('/login')
    return send_from_directory('landing_page', 'admin.html')

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect('/login')

@app.route('/api/boletas')
def api_boletas():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401
    
    df = inicializar_excel()
    df = df.fillna('')
    
    username = session.get('username', '')
    if username != 'admin' and not df.empty and 'Identificador de comercio' in df.columns:
        # Filtra las boletas donde el identificador contenga el nombre de usuario (ej: 'bentobox')
        df = df[df['Identificador de comercio'].str.contains(username, case=False, na=False)]
        
    data = df.to_dict('records')
    data.reverse() # Invertir para que los más nuevos salgan primero
    return jsonify(data)

@app.route('/api/clientes')
def api_clientes():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401
        
    df = inicializar_excel()
    username = session.get('username', '')
    if username != 'admin' and not df.empty and 'Identificador de comercio' in df.columns:
        df = df[df['Identificador de comercio'].str.contains(username, case=False, na=False)]
        
    clientes = obtener_metricas_clientes(df)
    return jsonify(clientes)

@app.route('/api/reportes_ia', methods=['POST'])
def api_reportes_ia():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401

    data_req = request.get_json(silent=True) or {}
    filtro_rapido = str(data_req.get('filtro_rapido', '')).strip()
    prompt_usuario = str(data_req.get('prompt', '')).strip()

    df = inicializar_excel()
    username = session.get('username', '')
    if username != 'admin' and not df.empty and 'Identificador de comercio' in df.columns:
        df = df[df['Identificador de comercio'].str.contains(username, case=False, na=False)]

    clientes = obtener_metricas_clientes(df)
    if not clientes:
        return jsonify({"success": True, "criterio": "No hay clientes registrados en el sistema", "clientes": [], "total": 0})

    criterio = "Lista general de clientes"
    filtrados = clientes

    # 1. Filtros predefinidos de 1 clic
    if filtro_rapido == 'top_10_mes':
        filtrados = sorted(clientes, key=lambda x: x['total_gastado'], reverse=True)[:10]
        criterio = "Top 10 clientes con mayor consumo acumulado"
    elif filtro_rapido == 'vip':
        filtrados = [c for c in clientes if c['total_compras'] >= 3]
        filtrados = sorted(filtrados, key=lambda x: x['total_compras'], reverse=True)
        criterio = "Clientes VIP (3 o más compras registradas)"
    elif filtro_rapido == 'inactivos':
        filtrados = [c for c in clientes if c['dias_inactivo'] >= 20]
        filtrados = sorted(filtrados, key=lambda x: x['dias_inactivo'], reverse=True)
        criterio = "Clientes inactivos (más de 20 días sin registrar visitas)"
    elif filtro_rapido == 'mayor_consumo':
        filtrados = [c for c in clientes if c['total_gastado'] >= 100]
        filtrados = sorted(filtrados, key=lambda x: x['total_gastado'], reverse=True)
        criterio = "Clientes con consumo acumulado mayor o igual a S/. 100.00"
    elif filtro_rapido == 'mas_puntos':
        filtrados = sorted(clientes, key=lambda x: x['puntos'], reverse=True)
        criterio = "Clientes ordenados por mayor cantidad de puntos acumulados"
    elif filtro_rapido == 'todos':
        filtrados = clientes
        criterio = f"Todos los clientes ({len(clientes)} en total)"
    elif prompt_usuario:
        # Segmentación real con IA (Gemini Flash-Lite ~1-2s, interpreta exactamente lo que pide el usuario)
        try:
            import google.generativeai as genai
            api_key = os.getenv("GEMINI_API_KEY")
            if api_key:
                genai.configure(api_key=api_key)

            prompt_resumen = []
            for c in clientes:
                # Formato ISO para que la IA compare fechas con 100% de precisión
                ultima_iso = c['ultima_visita']
                try:
                    ultima_iso = datetime.strptime(c['ultima_visita'], '%d/%m/%Y').strftime('%Y-%m-%d')
                except Exception:
                    pass

                prompt_resumen.append({
                    "dni": str(c['dni']),
                    "nombre": c['cliente'],
                    "total_gastado": c['total_gastado'],
                    "compras": c['total_compras'],
                    "puntos": c['puntos'],
                    "plato_favorito": c['plato_favorito'],
                    "dias_inactivo": c['dias_inactivo'],
                    "ultima_visita": c['ultima_visita'],
                    "ultima_visita_iso": ultima_iso,
                    "cumpleanos": c.get('cumpleanos', '')
                })

            hoy_str = datetime.now().strftime('%Y-%m-%d')
            gemini_prompt = f"""
Eres un analista experto de CRM e inteligencia comercial.
Fecha de hoy (YYYY-MM-DD): {hoy_str}

Base de clientes en formato JSON:
{json.dumps(prompt_resumen, ensure_ascii=False)}

Petición exacta del usuario: "{prompt_usuario}"

Reglas estrictas de filtrado:
1. Respeta exactamente las cantidades y condiciones pedidas:
   - Si pide en singular (ej. "la última venta", "la última compra", "el cliente que más gastó", "el que tiene más puntos"), devuelve SOLO 1 DNI (el que mejor cumple).
   - Si pide una cantidad (ej. "los 3 mejores", "top 5"), devuelve como máximo esa cantidad ordenada de mayor a menor relevancia.
   - Si pide una condición numérica (ej. "más de 100 puntos", "gasto menor a 100", "2 compras"), filtra estrictamente los que cumplen esa condición.
   - Para comparar fechas recientes o antiguas, usa el campo "ultima_visita_iso" (YYYY-MM-DD) o "dias_inactivo" (menor dias_inactivo = compra más reciente).
   - Si ningún cliente cumple la condición, devuelve "dnis_seleccionados": [].
2. Devuelve ÚNICAMENTE un objeto JSON válido con este formato exacto:
{{
  "criterio": "Descripción breve y precisa en español del filtro aplicado",
  "dnis_seleccionados": ["DNI1"]
}}
"""
            model_ia = genai.GenerativeModel(
                'gemini-flash-lite-latest',
                generation_config={
                    "max_output_tokens": 1024,
                    "temperature": 0.0,
                    "response_mime_type": "application/json"
                }
            )
            resp = model_ia.generate_content(gemini_prompt)
            resp_text = resp.text.strip()
            resp_text = re.sub(r'^```json\s*', '', resp_text, flags=re.IGNORECASE)
            resp_text = re.sub(r'^```\s*', '', resp_text)
            resp_text = re.sub(r'\s*```$', '', resp_text)

            parsed = json.loads(resp_text)
            criterio = parsed.get("criterio", f"Resultados para: '{prompt_usuario}'")
            dnis = [str(d).strip() for d in parsed.get("dnis_seleccionados", [])]

            if dnis:
                dnis_set = set(dnis)
                clientes_by_dni = {str(c['dni']): c for c in clientes}
                filtrados = [clientes_by_dni[d] for d in dnis if d in clientes_by_dni]
                for c in clientes:
                    if str(c['dni']) in dnis_set and c not in filtrados:
                        filtrados.append(c)
            else:
                criterio = parsed.get("criterio") or f"No se encontraron clientes que coincidan exactamente con: '{prompt_usuario}'"
                filtrados = []
        except Exception as e:
            print(f"[ERROR Gemini Segmentación]: {e}")
            query_lower = prompt_usuario.lower()
            filtrados = [c for c in clientes if query_lower in c['cliente'].lower() or query_lower in c['plato_favorito'].lower()]
            criterio = f"Coincidencias encontradas para: '{prompt_usuario}' (modo respaldo)"

    return jsonify({
        "success": True,
        "criterio": criterio,
        "total": len(filtrados),
        "clientes": filtrados
    })

def ejecutar_campana_hilo(destinatarios, mensaje_template):
    global campana_estado
    campana_estado["activa"] = True
    campana_estado["total"] = len(destinatarios)
    campana_estado["enviados"] = 0
    campana_estado["errores"] = 0
    campana_estado["progreso"] = 0
    campana_estado["detalles"] = []

    for i, dest in enumerate(destinatarios):
        nombre = dest.get("nombres") or dest.get("cliente") or "Cliente"
        primer_nombre = nombre.split()[0].title()
        puntos = dest.get("puntos", 0)
        compras = dest.get("total_compras", 1)
        plato = dest.get("plato_favorito", "tu plato favorito")
        tel = str(dest.get("celular", "")).strip()

        # Reemplazo dinámico de variables
        texto = mensaje_template
        texto = texto.replace("{nombre}", primer_nombre)
        texto = texto.replace("{puntos}", str(puntos))
        texto = texto.replace("{compras}", str(compras))
        texto = texto.replace("{plato_favorito}", str(plato))

        campana_estado["mensaje_actual"] = f"Enviando a {primer_nombre} ({i+1}/{len(destinatarios)})..."

        enviado, error_msg, num_wsp = enviar_whatsapp(tel, texto, timeout=20)

        if enviado:
            campana_estado["enviados"] += 1
            campana_estado["detalles"].append({
                "nombre": primer_nombre,
                "telefono": num_wsp,
                "estado": "Enviado ✅",
                "hora": datetime.now().strftime("%H:%M:%S")
            })
        else:
            campana_estado["errores"] += 1
            campana_estado["detalles"].append({
                "nombre": primer_nombre,
                "telefono": num_wsp or tel,
                "estado": f"Error ❌ ({error_msg[:80]})",
                "hora": datetime.now().strftime("%H:%M:%S")
            })

        campana_estado["progreso"] = int(round(((i + 1) / len(destinatarios)) * 100))

        # Pausa humana antispam entre 3 y 4.5 segundos si no es el último
        if i < len(destinatarios) - 1:
            time.sleep(3.5)

    campana_estado["mensaje_actual"] = "Campaña completada"
    campana_estado["activa"] = False

@app.route('/api/enviar_campana', methods=['POST'])
def api_enviar_campana():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401

    if campana_estado["activa"]:
        return jsonify({"error": "Ya hay una campaña de envíos en progreso. Espera a que termine."}), 400

    data = request.get_json(silent=True) or {}
    destinatarios = data.get("destinatarios", [])
    mensaje_template = data.get("mensaje_template", "").strip()

    if not destinatarios:
        return jsonify({"error": "No has seleccionado ningún destinatario."}), 400
    if not mensaje_template:
        return jsonify({"error": "El mensaje no puede estar vacío."}), 400

    hilo = threading.Thread(target=ejecutar_campana_hilo, args=(destinatarios, mensaje_template))
    hilo.daemon = True
    hilo.start()

    return jsonify({"success": True, "message": "Campaña iniciada con éxito."})

@app.route('/api/campana_status', methods=['GET'])
def api_campana_status():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401
    return jsonify(campana_estado)

@app.route('/api/whatsapp_status', methods=['GET'])
def api_whatsapp_status():
    if not session.get('logged_in'):
        return jsonify({"error": "No autorizado"}), 401
    try:
        resp = requests.get(f"{WHATSAPP_API_URL}/status", timeout=2.5)
        if resp.status_code == 200:
            return jsonify(resp.json())
        return jsonify({
            "online": True,
            "ready": False,
            "state": "error",
            "qr": None,
            "error": f"Respuesta inesperada de WhatsApp ({resp.status_code})"
        })
    except requests.exceptions.ConnectionError:
        return jsonify({
            "online": False,
            "ready": False,
            "state": "offline",
            "qr": None,
            "error": "El servicio de WhatsApp (puerto 3000) está apagado en el servidor."
        })
    except Exception as e:
        return jsonify({
            "online": False,
            "ready": False,
            "state": "error",
            "qr": None,
            "error": str(e)
        })

@app.route('/api/exportar')
def exportar_boletas():
    if not session.get('logged_in'):
        return redirect('/login')
        
    df = inicializar_excel()
    username = session.get('username', '')
    
    if username != 'admin' and not df.empty and 'Identificador de comercio' in df.columns:
        df = df[df['Identificador de comercio'].str.contains(username, case=False, na=False)]
        
    if df.empty:
        return "No hay datos para exportar", 404

    # Generar el Excel en memoria con las tres hojas
    output = BytesIO()
    
    df_detalle = generar_detalle_items(df)
    
    df_usuarios = df.groupby('DNI / CE').agg(
        Nombres=('Nombres', 'first'),
        Apellidos=('Apellidos', 'first'),
        Celular=('Celular / WhatsApp', 'first'),
        Total_Compras=('DNI / CE', 'count'),
        Total_Gastado=('Total compra', lambda x: sum(parse_monto_total(i) for i in x)),
        Puntos_Totales=('Puntos Ganados', lambda x: sum(int(round(float(i or 0))) for i in x) if 'Puntos Ganados' in df.columns else 0),
        Producto_Mas_Pedido=('Items comprados', lambda x: x.mode()[0] if not x.mode().empty else "Ninguno")
    ).reset_index()

    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name='Boletas', index=False)
        df_detalle.to_excel(writer, sheet_name='Detalle_Productos', index=False)
        df_usuarios.to_excel(writer, sheet_name='Resumen_Usuarios', index=False)
        autoajustar_columnas(writer)
        
    output.seek(0)
    return send_file(output, download_name=f"boletas_{username}.xlsx", as_attachment=True)

@app.route('/submit', methods=['POST'])
def submit():
    try:
        nombres = request.form.get('nombres')
        apellidos = request.form.get('apellidos')
        dni = request.form.get('dni')
        telefono = request.form.get('telefono')
        correo = request.form.get('correo')
        cumpleanos = request.form.get('cumpleanos')
        boleta = request.files.get('boleta')

        if not all([nombres, apellidos, dni, telefono, correo, boleta]):
            return jsonify({"error": "Faltan datos obligatorios en el formulario"}), 400

        # Formatear fecha
        fecha_corta = ""
        if cumpleanos:
            if "-" in cumpleanos:
                partes = cumpleanos.split("-")
                fecha_corta = f"{partes[2]}/{partes[1]}"
            else:
                fecha_corta = cumpleanos

        # Asegurar que las carpetas existan
        os.makedirs(CARPETA_BOLETAS, exist_ok=True)
        os.makedirs(CARPETA_PROCESADAS, exist_ok=True)

        # Guardar la boleta físicamente
        filename = boleta.filename.replace(" ", "_")
        ruta_boleta = os.path.join(CARPETA_BOLETAS, filename)
        boleta.save(ruta_boleta)

        # Procesar con IA
        datos_ia = procesar_imagen_con_ia(ruta_boleta)
        identificador, fecha, tipo, observaciones, codigo, items, total, igv = datos_ia

        df_boletas = inicializar_excel()

        # Validación de duplicado
        if codigo != "No detectado" and "Código identificador de boleta" in df_boletas.columns:
            if not df_boletas[df_boletas["Código identificador de boleta"].astype(str) == str(codigo)].empty:
                os.remove(ruta_boleta) # Limpiar archivo
                return jsonify({"error": "Esta boleta ya fue registrada anteriormente."}), 400

        compras_previas = 0
        puntos_previos = 0
        if "DNI / CE" in df_boletas.columns:
            dni_prev = df_boletas[df_boletas["DNI / CE"].astype(str).str.strip() == str(dni).strip()]
            compras_previas = dni_prev.shape[0]
            if "Puntos Ganados" in dni_prev.columns:
                puntos_previos = int(pd.to_numeric(dni_prev["Puntos Ganados"], errors='coerce').fillna(0).sum())
        num_compra = compras_previas + 1

        monto_compra_num = parse_monto_total(total)
        puntos_ganados = int(round(monto_compra_num * FACTOR_PUNTOS_POR_SOL))
        puntos_totales = puntos_previos + puntos_ganados

        estado_satisfaccion = request.form.get('estado_satisfaccion', 'Excelente (100%)')
        q1 = request.form.get('encuesta_q1', '5')
        q2 = request.form.get('encuesta_q2', '5')
        q3 = request.form.get('encuesta_q3', '5')
        q4 = request.form.get('encuesta_q4', '5')
        q5 = request.form.get('encuesta_q5', '5')

        nuevo_registro = pd.DataFrame([{
            "Nombres": nombres,
            "Apellidos": apellidos,
            "DNI / CE": dni,
            "Celular / WhatsApp": telefono,
            "Correo Electrónico": correo,
            "Fecha de nacimiento": fecha_corta,
            "Archivo Boleta": filename,
            "Identificador de comercio": identificador,
            "Fecha de emisión": fecha,
            "Tipo de servicio": tipo,
            "Observaciones": observaciones,
            "Código identificador de boleta": codigo,
            "Items comprados": items,
            "Total compra": total,
            "Total IGV": igv,
            "Satisfacción Servicio": estado_satisfaccion,
            "Encuesta_Q1": q1,
            "Encuesta_Q2": q2,
            "Encuesta_Q3": q3,
            "Encuesta_Q4": q4,
            "Encuesta_Q5": q5,
            "Puntos Ganados": puntos_ganados
        }])
        
        df_boletas = pd.concat([df_boletas, nuevo_registro], ignore_index=True)
        
        # Agrupar por DNI para resumen de usuarios
        df_usuarios = df_boletas.groupby('DNI / CE').agg(
            Nombres=('Nombres', 'first'),
            Apellidos=('Apellidos', 'first'),
            Celular=('Celular / WhatsApp', 'first'),
            Total_Compras=('DNI / CE', 'count'),
            Total_Gastado=('Total compra', lambda x: sum(parse_monto_total(i) for i in x)),
            Puntos_Totales=('Puntos Ganados', lambda x: sum(int(round(float(i or 0))) for i in x)),
            Producto_Mas_Pedido=('Items comprados', lambda x: x.mode()[0] if not x.mode().empty else "Ninguno")
        ).reset_index()

        df_detalle = generar_detalle_items(df_boletas)
        with pd.ExcelWriter(ARCHIVO_EXCEL, engine='openpyxl') as writer:
            df_boletas.to_excel(writer, sheet_name='Boletas', index=False)
            df_detalle.to_excel(writer, sheet_name='Detalle_Productos', index=False)
            df_usuarios.to_excel(writer, sheet_name='Resumen_Usuarios', index=False)
            autoajustar_columnas(writer)

        # Mensaje informativo enriquecido con Puntos Reales Acumulados
        linea_recompensa = ""
        if num_compra == 1:
            linea_recompensa = "\n🎁 *Beneficio de bienvenida:* Tienes un 20% de descuento en tu próximo pedido por WhatsApp."
        elif num_compra == 2:
            linea_recompensa = "\n✨ ¡Gracias por tu segunda compra! Tu preferencia nos impulsa a seguir mejorando."
        elif num_compra == 5:
            linea_recompensa = "\n🎉 ¡Alcanzaste tu 5ta compra! Tienes una promoción especial para canjear por aquí."

        mensaje_wsp = (
            f"¡Hola {nombres}! 🍱 Tu boleta ha sido validada con éxito.\n\n"
            f"🧾 *Monto registrado:* S/. {monto_compra_num:.2f}\n"
            f"⭐ *Puntos ganados en esta compra:* +{puntos_ganados} pts\n"
            f"🏆 *Saldo total acumulado:* {puntos_totales} puntos\n"
            f"{linea_recompensa}\n"
            f"¡Sigue acumulando puntos para canjear platos y descuentos exclusivos en BentoBox!"
        )

        # Enviar WhatsApp en segundo plano para responder al cliente de inmediato y nunca bloquear Nginx/Flask
        if mensaje_wsp and telefono:
            def _enviar_wsp_registro(tel_dest, msg_dest):
                ok_wsp, err_wsp, _ = enviar_whatsapp(tel_dest, msg_dest, timeout=20)
                if not ok_wsp:
                    print(f"[ERROR] No se pudo enviar WhatsApp en registro: {err_wsp}")

            hilo_wsp = threading.Thread(target=_enviar_wsp_registro, args=(telefono, mensaje_wsp), daemon=True)
            hilo_wsp.start()
        
        # Mover a procesadas
        shutil.move(ruta_boleta, os.path.join(CARPETA_PROCESADAS, filename))

        return jsonify({
            "success": True, 
            "message": f"Promoción activada. ¡Has acumulado {puntos_ganados} puntos!",
            "puntos_ganados": puntos_ganados,
            "puntos_totales": puntos_totales,
            "whatsapp_enviado": True
        })

    except Exception as e:
        print(f"[ERROR] API Web: {e}")
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    is_debug = os.getenv("FLASK_DEBUG", "0") == "1"
    print(f"🚀 Iniciando Servidor Web Temanyo/Bentobox en http://0.0.0.0:5000 (debug={is_debug})")
    app.run(host='0.0.0.0', port=5000, debug=is_debug, threaded=True)
