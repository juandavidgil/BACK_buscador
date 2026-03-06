import os
import logging
import pyodbc
from flask import Flask, request, jsonify
from flask_cors import CORS

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

#CONEXION A LA BASE DE DATOS
def get_conn():
    server   = "sqldbs-vus-dt-qa.database.windows.net"
    database = "sqldb-vus-dt-qa"
    username = "useradmindba"
    password = "Colombia423*"
    driver   = "{ODBC Driver 17 for SQL Server}"

    conn_str = (
        f"DRIVER={driver};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={username};"
        f"PWD={password};"
        "Encrypt=yes;TrustServerCertificate=no;"
    )

    return pyodbc.connect(conn_str)


@app.route('/')
def index():
    return "API funcionando correctamente"

#INICIO DE SESION
@app.route('/login', methods=['POST'])
def login():
    try:
        data = request.json
        correo = data.get('correo')
        password = data.get('contraseña')

        if not correo or not password:
            return jsonify({"mensaje": "Correo y contraseña son requeridos"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_usuario, nombre, correo, contraseña
            FROM UsuarioBuscadorApp
            WHERE correo = ?
        """, (correo,))

        user = cursor.fetchone()

        cursor.close()
        conn.close()

        if not user:
            return jsonify({"mensaje": "Usuario no encontrado"}), 404

        id_usuario, nombre, correo_db, password_db = user

        if password != password_db:
            return jsonify({"mensaje": "Contraseña incorrecta"}), 401

        return jsonify({
            "mensaje": "Inicio de sesión exitoso",
            "usuario": {
                "id_usuario": id_usuario,
                "nombre": nombre,
                "correo": correo_db
            }
        }), 200

    except Exception as e:
        log.exception("Error en login")
        return jsonify({"error": str(e)}), 500

#CONEXION DINAMICA A LAS BASES
def get_conn_dinamica(base_id):
    conn_config = get_conn()
    cursor = conn_config.cursor()

    cursor.execute("""
        SELECT 
            b.motor,
            b.host,
            b.puerto,
            b.nombre_bd,
            c.usuario_bd,
            c.password_bd,
            c.extra
        FROM BasesBuscadorApp b
        JOIN CredencialesBD c ON b.id_base = c.id_base
        WHERE b.id_base = ?
    """, (base_id,))

    row = cursor.fetchone()

    cursor.close()
    conn_config.close()

    if not row:
        raise Exception("Base no encontrada")

    motor, host, puerto, nombre_bd, usuario, password, extra = row
    motor = motor.lower()

    if motor == "sqlserver":
        conn_str = (
            "DRIVER={ODBC Driver 17 for SQL Server};"
            f"SERVER={host};"
            f"DATABASE={nombre_bd};"
            f"UID={usuario};"
            f"PWD={password};"
            "TrustServerCertificate=no;"
        )

    elif motor == "informix":
        extra_dict = eval(extra) if extra else {}
        informix_server = extra_dict.get("server")

        if not informix_server:
            raise Exception("SERVERNAME requerido para Informix")

        conn_str = (
            "DRIVER={IBM INFORMIX ODBC DRIVER};"
            f"SERVER={informix_server};"
            f"HOST={host};"
            f"SERVICE={puerto};"
            f"DATABASE={nombre_bd};"
            f"UID={usuario};"
            f"PWD={password};"
            "PROTOCOL=onsoctcp;"
        )

    else:
        raise Exception("Motor no soportado")

    return pyodbc.connect(conn_str, timeout=5)




#BARRA DE BUSQUEDA
@app.route('/buscar', methods=['GET'])
def buscar():
    q = request.args.get('query', '').strip()
    modo = request.args.get('modo', 'tablas').lower()
    base_id = request.args.get('baseId')

    if not q or not base_id:
        return jsonify([]), 200

    try:
        # ================== 1. Conexión dinámica ==================
        conn = get_conn_dinamica(base_id)
        cur = conn.cursor()

        # ================== 2. Obtener motor ==================
        conn_config = get_conn()
        c = conn_config.cursor()
        c.execute(
            "SELECT motor FROM BasesBuscadorApp WHERE id_base = ?",
            (base_id,)
        )
        row = c.fetchone()
        if not row:
            return jsonify({"error": "Base no encontrada"}), 404

        motor = row[0].lower()
        c.close()
        conn_config.close()

        param = f"%{q}%"

        # ================== 3. SQL SERVER ==================
        if motor == "sqlserver":

            if modo == "tablas":
                sql = """
                SELECT 
                    TABLE_SCHEMA + '.' + TABLE_NAME AS tabla,
                    STRING_AGG(COLUMN_NAME, ', ') AS columnas
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME LIKE ?
                GROUP BY TABLE_SCHEMA, TABLE_NAME
                ORDER BY TABLE_SCHEMA, TABLE_NAME
                """

            elif modo == "columnas":
                sql = """
                SELECT 
                    TABLE_SCHEMA + '.' + TABLE_NAME AS tabla,
                    STRING_AGG(COLUMN_NAME, ', ') AS columnas
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE COLUMN_NAME LIKE ?
                GROUP BY TABLE_SCHEMA, TABLE_NAME
                ORDER BY TABLE_SCHEMA, TABLE_NAME
                """

            else:
                return jsonify({"error": "Modo inválido"}), 400

            cur.execute(sql, (param,))
            rows = cur.fetchall()

            resultados = [
                {
                    "Tabla": row[0],
                    "Columnas": row[1]
                }
                for row in rows
            ]

        # ================== 4. INFORMIX ==================
        elif motor == "informix":

            if modo == "tablas":
                sql = """
                SELECT
                    TRIM(t.tabname) AS tabla,
                    c.colname AS columna
                FROM systables t
                JOIN syscolumns c ON t.tabid = c.tabid
                WHERE t.tabtype = 'T'
                  AND t.tabname LIKE ?
                ORDER BY t.tabname, c.colno
                """

            elif modo == "columnas":
                sql = """
                SELECT
                    TRIM(t.tabname) AS tabla,
                    c.colname AS columna
                FROM systables t
                JOIN syscolumns c ON t.tabid = c.tabid
                WHERE c.colname LIKE ?
                ORDER BY t.tabname, c.colno
                """

            else:
                return jsonify({"error": "Modo inválido"}), 400

            cur.execute(sql, (param,))
            rows = cur.fetchall()

            # ---- Agrupación en Python (clave del problema) ----
            agrupado = {}

            for tabla, columna in rows:
                if tabla not in agrupado:
                    agrupado[tabla] = []
                agrupado[tabla].append(columna)

            resultados = [
                {
                    "Tabla": tabla,
                    "Columnas": ", ".join(columnas)
                }
                for tabla, columnas in agrupado.items()
            ]

        else:
            return jsonify({"error": "Motor no soportado"}), 400

        cur.close()
        conn.close()

        return jsonify(resultados), 200

    except Exception as e:
        log.exception("Error en búsqueda")
        return jsonify({
            "error": "Error consultando la base seleccionada",
            "detalle": str(e)
        }), 500

        
#PERMISOS DE LOS USUARIOS
@app.route("/basesUsuario/<int:id_usuario>", methods=["GET"])
def bases_usuario(id_usuario):
    try:
        conn = get_conn()
        cursor = conn.cursor()

        query = """
        SELECT
            ub.id_base,
            ub.id_usuario,
            b.nombre
        FROM UsuarioBasePermiso ub
        JOIN BasesBuscadorApp b 
        ON ub.id_base = b.id_base
        WHERE ub.id_usuario = ?
        """

        cursor.execute(query, (id_usuario,))
        rows = cursor.fetchall()

        bases = []
        for row in rows:
            bases.append({
                "id_usuario": row.id_usuario,
                "id_base": row.id_base,
                "nombre": row.nombre
            })

        cursor.close()
        conn.close()

        return jsonify(bases), 200

    except Exception as e:
        log.error(f"Error al obtener bases del usuario {id_usuario}: {str(e)}")
        return jsonify({"error": "Error al obtener bases del usuario"}), 500


        
# VERIFICAR CORREO PARA CAMBIAR CONTRASEÑA
@app.route('/verificarCorreo', methods=['POST'])
def verificarCorreo():
    try:
        data = request.json
        correo = data.get('correo')
    
        if not correo:
            return jsonify({"mensaje": "El correo es requerido"}),

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_usuario, nombre, correo, contraseña
            FROM UsuarioBuscadorApp
         WHERE correo = ?
        """, (correo,))

        user = cursor.fetchone()

        cursor.close()
        conn.close()
        if not user:
            return jsonify({"mensaje": "Usuario no encontrado"}), 404

        id_usuario, nombre, correo_db, password_db =  user

        return jsonify({
            "mensaje": "Inicio de sesión exitoso",
            "usuario": {
            "id_usuario": id_usuario,
            "nombre": nombre,
            "correo": correo_db
            }
        }), 200

    except Exception as e:
        log.exception("Error en login")
        return jsonify({"error": str(e)}), 500

#CAMBIAR CONTRASEÑA

@app.route('/cambiarContrasena/<int:id_usuario>', methods=['POST'])
def cambiar_contraseña(id_usuario):
    try:
        data = request.get_json()

        contraseña_actual = data.get('actual')
        contraseña_nueva = data.get('nueva')

        if not contraseña_actual or not contraseña_nueva:
            return jsonify({
                "mensaje": "La contraseña actual y la nueva son obligatorias"
            }), 400

        conn = get_conn()
        cursor = conn.cursor()

        # Verificar contraseña actual
        cursor.execute("""
            SELECT contraseña
            FROM UsuarioBuscadorApp
            WHERE id_usuario = ?
        """, (id_usuario,))

        row = cursor.fetchone()

        if not row:
            cursor.close()
            conn.close()
            return jsonify({"mensaje": "Usuario no encontrado"}), 404

        contraseña_db = row[0]

        if contraseña_actual != contraseña_db:
            cursor.close()
            conn.close()
            return jsonify({"mensaje": "La contraseña actual no es válida"}), 401

        # Actualizar contraseña
        cursor.execute("""
            UPDATE UsuarioBuscadorApp
            SET contraseña = ?
            WHERE id_usuario = ?
        """, (contraseña_nueva, id_usuario))

        conn.commit()
        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Contraseña actualizada correctamente"
        }), 200

    except Exception as e:
        log.exception("Error al cambiar contraseña")
        return jsonify({"error": str(e)}), 500


 #============================================== ADMINISTRADOR ==========================================================   
