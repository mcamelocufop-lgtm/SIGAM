"""
SIGAM v4 — Sistema Integrado de Gestão de Moradias
Foco: Cadastro, Mobilização e Desmobilização de Moradias e Moradores

Alterações v4:
- Morador auto-mobilizado ao selecionar moradia no cadastro
- Dropdown empresa → moradias filtradas em todas as telas (JS cascading)
- Contrato atrelado à moradia, não à empresa
- Página Deploy removida do app
- UI simplificada e didática
- Preparado para Render.com (grátis) e Azure App Service
"""

import os, sqlite3, hashlib, io, csv, json
from datetime import datetime, date
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, session, g, jsonify, Response
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "sigam-v4-mude-em-producao")
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024
DATABASE = os.environ.get("DATABASE_URL", os.path.join(os.path.dirname(os.path.abspath(__file__)), "sigam.db"))
os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads"), exist_ok=True)

TIPOS = {'R': 'República', 'P': 'Pousada', 'H': 'Hotel', 'A': 'Alojamento', 'C': 'Casa'}
ST_INSP = {'solicitada': 'Solicitada', 'atendida': 'Atendida', 'nao_atendida': 'Não Atendida', 'aprovada': 'Aprovada', 'reprovada': 'Reprovada'}


# ═══════════════════════════════════════════════════════════════
# BANCO DE DADOS
# ═══════════════════════════════════════════════════════════════

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def close_db(e):
    db = g.pop("db", None)
    if db: db.close()

