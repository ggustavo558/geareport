"""G&A Report - gestão de laudos de engenharia clínica (G&A MEDTECH).
Executar:  python app.py   (abre o navegador em http://127.0.0.1:5050)
"""
import json
import os
import re
import sys
import threading
import webbrowser
from datetime import date, datetime

from flask import (Flask, abort, flash, redirect, render_template, request, send_file, url_for)

import calc
import db
from importar import importar_clientes
from pdfgen import gerar_pdf

app = Flask(__name__)
app.secret_key = "laudos-ec-local"
PORTA = 5050


# ------------------------------------------------------------------ utilidades
def con():
    return db.conectar()


@app.template_filter("br")
def f_br(v, casas=3):
    if v is None or v == "":
        return ""
    try:
        return calc.fmt(float(v), casas)
    except (TypeError, ValueError):
        return v


@app.template_filter("data")
def f_data(iso):
    if not iso:
        return ""
    try:
        return datetime.strptime(str(iso)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return iso


@app.template_filter("num")
def f_num(v):
    """Número para campos de formulário (vírgula decimal, sem zeros inúteis)."""
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    s = ("%.6f" % f).rstrip("0").rstrip(".")
    return s.replace(".", ",")


@app.context_processor
def globais():
    return {"TIPOS": db.TIPOS_CURTOS, "REGRAS": calc.REGRAS, "CHAVES_IEC": calc.CHAVES_IEC,
            "hoje": date.today().isoformat()}


def add_meses(iso, meses):
    d = datetime.strptime(iso[:10], "%Y-%m-%d").date()
    m = d.month - 1 + int(meses)
    ano, mes = d.year + m // 12, m % 12 + 1
    dias = [31, 29 if ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return date(ano, mes, min(d.day, dias[mes - 1])).isoformat()


def limpar_nome(t):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(t or "")).strip().rstrip(".")
    return re.sub(r"\s+", " ", t)[:80] or "SEM NOME"


def row(r):
    return dict(r) if r else None


def form_dict(campos):
    return {c: (request.form.get(c) or "").strip() for c in campos}


def empresa(c):
    return {r["chave"]: r["valor"] for r in c.execute("SELECT * FROM config")}


# ------------------------------------------------------------------ início
@app.route("/")
def inicio():
    c = con()
    stats = {
        "clientes": c.execute("SELECT COUNT(*) FROM clientes WHERE ativo=1").fetchone()[0],
        "equipamentos": c.execute("SELECT COUNT(*) FROM equipamentos WHERE ativo=1").fetchone()[0],
        "laudos": c.execute("SELECT COUNT(*) FROM laudos WHERE status='emitido'").fetchone()[0],
        "rascunhos": c.execute("SELECT COUNT(*) FROM laudos WHERE status='rascunho'").fetchone()[0],
    }
    padroes_venc = c.execute("SELECT * FROM padroes WHERE ativo=1 AND validade <> '' AND validade <= date('now','+30 day') "
                             "ORDER BY validade").fetchall()
    ultimos = c.execute("""SELECT l.*, cl.nome cliente, e.descricao equip, e.tag FROM laudos l
        LEFT JOIN clientes cl ON cl.id=l.cliente_id LEFT JOIN equipamentos e ON e.id=l.equipamento_id
        ORDER BY l.id DESC LIMIT 10""").fetchall()
    venc = vencimentos_lista(c, 30)
    return render_template("inicio.html", stats=stats, padroes_venc=padroes_venc, ultimos=ultimos, venc=venc)


# ------------------------------------------------------------------ clientes
CAMPOS_CLI = ["codigo_erp", "tipo", "nome", "razao_social", "documento", "ie", "telefone", "email", "cep",
              "logradouro", "numero", "complemento", "bairro", "cidade", "uf"]


@app.route("/clientes")
def clientes():
    q = request.args.get("q", "").strip()
    c = con()
    sql = """SELECT cl.*, (SELECT COUNT(*) FROM equipamentos e WHERE e.cliente_id=cl.id AND e.ativo=1) n_equip
             FROM clientes cl WHERE 1=1"""
    par = []
    if q:
        sql += " AND (cl.nome LIKE ? OR cl.razao_social LIKE ? OR cl.documento LIKE ? OR cl.codigo_erp = ? OR cl.cidade LIKE ?)"
        par = [f"%{q}%", f"%{q}%", f"%{q}%", q, f"%{q}%"]
    sql += " ORDER BY cl.ativo DESC, cl.nome"
    return render_template("clientes.html", clientes=c.execute(sql, par).fetchall(), q=q)


@app.route("/clientes/novo", methods=["GET", "POST"])
@app.route("/clientes/<int:cid>/editar", methods=["GET", "POST"])
def cliente_form(cid=None):
    c = con()
    cli = row(c.execute("SELECT * FROM clientes WHERE id=?", (cid,)).fetchone()) if cid else {}
    if request.method == "POST":
        d = form_dict(CAMPOS_CLI)
        d["ativo"] = 1 if request.form.get("ativo") else 0
        if not d["nome"]:
            flash("Informe o nome do cliente.", "erro")
            return render_template("cliente_form.html", cli=d)
        cols = list(d)
        if cid:
            c.execute(f"UPDATE clientes SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [d[k] for k in cols] + [cid])
        else:
            cid = c.execute(f"INSERT INTO clientes({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                            [d[k] for k in cols]).lastrowid
        c.commit()
        flash("Cliente salvo.", "ok")
        return redirect(url_for("cliente_ver", cid=cid))
    return render_template("cliente_form.html", cli=cli or {"ativo": 1, "tipo": "PJ"})


@app.route("/clientes/<int:cid>")
def cliente_ver(cid):
    c = con()
    cli = c.execute("SELECT * FROM clientes WHERE id=?", (cid,)).fetchone() or abort(404)
    equips = c.execute("SELECT * FROM equipamentos WHERE cliente_id=? ORDER BY ativo DESC, descricao, tag", (cid,)).fetchall()
    laudos = c.execute("""SELECT l.*, e.descricao equip, e.tag FROM laudos l JOIN equipamentos e ON e.id=l.equipamento_id
                          WHERE l.cliente_id=? ORDER BY l.id DESC LIMIT 200""", (cid,)).fetchall()
    return render_template("cliente_ver.html", cli=cli, equips=equips, laudos=laudos)


@app.route("/clientes/importar", methods=["GET", "POST"])
def clientes_importar():
    if request.method == "POST":
        f = request.files.get("arquivo")
        if not f or not f.filename:
            flash("Escolha o arquivo exportado do ERP.", "erro")
        else:
            try:
                n, a, i = importar_clientes(con(), f.filename, f.read())
                flash(f"Importação concluída: {n} novos, {a} atualizados, {i} linhas ignoradas.", "ok")
                return redirect(url_for("clientes"))
            except Exception as e:  # noqa: BLE001
                flash(f"Não foi possível importar: {e}", "erro")
    return render_template("clientes_importar.html")


# ------------------------------------------------------------------ equipamentos
CAMPOS_EQ = ["cliente_id", "descricao", "fabricante", "modelo", "tag", "serie", "patrimonio", "localizacao",
             "classe", "parte_aplicada", "cabo_destacavel", "observacoes"]


@app.route("/equipamentos")
def equipamentos():
    q = request.args.get("q", "").strip()
    c = con()
    sql = "SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE 1=1"
    par = []
    if q:
        sql += (" AND (e.descricao LIKE ? OR e.tag LIKE ? OR e.serie LIKE ? OR e.patrimonio LIKE ? OR e.modelo LIKE ?"
                " OR cl.nome LIKE ?)")
        par = [f"%{q}%"] * 6
    sql += " ORDER BY cl.nome, e.descricao LIMIT 500"
    return render_template("equipamentos.html", equips=c.execute(sql, par).fetchall(), q=q)


@app.route("/equipamentos/novo", methods=["GET", "POST"])
@app.route("/equipamentos/<int:eid>/editar", methods=["GET", "POST"])
def equip_form(eid=None):
    c = con()
    eq = row(c.execute("SELECT * FROM equipamentos WHERE id=?", (eid,)).fetchone()) if eid else \
        {"cliente_id": request.args.get("cliente_id", ""), "classe": "I", "parte_aplicada": "", "cabo_destacavel": "NÃO", "ativo": 1}
    clientes_ = c.execute("SELECT id, nome, cidade FROM clientes WHERE ativo=1 OR id=? ORDER BY nome",
                          (eq.get("cliente_id") or 0,)).fetchall()
    descricoes = [r[0] for r in c.execute("SELECT DISTINCT descricao FROM equipamentos UNION "
                                          "SELECT DISTINCT tipo_equipamento FROM procedimentos WHERE tipo_equipamento<>'' ORDER BY 1")]
    if request.method == "POST":
        d = form_dict(CAMPOS_EQ)
        d["descricao"] = d["descricao"].upper()
        d["ativo"] = 1 if request.form.get("ativo") else 0
        if not d["cliente_id"] or not d["descricao"]:
            flash("Cliente e descrição são obrigatórios.", "erro")
            return render_template("equip_form.html", eq=d, clientes=clientes_, descricoes=descricoes)
        cols = list(d)
        if eid:
            c.execute(f"UPDATE equipamentos SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [d[k] for k in cols] + [eid])
        else:
            eid = c.execute(f"INSERT INTO equipamentos({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                            [d[k] for k in cols]).lastrowid
        c.commit()
        flash("Equipamento salvo.", "ok")
        if request.form.get("acao") == "novo_outro":
            return redirect(url_for("equip_form", cliente_id=d["cliente_id"]))
        return redirect(url_for("equip_ver", eid=eid))
    return render_template("equip_form.html", eq=eq, clientes=clientes_, descricoes=descricoes)


@app.route("/equipamentos/<int:eid>")
def equip_ver(eid):
    c = con()
    eq = c.execute("SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE e.id=?",
                   (eid,)).fetchone() or abort(404)
    laudos = c.execute("SELECT * FROM laudos WHERE equipamento_id=? ORDER BY id DESC", (eid,)).fetchall()
    procs = c.execute("SELECT * FROM procedimentos WHERE ativo=1 ORDER BY tipo, nome").fetchall()
    return render_template("equip_ver.html", eq=eq, laudos=laudos, procs=procs)


# ------------------------------------------------------------------ técnicos
@app.route("/tecnicos", methods=["GET", "POST"])
def tecnicos():
    c = con()
    if request.method == "POST":
        tid = request.form.get("id")
        nome = (request.form.get("nome") or "").strip().upper()
        reg = (request.form.get("registro") or "").strip()
        ativo = 1 if request.form.get("ativo", "1") == "1" else 0
        if nome:
            if tid:
                c.execute("UPDATE tecnicos SET nome=?, registro=?, ativo=? WHERE id=?", (nome, reg, ativo, tid))
            else:
                c.execute("INSERT INTO tecnicos(nome, registro) VALUES(?,?)", (nome, reg))
            c.commit()
            flash("Técnico salvo.", "ok")
        return redirect(url_for("tecnicos"))
    return render_template("tecnicos.html", tecnicos=c.execute("SELECT * FROM tecnicos ORDER BY ativo DESC, nome").fetchall())


# ------------------------------------------------------------------ padrões
CAMPOS_PAD = ["descricao", "fabricante", "modelo", "tag", "serie", "patrimonio", "certificado", "emissor",
              "data_calibracao", "validade", "rastreabilidade"]


@app.route("/padroes")
def padroes():
    c = con()
    lista = c.execute("""SELECT p.*, (SELECT GROUP_CONCAT(DISTINCT grandeza) FROM padrao_pontos WHERE padrao_id=p.id) grandezas
                         FROM padroes p ORDER BY p.ativo DESC, p.descricao""").fetchall()
    return render_template("padroes.html", padroes=lista)


@app.route("/padroes/novo", methods=["GET", "POST"])
@app.route("/padroes/<int:pid>/editar", methods=["GET", "POST"])
def padrao_form(pid=None):
    c = con()
    p = row(c.execute("SELECT * FROM padroes WHERE id=?", (pid,)).fetchone()) if pid else {"ativo": 1}
    pontos = [dict(r) for r in c.execute("SELECT * FROM padrao_pontos WHERE padrao_id=? ORDER BY grandeza, nominal",
                                         (pid or 0,))]
    if request.method == "POST":
        d = form_dict(CAMPOS_PAD)
        d["descricao"] = d["descricao"].upper()
        d["ativo"] = 1 if request.form.get("ativo") else 0
        try:
            pts = json.loads(request.form.get("pontos_json") or "[]")
        except json.JSONDecodeError:
            pts = []
        if not d["descricao"]:
            flash("Informe a descrição do padrão.", "erro")
            return render_template("padrao_form.html", p=d, pontos=pts)
        cols = list(d)
        if pid:
            c.execute(f"UPDATE padroes SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [d[k] for k in cols] + [pid])
        else:
            pid = c.execute(f"INSERT INTO padroes({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                            [d[k] for k in cols]).lastrowid
        c.execute("DELETE FROM padrao_pontos WHERE padrao_id=?", (pid,))
        for pt in pts:
            g = (pt.get("grandeza") or "").strip()
            n = calc.num(pt.get("nominal"))
            if not g or n is None:
                continue
            c.execute("INSERT INTO padrao_pontos(padrao_id,grandeza,unidade,nominal,tendencia,U,k) VALUES(?,?,?,?,?,?,?)",
                      (pid, g, pt.get("unidade", ""), n, calc.num(pt.get("tendencia")) or 0.0,
                       calc.num(pt.get("U")) or 0.0, calc.num(pt.get("k")) or 2.0))
        c.commit()
        flash("Padrão salvo.", "ok")
        return redirect(url_for("padroes"))
    grandezas = sorted({r[0] for r in c.execute("SELECT DISTINCT grandeza FROM padrao_pontos")} |
                       {s.get("grandeza") for pr in c.execute("SELECT estrutura FROM procedimentos")
                        for s in json.loads(pr[0]).get("secoes", []) if s.get("grandeza")})
    return render_template("padrao_form.html", p=p, pontos=pontos, grandezas=grandezas)


# ------------------------------------------------------------------ procedimentos
@app.route("/procedimentos")
def procedimentos():
    c = con()
    return render_template("procedimentos.html",
                           procs=c.execute("SELECT * FROM procedimentos ORDER BY ativo DESC, tipo, nome").fetchall())


@app.route("/procedimentos/novo", methods=["GET", "POST"])
@app.route("/procedimentos/<int:pid>/editar", methods=["GET", "POST"])
def proc_form(pid=None):
    c = con()
    pr = row(c.execute("SELECT * FROM procedimentos WHERE id=?", (pid,)).fetchone()) if pid else \
        {"tipo": request.args.get("tipo", "CAL"), "validade_meses": 12, "regra": db.cfg(c, "regra_padrao", "banda_guarda"),
         "estrutura": json.dumps({"secoes": []}), "ativo": 1, "versao": "1.0", "data_revisao": date.today().isoformat()}
    if request.method == "POST":
        d = form_dict(["codigo", "nome", "tipo", "versao", "data_revisao", "tipo_equipamento", "validade_meses", "regra"])
        d["nome"] = d["nome"].upper()
        d["tipo_equipamento"] = d["tipo_equipamento"].upper()
        d["ativo"] = 1 if request.form.get("ativo") else 0
        try:
            est = json.loads(request.form.get("estrutura") or "{}")
        except json.JSONDecodeError:
            est = {"secoes": []}
        d["estrutura"] = json.dumps(est, ensure_ascii=False)
        if not d["nome"]:
            flash("Informe o nome do procedimento.", "erro")
            return render_template("proc_form.html", pr=d)
        cols = list(d)
        if pid:
            c.execute(f"UPDATE procedimentos SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [d[k] for k in cols] + [pid])
        else:
            pid = c.execute(f"INSERT INTO procedimentos({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                            [d[k] for k in cols]).lastrowid
        c.commit()
        flash("Procedimento salvo. Laudos já emitidos não são alterados (cada laudo guarda a versão usada).", "ok")
        return redirect(url_for("procedimentos"))
    grandezas = sorted({r[0] for r in c.execute("SELECT DISTINCT grandeza FROM padrao_pontos")})
    return render_template("proc_form.html", pr=pr, grandezas=grandezas)


@app.route("/procedimentos/<int:pid>/duplicar", methods=["POST"])
def proc_duplicar(pid):
    c = con()
    pr = row(c.execute("SELECT * FROM procedimentos WHERE id=?", (pid,)).fetchone()) or abort(404)
    pr.pop("id")
    pr["nome"] = pr["nome"] + " (CÓPIA)"
    cols = list(pr)
    nid = c.execute(f"INSERT INTO procedimentos({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                    [pr[k] for k in cols]).lastrowid
    c.commit()
    return redirect(url_for("proc_form", pid=nid))


# ------------------------------------------------------------------ laudos
@app.route("/laudos")
def laudos():
    c = con()
    f = {k: request.args.get(k, "").strip() for k in ["q", "tipo", "status", "de", "ate"]}
    sql = """SELECT l.*, cl.nome cliente, e.descricao equip, e.tag, e.serie FROM laudos l
             LEFT JOIN clientes cl ON cl.id=l.cliente_id LEFT JOIN equipamentos e ON e.id=l.equipamento_id WHERE 1=1"""
    par = []
    if f["q"]:
        sql += " AND (l.numero LIKE ? OR cl.nome LIKE ? OR e.tag LIKE ? OR e.serie LIKE ? OR l.os_numero LIKE ?)"
        par += [f"%{f['q']}%"] * 5
    if f["tipo"]:
        sql += " AND l.tipo=?"
        par.append(f["tipo"])
    if f["status"]:
        sql += " AND l.status=?"
        par.append(f["status"])
    if f["de"]:
        sql += " AND l.data_execucao>=?"
        par.append(f["de"])
    if f["ate"]:
        sql += " AND l.data_execucao<=?"
        par.append(f["ate"])
    sql += " ORDER BY l.id DESC LIMIT 1000"
    return render_template("laudos.html", laudos=c.execute(sql, par).fetchall(), f=f)


@app.route("/laudos/novo", methods=["GET", "POST"])
def laudo_novo():
    c = con()
    if request.method == "POST":
        eid = request.form.get("equipamento_id")
        pid = request.form.get("procedimento_id")
        eq = c.execute("SELECT * FROM equipamentos WHERE id=?", (eid,)).fetchone()
        pr = c.execute("SELECT * FROM procedimentos WHERE id=?", (pid,)).fetchone()
        if not eq or not pr:
            flash("Escolha o equipamento e o procedimento.", "erro")
            return redirect(url_for("laudo_novo", cliente_id=request.form.get("cliente_id", "")))
        lid = criar_rascunho(c, eq, pr)
        return redirect(url_for("laudo_editar", lid=lid))
    cid = request.args.get("cliente_id", "")
    eid = request.args.get("equipamento_id", "")
    if eid and not cid:
        r = c.execute("SELECT cliente_id FROM equipamentos WHERE id=?", (eid,)).fetchone()
        cid = str(r[0]) if r else ""
    clientes_ = c.execute("SELECT id, nome, cidade FROM clientes WHERE ativo=1 ORDER BY nome").fetchall()
    equips = c.execute("SELECT * FROM equipamentos WHERE ativo=1 AND cliente_id=? ORDER BY descricao, tag",
                       (cid or 0,)).fetchall()
    procs = c.execute("SELECT * FROM procedimentos WHERE ativo=1 ORDER BY tipo, nome").fetchall()
    return render_template("laudo_novo.html", clientes=clientes_, equips=equips, procs=procs, cid=cid, eid=eid,
                           tipo=request.args.get("tipo", ""))


def criar_rascunho(c, eq, pr, base=None):
    cli = c.execute("SELECT * FROM clientes WHERE id=?", (eq["cliente_id"],)).fetchone()
    hoje = date.today().isoformat()
    snap = {"codigo": pr["codigo"], "nome": pr["nome"], "versao": pr["versao"], "data_revisao": pr["data_revisao"],
            "tipo": pr["tipo"], **json.loads(pr["estrutura"])}
    # padrões sugeridos: o último laudo do mesmo procedimento
    padroes_sug = {"lista": [], "secoes": {}}
    ult = c.execute("SELECT padroes FROM laudos WHERE procedimento_id=? AND padroes IS NOT NULL ORDER BY id DESC LIMIT 1",
                    (pr["id"],)).fetchone()
    if ult and ult[0]:
        padroes_sug = json.loads(ult[0])
    tec = base["tecnico_id"] if base else None
    lid = c.execute("""INSERT INTO laudos(tipo,status,cliente_id,equipamento_id,procedimento_id,tecnico_id,local,
                       data_execucao,data_emissao,validade,regra,snapshot,dados,padroes)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (pr["tipo"], "rascunho", eq["cliente_id"], eq["id"], pr["id"], tec, cli["nome"] if cli else "",
                     hoje, hoje, add_meses(hoje, pr["validade_meses"] or 12), pr["regra"] or "banda_guarda",
                     json.dumps(snap, ensure_ascii=False), json.dumps({"secoes": {}}),
                     json.dumps(padroes_sug))).lastrowid
    c.commit()
    return lid


def carregar_laudo(c, lid):
    la = row(c.execute("SELECT * FROM laudos WHERE id=?", (lid,)).fetchone())
    if not la:
        abort(404)
    la["snap"] = json.loads(la["snapshot"])
    la["d"] = json.loads(la["dados"] or "{}")
    la["p"] = json.loads(la["padroes"] or "{}") or {"lista": [], "secoes": {}}
    return la


def dados_do_form(snap):
    """Lê o formulário do laudo e monta o dicionário de dados."""
    d = {"secoes": {}}
    for sec in snap.get("secoes", []):
        sid = str(sec["id"])
        itens = {}
        for it in sec.get("itens", []):
            iid = str(it["id"])
            reg = {"obs": (request.form.get(f"O|{sid}|{iid}") or "").strip()}
            if sec["tipo"] == "quant":
                n = int(sec.get("n_leituras") or 3)
                reg["leituras"] = [(request.form.get(f"L|{sid}|{iid}|{k}") or "").strip() for k in range(n)]
            elif sec["tipo"] == "valor":
                reg["valor"] = (request.form.get(f"V|{sid}|{iid}") or "").strip()
            else:
                reg["check"] = request.form.get(f"C|{sid}|{iid}") or ""
            itens[iid] = reg
        d["secoes"][sid] = {"itens": itens}
    return d


def padroes_do_form(snap):
    lista = [int(x) for x in request.form.getlist("padroes") if x.isdigit()]
    secoes = {}
    for sec in snap.get("secoes", []):
        if sec["tipo"] == "quant":
            v = request.form.get(f"P|{sec['id']}")
            if v and v.isdigit():
                secoes[str(sec["id"])] = int(v)
                if int(v) not in lista:
                    lista.append(int(v))
    return {"lista": lista, "secoes": secoes}


def pontos_por_secao(c, snap, pmap):
    out = {}
    for sec in snap.get("secoes", []):
        if sec["tipo"] != "quant":
            continue
        pid = pmap.get("secoes", {}).get(str(sec["id"]))
        if not pid:
            out[str(sec["id"])] = None
            continue
        g = sec.get("grandeza") or ""
        pts = [dict(r) for r in c.execute("SELECT * FROM padrao_pontos WHERE padrao_id=? AND grandeza=?", (pid, g))]
        out[str(sec["id"])] = pts
    return out


def executar_calculo(c, la, dados, pmap, regra):
    eq = row(c.execute("SELECT * FROM equipamentos WHERE id=?", (la["equipamento_id"],)).fetchone())
    if la["status"] == "emitido" and la["d"].get("_snap_equip"):
        eq = la["d"]["_snap_equip"]
    pts = pontos_por_secao(c, la["snap"], pmap)
    res = calc.calcular_laudo(la["snap"], dados, eq, pts, regra)
    nomes = {r["id"]: r for r in c.execute("SELECT * FROM padroes")}
    for rsec in res["secoes"]:
        sid = str(rsec["secao"]["id"])
        pid = pmap.get("secoes", {}).get(sid)
        if rsec["secao"]["tipo"] == "quant":
            if pid and pid in nomes:
                p = nomes[pid]
                rsec["padrao_txt"] = f"{p['descricao']} {p['tag'] or p['serie'] or ''}".strip()
                if not pts.get(sid):
                    res["avisos"].append(f"{rsec['secao']['titulo']}: o padrão escolhido não tem pontos da grandeza "
                                         f"'{rsec['secao'].get('grandeza')}' - tendência e incerteza do padrão = 0.")
            else:
                rsec["padrao_txt"] = "—"
                res["avisos"].append(f"{rsec['secao']['titulo']}: nenhum padrão selecionado.")
    return res, eq


@app.route("/laudos/<int:lid>/editar", methods=["GET", "POST"])
def laudo_editar(lid):
    c = con()
    la = carregar_laudo(c, lid)
    if la["status"] == "emitido" and request.method == "GET" and not request.args.get("revisar"):
        return redirect(url_for("laudo_ver", lid=lid))
    if request.method == "POST":
        cab = form_dict(["tecnico_id", "os_numero", "local", "data_execucao", "data_emissao", "validade", "observacoes", "regra"])
        cab["tecnico_id"] = cab["tecnico_id"] or None
        dados = dados_do_form(la["snap"])
        pmap = padroes_do_form(la["snap"])
        c.execute("""UPDATE laudos SET tecnico_id=?, os_numero=?, local=?, data_execucao=?, data_emissao=?, validade=?,
                     observacoes=?, regra=?, dados=?, padroes=? WHERE id=?""",
                  (cab["tecnico_id"], cab["os_numero"], cab["local"], cab["data_execucao"], cab["data_emissao"],
                   cab["validade"], cab["observacoes"], cab["regra"], json.dumps(dados, ensure_ascii=False),
                   json.dumps(pmap), lid))
        c.commit()
        if request.form.get("acao") == "emitir":
            return emitir(c, lid)
        flash("Rascunho salvo.", "ok")
        return redirect(url_for("laudo_editar", lid=lid, revisar=1 if la["status"] == "emitido" else None))
    eq = c.execute("SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE e.id=?",
                   (la["equipamento_id"],)).fetchone()
    tecs = c.execute("SELECT * FROM tecnicos WHERE ativo=1 OR id=? ORDER BY nome", (la["tecnico_id"] or 0,)).fetchall()
    pads = [dict(r) for r in c.execute("SELECT * FROM padroes WHERE ativo=1 OR id IN (%s) ORDER BY descricao" %
                                       (",".join(str(int(x)) for x in la["p"].get("lista", [])) or "0"))]
    gmap = {}
    for r in c.execute("SELECT DISTINCT padrao_id, grandeza FROM padrao_pontos"):
        gmap.setdefault(r[0], set()).add(r[1])
    for p in pads:
        p["grandezas"] = sorted(gmap.get(p["id"], []))
    # sugere automaticamente o padrão de cada seção (o que tem a grandeza; prefere os já marcados)
    la["p"].setdefault("secoes", {})
    la["p"].setdefault("lista", [])
    for sec in la["snap"].get("secoes", []):
        sid = str(sec["id"])
        if sec["tipo"] != "quant" or la["p"]["secoes"].get(sid):
            continue
        cand = [p for p in pads if sec.get("grandeza") in p["grandezas"] and p.get("ativo")]
        cand.sort(key=lambda p: ((p.get("validade") or "9999") < (la.get("data_execucao") or ""), p["id"] not in la["p"]["lista"]))
        if cand:
            la["p"]["secoes"][sid] = cand[0]["id"]
            if cand[0]["id"] not in la["p"]["lista"]:
                la["p"]["lista"].append(cand[0]["id"])
    res, _ = executar_calculo(c, la, la["d"], la["p"], la["regra"])
    return render_template("laudo_form.html", la=la, eq=eq, tecs=tecs, pads=pads, res=res)


@app.route("/laudos/<int:lid>/calcular", methods=["POST"])
def laudo_calcular(lid):
    c = con()
    la = carregar_laudo(c, lid)
    dados = dados_do_form(la["snap"])
    pmap = padroes_do_form(la["snap"])
    res, _ = executar_calculo(c, la, dados, pmap, request.form.get("regra") or la["regra"])
    return render_template("_resultado.html", res=res, tipo=la["tipo"])


def caminho_pdf(c, la, cli, eq):
    base = db.cfg(c, "pasta_laudos") or os.path.join(db.BASE, "Laudos")
    ident = eq.get("tag") or eq.get("serie") or eq.get("patrimonio") or f"ID{eq['id']}"
    pasta = os.path.join(base, limpar_nome(cli.get("nome")), limpar_nome(f"{eq.get('descricao')} - {ident}"),
                         (la.get("data_execucao") or date.today().isoformat())[:4])
    return os.path.join(pasta, f"{la['tipo']}_{la['numero']}.pdf")


def emitir(c, lid, reemissao=False):
    la = carregar_laudo(c, lid)
    erros = []
    if not la.get("tecnico_id"):
        erros.append("Selecione o técnico executor.")
    if not la.get("data_execucao"):
        erros.append("Informe a data de execução.")
    pads = [row(c.execute("SELECT * FROM padroes WHERE id=?", (pid,)).fetchone()) for pid in la["p"].get("lista", [])]
    pads = [p for p in pads if p]
    for p in pads:
        p["vencido"] = bool(p.get("validade") and la.get("data_execucao") and p["validade"] < la["data_execucao"])
        if p["vencido"]:
            erros.append(f"Padrão {p['descricao']} ({p.get('tag') or p.get('serie')}) estava vencido em "
                         f"{f_data(la['data_execucao'])} (validade {f_data(p['validade'])}).")
    if la["tipo"] in ("CAL", "TSE") and not pads:
        erros.append("Selecione os padrões utilizados.")
    res, eq = executar_calculo(c, la, la["d"], la["p"], la["regra"])
    if res["geral"] == "PENDENTE":
        erros.append("Há itens sem preenchimento (marque N/A no que não se aplica).")
    if erros and not reemissao:
        for e in erros:
            flash(e, "erro")
        return redirect(url_for("laudo_editar", lid=lid, revisar=1 if la["status"] == "emitido" else None))

    cli = (la["d"].get("_snap_cliente") if reemissao and la["d"].get("_snap_cliente") else
           row(c.execute("SELECT * FROM clientes WHERE id=?", (la["cliente_id"],)).fetchone()))
    eq = la["d"].get("_snap_equip") if reemissao and la["d"].get("_snap_equip") else eq
    if not la.get("numero"):
        ano = (la.get("data_emissao") or date.today().isoformat())[:4]
        seq = int(db.cfg(c, "proximo_numero", "1") or 1)
        numero = f"{ano}{seq:05d}"
        while c.execute("SELECT 1 FROM laudos WHERE numero=?", (numero,)).fetchone():
            seq += 1
            numero = f"{ano}{seq:05d}"
        db.set_cfg(c, "proximo_numero", str(seq + 1))
        la["numero"] = numero
    tec = row(c.execute("SELECT * FROM tecnicos WHERE id=?", (la["tecnico_id"],)).fetchone()) or {}
    emp = empresa(c)
    caminho = caminho_pdf(c, la, cli, eq)
    ctx = {"empresa": emp, "laudo": la, "cliente": cli, "equip": eq, "proc": la["snap"], "padroes": pads,
           "resultado": res, "tecnico_nome": tec.get("nome", ""), "tecnico_registro": tec.get("registro", ""),
           "logo": os.path.join(db.DADOS, "logo.png"), "assinatura": os.path.join(db.DADOS, "assinatura.png")}
    try:
        gerar_pdf(caminho, ctx)
    except PermissionError:
        flash("Não consegui gravar o PDF: feche o arquivo se ele estiver aberto e tente de novo.", "erro")
        return redirect(url_for("laudo_ver", lid=lid) if la["status"] == "emitido" else url_for("laudo_editar", lid=lid))
    d = la["d"]
    d["_snap_cliente"], d["_snap_equip"] = cli, eq
    d["_snap_padroes"] = pads
    c.execute("UPDATE laudos SET numero=?, status='emitido', resultado=?, pdf_path=?, dados=? WHERE id=?",
              (la["numero"], res["geral"], caminho, json.dumps(d, ensure_ascii=False, default=str), lid))
    c.commit()
    flash(f"Laudo {la['numero']} emitido e salvo em: {caminho}", "ok")
    return redirect(url_for("laudo_ver", lid=lid))


@app.route("/laudos/<int:lid>")
def laudo_ver(lid):
    c = con()
    la = carregar_laudo(c, lid)
    eq = c.execute("SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE e.id=?",
                   (la["equipamento_id"],)).fetchone()
    if la["status"] != "emitido":
        return redirect(url_for("laudo_editar", lid=lid))
    res, _ = executar_calculo(c, la, la["d"], la["p"], la["regra"])
    tec = c.execute("SELECT * FROM tecnicos WHERE id=?", (la["tecnico_id"] or 0,)).fetchone()
    existe = bool(la.get("pdf_path") and os.path.exists(la["pdf_path"]))
    return render_template("laudo_ver.html", la=la, eq=eq, res=res, tec=tec, existe=existe)


@app.route("/laudos/<int:lid>/pdf")
def laudo_pdf(lid):
    c = con()
    la = carregar_laudo(c, lid)
    if not la.get("pdf_path") or not os.path.exists(la["pdf_path"]):
        flash("Arquivo PDF não encontrado. Use 'Gerar PDF novamente'.", "erro")
        return redirect(url_for("laudo_ver", lid=lid))
    return send_file(la["pdf_path"], mimetype="application/pdf")


@app.route("/laudos/<int:lid>/reemitir", methods=["POST"])
def laudo_reemitir(lid):
    return emitir(con(), lid, reemissao=True)


@app.route("/laudos/<int:lid>/revisar", methods=["POST"])
def laudo_revisar(lid):
    """Volta um laudo emitido para edição mantendo o número (para corrigir erro de digitação)."""
    c = con()
    c.execute("UPDATE laudos SET status='rascunho' WHERE id=?", (lid,))
    c.commit()
    flash("Laudo reaberto para correção. Ao emitir novamente, o mesmo número será mantido e o PDF substituído.", "ok")
    return redirect(url_for("laudo_editar", lid=lid))


@app.route("/laudos/<int:lid>/duplicar", methods=["POST"])
def laudo_duplicar(lid):
    """Novo laudo do mesmo equipamento/procedimento (ex.: próxima calibração)."""
    c = con()
    la = carregar_laudo(c, lid)
    eq = c.execute("SELECT * FROM equipamentos WHERE id=?", (la["equipamento_id"],)).fetchone()
    pr = c.execute("SELECT * FROM procedimentos WHERE id=?", (la["procedimento_id"],)).fetchone()
    if not pr:
        flash("O procedimento original foi excluído.", "erro")
        return redirect(url_for("laudo_ver", lid=lid))
    nid = criar_rascunho(c, eq, pr, base=la)
    return redirect(url_for("laudo_editar", lid=nid))


@app.route("/laudos/<int:lid>/excluir", methods=["POST"])
def laudo_excluir(lid):
    c = con()
    la = carregar_laudo(c, lid)
    if la["status"] == "emitido" or la.get("numero"):
        flash("Laudos que já receberam número não podem ser excluídos (rastreabilidade).", "erro")
        return redirect(url_for("laudo_ver", lid=lid))
    c.execute("DELETE FROM laudos WHERE id=?", (lid,))
    c.commit()
    flash("Rascunho excluído.", "ok")
    return redirect(url_for("laudos"))


@app.route("/laudos/<int:lid>/pasta", methods=["POST"])
def laudo_pasta(lid):
    la = carregar_laudo(con(), lid)
    pasta = os.path.dirname(la.get("pdf_path") or "")
    if pasta and os.path.isdir(pasta) and sys.platform.startswith("win"):
        os.startfile(pasta)  # noqa: S606
    else:
        flash(f"Pasta: {pasta}", "ok")
    return redirect(url_for("laudo_ver", lid=lid))


# ------------------------------------------------------------------ vencimentos
def vencimentos_lista(c, dias):
    return c.execute("""
        SELECT l.*, cl.nome cliente, e.descricao equip, e.tag, e.serie, e.localizacao,
               CAST(julianday(l.validade) - julianday('now','localtime') AS INTEGER) dias
        FROM laudos l JOIN equipamentos e ON e.id=l.equipamento_id JOIN clientes cl ON cl.id=l.cliente_id
        WHERE l.status='emitido' AND e.ativo=1 AND l.id IN (
            SELECT MAX(id) FROM laudos WHERE status='emitido' GROUP BY equipamento_id, tipo)
          AND l.validade <= date('now','localtime', ?)
        ORDER BY l.validade""", (f"+{int(dias)} day",)).fetchall()


@app.route("/vencimentos")
def vencimentos():
    dias = request.args.get("dias", "60")
    dias = int(dias) if dias.isdigit() else 60
    return render_template("vencimentos.html", lista=vencimentos_lista(con(), dias), dias=dias)


# ------------------------------------------------------------------ configurações
CAMPOS_CFG = ["empresa_nome", "empresa_cnpj", "empresa_endereco", "empresa_telefone", "empresa_email", "rt_nome",
              "rt_registro", "pasta_laudos", "proximo_numero", "regra_padrao", "obs_padrao"]


@app.route("/config", methods=["GET", "POST"])
def config():
    c = con()
    if request.method == "POST":
        for k in CAMPOS_CFG:
            db.set_cfg(c, k, (request.form.get(k) or "").strip())
        for campo in ("logo", "assinatura"):
            f = request.files.get(campo)
            if f and f.filename:
                if not f.filename.lower().endswith(".png") and not f.filename.lower().endswith((".jpg", ".jpeg")):
                    flash("Use imagens PNG ou JPG.", "erro")
                    continue
                from reportlab.lib.utils import ImageReader  # valida a imagem
                dados = f.read()
                try:
                    import io
                    ImageReader(io.BytesIO(dados))
                except Exception:  # noqa: BLE001
                    flash(f"Imagem de {campo} inválida.", "erro")
                    continue
                with open(os.path.join(db.DADOS, f"{campo}.png"), "wb") as fh:
                    fh.write(dados)
            if request.form.get(f"remover_{campo}"):
                p = os.path.join(db.DADOS, f"{campo}.png")
                if os.path.exists(p):
                    os.remove(p)
        c.commit()
        flash("Configurações salvas.", "ok")
        return redirect(url_for("config"))
    return render_template("config.html", cfg=empresa(c),
                           tem_logo=os.path.exists(os.path.join(db.DADOS, "logo.png")),
                           tem_ass=os.path.exists(os.path.join(db.DADOS, "assinatura.png")))


@app.route("/imagem/<nome>")
def imagem(nome):
    if nome not in ("logo", "assinatura"):
        abort(404)
    p = os.path.join(db.DADOS, f"{nome}.png")
    if not os.path.exists(p):
        abort(404)
    return send_file(p)


@app.route("/backup")
def backup():
    """Baixa uma cópia do banco de dados."""
    nome = f"backup_laudos_{datetime.now():%Y%m%d_%H%M}.db"
    return send_file(db.DB_PATH, as_attachment=True, download_name=nome)


if __name__ == "__main__":
    db.inicializar()
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{PORTA}")).start()
    print(f"\n  G&A Report rodando em http://127.0.0.1:{PORTA}\n  Feche esta janela para encerrar.\n")
    app.run(host="127.0.0.1", port=PORTA, debug=False)