#CONSULTAR USUARIOS EN ADMINISTRADOR
@app.route('/usuarios', methods=['GET'])
def usuarios():

    try:
        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_usuario, nombre, correo, estado
            FROM UsuarioBuscadorApp
        """)

        rows = cursor.fetchall()

        cursor.close()
        conn.close()
        
        usuarios = [
            {"id_usuario": r[0], "nombre": r[1], "correo": r[2], "estado": r[3]}
            for r in rows
        ]

        return jsonify(usuarios), 200

    except Exception as e:
        log.exception("Error consultando usuarios")
        return jsonify({"error": str(e)}), 500
    


#REGISTRAR USUARIO EN ADMINISTRADOR
@app.route('/registrar', methods=['POST'])
def registrar():
    try:
        data = request.json

        nombre = data.get('nombre')
        correo = data.get('correo')
        contraseña = data.get('contraseña')
        estado = data.get('seleccion')

        # Validaciones básicas
        if not nombre or not correo or not contraseña:
            return jsonify({"mensaje": "Todos los campos son obligatorios"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        # Verificar si el correo ya existe
        cursor.execute("""
            SELECT 1
            FROM UsuarioBuscadorApp
            WHERE correo = ?
        """, (correo,))

        if cursor.fetchone():
            cursor.close()
            conn.close()
            return jsonify({"mensaje": "El correo ya está registrado"}), 409

        # Insertar usuario
        cursor.execute("""
            INSERT INTO UsuarioBuscadorApp (nombre, correo, contraseña, estado)
            VALUES (?, ?, ?, ?)
        """, (nombre, correo, contraseña, estado))

        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Usuario registrado correctamente",
            "usuario": {
                "nombre": nombre,
                "correo": correo,
                "contraseña": contraseña,
                "estado": estado
            }
        }), 201

    except Exception as e:
        log.exception("Error al registrar usuario")
        return jsonify({"error": str(e)}), 500

#ELIMINAR USUARIOS EN ADMINISTRADOR
@app.route('/eliminar', methods=['DELETE'])
def eliminar():
    try:
        # Leer JSON del body
        if not request.is_json:
            return jsonify({"error": "Se esperaba JSON en la solicitud"}), 400

        data = request.get_json()
        id_usuario = data.get('id_usuario')

        if not id_usuario:
            return jsonify({"error": "Se requiere id_usuario"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM UsuarioBuscadorApp WHERE id_usuario = ?", (id_usuario,))
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Usuario eliminado correctamente",
            "usuario": {"id_usuario": id_usuario}
        }), 200

    except Exception as e:
        log.exception("Error al eliminar el usuario")
        return jsonify({"error": str(e)}), 500


#INFORMACION DEL USUARIO PARA ACTUALIZAR DATOS
@app.route('/usuario/<int:id_usuario>', methods=['GET'])
def obtener_usuario(id_usuario):
    try:
        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_usuario, nombre, correo, contraseña, estado
            FROM UsuarioBuscadorApp
            WHERE id_usuario = ?
        """, (id_usuario,))


        row = cursor.fetchone()

        cursor.close()
        conn.close()

        if not row:
            return jsonify({"error": "Usuario no encontrado"}), 404

        return jsonify({
            "id_usuario": row[0],
            "nombre": row[1],
            "correo": row[2],
            "contraseña": row[3],
            "estado": row[4]
        }), 200

    except Exception as e:
        log.exception("Error obteniendo usuario")
        return jsonify({"error": str(e)}), 500

