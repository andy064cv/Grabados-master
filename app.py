import os, sqlite3, secrets, hashlib
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, render_template_string, request, redirect, url_for, session, flash, jsonify, send_from_directory, make_response
from werkzeug.utils import secure_filename
from xhtml2pdf import pisa
from io import BytesIO

BASE_DIR=os.path.dirname(os.path.abspath(__file__))
DB_PATH=os.path.join(BASE_DIR,'grabados_master.db')
UPLOAD_DIR=os.path.join(BASE_DIR,'static','uploads')
os.makedirs(UPLOAD_DIR, exist_ok=True)

app=Flask(__name__)
app.secret_key=os.getenv('SECRET_KEY','grabados_master_final_secret')
app.config['UPLOAD_FOLDER']=UPLOAD_DIR
app.config['MAX_CONTENT_LENGTH']=4*1024*1024
ALLOWED={'png','jpg','jpeg','webp','gif'}

def db():
    con=sqlite3.connect(DB_PATH)
    con.row_factory=sqlite3.Row
    return con

def h(p): return hashlib.sha256(p.encode()).hexdigest()

def init_db():
    con=db(); c=con.cursor()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS usuarios(
      id_usuario INTEGER PRIMARY KEY AUTOINCREMENT,nombre TEXT NOT NULL,apellidos TEXT DEFAULT '',email TEXT UNIQUE NOT NULL,
      contrasena TEXT NOT NULL,telefono TEXT DEFAULT '',tipo_usuario TEXT NOT NULL DEFAULT 'cliente',activo INTEGER DEFAULT 1,fecha TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS perfiles_compra(
      id_perfil INTEGER PRIMARY KEY AUTOINCREMENT,id_usuario INTEGER UNIQUE NOT NULL,nombre_completo TEXT,telefono TEXT,direccion TEXT,colonia TEXT,ciudad TEXT,estado TEXT,codigo_postal TEXT,referencias TEXT,
      FOREIGN KEY(id_usuario) REFERENCES usuarios(id_usuario) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS productos(
      id_producto INTEGER PRIMARY KEY AUTOINCREMENT,nombre TEXT NOT NULL,descripcion TEXT,material TEXT DEFAULT 'MDF',categoria TEXT DEFAULT 'Colección',precio REAL NOT NULL,stock INTEGER NOT NULL DEFAULT 0,emoji TEXT DEFAULT '🔑',imagen TEXT DEFAULT '',activo INTEGER DEFAULT 1,fecha TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS pedidos(
      id_pedido INTEGER PRIMARY KEY AUTOINCREMENT,id_usuario INTEGER NOT NULL,folio TEXT UNIQUE NOT NULL,fecha TEXT DEFAULT CURRENT_TIMESTAMP,total REAL NOT NULL,estado TEXT DEFAULT 'En proceso',entrega_estimada TEXT,
      nombre_completo TEXT,telefono TEXT,direccion TEXT,ciudad TEXT,estado_envio TEXT,codigo_postal TEXT,rfc TEXT,razon_social TEXT,regimen_fiscal TEXT,requiere_factura INTEGER DEFAULT 0, metodo_pago TEXT DEFAULT '', tarjeta_ultimos TEXT DEFAULT '', autorizacion_pago TEXT DEFAULT '',
      FOREIGN KEY(id_usuario) REFERENCES usuarios(id_usuario));
    CREATE TABLE IF NOT EXISTS detalle_pedidos(
      id_detalle INTEGER PRIMARY KEY AUTOINCREMENT,id_pedido INTEGER NOT NULL,id_producto INTEGER,nombre TEXT NOT NULL,cantidad INTEGER NOT NULL,precio_unitario REAL NOT NULL,tipo TEXT DEFAULT 'producto',
      FOREIGN KEY(id_pedido) REFERENCES pedidos(id_pedido) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS cotizaciones(
      id_cotizacion INTEGER PRIMARY KEY AUTOINCREMENT,id_usuario INTEGER,folio TEXT UNIQUE,descripcion TEXT,material TEXT,cantidad INTEGER,precio_unitario REAL,total REAL,fecha TEXT DEFAULT CURRENT_TIMESTAMP,
      FOREIGN KEY(id_usuario) REFERENCES usuarios(id_usuario));
    CREATE TABLE IF NOT EXISTS mensajes(
      id_mensaje INTEGER PRIMARY KEY AUTOINCREMENT,nombre TEXT,email TEXT,telefono TEXT,mensaje TEXT,fecha TEXT DEFAULT CURRENT_TIMESTAMP,estado TEXT DEFAULT 'Nuevo');
    ''')
    # Actualiza bases antiguas sin borrar información
    cols=[r['name'] for r in c.execute("PRAGMA table_info(pedidos)").fetchall()]
    if 'metodo_pago' not in cols: c.execute("ALTER TABLE pedidos ADD COLUMN metodo_pago TEXT DEFAULT ''")
    if 'tarjeta_ultimos' not in cols: c.execute("ALTER TABLE pedidos ADD COLUMN tarjeta_ultimos TEXT DEFAULT ''")
    if 'autorizacion_pago' not in cols: c.execute("ALTER TABLE pedidos ADD COLUMN autorizacion_pago TEXT DEFAULT ''")
    if c.execute('SELECT COUNT(*) n FROM usuarios').fetchone()['n']==0:
        c.executemany('INSERT INTO usuarios(nombre,apellidos,email,contrasena,telefono,tipo_usuario) VALUES(?,?,?,?,?,?)',[
            ('Cliente','Demo','cliente@mail.com',h('123456'),'8112345678','cliente'),
            ('Proveedor','Demo','proveedor@mail.com',h('123456'),'8112345678','proveedor'),
            ('Admin','Master','admin@mail.com',h('123456'),'8112345678','admin')])
    if c.execute('SELECT COUNT(*) n FROM productos').fetchone()['n']==0:
        productos=[
          ('Goku','Llavero estilo chiquito de colección.','MDF','Superhéroes',45,20,'🐉',''),
          ('Stitch','Llavero colorido de personaje.','Acrílico','Personajes',55,20,'👽',''),
          ('Pikachu','Diseño amarillo para fans.','MDF','Personajes',45,30,'⚡',''),
          ('Naruto','Llavero anime grabado.','Acrílico','Anime',55,12,'🍥',''),
          ('Batman','Diseño oscuro de colección.','MDF','Superhéroes',50,15,'🦇',''),
          ('Spiderman','Llavero rojo con diseño juvenil.','Acrílico','Superhéroes',60,18,'🕷️',''),
          ('Mario Bros','Llavero gamer clásico.','MDF','Videojuegos',45,22,'🍄',''),
          ('Minecraft','Diseño tipo bloque personalizado.','MDF','Videojuegos',45,25,'🟩',''),
          ('Hello Kitty','Llavero tierno para regalo.','Acrílico','Personajes',55,14,'🎀',''),
          ('Metal Premium','Llavero metálico con grabado elegante.','Metal','Premium',95,8,'🏅','')]
        c.executemany('INSERT INTO productos(nombre,descripcion,material,categoria,precio,stock,emoji,imagen) VALUES(?,?,?,?,?,?,?,?)',productos)
    con.commit(); con.close()

def current_user():
    uid=session.get('user_id')
    if not uid: return None
    con=db(); u=con.execute('SELECT * FROM usuarios WHERE id_usuario=? AND activo=1',(uid,)).fetchone(); con.close()
    return dict(u) if u else None

@app.context_processor
def inject():
    cart=session.get('cart',[])
    return {'usuario':current_user(),'cart_count':sum(int(i.get('cantidad',0)) for i in cart)}

def login_required(role=None):
    def deco(fn):
        @wraps(fn)
        def wrap(*a,**kw):
            u=current_user()
            if not u:
                flash('Inicia sesión para continuar.','err')
                return redirect(url_for('login',next=request.path))
            if role and u['tipo_usuario']!=role:
                flash('No tienes permiso para entrar a esa sección.','err')
                return redirect(url_for('index'))
            return fn(*a,**kw)
        return wrap
    return deco

def allowed(filename):
    return '.' in filename and filename.rsplit('.',1)[1].lower() in ALLOWED

def product_img_path(file):
    if file and file.filename and allowed(file.filename):
        name=secure_filename(file.filename)
        name=f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}_{name}"
        file.save(os.path.join(UPLOAD_DIR,name))
        return f'/static/uploads/{name}'
    return ''

def all_products(search='',cat=''):
    con=db()
    q='SELECT * FROM productos WHERE activo=1'; params=[]
    if search:
        q+=' AND (lower(nombre) LIKE ? OR lower(material) LIKE ? OR lower(categoria) LIKE ?)'; s=f'%{search.lower()}%'; params += [s,s,s]
    if cat:
        q+=' AND categoria=?'; params.append(cat)
    q+=' ORDER BY id_producto DESC'
    rows=[dict(r) for r in con.execute(q,params).fetchall()]
    cats=[r['categoria'] for r in con.execute('SELECT DISTINCT categoria FROM productos WHERE activo=1 ORDER BY categoria').fetchall()]
    con.close(); return rows,cats

@app.route('/')
def index():
    productos,categorias=all_products(request.args.get('q',''),request.args.get('cat',''))
    return render_template('index.html',productos=productos,categorias=categorias,q=request.args.get('q',''),cat=request.args.get('cat',''))

@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        email=request.form.get('email','').strip().lower(); password=request.form.get('password',''); tipo=request.form.get('tipo_usuario','cliente')
        con=db(); u=con.execute('SELECT * FROM usuarios WHERE email=? AND contrasena=? AND tipo_usuario=? AND activo=1',(email,h(password),tipo)).fetchone(); con.close()
        if u:
            session['user_id']=u['id_usuario']; session.permanent=True
            flash(f'Bienvenido {u["nombre"]}.','ok')
            nxt=request.args.get('next') or url_for('index')
            if tipo=='admin': nxt=url_for('admin')
            elif tipo=='proveedor': nxt=url_for('proveedor')
            return redirect(nxt)
        flash('Correo, contraseña o tipo de usuario incorrecto.','err')
    return render_template('login.html')

@app.route('/registro',methods=['POST'])
def registro():
    nombre=request.form.get('nombre','').strip(); apellidos=request.form.get('apellidos','').strip(); email=request.form.get('email','').strip().lower(); tel=''.join(ch for ch in request.form.get('telefono','') if ch.isdigit())[:10]
    password=request.form.get('password',''); confirm=request.form.get('confirm',''); tipo=request.form.get('tipo_usuario','cliente')
    if not nombre or not email or '@' not in email or len(tel)!=10 or len(password)<6 or password!=confirm:
        flash('Revisa los datos: correo válido, teléfono de 10 dígitos y contraseña mínima de 6 caracteres.','err'); return redirect(url_for('login'))
    try:
        con=db(); con.execute('INSERT INTO usuarios(nombre,apellidos,email,contrasena,telefono,tipo_usuario) VALUES(?,?,?,?,?,?)',(nombre,apellidos,email,h(password),tel,tipo)); con.commit(); con.close()
        flash('Cuenta creada. Ahora inicia sesión.','ok')
    except sqlite3.IntegrityError: flash('Ese correo ya está registrado.','err')
    return redirect(url_for('login'))

@app.route('/logout')
def logout():
    session.pop('user_id',None); flash('Sesión cerrada.','ok'); return redirect(url_for('index'))

@app.route('/carrito')
def carrito():
    return render_template('carrito.html',items=session.get('cart',[]),total=sum(float(i['precio'])*int(i['cantidad']) for i in session.get('cart',[])))

@app.route('/carrito/agregar/<int:pid>',methods=['POST'])
def add_cart(pid):
    qty=max(1,int(request.form.get('cantidad',1)))
    con=db(); p=con.execute('SELECT * FROM productos WHERE id_producto=? AND activo=1',(pid,)).fetchone(); con.close()
    if not p: flash('Producto no encontrado.','err'); return redirect(url_for('index'))
    cart=session.get('cart',[])
    current=sum(i['cantidad'] for i in cart if i.get('tipo')=='producto' and i.get('id_producto')==pid)
    if current+qty > p['stock']:
        flash(f'Stock insuficiente. Solo quedan {p["stock"]} unidades de {p["nombre"]}.','err'); return redirect(url_for('index'))
    found=False
    for i in cart:
        if i.get('tipo')=='producto' and i.get('id_producto')==pid:
            i['cantidad'] += qty; found=True
    if not found:
        cart.append({'tipo':'producto','id_producto':pid,'nombre':p['nombre'],'precio':float(p['precio']),'cantidad':qty,'emoji':p['emoji'],'imagen':p['imagen'],'stock':p['stock']})
    session['cart']=cart; session.modified=True
    flash(f'{p["nombre"]} agregado al carrito.','ok')
    return redirect(request.referrer or url_for('index'))

@app.route('/carrito/qty/<int:index>/<op>')
def cart_qty(index,op):
    cart=session.get('cart',[])
    if 0<=index<len(cart):
        item=cart[index]
        if op=='plus':
            if item.get('tipo')=='producto':
                con=db(); p=con.execute('SELECT stock FROM productos WHERE id_producto=?',(item['id_producto'],)).fetchone(); con.close()
                if p and item['cantidad']>=p['stock']: flash('No hay más stock disponible.','err')
                else: item['cantidad']+=1
            else: item['cantidad']+=1
        elif op=='minus': item['cantidad']-=1
        if item['cantidad']<=0: cart.pop(index)
    session['cart']=cart; session.modified=True; return redirect(url_for('carrito'))

@app.route('/carrito/eliminar/<int:index>')
def cart_del(index):
    cart=session.get('cart',[])
    if 0<=index<len(cart): cart.pop(index)
    session['cart']=cart; session.modified=True; return redirect(url_for('carrito'))

@app.route('/carrito/vaciar')
def cart_clear():
    session['cart']=[]; flash('Carrito vaciado.','ok'); return redirect(url_for('carrito'))

@app.route('/personalizar',methods=['GET','POST'])
def personalizar():
    if request.method=='POST':
        desc=request.form.get('descripcion','').strip(); material=request.form.get('material','MDF'); qty=max(1,int(request.form.get('cantidad',1)))
        base={'MDF':55,'Acrílico':70,'Metal':115}.get(material,60)
        extra=20 if len(desc)>80 else 0
        unit=base+extra; total=unit*qty
        folio='COT-'+datetime.now().strftime('%Y%m%d%H%M%S')
        u=current_user(); uid=u['id_usuario'] if u else None
        con=db(); con.execute('INSERT INTO cotizaciones(id_usuario,folio,descripcion,material,cantidad,precio_unitario,total) VALUES(?,?,?,?,?,?,?)',(uid,folio,desc,material,qty,unit,total)); con.commit(); con.close()
        cart=session.get('cart',[]); cart.append({'tipo':'personalizado','id_producto':None,'nombre':f'Personalizado {material}','precio':float(unit),'cantidad':qty,'emoji':'✨','imagen':'','descripcion':desc,'folio':folio})
        session['cart']=cart; session.modified=True
        flash(f'Cotización {folio} agregada al carrito.','ok')
        return redirect(url_for('carrito'))
    return render_template('personalizar.html')

@app.route('/contacto',methods=['GET','POST'])
def contacto():
    if request.method=='POST':
        con=db(); con.execute('INSERT INTO mensajes(nombre,email,telefono,mensaje) VALUES(?,?,?,?)',(request.form.get('nombre'),request.form.get('email'),request.form.get('telefono'),request.form.get('mensaje'))); con.commit(); con.close()
        flash('Mensaje enviado correctamente.','ok'); return redirect(url_for('contacto'))
    return render_template('contacto.html')

@app.route('/checkout',methods=['GET','POST'])
@login_required('cliente')
def checkout():
    cart=session.get('cart',[])
    if not cart: flash('Tu carrito está vacío.','err'); return redirect(url_for('index'))
    u=current_user(); con=db(); perfil=con.execute('SELECT * FROM perfiles_compra WHERE id_usuario=?',(u['id_usuario'],)).fetchone()
    if request.method=='POST':
        # validar stock antes de confirmar
        for item in cart:
            if item.get('tipo')=='producto':
                p=con.execute('SELECT stock,nombre FROM productos WHERE id_producto=? AND activo=1',(item['id_producto'],)).fetchone()
                if not p or item['cantidad']>p['stock']:
                    con.close(); flash(f'Stock insuficiente para {item["nombre"]}.','err'); return redirect(url_for('carrito'))
        nombre=request.form.get('nombre_completo','').strip(); tel=request.form.get('telefono','').strip(); direccion=request.form.get('direccion','').strip(); ciudad=request.form.get('ciudad','').strip(); estado=request.form.get('estado','').strip(); cp=request.form.get('codigo_postal','').strip()
        numero=''.join(ch for ch in request.form.get('numero_tarjeta','') if ch.isdigit())
        venc=request.form.get('vencimiento','').strip(); cvv=''.join(ch for ch in request.form.get('cvv','') if ch.isdigit())
        titular=request.form.get('nombre_titular','').strip()
        if not nombre or not tel or not direccion or not ciudad or not estado or not cp:
            flash('Completa los datos de envío.','err'); return redirect(url_for('checkout'))
        if not titular or len(numero)<13 or len(numero)>19 or len(venc)!=5 or '/' not in venc or len(cvv)<3:
            flash('Revisa los datos de pago.','err'); return redirect(url_for('checkout'))
        if request.form.get('guardar_info')=='on':
            con.execute('INSERT INTO perfiles_compra(id_usuario,nombre_completo,telefono,direccion,colonia,ciudad,estado,codigo_postal,referencias) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id_usuario) DO UPDATE SET nombre_completo=excluded.nombre_completo,telefono=excluded.telefono,direccion=excluded.direccion,colonia=excluded.colonia,ciudad=excluded.ciudad,estado=excluded.estado,codigo_postal=excluded.codigo_postal,referencias=excluded.referencias',
                        (u['id_usuario'],nombre,tel,direccion,request.form.get('colonia',''),ciudad,estado,cp,request.form.get('referencias','')))
        total=sum(float(i['precio'])*int(i['cantidad']) for i in cart); folio='GM-'+datetime.now().strftime('%Y%m%d%H%M%S')
        entrega=(datetime.now()+timedelta(days=4)).strftime('%d/%m/%Y')
        autorizacion='AUT-'+secrets.token_hex(4).upper()
        cur=con.cursor(); cur.execute('INSERT INTO pedidos(id_usuario,folio,total,entrega_estimada,nombre_completo,telefono,direccion,ciudad,estado_envio,codigo_postal,rfc,razon_social,regimen_fiscal,requiere_factura,metodo_pago,tarjeta_ultimos,autorizacion_pago) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
          (u['id_usuario'],folio,total,entrega,nombre,tel,direccion,ciudad,estado,cp,request.form.get('rfc',''),request.form.get('razon_social',''),request.form.get('regimen_fiscal',''),1 if request.form.get('factura')=='on' else 0,request.form.get('metodo_pago','Tarjeta'),numero[-4:],autorizacion))
        oid=cur.lastrowid
        for item in cart:
            cur.execute('INSERT INTO detalle_pedidos(id_pedido,id_producto,nombre,cantidad,precio_unitario,tipo) VALUES(?,?,?,?,?,?)',(oid,item.get('id_producto'),item['nombre'],item['cantidad'],item['precio'],item['tipo']))
            if item.get('tipo')=='producto': cur.execute('UPDATE productos SET stock=stock-? WHERE id_producto=?',(item['cantidad'],item['id_producto']))
        con.commit(); con.close(); session['cart']=[]; session.modified=True
        return render_template('compra_exitosa.html',folio=folio,entrega=entrega,total=total)
    con.close()
    return render_template('checkout.html',items=cart,total=sum(float(i['precio'])*int(i['cantidad']) for i in cart),perfil=perfil)

@app.route('/mis-pedidos')
@login_required('cliente')
def mis_pedidos():
    u=current_user(); con=db(); pedidos=[dict(r) for r in con.execute('SELECT * FROM pedidos WHERE id_usuario=? ORDER BY id_pedido DESC',(u['id_usuario'],)).fetchall()]; con.close()
    return render_template('mis_pedidos.html',pedidos=pedidos)

@app.route('/pedido/<folio>')
@login_required()
def pedido_detalle(folio):
    u=current_user(); con=db(); p=con.execute('SELECT * FROM pedidos WHERE folio=?',(folio,)).fetchone()
    if not p or (u['tipo_usuario']=='cliente' and p['id_usuario']!=u['id_usuario']):
        con.close(); flash('Pedido no encontrado.','err'); return redirect(url_for('index'))
    items=[dict(r) for r in con.execute('SELECT * FROM detalle_pedidos WHERE id_pedido=?',(p['id_pedido'],)).fetchall()]; con.close()
    return render_template('pedido_detalle.html',p=p,items=items)

@app.route('/factura/<folio>')
@login_required()
def factura(folio):
    u = current_user()
    con = db()
    p = con.execute('SELECT * FROM pedidos WHERE folio=?', (folio,)).fetchone()

    if not p or (u['tipo_usuario'] == 'cliente' and p['id_usuario'] != u['id_usuario']):
        con.close()
        return 'No encontrado', 404

    items = [
        dict(r) for r in con.execute(
            'SELECT * FROM detalle_pedidos WHERE id_pedido=?',
            (p['id_pedido'],)
        ).fetchall()
    ]

    con.close()

    html = render_template('factura.html', p=p, items=items)

    pdf = BytesIO()
    pisa.CreatePDF(html, dest=pdf)
    pdf.seek(0)

    response = make_response(pdf.read())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename=Factura_{folio}.pdf'

    return response

@app.route('/producto/guardar',methods=['POST'])
@login_required()
def guardar_producto():
    u=current_user()
    if u['tipo_usuario'] not in ('admin','proveedor'): flash('No autorizado.','err'); return redirect(url_for('index'))
    pid=request.form.get('id_producto')
    nombre=request.form.get('nombre','').strip(); precio=float(request.form.get('precio') or 0); stock=int(request.form.get('stock') or 0)
    if not nombre or precio<=0: flash('Completa nombre y precio.','err'); return redirect(request.referrer or url_for('admin'))
    img=product_img_path(request.files.get('imagen'))
    con=db()
    if pid:
        old=con.execute('SELECT imagen FROM productos WHERE id_producto=?',(pid,)).fetchone()
        final_img=img or request.form.get('imagen_actual','') or (old['imagen'] if old else '')
        con.execute('UPDATE productos SET nombre=?,descripcion=?,material=?,categoria=?,precio=?,stock=?,emoji=?,imagen=?,activo=1 WHERE id_producto=?',(nombre,request.form.get('descripcion'),request.form.get('material'),request.form.get('categoria'),precio,stock,request.form.get('emoji') or '🔑',final_img,pid))
        flash('Producto editado.','ok')
    else:
        con.execute('INSERT INTO productos(nombre,descripcion,material,categoria,precio,stock,emoji,imagen) VALUES(?,?,?,?,?,?,?,?)',(nombre,request.form.get('descripcion'),request.form.get('material'),request.form.get('categoria'),precio,stock,request.form.get('emoji') or '🔑',img))
        flash('Producto agregado.','ok')
    con.commit(); con.close(); return redirect(request.referrer or url_for('admin'))

@app.route('/producto/borrar/<int:pid>')
@login_required()
def borrar_producto(pid):
    u=current_user()
    if u['tipo_usuario'] not in ('admin','proveedor'): flash('No autorizado.','err'); return redirect(url_for('index'))
    con=db(); con.execute('UPDATE productos SET activo=0 WHERE id_producto=?',(pid,)); con.commit(); con.close(); flash('Producto borrado del catálogo.','ok')
    return redirect(request.referrer or url_for('admin'))

def dashboard_data():
    con=db()
    ventas=con.execute('SELECT COUNT(*) pedidos, COALESCE(SUM(total),0) total FROM pedidos').fetchone()
    productos=[dict(r) for r in con.execute('SELECT * FROM productos WHERE activo=1 ORDER BY id_producto DESC').fetchall()]
    pedidos=[dict(r) for r in con.execute('SELECT p.*, u.email FROM pedidos p JOIN usuarios u ON p.id_usuario=u.id_usuario ORDER BY p.id_pedido DESC').fetchall()]
    top=[dict(r) for r in con.execute('SELECT nombre, SUM(cantidad) cantidad, SUM(cantidad*precio_unitario) total FROM detalle_pedidos GROUP BY nombre ORDER BY cantidad DESC LIMIT 5').fetchall()]
    por_dia=[dict(r) for r in con.execute("SELECT substr(fecha,1,10) dia, SUM(total) total FROM pedidos GROUP BY substr(fecha,1,10) ORDER BY dia LIMIT 10").fetchall()]
    mensajes=[dict(r) for r in con.execute('SELECT * FROM mensajes ORDER BY id_mensaje DESC').fetchall()]
    cot=[dict(r) for r in con.execute('SELECT * FROM cotizaciones ORDER BY id_cotizacion DESC').fetchall()]
    con.close(); return ventas,productos,pedidos,top,por_dia,mensajes,cot

@app.route('/admin')
@login_required('admin')
def admin():
    folio=request.args.get('folio','').strip(); data=dashboard_data(); ventas,productos,pedidos,top,por_dia,mensajes,cot=data
    if folio: pedidos=[p for p in pedidos if folio.lower() in p['folio'].lower()]
    return render_template('admin.html',ventas=ventas,productos=productos,pedidos=pedidos,top=top,por_dia=por_dia,mensajes=mensajes,cotizaciones=cot,folio=folio)

@app.route('/proveedor')
@login_required('proveedor')
def proveedor():
    data=dashboard_data(); return render_template('proveedor.html',ventas=data[0],productos=data[1],pedidos=data[2],top=data[3],por_dia=data[4],cotizaciones=data[6])

@app.route('/pedido/entregado/<int:oid>')
@login_required('admin')
def marcar_entregado(oid):
    con=db(); con.execute("UPDATE pedidos SET estado='Entregado' WHERE id_pedido=?",(oid,)); con.commit(); con.close(); flash('Pedido marcado como entregado.','ok'); return redirect(url_for('admin')+'#pedidos')

@app.route('/api/session')
def api_session():
    u=current_user(); return jsonify({'logged':bool(u),'usuario':u})

@app.errorhandler(413)
def too_large(e):
    flash('La imagen es demasiado grande. Usa una imagen menor a 4 MB.','err'); return redirect(request.referrer or url_for('index'))
@app.route('/admin/usuarios')
@login_required('admin')
def admin_usuarios():
    con = db()
    usuarios = [dict(r) for r in con.execute('''
        SELECT id_usuario, nombre, apellidos, email, telefono, tipo_usuario, activo, fecha
        FROM usuarios
        ORDER BY id_usuario DESC
    ''').fetchall()]
    con.close()

    html = '''
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <title>Usuarios registrados</title>
        <style>
            body {
                font-family: Arial, sans-serif;
                background: #f3f5f7;
                padding: 30px;
            }
            h1 {
                color: #0f4c4c;
            }
            table {
                width: 100%;
                border-collapse: collapse;
                background: white;
                box-shadow: 0 4px 12px rgba(0,0,0,0.08);
            }
            th, td {
                padding: 12px;
                border-bottom: 1px solid #ddd;
                text-align: left;
            }
            th {
                background: #0f4c4c;
                color: white;
            }
            tr:hover {
                background: #f1f1f1;
            }
            a {
                display: inline-block;
                margin-bottom: 20px;
                color: #0f4c4c;
                font-weight: bold;
                text-decoration: none;
            }
        </style>
    </head>
    <body>
        <a href="/admin">← Volver al panel admin</a>
        <h1>Usuarios registrados</h1>
        <table>
            <tr>
                <th>ID</th>
                <th>Nombre</th>
                <th>Apellidos</th>
                <th>Email</th>
                <th>Teléfono</th>
                <th>Tipo</th>
                <th>Activo</th>
                <th>Fecha</th>
            </tr>
            {% for u in usuarios %}
            <tr>
                <td>{{ u.id_usuario }}</td>
                <td>{{ u.nombre }}</td>
                <td>{{ u.apellidos }}</td>
                <td>{{ u.email }}</td>
                <td>{{ u.telefono }}</td>
                <td>{{ u.tipo_usuario }}</td>
                <td>{{ 'Sí' if u.activo == 1 else 'No' }}</td>
                <td>{{ u.fecha }}</td>
            </tr>
            {% endfor %}
        </table>
    </body>
    </html>
    '''

    return render_template_string(html, usuarios=usuarios)
if __name__=='__main__':
    init_db()
    app.run(host='0.0.0.0',port=int(os.getenv('PORT',5000)),debug=True)
else:
    init_db()