def init_db():
    db = sqlite3.connect(DATABASE)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS empresas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo TEXT UNIQUE NOT NULL,
        codigo_sap TEXT,
        nome TEXT NOT NULL,
        ativo INTEGER DEFAULT 1,
        criado_em TEXT DEFAULT (datetime('now','localtime'))
    );
    CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        senha_hash TEXT NOT NULL,
        perfil TEXT NOT NULL CHECK(perfil IN ('admin','empresa','inspetor')),
        empresa_id INTEGER,
        ativo INTEGER DEFAULT 1,
        criado_em TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (empresa_id) REFERENCES empresas(id)
    );
    CREATE TABLE IF NOT EXISTS moradias (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tag TEXT UNIQUE,
        codigo_empresa TEXT,
        tipo_moradia TEXT NOT NULL,
        chave TEXT,
        sequencial INTEGER,
        empresa_id INTEGER,
        contrato TEXT,
        tipo_contrato TEXT,
        unidade TEXT,
        status TEXT DEFAULT 'NÃO MOBILIZADO',
        pais TEXT DEFAULT 'BRASIL',
        estado TEXT DEFAULT 'MINAS GERAIS',
        cidade TEXT,
        bairro TEXT,
        rua TEXT,
        numero TEXT,
        complemento TEXT,
        latitude REAL,
        longitude REAL,
        responsavel_nome TEXT,
        responsavel_contato TEXT,
        responsavel_email TEXT,
        data_mobilizacao TEXT,
        data_desmobilizacao TEXT,
        capacidade INTEGER DEFAULT 0,
        inspecao_previa_id INTEGER,
        origem TEXT DEFAULT 'manual',
        criado_em TEXT DEFAULT (datetime('now','localtime')),
        atualizado_em TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (empresa_id) REFERENCES empresas(id)
    );
    CREATE TABLE IF NOT EXISTS moradores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        cpf TEXT,
        empresa_id INTEGER,
        cargo TEXT,
        moradia_id INTEGER,
        contato TEXT,
        data_entrada TEXT,
        data_saida TEXT,
        status TEXT DEFAULT 'cadastrado',
        observacoes TEXT,
        criado_em TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (empresa_id) REFERENCES empresas(id),
        FOREIGN KEY (moradia_id) REFERENCES moradias(id)
    );
    CREATE TABLE IF NOT EXISTS historico_moradores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        morador_id INTEGER NOT NULL,
        moradia_id INTEGER NOT NULL,
        empresa_id INTEGER,
        data_inicio TEXT NOT NULL,
        data_fim TEXT,
        motivo_saida TEXT,
        FOREIGN KEY (morador_id) REFERENCES moradores(id),
        FOREIGN KEY (moradia_id) REFERENCES moradias(id)
    );
    CREATE TABLE IF NOT EXISTS inspecoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo TEXT NOT NULL,
        empresa_id INTEGER,
        moradia_id INTEGER,
        previa_estado TEXT, previa_cidade TEXT, previa_bairro TEXT,
        previa_rua TEXT, previa_numero TEXT, previa_complemento TEXT,
        previa_latitude REAL, previa_longitude REAL,
        previa_tipo_moradia TEXT DEFAULT 'R',
        previa_capacidade INTEGER DEFAULT 0,
        previa_responsavel_nome TEXT, previa_responsavel_contato TEXT,
        previa_responsavel_email TEXT,
        previa_contrato TEXT, previa_unidade TEXT,
        solicitante_id INTEGER, solicitante_nome TEXT,
        data_solicitacao TEXT DEFAULT (datetime('now','localtime')),
        inspetor TEXT, data_inspecao TEXT,
        status TEXT DEFAULT 'solicitada',
        resultado TEXT, observacoes TEXT, observacoes_resultado TEXT,
        tag_gerada TEXT,
        FOREIGN KEY (empresa_id) REFERENCES empresas(id),
        FOREIGN KEY (moradia_id) REFERENCES moradias(id)
    );
    CREATE TABLE IF NOT EXISTS log_auditoria (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario_id INTEGER, acao TEXT NOT NULL,
        tabela TEXT, registro_id INTEGER, detalhes TEXT,
        data_hora TEXT DEFAULT (datetime('now','localtime'))
    );
    """)
    # Seed admin
    if db.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0:
        s = hashlib.sha256("admin123".encode()).hexdigest()
        db.execute("INSERT INTO usuarios (nome,email,senha_hash,perfil) VALUES (?,?,?,?)",
                   ("Matheus Henrique", "matheus.cruz@samarco.com", s, "admin"))
    db.commit()
    db.close()
    print("✅ SIGAM v4 — Banco inicializado!")


# ═══════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════

def mask_cpf(cpf):
    if not cpf or len(cpf) < 11: return "***.***.***-**"
    l = cpf.replace(".","").replace("-","").replace(" ","")
    return f"***.{l[3:6]}.{l[6:9]}-**" if len(l) >= 9 else "***.***.***-**"

@app.template_filter("mcpf")
def f_cpf(c): return mask_cpf(c)

@app.template_filter("dbr")
def f_data(s):
    if not s: return "—"
    try: return datetime.strptime(str(s)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except: return str(s)

@app.template_filter("tmor")
def f_tipo(c): return TIPOS.get(c, c)

@app.template_filter("sinsp")
def f_si(s): return ST_INSP.get(s, s)

def login_required(f):
    @wraps(f)
    def d(*a, **kw):
        if "uid" not in session: return redirect(url_for("login"))
        return f(*a, **kw)
    return d

def admin_required(f):
    @wraps(f)
    def d(*a, **kw):
        if session.get("perfil") != "admin":
            flash("Acesso restrito.", "danger"); return redirect(url_for("dashboard"))
        return f(*a, **kw)
    return d

def is_admin(): return session.get("perfil") == "admin"
def eid(): return session.get("eid")

def ocupacao(mid):
    return get_db().execute("SELECT COUNT(*) as t FROM moradores WHERE moradia_id=? AND status='mobilizado'", (mid,)).fetchone()["t"]

def gerar_tag(db, cod, tipo):
    ch = f"{cod}{tipo}"
    seq = db.execute("SELECT COALESCE(MAX(sequencial),0)+1 as n FROM moradias WHERE chave=?", (ch,)).fetchone()["n"]
    return f"{cod}-{seq:04d}-{tipo}", ch, seq

def log(acao, tab=None, rid=None, det=None):
    get_db().execute("INSERT INTO log_auditoria (usuario_id,acao,tabela,registro_id,detalhes) VALUES (?,?,?,?,?)",
                     (session.get("uid"), acao, tab, rid, det))
    get_db().commit()

@app.context_processor
def ctx():
    return {"now": datetime.now(), "user": session.get("nome",""), "perfil": session.get("perfil",""),
            "user_empresa": session.get("enome",""), "TIPOS": TIPOS}


# ═══════════════════════════════════════════════════════════════
# AUTH
# ═══════════════════════════════════════════════════════════════

@app.route("/")
def index(): return redirect(url_for("dashboard") if "uid" in session else url_for("login"))

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email","").strip().lower()
        senha = request.form.get("senha","").strip()
        if not email or not senha:
            flash("Preencha todos os campos.", "danger"); return render_template("login.html")
        db = get_db()
        u = db.execute("SELECT u.*, e.nome as enome FROM usuarios u LEFT JOIN empresas e ON u.empresa_id=e.id WHERE u.email=? AND u.ativo=1", (email,)).fetchone()
        if u and u["senha_hash"] == hashlib.sha256(senha.encode()).hexdigest():
            session.update({"uid":u["id"], "nome":u["nome"], "email":u["email"], "perfil":u["perfil"], "eid":u["empresa_id"], "enome":u["enome"] or "Samarco"})
            log("login", det=email); return redirect(url_for("dashboard"))
        flash("E-mail ou senha incorretos.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout(): log("logout"); session.clear(); return redirect(url_for("login"))


# ═══════════════════════════════════════════════════════════════
# DASHBOARD
# ═══════════════════════════════════════════════════════════════

@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    adm = is_admin(); e = eid()
    if adm:
        mors = db.execute("SELECT * FROM moradias").fetchall()
        n_mob = db.execute("SELECT COUNT(*) as t FROM moradores WHERE status='mobilizado'").fetchone()["t"]
        n_insp = db.execute("SELECT COUNT(*) as t FROM inspecoes WHERE status='solicitada'").fetchone()["t"]
    else:
        mors = db.execute("SELECT * FROM moradias WHERE empresa_id=?", (e,)).fetchall()
        n_mob = db.execute("SELECT COUNT(*) as t FROM moradores WHERE status='mobilizado' AND empresa_id=?", (e,)).fetchone()["t"]
        n_insp = db.execute("SELECT COUNT(*) as t FROM inspecoes WHERE status='solicitada' AND empresa_id=?", (e,)).fetchone()["t"]

    n_mor_mob = len([m for m in mors if m["status"]=="MOBILIZADO"])
    cap = sum(m["capacidade"] or 0 for m in mors if m["status"]=="MOBILIZADO")
    tipos = {}
    for m in mors:
        t = TIPOS.get(m["tipo_moradia"], m["tipo_moradia"]); tipos[t] = tipos.get(t,0)+1
    unis = {}
    for m in mors:
        u = m["unidade"] or "Sem unidade"; unis[u] = unis.get(u,0)+1

    return render_template("dashboard.html", n_mor_mob=n_mor_mob, n_all=len(mors),
        n_mob=n_mob, n_insp=n_insp, cap=cap, tipos=tipos, unis=unis, adm=adm)


# ═══════════════════════════════════════════════════════════════
# EMPRESAS
# ═══════════════════════════════════════════════════════════════

@app.route("/empresas")
@login_required
@admin_required
def empresas():
    db = get_db(); q = request.args.get("q","")
    sql = "SELECT * FROM empresas WHERE 1=1"
    p = []
    if q: sql += " AND (nome LIKE ? OR codigo LIKE ?)"; p.extend([f"%{q}%"]*2)
    return render_template("empresas.html", empresas=db.execute(sql+" ORDER BY nome", p).fetchall(), q=q)

@app.route("/empresas/nova", methods=["GET","POST"])
@login_required
@admin_required
def empresa_nova():
    if request.method == "POST":
        db = get_db()
        try:
            db.execute("INSERT INTO empresas (codigo,codigo_sap,nome) VALUES (?,?,?)",
                       (request.form["codigo"].upper(), request.form.get("codigo_sap",""), request.form["nome"]))
            db.commit(); flash(f"Empresa '{request.form['nome']}' cadastrada!", "success")
        except sqlite3.IntegrityError:
            flash(f"Código '{request.form['codigo']}' já existe!", "danger")
        return redirect(url_for("empresas"))
    return render_template("empresa_form.html")

@app.route("/empresas/<int:id>/usuario", methods=["POST"])
@login_required
@admin_required
def empresa_usuario(id):
    db = get_db()
    emp = db.execute("SELECT * FROM empresas WHERE id=?", (id,)).fetchone()
    if not emp: flash("Empresa não encontrada.", "danger"); return redirect(url_for("empresas"))
    email = request.form.get("email","").strip().lower()
    nome = request.form.get("nome_usuario","").strip()
    senha = request.form.get("senha","sigam2026")
    try:
        db.execute("INSERT INTO usuarios (nome,email,senha_hash,perfil,empresa_id) VALUES (?,?,?,?,?)",
                   (nome, email, hashlib.sha256(senha.encode()).hexdigest(), "empresa", id))
        db.commit(); flash(f"Usuário '{nome}' criado! Senha: {senha}", "success")
    except sqlite3.IntegrityError:
        flash(f"E-mail '{email}' já cadastrado!", "danger")
    return redirect(url_for("empresas"))


# ═══════════════════════════════════════════════════════════════
# API: Moradias por empresa (para cascading dropdown JS)
# ═══════════════════════════════════════════════════════════════

@app.route("/api/moradias_por_empresa/<int:empresa_id>")
@login_required
def api_moradias_empresa(empresa_id):
    """Retorna moradias de uma empresa para preencher dropdown via JS."""
    db = get_db()
    rows = db.execute("SELECT id, tag, capacidade, status FROM moradias WHERE empresa_id=? AND status='MOBILIZADO' ORDER BY tag", (empresa_id,)).fetchall()
    result = []
    for r in rows:
        oc = ocupacao(r["id"])
        vagas = (r["capacidade"] or 0) - oc
        result.append({"id": r["id"], "tag": r["tag"], "capacidade": r["capacidade"] or 0, "ocupacao": oc, "vagas": vagas})
    return jsonify(result)


# ═══════════════════════════════════════════════════════════════
# MORADIAS
# ═══════════════════════════════════════════════════════════════

@app.route("/moradias")
@login_required
def moradias():
    db = get_db(); adm = is_admin(); e = eid()
    q = request.args.get("q",""); fs = request.args.get("status","todos"); fu = request.args.get("unidade","todos")

    sql = "SELECT m.*, e.nome as enome, e.codigo as ecod FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id WHERE 1=1"
    p = []
    if not adm and e: sql += " AND m.empresa_id=?"; p.append(e)
    if q: sql += " AND (m.tag LIKE ? OR m.rua LIKE ? OR m.cidade LIKE ? OR e.nome LIKE ?)"; p.extend([f"%{q}%"]*4)
    if fs != "todos": sql += " AND m.status=?"; p.append(fs)
    if fu != "todos": sql += " AND m.unidade=?"; p.append(fu)

    lista = db.execute(sql+" ORDER BY m.tag", p).fetchall()
    data = [dict(m, ocupacao=ocupacao(m["id"])) for m in lista]

    usql = "SELECT DISTINCT unidade FROM moradias WHERE unidade IS NOT NULL"
    if not adm and e: usql += f" AND empresa_id={e}"
    unis = [r["unidade"] for r in db.execute(usql+" ORDER BY unidade").fetchall()]

    return render_template("moradias.html", moradias=data, q=q, fs=fs, fu=fu, unis=unis, total=len(lista))

@app.route("/moradias/<int:id>")
@login_required
def moradia_det(id):
    db = get_db()
    m = db.execute("SELECT m.*, e.nome as enome FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id WHERE m.id=?", (id,)).fetchone()
    if not m: flash("Não encontrada.", "danger"); return redirect(url_for("moradias"))
    if not is_admin() and m["empresa_id"] != eid():
        flash("Sem acesso.", "danger"); return redirect(url_for("moradias"))
    moradores = db.execute("SELECT mor.*, e.nome as enome FROM moradores mor LEFT JOIN empresas e ON mor.empresa_id=e.id WHERE mor.moradia_id=? AND mor.status='mobilizado' ORDER BY mor.nome", (id,)).fetchall()
    hist = db.execute("SELECT h.*, mor.nome as mnome, e.nome as enome FROM historico_moradores h LEFT JOIN moradores mor ON h.morador_id=mor.id LEFT JOIN empresas e ON h.empresa_id=e.id WHERE h.moradia_id=? ORDER BY h.data_inicio DESC LIMIT 30", (id,)).fetchall()
    return render_template("moradia_det.html", m=m, moradores=moradores, hist=hist, oc=ocupacao(id))

@app.route("/moradias/nova", methods=["GET","POST"])
@login_required
def moradia_nova():
    db = get_db()
    emps = db.execute("SELECT id,codigo,nome FROM empresas WHERE ativo=1 ORDER BY nome").fetchall()
    if request.method == "POST":
        eid_f = int(request.form["empresa_id"])
        emp = db.execute("SELECT codigo FROM empresas WHERE id=?", (eid_f,)).fetchone()
        tipo = request.form["tipo_moradia"]
        tag, ch, seq = gerar_tag(db, emp["codigo"], tipo)
        lat = float(request.form["latitude"]) if request.form.get("latitude") else None
        lng = float(request.form["longitude"]) if request.form.get("longitude") else None
        db.execute("""INSERT INTO moradias (tag,codigo_empresa,tipo_moradia,chave,sequencial,empresa_id,
            contrato,tipo_contrato,unidade,status,estado,cidade,bairro,rua,numero,complemento,
            latitude,longitude,responsavel_nome,responsavel_contato,responsavel_email,
            data_mobilizacao,data_desmobilizacao,capacidade,origem) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tag, emp["codigo"], tipo, ch, seq, eid_f,
             request.form.get("contrato",""), request.form.get("tipo_contrato",""),
             request.form.get("unidade",""), request.form.get("status","NÃO MOBILIZADO"),
             request.form.get("estado","MINAS GERAIS"), request.form.get("cidade",""),
             request.form.get("bairro",""), request.form.get("rua",""),
             request.form.get("numero",""), request.form.get("complemento",""),
             lat, lng, request.form.get("responsavel_nome",""),
             request.form.get("responsavel_contato",""), request.form.get("responsavel_email",""),
             request.form.get("data_mobilizacao",""), request.form.get("data_desmobilizacao",""),
             int(request.form.get("capacidade",0)), "manual"))
        db.commit(); log("criar_moradia","moradias",det=tag)
        flash(f"Moradia '{tag}' cadastrada!", "success"); return redirect(url_for("moradias"))
    return render_template("moradia_form.html", m=None, emps=emps)