#ACTUALIZAR USUARIO EN ADMINISTRADOR
@app.route('/usuario/<int:id_usuario>', methods=['PUT'])
def actualizar_usuario(id_usuario):
    try:
        data = request.get_json()
        nombre = data.get("nombre")
        correo = data.get("correo")
        contraseña = data.get("contraseña")
        estado = data.get("seleccion")
        if not nombre or not correo:
            return jsonify({"error": "Nombre y correo son obligatorios"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            UPDATE UsuarioBuscadorApp
            SET nombre = ?, correo = ?, contraseña = ?, estado = ?
            WHERE id_usuario = ?
        """, (nombre, correo, contraseña, estado, id_usuario))

        conn.commit()
        cursor.close()
        conn.close()

        return jsonify({"mensaje": "Usuario actualizado correctamente"}), 200

    except Exception as e:
        log.exception("Error actualizando usuario")
        return jsonify({"error": str(e)}), 500
    



#INICIO DE SESION PARA ADMINISTRADOR
@app.route('/sesionAdministrador', methods=['POST'])
def sesionAdministrador():
    try:
        data = request.json
        correo = data.get('correo')
        password = data.get('contraseña')
       
        if not correo or not password:
            return jsonify({"mensaje": "Correo y contraseña son requeridos"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_usuario, nombre, correo, contraseña, estado
            FROM UsuarioBuscadorApp
            WHERE correo = ?
        """, (correo,))

        user = cursor.fetchone()

        cursor.close()
        conn.close()

        if not user:
            return jsonify({"mensaje": "Usuario no encontrado"}), 404

        id_usuario, nombre, correo_db, password_db, es_admin = user

        if password != password_db:
            return jsonify({"mensaje": "Contraseña incorrecta"}), 401

        if int(es_admin) !=1:
            return jsonify({
                "mensaje": "Acceso denegado. Usuario no es administrador"
            }), 403

        return jsonify({
            "mensaje": "Inicio de sesión exitoso",
            "usuario": {
                "id_usuario": id_usuario,
                "nombre": nombre,
                "correo": correo_db,
                "estado": True
            }
        }), 200

    except Exception as e:
        log.exception("Error en login")
        return jsonify({"error": "Error interno del servidor"}), 500



#CONSULTAR BASES EN ADMINISTRADOR
@app.route('/bases', methods=['GET'])
def bases():

    try:
        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_base, nombre, motor, host,puerto, nombre_bd, nombre, nombre
            FROM BasesBuscadorApp
        """)

        rows = cursor.fetchall()

        cursor.close()
        conn.close()
        
        bases = [
            {"id_base": r[0], "nombre": r[1], "motor": r[2], "host": r[3], "puerto": r[4], "nombre_bd": r[5]}
            for r in rows
        ]

        return jsonify(bases), 200

    except Exception as e:
        log.exception("Error consultando bases de datos")
        return jsonify({"error": str(e)}), 500
    

# REGISTRAR BASE DE DATOS + CREDENCIALES
@app.route('/registrarBD', methods=['POST'])
def registrar_bd():
    try:
        data = request.json

        nombre = data.get('nombre')
        motor = data.get('motor')
        host = data.get('host')
        puerto = data.get('port')
        nombre_bd = data.get('database')
        usuario_bd = data.get('username')
        password_bd = data.get('password')
        extra = data.get('extra')

        if not nombre or not motor:
            return jsonify({"mensaje": "Nombre y motor son obligatorios"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        #  Insertar base
        cursor.execute("""
            INSERT INTO dbo.BasesBuscadorApp
            (nombre, motor, host, puerto, nombre_bd)
            OUTPUT INSERTED.id_base
            VALUES (?, ?, ?, ?, ?)
        """, (nombre, motor, host, puerto, nombre_bd))

        id_base = cursor.fetchone()[0]

        #  Insertar credenciales
        cursor.execute("""
            INSERT INTO dbo.CredencialesBD
            (id_base, usuario_bd, password_bd, extra)
            VALUES (?, ?, ?, ?)
        """, (id_base, usuario_bd, password_bd, str(extra)))

        conn.commit()
        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Base de datos registrada correctamente",
            "id_base": id_base
        }), 201

    except Exception as e:
        log.exception("Error registrando base de datos")
        return jsonify({"error": str(e)}), 500
    
@app.route("/probarConexion", methods=["POST"])
def probar_conexion():
    data = request.get_json()

    if not data:
        return jsonify({"mensaje": "JSON inválido"}), 400

    motor = data.get("motor")
    host = data.get("host")
    port = data.get("port")
    database = data.get("database")
    username = data.get("username")
    password = data.get("password")
    extra = data.get("extra", {})



    if motor == "informix" and not port:
        return jsonify({"mensaje": "SERVICE (puerto) requerido para Informix"}), 400

    try:
        # ================= POSTGRES =================
        if motor == "postgres":
            conn = psycopg2.connect(
                host=host,
                port=int(port),
                dbname=database,
                user=username,
                password=password,
                connect_timeout=5
            )
            conn.close()

        # ================= SQL SERVER =================
        elif motor == "sqlserver":
            conn_str = (
                "DRIVER={ODBC Driver 17 for SQL Server};"
                f"SERVER={host};"
                f"DATABASE={database};"
                f"UID={username};"
                f"PWD={password};"
                "Encrypt=yes;"
                "TrustServerCertificate=no;"
            )
            conn = pyodbc.connect(conn_str, timeout=5)
            conn.close()

        # ================= INFORMIX =================
        elif motor == "informix":
            informix_server = extra.get("server")

            if not informix_server:
                return jsonify({
                    "mensaje": "Falta parámetro extra.server para Informix"
                }), 400

            conn_str = (
                "DRIVER={IBM INFORMIX ODBC DRIVER};"
                f"SERVER={informix_server};"
                f"HOST={host};"
                f"SERVICE={port};"
                f"DATABASE={database};"
                f"UID={username};"
                f"PWD={password};"
                "PROTOCOL=onsoctcp;"
            )

            conn = pyodbc.connect(conn_str, timeout=5)
            conn.close()

        else:
            return jsonify({"mensaje": "Motor no soportado"}), 400

        return jsonify({"mensaje": "Conexión exitosa"}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()

        return jsonify({
        "mensaje": "No se pudo conectar",
        "error": str(e)
    }), 500
    

#ELIMINAR USUARIOS EN ADMINISTRADOR
@app.route('/eliminarBase', methods=['DELETE'])
def eliminarBase():
    try:
        # Leer JSON del body
        if not request.is_json:
            return jsonify({"error": "Se esperaba JSON en la solicitud"}), 400

        data = request.get_json()
        id_base = data.get('id_base')

        if not id_base:
            return jsonify({"error": "Se requiere id_base"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM BasesBuscadorApp WHERE id_base = ?", (id_base,))
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Base eliminada correctamente",
            "base": {"id_base": id_base}
        }), 200

    except Exception as e:
        log.exception("Error al eliminar la base")
        return jsonify({"error": str(e)}), 500
    
#OBTENER ID DE LA BASE PARA EDITAR
@app.route('/base/<int:id_base>', methods=['GET'])
def obtener_base(id_base):
    try:
        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT 
                b.id_base,
                b.nombre,
                b.motor,
                b.host,
                b.puerto,
                b.nombre_bd,
                c.usuario_bd,
                c.password_bd,
                c.extra
            FROM BasesBuscadorApp b
            LEFT JOIN CredencialesBD c ON b.id_base = c.id_base
            WHERE b.id_base = ?
        """, (id_base,))

        row = cursor.fetchone()
        cursor.close()
        conn.close()

        if not row:
            return jsonify({"error": "Base no encontrada"}), 404

        return jsonify({
            "id_base": row[0],
            "nombre": row[1],
            "motor": row[2],
            "host": row[3],
            "puerto": row[4],
            "nombre_bd": row[5],
            "usuario_bd": row[6],
            "password_bd": row[7],
            "extra": row[8]
        }), 200

    except Exception as e:
        log.exception("Error obteniendo base")
        return jsonify({"error": str(e)}), 500
    

