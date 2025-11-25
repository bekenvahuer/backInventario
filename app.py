from flask import Flask, request, jsonify
from flask_cors import CORS
import pdfplumber
import json
import os
import tempfile
import re
from werkzeug.utils import secure_filename

app = Flask(__name__)

# Configuración CORS para producción con React/Vite
CORS(app, origins=[
    "http://localhost:5173",
    "http://127.0.0.1:5173", 
    "https://frontinventario-bpgc.onrender.com",  # Reemplaza con tu URL de frontend
    "https://*.onrender.com",
    "https://*.vercel.app"
])

# Configuración
UPLOAD_FOLDER = tempfile.gettempdir()
ALLOWED_EXTENSIONS = {'pdf'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

# Configuración para producción
app.config['JSON_SORT_KEYS'] = False
app.config['JSONIFY_PRETTYPRINT_REGULAR'] = False

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def extract_proveedor_from_pdf(pdf_path):
    """Extrae el nombre del proveedor del PDF"""
    proveedor = "Proveedor no identificado"
    
    try:
        with pdfplumber.open(pdf_path) as pdf:
            first_page = pdf.pages[0]
            text = first_page.extract_text()
            
            lines = text.split('\n')
            for line in lines:
                line = line.strip()
                if line and not any(keyword in line.upper() for keyword in 
                                  ['NIT', 'FACTURA', 'FECHA', 'ITEM', 'TOTAL', 'CÓDIGO', 'DESCRIPCIÓN']):
                    if len(line) > 3 and not any(char.isdigit() for char in line):
                        proveedor = line
                        break
                        
    except Exception as e:
        print(f"Error extrayendo proveedor: {e}")
    
    return proveedor

def extract_format_omega(pdf_path):
    """Extrae datos del formato OMEGA (primera factura)"""
    items = []
    
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                tables = page.extract_tables()
                
                for table in tables:
                    for row in table:
                        if (row and len(row) >= 7 and 
                            row[0] and str(row[0]).strip().isdigit()):
                            
                            items.append({
                                "item": str(row[0]).strip(),
                                "referencia": str(row[1]).strip() if row[1] else "",
                                "descripcion": str(row[2]).strip() if row[2] else "",
                                "unidad": str(row[3]).strip() if row[3] else "",
                                "cantidad": str(row[4]).strip() if row[4] else "",
                                "valor_unitario": str(row[5]).strip() if row[5] else "",
                                "valor_total": str(row[6]).strip() if row[6] else ""
                            })
    except Exception as e:
        print(f"Error en formato Omega: {e}")
    
    return items

def extract_format_nuevo(pdf_path):
    """Extrae datos del nuevo formato (como image.png)"""
    items = []
    
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                # Método 1: Extraer tablas
                tables = page.extract_tables()
                
                for table in tables:
                    for i, row in enumerate(table):
                        # Buscar filas con datos numéricos en las columnas de valor
                        if (row and len(row) >= 8 and 
                            any(str(cell).strip().replace('.', '').replace(',', '').isdigit() 
                                for cell in row[5:8] if cell)):
                            
                            # Verificar si es encabezado
                            if any(keyword in str(row[0]).upper() for keyword in ['CÓDIGO', 'CODIGO', 'EAN']):
                                continue
                            
                            # Extraer código interno de la descripción
                            descripcion = str(row[2]).strip() if row[2] else ""
                            codigo_interno = ""
                            
                            # Buscar patrón "número. código descripción"
                            match = re.search(r'\d+\.\s*(\d+)\s+(.+)', descripcion)
                            if match:
                                codigo_interno = match.group(1)
                                descripcion_limpia = match.group(2)
                            else:
                                descripcion_limpia = descripcion
                                # Buscar código en otras columnas
                                if row[1]:
                                    codigo_interno = str(row[1]).strip()
                            
                            # Limpiar y formatear valores numéricos
                            try:
                                unidades = str(row[4]).strip() if row[4] else "0"
                                valor_unitario = str(row[5]).strip() if row[5] else "0"
                                valor_total = str(row[6]).strip() if row[6] else "0"
                                
                                # Limpiar caracteres no numéricos excepto punto y coma
                                valor_unitario = re.sub(r'[^\d.,]', '', valor_unitario)
                                valor_total = re.sub(r'[^\d.,]', '', valor_total)
                                
                                # Reemplazar comas por puntos para decimales
                                valor_unitario = valor_unitario.replace(',', '.')
                                valor_total = valor_total.replace(',', '.')
                                
                            except:
                                valor_unitario = "0"
                                valor_total = "0"
                            
                            items.append({
                                "item": str(len(items) + 1),
                                "referencia": codigo_interno,
                                "descripcion": descripcion_limpia,
                                "unidad": str(row[3]).strip() if row[3] else "UN",
                                "cantidad": unidades,
                                "valor_unitario": valor_unitario,
                                "valor_total": valor_total
                            })
                
                # Método 2: Extraer por texto si las tablas no funcionan
                if not items:
                    text = page.extract_text()
                    lines = text.split('\n')
                    
                    for line in lines:
                        line = line.strip()
                        # Buscar líneas con patrones de productos
                        if (re.search(r'\d+\.\s*\d+\s+[A-Za-z]', line) and
                            any(keyword in line for keyword in ['.00', ',00'])):
                            
                            # Extraer datos usando regex
                            match = re.search(r'(\d+)\.\s*(\d+)\s+([A-Za-z\s]+)\s+(\d+)\s+([\d.,]+)\s+([\d.,]+)', line)
                            if match:
                                items.append({
                                    "item": match.group(1),
                                    "referencia": match.group(2),
                                    "descripcion": match.group(3).strip(),
                                    "unidad": "UN",
                                    "cantidad": match.group(4),
                                    "valor_unitario": match.group(5).replace(',', '.'),
                                    "valor_total": match.group(6).replace(',', '.')
                                })
                                
    except Exception as e:
        print(f"Error en formato nuevo: {e}")
    
    return items

def detect_format(pdf_path):
    """Detecta automáticamente el formato de la factura"""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            first_page = pdf.pages[0]
            text = first_page.extract_text().upper()
            
            # Buscar indicadores del formato nuevo
            if any(keyword in text for keyword in ['CÓDIGO EAN', 'CODIGO EAN', 'LISTA EMPAQUE', 'UNIDADES', 'U/M']):
                return "nuevo"
            # Buscar indicadores del formato Omega
            elif any(keyword in text for keyword in ['REFERENCIA', 'DESCRIPCIÓN', 'V. UNIT', 'VALOR TOTAL']):
                return "omega"
            else:
                return "omega"  # Por defecto
                
    except Exception as e:
        print(f"Error detectando formato: {e}")
        return "omega"

def extract_table_from_pdf(pdf_path):
    proveedor = extract_proveedor_from_pdf(pdf_path)
    
    # Detectar formato automáticamente
    formato = detect_format(pdf_path)
    print(f"Formato detectado: {formato}")
    
    if formato == "nuevo":
        items = extract_format_nuevo(pdf_path)
    else:
        items = extract_format_omega(pdf_path)
    
    return {
        "proveedor": proveedor,
        "items": items,
        "total_items": len(items),
        "formato_detectado": formato
    }

@app.route('/')
def home():
    return jsonify({
        "message": "Servidor de procesamiento de facturas PDF - MultiFormato",
        "status": "online",
        "version": "1.0.0",
        "endpoints": {
            "upload_pdf": "POST /upload-pdf",
            "health": "GET /health"
        }
    })

@app.route('/health')
def health():
    return jsonify({
        "status": "healthy",
        "service": "pdf-processor",
        "timestamp": "2024-01-01T00:00:00Z"  # En producción usar datetime
    })

@app.route('/upload-pdf', methods=['POST', 'OPTIONS'])
def upload_pdf():
    if request.method == 'OPTIONS':
        return '', 200
        
    if 'file' not in request.files:
        return jsonify({"error": "No se encontró el archivo"}), 400
    
    file = request.files['file']
    
    if file.filename == '':
        return jsonify({"error": "No se seleccionó ningún archivo"}), 400
    
    if file and allowed_file(file.filename):
        try:
            filename = secure_filename(file.filename)
            temp_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(temp_path)
            
            result = extract_table_from_pdf(temp_path)
            
            try:
                os.remove(temp_path)
            except:
                pass
            
            return jsonify({
                "success": True,
                "data": result,
                "message": "PDF procesado correctamente"
            })
            
        except Exception as e:
            try:
                os.remove(temp_path)
            except:
                pass
            return jsonify({
                "success": False,
                "error": f"Error procesando el archivo: {str(e)}"
            }), 500
    
    return jsonify({
        "success": False,
        "error": "Tipo de archivo no permitido. Solo se aceptan PDFs"
    }), 400

# Manejo de errores
@app.errorhandler(404)
def not_found(error):
    return jsonify({
        "success": False,
        "error": "Endpoint no encontrado"
    }), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({
        "success": False,
        "error": "Error interno del servidor"
    }), 500

@app.errorhandler(413)
def too_large(error):
    return jsonify({
        "success": False,
        "error": "Archivo demasiado grande. Máximo 16MB"
    }), 413

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)