@app.route("/moradias/<int:id>/editar", methods=["GET","POST"])
@login_required
def moradia_edit(id):
    db = get_db()
    m = db.execute("SELECT * FROM moradias WHERE id=?", (id,)).fetchone()
    if not m: flash("Não encontrada.", "danger"); return redirect(url_for("moradias"))
    emps = db.execute("SELECT id,codigo,nome FROM empresas WHERE ativo=1 ORDER BY nome").fetchall()
    if request.method == "POST":
        lat = float(request.form["latitude"]) if request.form.get("latitude") else None
        lng = float(request.form["longitude"]) if request.form.get("longitude") else None
        eid_f = int(request.form["empresa_id"]) if request.form.get("empresa_id") else None
        ns = request.form.get("status", m["status"])
        mob = request.form.get("data_mobilizacao", m["data_mobilizacao"])
        desmob = request.form.get("data_desmobilizacao", m["data_desmobilizacao"])
        if ns == "MOBILIZADO" and m["status"] != "MOBILIZADO" and not mob: mob = date.today().isoformat()
        if ns == "DESMOBILIZADO" and m["status"] != "DESMOBILIZADO" and not desmob: desmob = date.today().isoformat()
        db.execute("""UPDATE moradias SET empresa_id=?,contrato=?,tipo_contrato=?,unidade=?,status=?,
            estado=?,cidade=?,bairro=?,rua=?,numero=?,complemento=?,latitude=?,longitude=?,
            responsavel_nome=?,responsavel_contato=?,responsavel_email=?,
            data_mobilizacao=?,data_desmobilizacao=?,capacidade=?,atualizado_em=datetime('now','localtime') WHERE id=?""",
            (eid_f, request.form.get("contrato",""), request.form.get("tipo_contrato",""),
             request.form.get("unidade",""), ns, request.form.get("estado",""),
             request.form.get("cidade",""), request.form.get("bairro",""),
             request.form.get("rua",""), request.form.get("numero",""),
             request.form.get("complemento",""), lat, lng,
             request.form.get("responsavel_nome",""), request.form.get("responsavel_contato",""),
             request.form.get("responsavel_email",""), mob, desmob,
             int(request.form.get("capacidade",0)), id))
        db.commit(); log("editar_moradia","moradias",id)
        flash("Moradia atualizada!", "success"); return redirect(url_for("moradia_det", id=id))
    return render_template("moradia_form.html", m=m, emps=emps)