#EDITAR BASE EN ADMINISTRADOR
@app.route('/base/<int:id_base>', methods=['PUT'])
def actualizar_base(id_base):
    try:
        data = request.get_json()

        nombre = data.get('nombre')
        motor = data.get('motor')
        host = data.get('host')
        puerto = data.get('puerto')
        nombre_bd = data.get('nombre_bd')
        usuario_bd = data.get('usuario_bd')
        password_bd = data.get('password_bd')
        extra = data.get('extra')

        if not nombre or not motor:
            return jsonify({
                "error": "Nombre y motor son obligatorios"
            }), 400

        conn = get_conn()
        cursor = conn.cursor()

        # Actualizar base
        cursor.execute("""
            UPDATE BasesBuscadorApp
            SET nombre = ?, motor = ?, host = ?, puerto = ?, nombre_bd = ?
            WHERE id_base = ?
        """, (nombre, motor, host, puerto, nombre_bd, id_base))

        # Actualizar credenciales
        cursor.execute("""
            UPDATE CredencialesBD
            SET usuario_bd = ?, password_bd = ?, extra = ?
            WHERE id_base = ?
        """, (usuario_bd, password_bd, str(extra), id_base))

        conn.commit()
        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Base de datos actualizada correctamente"
        }), 200

    except Exception as e:
        log.exception("Error actualizando base")
        return jsonify({"error": str(e)}), 500
    



#CONSULTAR ASIGNACIONES EN ADMINSITRADOR
@app.route('/asignaciones', methods=['GET'])
def asignaciones():
    try:
        conn = get_conn()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT p.id_permiso, p.id_usuario, p.id_base, u.nombre as nombre_usuario, b.nombre as nombre_base
            FROM UsuarioBasePermiso p
            left join BasesBuscadorApp b
            on p.id_base = b.id_base
            left join UsuarioBuscadorApp u
            on p.id_usuario = u.id_usuario
        """)

        rows = cursor.fetchall()

        cursor.close()
        conn.close()

        permisos = [
            {"id_permiso": r[0], "i_dusuario": r[1], "id_base": r[2], "nombre_usuario": r[3], "nombre_base": r[4]}
            for r in rows
        ]

        return jsonify(permisos), 200
    
    except Exception as e:
        log.exception("Error consultando permisos")
        return jsonify({"error": str(e)}), 500




#ELIMINAR ASIGNACION EN ADMINSITRADOR
@app.route('/eliminarAsignacion', methods=['DELETE'])
def eliminarAsignacion():
    try:
        # Leer JSON del body
        if not request.is_json:
            return jsonify({"error": "Se esperaba JSON en la solicitud"}), 400

        data = request.get_json()
        id_permiso = data.get('id_permiso')

        if not id_permiso:
            return jsonify({"error": "Se requiere id_permiso"}), 400

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM UsuarioBasePermiso WHERE id_permiso = ?", (id_permiso,))
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({
            "mensaje": "Usuario eliminado correctamente",
            "usuario": {"id_permiso": id_permiso}
        }), 200

    except Exception as e:
        log.exception("Error al eliminar el permiso")
        return jsonify({"error": str(e)}), 500
    
    
#CONSULTAR ID DEL PERMISO PARA EDITAR
@app.route("/asignacion/<int:id_permiso>", methods=["GET"])
def obtener_asignacion(id_permiso):
    try:
        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id_permiso, id_usuario, id_base
            FROM UsuarioBasePermiso
            WHERE id_permiso = ?
        """, (id_permiso,))

        row = cursor.fetchone()
        cursor.close()
        conn.close()

        if not row:
            return jsonify({"error": "Asignación no encontrada"}), 404

        return jsonify({
            "id_permiso": row[0],
            "id_usuario": row[1],
            "id_base": row[2],
        }), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 500