# ═══════════════════════════════════════════════════════════════
# MORADORES (auto-mobiliza ao cadastrar com moradia)
# ═══════════════════════════════════════════════════════════════

@app.route("/moradores")
@login_required
def moradores():
    db = get_db(); adm = is_admin(); e = eid()
    q = request.args.get("q",""); sf = request.args.get("status","todos")
    sql = "SELECT mor.*, m.tag as mtag, e.nome as enome FROM moradores mor LEFT JOIN moradias m ON mor.moradia_id=m.id LEFT JOIN empresas e ON mor.empresa_id=e.id WHERE 1=1"
    p = []
    if not adm and e: sql += " AND mor.empresa_id=?"; p.append(e)
    if q: sql += " AND (mor.nome LIKE ? OR e.nome LIKE ? OR m.tag LIKE ?)"; p.extend([f"%{q}%"]*3)
    if sf != "todos": sql += " AND mor.status=?"; p.append(sf)
    return render_template("moradores.html", moradores=db.execute(sql+" ORDER BY mor.nome", p).fetchall(), q=q, sf=sf)

@app.route("/moradores/novo", methods=["GET","POST"])
@login_required
def morador_novo():
    db = get_db(); adm = is_admin(); e = eid()
    if adm:
        emps = db.execute("SELECT id,nome FROM empresas WHERE ativo=1 ORDER BY nome").fetchall()
    else:
        emps = db.execute("SELECT id,nome FROM empresas WHERE id=?", (e,)).fetchall()

    if request.method == "POST":
        mid = int(request.form["moradia_id"]) if request.form.get("moradia_id") else None
        eid_f = int(request.form["empresa_id"]) if request.form.get("empresa_id") else e
        dt = request.form.get("data_entrada") or date.today().isoformat()

        # Check capacity if moradia selected
        if mid:
            mor = db.execute("SELECT capacidade FROM moradias WHERE id=?", (mid,)).fetchone()
            oc = ocupacao(mid)
            if mor and mor["capacidade"] > 0 and oc >= mor["capacidade"]:
                flash("⚠️ Moradia lotada! Não há vagas disponíveis.", "danger")
                return render_template("morador_form.html", mor=None, emps=emps)

        # AUTO-MOBILIZE: se selecionou moradia, já entra como mobilizado
        status = "mobilizado" if mid else "cadastrado"

        db.execute("INSERT INTO moradores (nome,cpf,empresa_id,cargo,moradia_id,contato,data_entrada,status) VALUES (?,?,?,?,?,?,?,?)",
            (request.form["nome"], request.form.get("cpf",""), eid_f,
             request.form.get("cargo",""), mid, request.form.get("contato",""), dt, status))
        morador_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Register history if mobilized
        if mid:
            db.execute("INSERT INTO historico_moradores (morador_id,moradia_id,empresa_id,data_inicio) VALUES (?,?,?,?)",
                       (morador_id, mid, eid_f, dt))

        db.commit(); log("cadastrar_morador","moradores",morador_id, request.form["nome"])
        msg = f"Morador '{request.form['nome']}' cadastrado"
        if mid: msg += " e mobilizado na moradia!"
        else: msg += "! (sem moradia — cadastrado apenas)"
        flash(msg, "success"); return redirect(url_for("moradores"))

    return render_template("morador_form.html", mor=None, emps=emps)

@app.route("/moradores/<int:id>")
@login_required
def morador_det(id):
    db = get_db()
    m = db.execute("SELECT mor.*, mt.tag as mtag, e.nome as enome FROM moradores mor LEFT JOIN moradias mt ON mor.moradia_id=mt.id LEFT JOIN empresas e ON mor.empresa_id=e.id WHERE mor.id=?", (id,)).fetchone()
    if not m: flash("Não encontrado.", "danger"); return redirect(url_for("moradores"))
    if not is_admin() and m["empresa_id"] != eid():
        flash("Sem acesso.", "danger"); return redirect(url_for("moradores"))
    hist = db.execute("SELECT h.*, mt.tag as mtag FROM historico_moradores h LEFT JOIN moradias mt ON h.moradia_id=mt.id WHERE h.morador_id=? ORDER BY h.data_inicio DESC", (id,)).fetchall()

    # Get moradias for this morador's empresa (for transfer/mobilize dropdowns)
    moradias_disp = db.execute("SELECT id,tag,capacidade FROM moradias WHERE status='MOBILIZADO' AND empresa_id=? ORDER BY tag", (m["empresa_id"],)).fetchall()

    log("ver_morador","moradores",id,m["nome"])
    return render_template("morador_det.html", m=m, hist=hist, moradias=moradias_disp)

@app.route("/moradores/<int:id>/mobilizar", methods=["POST"])
@login_required
def morador_mob(id):
    db = get_db()
    mid = int(request.form["moradia_id"])
    mor = db.execute("SELECT capacidade FROM moradias WHERE id=?", (mid,)).fetchone()
    oc = ocupacao(mid)
    if mor and mor["capacidade"] > 0 and oc >= mor["capacidade"]:
        flash("⚠️ Moradia lotada!", "danger"); return redirect(url_for("morador_det", id=id))
    dt = date.today().isoformat()
    db.execute("UPDATE moradores SET moradia_id=?,status='mobilizado',data_entrada=? WHERE id=?", (mid,dt,id))
    morador = db.execute("SELECT empresa_id FROM moradores WHERE id=?", (id,)).fetchone()
    db.execute("INSERT INTO historico_moradores (morador_id,moradia_id,empresa_id,data_inicio) VALUES (?,?,?,?)", (id,mid,morador["empresa_id"],dt))
    db.commit(); log("mobilizar","moradores",id); flash("✅ Morador mobilizado!", "success")
    return redirect(url_for("morador_det", id=id))

@app.route("/moradores/<int:id>/desmobilizar", methods=["POST"])
@login_required
def morador_desmob(id):
    db = get_db(); dt = date.today().isoformat()
    morador = db.execute("SELECT moradia_id FROM moradores WHERE id=?", (id,)).fetchone()
    db.execute("UPDATE moradores SET status='desmobilizado',data_saida=? WHERE id=?", (dt,id))
    if morador["moradia_id"]:
        db.execute("UPDATE historico_moradores SET data_fim=?,motivo_saida='Desmobilização' WHERE morador_id=? AND moradia_id=? AND data_fim IS NULL", (dt,id,morador["moradia_id"]))
    db.commit(); log("desmobilizar","moradores",id); flash("Morador desmobilizado.", "success")
    return redirect(url_for("morador_det", id=id))

@app.route("/moradores/<int:id>/transferir", methods=["POST"])
@login_required
def morador_transf(id):
    db = get_db()
    nmid = int(request.form["moradia_id"])
    mor = db.execute("SELECT capacidade FROM moradias WHERE id=?", (nmid,)).fetchone()
    oc = ocupacao(nmid)
    if mor and mor["capacidade"] > 0 and oc >= mor["capacidade"]:
        flash("⚠️ Moradia destino lotada!", "danger"); return redirect(url_for("morador_det", id=id))
    dt = date.today().isoformat()
    morador = db.execute("SELECT moradia_id,empresa_id FROM moradores WHERE id=?", (id,)).fetchone()
    if morador["moradia_id"]:
        db.execute("UPDATE historico_moradores SET data_fim=?,motivo_saida='Transferência' WHERE morador_id=? AND moradia_id=? AND data_fim IS NULL", (dt,id,morador["moradia_id"]))
    db.execute("UPDATE moradores SET moradia_id=?,status='mobilizado',data_entrada=? WHERE id=?", (nmid,dt,id))
    db.execute("INSERT INTO historico_moradores (morador_id,moradia_id,empresa_id,data_inicio) VALUES (?,?,?,?)", (id,nmid,morador["empresa_id"],dt))
    db.commit(); log("transferir","moradores",id); flash("✅ Morador transferido!", "success")
    return redirect(url_for("morador_det", id=id))


# ═══════════════════════════════════════════════════════════════
# INSPEÇÕES
# ═══════════════════════════════════════════════════════════════

@app.route("/inspecoes")
@login_required
def inspecoes():
    db = get_db(); adm = is_admin(); e = eid()
    ft = request.args.get("tipo","todos"); fs = request.args.get("status","todos")
    sql = "SELECT i.*, m.tag as mtag, e.nome as enome FROM inspecoes i LEFT JOIN moradias m ON i.moradia_id=m.id LEFT JOIN empresas e ON i.empresa_id=e.id WHERE 1=1"
    p = []
    if not adm and e: sql += " AND i.empresa_id=?"; p.append(e)
    if ft != "todos": sql += " AND i.tipo=?"; p.append(ft)
    if fs != "todos": sql += " AND i.status=?"; p.append(fs)
    return render_template("inspecoes.html", inspecoes=db.execute(sql+" ORDER BY i.data_solicitacao DESC", p).fetchall(), ft=ft, fs=fs, adm=adm)

@app.route("/inspecoes/nova", methods=["GET","POST"])
@login_required
def inspecao_nova():
    db = get_db(); adm = is_admin(); e = eid()
    if adm:
        emps = db.execute("SELECT id,codigo,nome FROM empresas WHERE ativo=1 ORDER BY nome").fetchall()
    else:
        emps = db.execute("SELECT id,codigo,nome FROM empresas WHERE id=?", (e,)).fetchall()

    if request.method == "POST":
        tipo = request.form["tipo"]
        eid_f = int(request.form["empresa_id"]) if request.form.get("empresa_id") else e
        if not adm: eid_f = e
        mid = int(request.form["moradia_id"]) if request.form.get("moradia_id") else None

        if tipo == "Prévia Mobilização":
            lat = float(request.form["previa_latitude"]) if request.form.get("previa_latitude") else None
            lng = float(request.form["previa_longitude"]) if request.form.get("previa_longitude") else None
            emp = db.execute("SELECT codigo FROM empresas WHERE id=?", (eid_f,)).fetchone()
            tmor = request.form.get("previa_tipo_moradia","R")
            tag_prev, _, _ = gerar_tag(db, emp["codigo"], tmor)
            db.execute("""INSERT INTO inspecoes (tipo,empresa_id,solicitante_id,solicitante_nome,observacoes,status,
                previa_estado,previa_cidade,previa_bairro,previa_rua,previa_numero,previa_complemento,
                previa_latitude,previa_longitude,previa_tipo_moradia,previa_capacidade,
                previa_responsavel_nome,previa_responsavel_contato,previa_responsavel_email,
                previa_contrato,previa_unidade,tag_gerada) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (tipo, eid_f, session["uid"], session["nome"], request.form.get("observacoes",""), "solicitada",
                 request.form.get("previa_estado","MINAS GERAIS"), request.form.get("previa_cidade",""),
                 request.form.get("previa_bairro",""), request.form.get("previa_rua",""),
                 request.form.get("previa_numero",""), request.form.get("previa_complemento",""),
                 lat, lng, tmor, int(request.form.get("previa_capacidade",0)),
                 request.form.get("previa_responsavel_nome",""), request.form.get("previa_responsavel_contato",""),
                 request.form.get("previa_responsavel_email",""),
                 request.form.get("previa_contrato",""), request.form.get("previa_unidade",""), tag_prev))
        else:
            db.execute("INSERT INTO inspecoes (tipo,empresa_id,moradia_id,solicitante_id,solicitante_nome,observacoes,status) VALUES (?,?,?,?,?,?,?)",
                (tipo, eid_f, mid, session["uid"], session["nome"], request.form.get("observacoes",""), "solicitada"))
        db.commit(); log("solicitar_inspecao","inspecoes",det=tipo)
        flash(f"Inspeção '{tipo}' solicitada!", "success"); return redirect(url_for("inspecoes"))

    return render_template("inspecao_form.html", emps=emps)

@app.route("/inspecoes/<int:id>/atender", methods=["POST"])
@login_required
def inspecao_atender(id):
    db = get_db()
    db.execute("UPDATE inspecoes SET status='atendida',data_inspecao=?,inspetor=?,observacoes_resultado=? WHERE id=?",
               (date.today().isoformat(), session["nome"], request.form.get("obs",""), id))
    db.commit(); log("atender_inspecao","inspecoes",id); flash("Inspeção atendida!", "success")
    return redirect(url_for("inspecoes"))

@app.route("/inspecoes/<int:id>/aprovar")
@login_required
@admin_required
def inspecao_aprovar(id):
    db = get_db()
    insp = db.execute("SELECT * FROM inspecoes WHERE id=?", (id,)).fetchone()
    if not insp or insp["tipo"] != "Prévia Mobilização":
        flash("Inspeção inválida.", "danger"); return redirect(url_for("inspecoes"))
    emp = db.execute("SELECT codigo FROM empresas WHERE id=?", (insp["empresa_id"],)).fetchone()
    tmor = insp["previa_tipo_moradia"] or "R"
    tag, ch, seq = gerar_tag(db, emp["codigo"], tmor)
    db.execute("""INSERT INTO moradias (tag,codigo_empresa,tipo_moradia,chave,sequencial,empresa_id,
        contrato,unidade,status,estado,cidade,bairro,rua,numero,complemento,
        latitude,longitude,responsavel_nome,responsavel_contato,responsavel_email,
        capacidade,inspecao_previa_id,origem) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (tag, emp["codigo"], tmor, ch, seq, insp["empresa_id"],
         insp["previa_contrato"], insp["previa_unidade"], "NÃO MOBILIZADO",
         insp["previa_estado"], insp["previa_cidade"], insp["previa_bairro"],
         insp["previa_rua"], insp["previa_numero"], insp["previa_complemento"],
         insp["previa_latitude"], insp["previa_longitude"],
         insp["previa_responsavel_nome"], insp["previa_responsavel_contato"],
         insp["previa_responsavel_email"], insp["previa_capacidade"], id, "inspecao_previa"))
    moradia_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute("UPDATE inspecoes SET status='aprovada',moradia_id=?,tag_gerada=?,resultado='Aprovada' WHERE id=?", (moradia_id,tag,id))
    db.commit(); log("aprovar_inspecao","inspecoes",id,f"TAG {tag}")
    flash(f"✅ Aprovada! Moradia '{tag}' criada. Agora pode ser mobilizada.", "success")
    return redirect(url_for("moradia_det", id=moradia_id))