#ACTUALIZAR ASIGNACION EN BUSCADOR
@app.route("/asignacion/<int:id_permiso>", methods=["PUT"])
def actualizar_asignacion(id_permiso):
    data = request.json

    conn = get_conn()
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE UsuarioBasePermiso
        SET id_usuario = ?, id_base = ?
        WHERE id_permiso = ?
    """, (
        data["id_usuario"],
        data["id_base"],
        id_permiso
    ))

    conn.commit()
    cursor.close()
    conn.close()

    return jsonify({"mensaje": "Asignación actualizada"}), 200






@app.route("/usuarios", methods=["GET"])
def listar_usuarios():
    conn = get_conn()
    cursor = conn.cursor()

    cursor.execute("SELECT id_usuario, nombre FROM UsuarioBuscadorApp")
    rows = cursor.fetchall()

    cursor.close()
    conn.close()

    return jsonify([
        {"id_usuario": r[0], "nombre": r[1]}
        for r in rows
    ])

@app.route("/bases", methods=["GET"])
def listar_bases():
    conn = get_conn()
    cursor = conn.cursor()

    cursor.execute("SELECT id_base, nombre FROM BasesBuscadorApp")
    rows = cursor.fetchall()

    cursor.close()
    conn.close()

    return jsonify([
        {"id_base": r[0], "nombre": r[1]}
        for r in rows
    ])










if __name__ == '__main__':
    app.run(host="127.0.0.1", port=5001, debug=False)