@app.route("/inspecoes/<int:id>/reprovar")
@login_required
@admin_required
def inspecao_reprovar(id):
    db = get_db()
    db.execute("UPDATE inspecoes SET status='reprovada',resultado='Reprovada' WHERE id=?", (id,))
    db.commit(); flash("Inspeção reprovada.", "warning"); return redirect(url_for("inspecoes"))

@app.route("/inspecoes/<int:id>/nao_atendida")
@login_required
def inspecao_na(id):
    db = get_db()
    db.execute("UPDATE inspecoes SET status='nao_atendida' WHERE id=?", (id,))
    db.commit(); flash("Marcada como não atendida.", "warning"); return redirect(url_for("inspecoes"))


# ═══════════════════════════════════════════════════════════════
# MAPA
# ═══════════════════════════════════════════════════════════════

@app.route("/mapa")
@login_required
def mapa():
    db = get_db(); adm = is_admin(); e = eid()
    sql = "SELECT m.*, e.nome as enome FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id WHERE m.latitude IS NOT NULL AND m.longitude IS NOT NULL"
    p = []
    if not adm and e: sql += " AND m.empresa_id=?"; p.append(e)
    mors = db.execute(sql, p).fetchall()
    data = json.dumps([{"id":m["id"],"tag":m["tag"],"lat":m["latitude"],"lng":m["longitude"],
        "status":m["status"],"tipo":TIPOS.get(m["tipo_moradia"],m["tipo_moradia"]),
        "empresa":m["enome"] or "","endereco":f"{m['rua'] or ''}, {m['numero'] or ''} - {m['bairro'] or ''}, {m['cidade'] or ''}",
        "cap":m["capacidade"] or 0,"oc":ocupacao(m["id"]),"resp":m["responsavel_nome"] or ""} for m in mors])
    return render_template("mapa.html", data=data)


# ═══════════════════════════════════════════════════════════════
# HISTÓRICO
# ═══════════════════════════════════════════════════════════════

@app.route("/historico")
@login_required
def historico():
    db = get_db()
    sql = "SELECT h.*, mor.nome as mnome, m.tag as mtag, e.nome as enome FROM historico_moradores h LEFT JOIN moradores mor ON h.morador_id=mor.id LEFT JOIN moradias m ON h.moradia_id=m.id LEFT JOIN empresas e ON h.empresa_id=e.id WHERE 1=1"
    p = []
    if not is_admin() and eid(): sql += " AND h.empresa_id=?"; p.append(eid())
    return render_template("historico.html", hist=db.execute(sql+" ORDER BY h.data_inicio DESC LIMIT 200", p).fetchall())


# ═══════════════════════════════════════════════════════════════
# IMPORT / EXPORT
# ═══════════════════════════════════════════════════════════════

@app.route("/importar", methods=["GET","POST"])
@login_required
@admin_required
def importar():
    if request.method == "POST":
        f = request.files.get("arquivo"); ti = request.form.get("tipo","moradias")
        if not f or not f.filename: flash("Selecione um arquivo.", "danger"); return render_template("importar.html")
        try:
            import openpyxl; wb = openpyxl.load_workbook(f, data_only=True)
            if ti == "moradias": return _imp_mor(wb)
            elif ti == "empresas": return _imp_emp(wb)
            elif ti == "moradores": return _imp_pess(wb)
        except Exception as ex:
            flash(f"Erro: {str(ex)}", "danger"); import traceback; traceback.print_exc()
    return render_template("importar.html")

def _imp_mor(wb):
    db = get_db()
    sn = next((s for s in wb.sheetnames if "TAG_REPUBLICA" in s.upper() and "REPARACAO" not in s.upper()), wb.sheetnames[0])
    ws = wb[sn]; headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    imp = skip = 0
    for rn, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
        try:
            d = dict(zip(headers, row)); cod = d.get("CODIGO")
            if not cod: continue
            tipo = d.get("REPUBLICA/ALOJAMENTO","R"); st = d.get("STATUS")
            if not st: continue
            eid_v = None
            emp = db.execute("SELECT id FROM empresas WHERE codigo=?", (cod,)).fetchone()
            if not emp:
                en = d.get("EMPRESA", cod)
                if en: db.execute("INSERT OR IGNORE INTO empresas (codigo,nome) VALUES (?,?)", (cod,en)); db.commit()
                emp = db.execute("SELECT id FROM empresas WHERE codigo=?", (cod,)).fetchone()
            if emp: eid_v = emp["id"]
            sr = d.get("SEQUENCIAL"); seq = int(sr) if sr else rn-1
            tag = f"{cod}-{seq:04d}-{tipo}"
            if db.execute("SELECT id FROM moradias WHERE tag=?", (tag,)).fetchone(): skip += 1; continue
            mob = d.get("MOBILIZAÇÃO") or d.get("MOBILIZACAO")
            if mob and hasattr(mob,'strftime'): mob = mob.strftime("%Y-%m-%d")
            elif mob: mob = str(mob)[:10]
            else: mob = None
            desmob = d.get("DESMOBILIZAÇÃO") or d.get("DESMOBILIZACAO")
            if desmob and hasattr(desmob,'strftime'): desmob = desmob.strftime("%Y-%m-%d")
            elif desmob: desmob = str(desmob)[:10]
            else: desmob = None
            lat = float(d.get("LATITUDE")) if d.get("LATITUDE") else None
            lng = float(d.get("LONGITUDE")) if d.get("LONGITUDE") else None
            ct = str(d.get("CONTRATO","")) if d.get("CONTRATO") else ""
            db.execute("""INSERT INTO moradias (tag,codigo_empresa,tipo_moradia,chave,sequencial,empresa_id,
                contrato,tipo_contrato,unidade,status,pais,estado,cidade,bairro,rua,numero,complemento,
                latitude,longitude,responsavel_nome,responsavel_contato,responsavel_email,
                data_mobilizacao,data_desmobilizacao,capacidade,origem) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (tag,cod,tipo,f"{cod}{tipo}",seq,eid_v,ct,d.get("TIPO DE CONTRATO",""),d.get("UNIDADE",""),
                 st or "NÃO MOBILIZADO",d.get("PAIS","BRASIL"),d.get("ESTADO","MINAS GERAIS"),
                 d.get("CIDADE",""),d.get("BAIRRO",""),d.get("RUA",""),
                 str(d.get("NUMERO","")) if d.get("NUMERO") else "",d.get("COMPLEMENTO",""),
                 lat,lng,d.get("NOME RESPONSAVEL",""),d.get("CONTATO",""),d.get("E-MAIL",""),
                 mob,desmob,0,"import"))
            imp += 1
        except: continue
    db.commit(); log("importar_moradias","moradias",det=f"{imp} imp, {skip} skip")
    flash(f"{imp} moradias importadas, {skip} já existiam.", "success" if imp > 0 else "warning")
    return redirect(url_for("moradias"))

def _imp_emp(wb):
    db = get_db()
    sn = next((s for s in wb.sheetnames if "BASE_COD" in s.upper() or "EMPRESA" in s.upper()), wb.sheetnames[0])
    ws = wb[sn]; imp = 0
    for row in ws.iter_rows(min_row=2, values_only=True):
        nome = str(row[2]) if row[2] else ""; cod = str(row[3]) if row[3] else ""
        if not nome or not cod: continue
        try: db.execute("INSERT OR IGNORE INTO empresas (codigo,codigo_sap,nome) VALUES (?,?,?)", (cod,str(row[1]) if row[1] else "",nome)); imp += 1
        except: continue
    db.commit(); flash(f"{imp} empresas processadas.", "success"); return redirect(url_for("empresas"))

def _imp_pess(wb):
    db = get_db(); ws = wb.active
    headers = [str(c.value).strip().upper() if c.value else "" for c in next(ws.iter_rows(min_row=1, max_row=1))]
    cm = {}
    for i, h in enumerate(headers):
        if "NOME" in h and "EMPRESA" not in h and "RESP" not in h: cm["nome"]=i
        elif "CPF" in h: cm["cpf"]=i
        elif "EMPRESA" in h or "FORNECEDOR" in h: cm["empresa"]=i
        elif "CARGO" in h or "FUNÇ" in h: cm["cargo"]=i
        elif "TAG" in h or "MORADIA" in h: cm["tag"]=i
        elif "CONTATO" in h or "TEL" in h: cm["contato"]=i
        elif "ENTRADA" in h or "DATA" in h: cm["dt"]=i
    if "nome" not in cm: flash("Coluna 'NOME' não encontrada.", "danger"); return redirect(url_for("importar"))
    imp = 0
    for rn, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
        try:
            nome = row[cm["nome"]] if cm.get("nome") is not None else None
            if not nome: continue
            cpf = str(row[cm["cpf"]]) if cm.get("cpf") is not None and row[cm["cpf"]] else ""
            en = str(row[cm["empresa"]]) if cm.get("empresa") is not None and row[cm["empresa"]] else ""
            cargo = str(row[cm["cargo"]]) if cm.get("cargo") is not None and row[cm["cargo"]] else ""
            tag = str(row[cm["tag"]]) if cm.get("tag") is not None and row[cm["tag"]] else ""
            contato = str(row[cm["contato"]]) if cm.get("contato") is not None and row[cm["contato"]] else ""
            dr = row[cm["dt"]] if cm.get("dt") is not None else None
            dt = dr.strftime("%Y-%m-%d") if dr and hasattr(dr,'strftime') else date.today().isoformat()
            eid_v = None
            if en:
                emp = db.execute("SELECT id FROM empresas WHERE nome LIKE ? OR codigo=?", (f"%{en}%",en)).fetchone()
                if emp: eid_v = emp["id"]
            mid = None
            if tag:
                mr = db.execute("SELECT id FROM moradias WHERE tag=?", (tag,)).fetchone()
                if mr: mid = mr["id"]
            # Auto-mobilize if moradia found
            status = "mobilizado" if mid else "cadastrado"
            db.execute("INSERT INTO moradores (nome,cpf,empresa_id,cargo,moradia_id,contato,data_entrada,status) VALUES (?,?,?,?,?,?,?,?)",
                       (nome,cpf,eid_v,cargo,mid,contato,dt,status))
            mrid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
            if mid:
                db.execute("INSERT INTO historico_moradores (morador_id,moradia_id,empresa_id,data_inicio) VALUES (?,?,?,?)", (mrid,mid,eid_v,dt))
            imp += 1
        except: continue
    db.commit(); flash(f"{imp} moradores importados.", "success" if imp > 0 else "warning")
    return redirect(url_for("moradores"))

@app.route("/exportar")
@login_required
def exportar(): return render_template("exportar.html")

@app.route("/exportar/<tab>")
@login_required
def exportar_csv(tab):
    db = get_db(); adm = is_admin(); e = eid()
    ef = "" if adm else f" WHERE m.empresa_id={e}" if e else ""
    ef2 = "" if adm else f" WHERE mor.empresa_id={e}" if e else ""
    ef3 = "" if adm else f" WHERE h.empresa_id={e}" if e else ""
    ef4 = "" if adm else f" WHERE i.empresa_id={e}" if e else ""
    queries = {
        "moradias": f"SELECT m.id,m.tag,m.tipo_moradia,m.status,e.codigo as ecod,e.nome as enome,m.contrato,m.tipo_contrato,m.unidade,m.estado,m.cidade,m.bairro,m.rua,m.numero,m.complemento,m.latitude,m.longitude,m.responsavel_nome,m.responsavel_contato,m.responsavel_email,m.data_mobilizacao,m.data_desmobilizacao,m.capacidade,m.criado_em FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id{ef}",
        "moradores": f"SELECT mor.id,mor.nome,mor.cpf,e.nome as enome,mor.cargo,m.tag as mtag,mor.contato,mor.data_entrada,mor.data_saida,mor.status,mor.criado_em FROM moradores mor LEFT JOIN moradias m ON mor.moradia_id=m.id LEFT JOIN empresas e ON mor.empresa_id=e.id{ef2}",
        "historico": f"SELECT h.id,mor.nome as mnome,m.tag as mtag,e.nome as enome,h.data_inicio,h.data_fim,h.motivo_saida FROM historico_moradores h LEFT JOIN moradores mor ON h.morador_id=mor.id LEFT JOIN moradias m ON h.moradia_id=m.id LEFT JOIN empresas e ON h.empresa_id=e.id{ef3}",
        "empresas": "SELECT id,codigo,codigo_sap,nome,ativo,criado_em FROM empresas",
        "inspecoes": f"SELECT i.id,i.tipo,e.nome as enome,m.tag as mtag,i.solicitante_nome,i.data_solicitacao,i.inspetor,i.data_inspecao,i.status,i.resultado,i.observacoes,i.tag_gerada FROM inspecoes i LEFT JOIN empresas e ON i.empresa_id=e.id LEFT JOIN moradias m ON i.moradia_id=m.id{ef4}",
        "ocupacao": f"SELECT m.tag,m.tipo_moradia,e.nome as enome,m.unidade,m.status,m.capacidade,(SELECT COUNT(*) FROM moradores mor WHERE mor.moradia_id=m.id AND mor.status='mobilizado') as oc,m.cidade,m.bairro FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id{ef}",
    }
    if tab not in queries: flash("Tabela inválida.", "danger"); return redirect(url_for("exportar"))
    rows = db.execute(queries[tab]).fetchall()
    out = io.StringIO(); w = csv.writer(out, delimiter=";")
    if rows:
        w.writerow(rows[0].keys())
        for r in rows:
            rd = list(r); keys = list(r.keys())
            if "cpf" in keys: rd[keys.index("cpf")] = mask_cpf(rd[keys.index("cpf")])
            w.writerow(rd)
    log("exportar",tab,det=f"{len(rows)} reg"); out.seek(0)
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=sigam_{tab}_{date.today().isoformat()}.csv"})

@app.route("/exportar/template_moradores")
@login_required
def exp_template():
    out = io.StringIO(); w = csv.writer(out, delimiter=";")
    w.writerow(["NOME","CPF","EMPRESA","CARGO","TAG_MORADIA","CONTATO","DATA_ENTRADA"])
    w.writerow(["João Silva","123.456.789-00","CONSTRUTORA ALPHA","Eletricista","CRD-0001-R","(31) 99999-0000","2026-04-01"])
    out.seek(0)
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=template_moradores.csv"})


# ═══════════════════════════════════════════════════════════════
# APIs JSON
# ═══════════════════════════════════════════════════════════════

@app.route("/api/moradias")
@login_required
def api_moradias():
    db = get_db()
    sql = "SELECT m.*, e.nome as enome FROM moradias m LEFT JOIN empresas e ON m.empresa_id=e.id"
    if not is_admin() and eid(): sql += f" WHERE m.empresa_id={eid()}"
    return jsonify([dict(r) for r in db.execute(sql).fetchall()])

@app.route("/api/moradores")
@login_required
def api_moradores():
    db = get_db()
    sql = "SELECT mor.id,mor.nome,mor.cargo,mor.status,mor.data_entrada,mor.data_saida,m.tag as mtag,e.nome as enome FROM moradores mor LEFT JOIN moradias m ON mor.moradia_id=m.id LEFT JOIN empresas e ON mor.empresa_id=e.id"
    if not is_admin() and eid(): sql += f" WHERE mor.empresa_id={eid()}"
    return jsonify([dict(r) for r in db.execute(sql).fetchall()])

@app.route("/api/historico_mensal")
@login_required
def api_hist():
    db = get_db()
    return jsonify([dict(r) for r in db.execute("""
        SELECT strftime('%Y-%m',h.data_inicio) as mes, m.tag as mtag, e.nome as enome, COUNT(*) as total
        FROM historico_moradores h LEFT JOIN moradias m ON h.moradia_id=m.id LEFT JOIN empresas e ON h.empresa_id=e.id
        WHERE h.data_inicio IS NOT NULL GROUP BY mes, m.tag, e.nome ORDER BY mes DESC, m.tag
    """).fetchall()])

@app.route("/lgpd")
@login_required
@admin_required
def lgpd():
    db = get_db()
    logs = db.execute("SELECT la.*, u.nome as unome, u.email as uemail FROM log_auditoria la LEFT JOIN usuarios u ON la.usuario_id=u.id ORDER BY la.data_hora DESC LIMIT 50").fetchall()
    return render_template("lgpd.html", logs=logs)


# ═══════════════════════════════════════════════════════════════
# INIT
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    init_db()
    print()
    print("╔════════════════════════════════════════════════════════╗")
    print("║  SIGAM — Sistema Integrado de Gestão de Moradias      ║")
    print("║                                                        ║")
    print("║  🌐 http://localhost:5000                              ║")
    print("║  📧 matheus.cruz@samarco.com / admin123                ║")
    print("╚════════════════════════════════════════════════════════╝")
    print()
    app.run(debug=True, host="0.0.0.0", port=5000)
