"""G&A Report - gestão de certificados de engenharia clínica (G&A MEDTECH).
Executar:  python app.py   (abre o navegador em http://127.0.0.1:5050)
"""
import io
import json
import os
import sys
import threading
import webbrowser
from datetime import date, datetime

from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, url_for

import calc
import db
import servicos as sv
from importar import importar_clientes

VERSAO = "2.0"
app = Flask(__name__)
app.secret_key = "gareport-local"
PORTA = 5050


# ------------------------------------------------------------------ utilidades
def con():
    """Uma conexão por requisição, fechada no fim (desfaz o que não foi confirmado)."""
    if "db" not in g:
        g.db = db.conectar()
    return g.db


@app.teardown_appcontext
def fechar_conexao(exc):
    c = g.pop("db", None)
    if c is not None:
        if c.in_transaction:
            c.rollback()
        c.close()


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
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return ("%.6f" % f).rstrip("0").rstrip(".").replace(".", ",")


@app.context_processor
def globais():
    return {"TIPOS": db.TIPOS_CURTOS, "TIPOS_LONGOS": db.TIPOS, "REGRAS": calc.REGRAS, "CHAVES_IEC": calc.CHAVES_IEC,
            "STATUS_OS": db.STATUS_OS, "SITUACAO_PLANO": sv.SITUACAO_PLANO, "hoje": date.today().isoformat(),
            "VERSAO": VERSAO}


def form_dict(campos):
    return {c: (request.form.get(c) or "").strip() for c in campos}


def salvar(c, tabela, campos, dados, rid=None):
    cols = [k for k in campos if k in dados]
    if rid:
        c.execute(f"UPDATE {tabela} SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [dados[k] for k in cols] + [rid])
        return rid
    return c.execute(f"INSERT INTO {tabela}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                     [dados[k] for k in cols]).lastrowid


def msgs(lista, cat="erro"):
    for m in lista:
        flash(m, cat)


# ------------------------------------------------------------------ painel
@app.route("/")
def inicio():
    c = con()
    n = sv.gerar_os_automaticas(c)
    if n:
        flash(f"{n} ordem(ns) de serviço aberta(s) automaticamente pelos planos de manutenção.", "ok")
    itens = sv.itens_plano(c)
    agenda = sorted([i for i in itens if i["situacao"] != "em_dia" or (i["dias"] is not None and i["dias"] <= 30)],
                    key=lambda i: i["proxima"])[:40]
    andamento = c.execute(
        """SELECT o.*, cl.nome cliente, e.descricao equip, e.tag, e.serie, pr.nome proc_nome FROM ordens_servico o
           JOIN clientes cl ON cl.id=o.cliente_id JOIN equipamentos e ON e.id=o.equipamento_id
           LEFT JOIN procedimentos pr ON pr.id=o.procedimento_id
           WHERE o.status IN ('aberta','em_execucao','em_revisao') ORDER BY o.data_prevista, o.id LIMIT 40""").fetchall()
    ultimos = c.execute(
        """SELECT ce.*, cl.nome cliente, e.descricao equip, e.tag FROM certificados ce
           JOIN clientes cl ON cl.id=ce.cliente_id JOIN equipamentos e ON e.id=ce.equipamento_id
           ORDER BY ce.id DESC LIMIT 10""").fetchall()
    venc = c.execute(
        """SELECT COUNT(*) FROM certificados c WHERE c.status='vigente' AND c.validade < date('now','localtime')
           AND NOT EXISTS (SELECT 1 FROM certificados c2 WHERE c2.equipamento_id=c.equipamento_id AND c2.tipo=c.tipo
                           AND c2.status='vigente' AND c2.data_execucao > c.data_execucao)""").fetchone()[0]
    stats = {
        "abertas": sum(1 for o in andamento if o["status"] == "aberta"),
        "emissao": sum(1 for o in andamento if o["status"] in ("em_execucao", "em_revisao")),
        "plano_vencidos": sum(1 for i in itens if i["situacao"] == "vencido"),
        "cert_vencidos": venc,
        "equipamentos": c.execute("SELECT COUNT(*) FROM equipamentos WHERE ativo=1").fetchone()[0],
        "clientes": c.execute("SELECT COUNT(*) FROM clientes WHERE ativo=1").fetchone()[0],
    }
    padroes_venc = c.execute("SELECT * FROM padroes WHERE ativo=1 AND validade <> '' AND "
                             "validade <= date('now','+30 day') ORDER BY validade").fetchall()
    return render_template("inicio.html", stats=stats, agenda=agenda, andamento=andamento, ultimos=ultimos,
                           padroes_venc=padroes_venc)


# ------------------------------------------------------------------ clientes
CAMPOS_CLI = ["codigo_erp", "tipo", "nome", "razao_social", "documento", "ie", "telefone", "email", "cep",
              "logradouro", "numero", "complemento", "bairro", "cidade", "uf", "ativo"]


@app.route("/clientes")
def clientes():
    q = request.args.get("q", "").strip()
    c = con()
    sql = """SELECT cl.*, (SELECT COUNT(*) FROM equipamentos e WHERE e.cliente_id=cl.id AND e.ativo=1) n_equip,
             (SELECT COUNT(*) FROM ordens_servico o WHERE o.cliente_id=cl.id AND o.status IN ('aberta','em_execucao','em_revisao')) n_os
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
    cli = sv.row(c.execute("SELECT * FROM clientes WHERE id=?", (cid,)).fetchone()) if cid else {"ativo": 1, "tipo": "PJ"}
    if request.method == "POST":
        d = form_dict(CAMPOS_CLI)
        d["ativo"] = 1 if request.form.get("ativo") else 0
        if not d["nome"]:
            flash("Informe o nome do cliente.", "erro")
            return render_template("cliente_form.html", cli=d)
        cid = salvar(c, "clientes", CAMPOS_CLI, d, cid)
        c.commit()
        flash("Cliente salvo.", "ok")
        return redirect(url_for("cliente_ver", cid=cid))
    return render_template("cliente_form.html", cli=cli)


@app.route("/clientes/<int:cid>")
def cliente_ver(cid):
    c = con()
    cli = c.execute("SELECT * FROM clientes WHERE id=?", (cid,)).fetchone() or abort(404)
    equips = [dict(e) for e in c.execute("SELECT * FROM equipamentos WHERE cliente_id=? ORDER BY ativo DESC, descricao, tag",
                                         (cid,))]
    sit = situacao_por_equipamento(c, cliente_id=cid)
    for e in equips:
        e["sit"] = sit.get(e["id"])
    certs = c.execute("""SELECT ce.*, e.descricao equip, e.tag FROM certificados ce JOIN equipamentos e ON e.id=ce.equipamento_id
                         WHERE ce.cliente_id=? AND ce.status='vigente' ORDER BY ce.id DESC LIMIT 300""", (cid,)).fetchall()
    planos = c.execute("""SELECT p.*, pr.nome proc_nome, (SELECT COUNT(*) FROM plano_equipamentos pe WHERE pe.plano_id=p.id) n
                          FROM planos p JOIN procedimentos pr ON pr.id=p.procedimento_id WHERE p.cliente_id=? ORDER BY p.nome""",
                       (cid,)).fetchall()
    oss = c.execute("""SELECT o.*, e.descricao equip, e.tag FROM ordens_servico o JOIN equipamentos e ON e.id=o.equipamento_id
                       WHERE o.cliente_id=? AND o.status IN ('aberta','em_execucao','em_revisao') ORDER BY o.data_prevista""",
                    (cid,)).fetchall()
    return render_template("cliente_ver.html", cli=cli, equips=equips, certs=certs, planos=planos, oss=oss)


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
             "classe", "parte_aplicada", "cabo_destacavel", "observacoes", "ativo"]


def situacao_por_equipamento(c, cliente_id=None):
    """Resumo por equipamento: próxima data de plano, situação mais crítica, último certificado."""
    out = {}
    ordem = {"vencido": 0, "programar": 1, "os_aberta": 2, "em_dia": 3}
    for i in sv.itens_plano(c, cliente_id=cliente_id):
        s = out.setdefault(i["equipamento_id"], {"proxima": i["proxima"], "situacao": i["situacao"], "planos": 0})
        s["planos"] += 1
        if i["proxima"] < s["proxima"]:
            s["proxima"] = i["proxima"]
        if ordem[i["situacao"]] < ordem[s["situacao"]]:
            s["situacao"] = i["situacao"]
    sql = """SELECT equipamento_id, MAX(data_execucao) ult, MIN(CASE WHEN validade < date('now','localtime') THEN 1 ELSE 0 END) todos_venc
             FROM certificados WHERE status='vigente'"""
    par = []
    if cliente_id:
        sql += " AND cliente_id=?"
        par.append(cliente_id)
    for r in c.execute(sql + " GROUP BY equipamento_id", par):
        s = out.setdefault(r["equipamento_id"], {"proxima": None, "situacao": None, "planos": 0})
        s["ultimo"] = r["ult"]
    for r in c.execute("SELECT equipamento_id, COUNT(*) n FROM ordens_servico WHERE status IN "
                       "('aberta','em_execucao','em_revisao') GROUP BY equipamento_id"):
        out.setdefault(r["equipamento_id"], {"proxima": None, "situacao": None, "planos": 0})["os"] = r["n"]
    return out


@app.route("/equipamentos")
def equipamentos():
    q = request.args.get("q", "").strip()
    c = con()
    sql = "SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE 1=1"
    par = []
    if q:
        sql += (" AND (e.descricao LIKE ? OR e.tag LIKE ? OR e.serie LIKE ? OR e.patrimonio LIKE ? OR e.modelo LIKE ?"
                " OR cl.nome LIKE ? OR e.localizacao LIKE ?)")
        par = [f"%{q}%"] * 7
    sql += " ORDER BY e.ativo DESC, cl.nome, e.descricao LIMIT 1000"
    equips = [dict(e) for e in c.execute(sql, par)]
    sit = situacao_por_equipamento(c)
    for e in equips:
        e["sit"] = sit.get(e["id"])
    return render_template("equipamentos.html", equips=equips, q=q)


@app.route("/equipamentos/novo", methods=["GET", "POST"])
@app.route("/equipamentos/<int:eid>/editar", methods=["GET", "POST"])
def equip_form(eid=None):
    c = con()
    eq = sv.row(c.execute("SELECT * FROM equipamentos WHERE id=?", (eid,)).fetchone()) if eid else \
        {"cliente_id": request.args.get("cliente_id", ""), "classe": "I", "parte_aplicada": "", "cabo_destacavel": "NÃO",
         "ativo": 1}
    clientes_ = c.execute("SELECT id, nome, cidade FROM clientes WHERE ativo=1 OR id=? ORDER BY nome",
                          (eq.get("cliente_id") or 0,)).fetchall()
    descricoes = [r[0] for r in c.execute("SELECT DISTINCT descricao FROM equipamentos UNION SELECT DISTINCT "
                                          "tipo_equipamento FROM procedimentos WHERE tipo_equipamento<>'' ORDER BY 1")]
    if request.method == "POST":
        d = form_dict(CAMPOS_EQ)
        d["descricao"] = d["descricao"].upper()
        d["ativo"] = 1 if request.form.get("ativo") else 0
        if not d["cliente_id"] or not d["descricao"]:
            flash("Cliente e descrição são obrigatórios.", "erro")
            return render_template("equip_form.html", eq=d, clientes=clientes_, descricoes=descricoes)
        eid = salvar(c, "equipamentos", CAMPOS_EQ, d, eid)
        c.commit()
        flash("Equipamento salvo.", "ok")
        if request.form.get("acao") == "novo_outro":
            return redirect(url_for("equip_form", cliente_id=d["cliente_id"]))
        return redirect(url_for("equip_ver", eid=eid))
    return render_template("equip_form.html", eq=eq, clientes=clientes_, descricoes=descricoes)


@app.route("/equipamentos/<int:eid>")
def equip_ver(eid):
    c = con()
    eq = c.execute("SELECT e.*, cl.nome cliente, cl.cidade cli_cidade FROM equipamentos e JOIN clientes cl ON "
                   "cl.id=e.cliente_id WHERE e.id=?", (eid,)).fetchone() or abort(404)
    r = sv.resumo_equipamento(c, eid)
    procs = sv.procs_aplicaveis(c, eq["descricao"])
    todos_procs = c.execute("SELECT * FROM procedimentos WHERE ativo=1 ORDER BY tipo, nome").fetchall()
    ja = {i["plano_id"] for i in r["itens"]}
    planos = [p for p in c.execute("""SELECT p.*, pr.nome proc_nome FROM planos p JOIN procedimentos pr ON
                                      pr.id=p.procedimento_id WHERE p.ativo=1 AND (p.cliente_id IS NULL OR p.cliente_id=?)
                                      ORDER BY p.nome""", (eq["cliente_id"],)) if p["id"] not in ja]
    return render_template("equip_ver.html", eq=eq, r=r, procs=procs, todos_procs=todos_procs, planos=planos,
                           aba=request.args.get("aba", "geral"))


@app.route("/equipamentos/<int:eid>/os", methods=["POST"])
def equip_nova_os(eid):
    c = con()
    pid = request.form.get("procedimento_id")
    if not pid:
        flash("Escolha o procedimento.", "erro")
        return redirect(url_for("equip_ver", eid=eid, aba="os"))
    plano_id = request.form.get("plano_id") or None
    oid = sv.criar_os(c, eid, int(pid), origem="plano" if plano_id else "manual", plano_id=plano_id)
    flash("Ordem de serviço aberta.", "ok")
    return redirect(url_for("os_editar", oid=oid))


@app.route("/equipamentos/<int:eid>/planos", methods=["POST"])
def equip_add_plano(eid):
    c = con()
    pid = request.form.get("plano_id")
    if pid:
        c.execute("INSERT OR IGNORE INTO plano_equipamentos(plano_id, equipamento_id) VALUES(?,?)", (pid, eid))
        c.commit()
        flash("Equipamento incluído no plano.", "ok")
    return redirect(url_for("equip_ver", eid=eid, aba="planos"))


# ------------------------------------------------------------------ padrões
CAMPOS_PAD = ["descricao", "fabricante", "modelo", "tag", "serie", "patrimonio", "certificado", "emissor",
              "data_calibracao", "validade", "rastreabilidade", "ativo"]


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
    p = sv.row(c.execute("SELECT * FROM padroes WHERE id=?", (pid,)).fetchone()) if pid else {"ativo": 1}
    pontos = [dict(r) for r in c.execute("SELECT * FROM padrao_pontos WHERE padrao_id=? ORDER BY grandeza, nominal",
                                         (pid or 0,))]
    grandezas = sorted({r[0] for r in c.execute("SELECT DISTINCT grandeza FROM padrao_pontos")} |
                       {s.get("grandeza") for pr in c.execute("SELECT estrutura FROM procedimentos")
                        for s in json.loads(pr[0]).get("secoes", []) if s.get("grandeza")})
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
            return render_template("padrao_form.html", p=d, pontos=pts, grandezas=grandezas)
        pid = salvar(c, "padroes", CAMPOS_PAD, d, pid)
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
    return render_template("padrao_form.html", p=p, pontos=pontos, grandezas=grandezas)


# ------------------------------------------------------------------ planos de manutenção
CAMPOS_PLANO = ["nome", "cliente_id", "procedimento_id", "periodicidade_meses", "antecedencia_dias", "data_inicio",
                "gerar_auto", "observacoes", "ativo"]


@app.route("/planos")
def planos():
    c = con()
    lista = [dict(p) for p in c.execute(
        """SELECT p.*, pr.nome proc_nome, pr.tipo, cl.nome cliente FROM planos p JOIN procedimentos pr ON pr.id=p.procedimento_id
           LEFT JOIN clientes cl ON cl.id=p.cliente_id ORDER BY p.ativo DESC, cl.nome, p.nome""")]
    itens = sv.itens_plano(c, somente_ativos=False)
    for p in lista:
        its = [i for i in itens if i["plano_id"] == p["id"]]
        p["n"] = len(its)
        for k in ("vencido", "programar", "os_aberta", "em_dia"):
            p[k] = sum(1 for i in its if i["situacao"] == k)
        p["proxima"] = min((i["proxima"] for i in its), default=None)
    return render_template("planos.html", planos=lista)


@app.route("/planos/novo", methods=["GET", "POST"])
@app.route("/planos/<int:pid>/editar", methods=["GET", "POST"])
def plano_form(pid=None):
    c = con()
    pl = sv.row(c.execute("SELECT * FROM planos WHERE id=?", (pid,)).fetchone()) if pid else {
        "periodicidade_meses": 12, "antecedencia_dias": 30, "data_inicio": sv.hoje(), "gerar_auto": 1, "ativo": 1,
        "cliente_id": request.args.get("cliente_id", ""), "procedimento_id": request.args.get("procedimento_id", "")}
    marcados = {r[0] for r in c.execute("SELECT equipamento_id FROM plano_equipamentos WHERE plano_id=?", (pid or 0,))}
    if not pid and request.args.get("equipamento_id"):
        marcados.add(int(request.args["equipamento_id"]))
    clientes_ = c.execute("SELECT id, nome FROM clientes WHERE ativo=1 ORDER BY nome").fetchall()
    procs = c.execute("SELECT * FROM procedimentos WHERE ativo=1 OR id=? ORDER BY tipo, nome",
                      (pl.get("procedimento_id") or 0,)).fetchall()
    equips = c.execute("""SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id
                          WHERE e.ativo=1 ORDER BY cl.nome, e.descricao, e.tag""").fetchall()
    if request.method == "POST":
        d = form_dict(CAMPOS_PLANO)
        d["gerar_auto"] = 1 if request.form.get("gerar_auto") else 0
        d["ativo"] = 1 if request.form.get("ativo") else 0
        d["cliente_id"] = d["cliente_id"] or None
        d["periodicidade_meses"] = int(d["periodicidade_meses"] or 12)
        d["antecedencia_dias"] = int(d["antecedencia_dias"] or 0)
        sel = {int(x) for x in request.form.getlist("equipamentos") if x.isdigit()}
        if not d["nome"] or not d["procedimento_id"]:
            flash("Informe o nome e o procedimento do plano.", "erro")
            return render_template("plano_form.html", pl=d, marcados=sel, clientes=clientes_, procs=procs, equips=equips)
        novo = not pid
        pid = salvar(c, "planos", CAMPOS_PLANO, d, pid)
        atuais = {r[0] for r in c.execute("SELECT equipamento_id FROM plano_equipamentos WHERE plano_id=?", (pid,))}
        for eid in sel - atuais:
            c.execute("INSERT INTO plano_equipamentos(plano_id, equipamento_id) VALUES(?,?)", (pid, eid))
        for eid in atuais - sel:
            c.execute("DELETE FROM plano_equipamentos WHERE plano_id=? AND equipamento_id=?", (pid, eid))
        c.commit()
        flash(f"Plano {'criado' if novo else 'salvo'} com {len(sel)} equipamento(s).", "ok")
        if d["gerar_auto"] and d["ativo"]:
            n = sv.gerar_os_do_plano(c, pid)
            c.commit()
            if n:
                flash(f"{n} OS aberta(s) para os equipamentos vencidos ou dentro da antecedência.", "ok")
        return redirect(url_for("plano_ver", pid=pid))
    return render_template("plano_form.html", pl=pl, marcados=marcados, clientes=clientes_, procs=procs, equips=equips)


@app.route("/planos/<int:pid>")
def plano_ver(pid):
    c = con()
    pl = c.execute("""SELECT p.*, pr.nome proc_nome, pr.codigo proc_codigo, pr.versao proc_versao, pr.tipo, cl.nome cliente
                      FROM planos p JOIN procedimentos pr ON pr.id=p.procedimento_id LEFT JOIN clientes cl ON cl.id=p.cliente_id
                      WHERE p.id=?""", (pid,)).fetchone() or abort(404)
    itens = sv.itens_plano(c, plano_id=pid, somente_ativos=False)
    return render_template("plano_ver.html", pl=pl, itens=itens)


@app.route("/planos/<int:pid>/gerar", methods=["POST"])
def plano_gerar(pid):
    c = con()
    if request.form.get("modo") == "selecionados":
        ids = {int(x) for x in request.form.getlist("equipamentos") if x.isdigit()}
        n = sv.gerar_os_do_plano(c, pid, equipamento_ids=ids, somente_devidos=False)
    else:
        n = sv.gerar_os_do_plano(c, pid)
    c.commit()
    flash(f"{n} ordem(ns) de serviço aberta(s)." if n else "Nenhuma OS nova (itens já têm OS aberta ou estão em dia).",
          "ok")
    return redirect(url_for("plano_ver", pid=pid))


@app.route("/planos/<int:pid>/remover/<int:eid>", methods=["POST"])
def plano_remover_equip(pid, eid):
    c = con()
    c.execute("DELETE FROM plano_equipamentos WHERE plano_id=? AND equipamento_id=?", (pid, eid))
    c.commit()
    flash("Equipamento retirado do plano. Certificados e OS já existentes não são afetados.", "ok")
    return redirect(request.form.get("voltar") or url_for("plano_ver", pid=pid))


# ------------------------------------------------------------------ ordens de serviço
@app.route("/os")
def os_lista():
    c = con()
    f = {k: request.args.get(k, "").strip() for k in ["q", "status", "tipo", "origem", "de", "ate"]}
    if "status" not in request.args:
        f["status"] = "andamento"
    sql = """SELECT o.*, cl.nome cliente, e.descricao equip, e.tag, e.serie, pr.nome proc_nome, p.nome plano, t.nome tecnico
             FROM ordens_servico o JOIN clientes cl ON cl.id=o.cliente_id JOIN equipamentos e ON e.id=o.equipamento_id
             LEFT JOIN procedimentos pr ON pr.id=o.procedimento_id LEFT JOIN planos p ON p.id=o.plano_id
             LEFT JOIN tecnicos t ON t.id=o.tecnico_id WHERE 1=1"""
    par = []
    if f["q"]:
        sql += " AND (o.numero LIKE ? OR cl.nome LIKE ? OR e.tag LIKE ? OR e.serie LIKE ? OR o.cert_numero LIKE ?)"
        par += [f"%{f['q']}%"] * 5
    if f["status"] == "andamento":
        sql += " AND o.status IN ('aberta','em_execucao','em_revisao')"
    elif f["status"]:
        sql += " AND o.status=?"
        par.append(f["status"])
    if f["tipo"]:
        sql += " AND o.tipo=?"
        par.append(f["tipo"])
    if f["origem"]:
        sql += " AND o.origem=?"
        par.append(f["origem"])
    if f["de"]:
        sql += " AND COALESCE(o.data_execucao, o.data_prevista)>=?"
        par.append(f["de"])
    if f["ate"]:
        sql += " AND COALESCE(o.data_execucao, o.data_prevista)<=?"
        par.append(f["ate"])
    sql += " ORDER BY CASE WHEN o.status IN ('aberta','em_execucao','em_revisao') THEN 0 ELSE 1 END, o.data_prevista, o.id DESC LIMIT 1000"
    return render_template("os_lista.html", oss=c.execute(sql, par).fetchall(), f=f)


@app.route("/os/nova", methods=["GET", "POST"])
def os_nova():
    c = con()
    if request.method == "POST":
        eid, pid = request.form.get("equipamento_id"), request.form.get("procedimento_id")
        if not eid or not pid:
            flash("Escolha o equipamento e o procedimento.", "erro")
            return redirect(url_for("os_nova", cliente_id=request.form.get("cliente_id", "")))
        oid = sv.criar_os(c, int(eid), int(pid))
        return redirect(url_for("os_editar", oid=oid))
    cid = request.args.get("cliente_id", "")
    eid = request.args.get("equipamento_id", "")
    if eid and not cid:
        r = c.execute("SELECT cliente_id FROM equipamentos WHERE id=?", (eid,)).fetchone()
        cid = str(r[0]) if r else ""
    clientes_ = c.execute("SELECT id, nome, cidade FROM clientes WHERE ativo=1 ORDER BY nome").fetchall()
    equips = c.execute("SELECT * FROM equipamentos WHERE ativo=1 AND cliente_id=? ORDER BY descricao, tag",
                       (cid or 0,)).fetchall()
    procs = c.execute("SELECT * FROM procedimentos WHERE ativo=1 ORDER BY tipo, nome").fetchall()
    return render_template("os_nova.html", clientes=clientes_, equips=equips, procs=procs, cid=cid, eid=eid)


def dados_do_form(snap):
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


def padroes_com_grandezas(c, o):
    ids = ",".join(str(int(x)) for x in o["p"].get("lista", [])) or "0"
    pads = [dict(r) for r in c.execute(f"SELECT * FROM padroes WHERE ativo=1 OR id IN ({ids}) ORDER BY descricao")]
    gmap = {}
    for r in c.execute("SELECT DISTINCT padrao_id, grandeza FROM padrao_pontos"):
        gmap.setdefault(r[0], set()).add(r[1])
    for p in pads:
        p["grandezas"] = sorted(gmap.get(p["id"], []))
    return pads


@app.route("/os/<int:oid>", methods=["GET", "POST"])
def os_editar(oid):
    c = con()
    o = sv.carregar_os(c, oid) or abort(404)
    editavel = o["status"] in ("aberta", "em_execucao", "em_revisao")
    if request.method == "POST":
        if not editavel:
            flash("Esta OS está fechada. Use 'Reabrir para revisão' para alterar.", "erro")
            return redirect(url_for("os_editar", oid=oid))
        cab = form_dict(["tecnico_id", "local", "data_execucao", "data_emissao", "validade", "observacoes", "regra", "numero"])
        cab["tecnico_id"] = cab["tecnico_id"] or None
        dados = dados_do_form(o["snap"])
        pmap = padroes_do_form(o["snap"])
        novo_status = o["status"]
        if o["status"] == "aberta" and (sv.tem_lancamentos(dados) or cab["data_execucao"]):
            novo_status = "em_execucao"
        if cab["data_execucao"] and not cab["validade"]:
            cab["validade"] = sv.add_meses(cab["data_execucao"], o["snap"].get("validade_meses") or 12)
        c.execute("""UPDATE ordens_servico SET numero=?, tecnico_id=?, local=?, data_execucao=?, data_emissao=?, validade=?,
                     observacoes=?, regra=?, dados=?, padroes=?, status=?, atualizado_em=CURRENT_TIMESTAMP WHERE id=?""",
                  (cab["numero"] or o["numero"], cab["tecnico_id"], cab["local"], cab["data_execucao"] or None,
                   cab["data_emissao"] or None, cab["validade"] or None, cab["observacoes"], cab["regra"] or o["regra"],
                   json.dumps(dados, ensure_ascii=False), json.dumps(pmap), novo_status, oid))
        c.commit()
        if request.form.get("acao") == "emitir":
            cid, erros = sv.emitir_certificado(c, oid, (request.form.get("motivo_revisao") or "").strip())
            if erros:
                msgs(erros)
                return redirect(url_for("os_editar", oid=oid))
            cert = c.execute("SELECT * FROM certificados WHERE id=?", (cid,)).fetchone()
            rev = f" revisão {cert['revisao']:02d}" if cert["revisao"] else ""
            flash(f"Certificado {cert['numero']}{rev} emitido e salvo em: {cert['pdf_path']}", "ok")
            return redirect(url_for("cert_ver", cid=cid))
        flash("OS salva.", "ok")
        return redirect(url_for("os_editar", oid=oid))
    eq = c.execute("SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE e.id=?",
                   (o["equipamento_id"],)).fetchone()
    tecs = c.execute("SELECT * FROM tecnicos WHERE ativo=1 OR id=? ORDER BY nome", (o["tecnico_id"] or 0,)).fetchall()
    pads = padroes_com_grandezas(c, o)
    if editavel:
        sv.sugerir_padroes(o, pads)
    res, _ = sv.calcular(c, o)
    if not o.get("data_execucao") and editavel:
        o["data_execucao_sugerida"] = sv.hoje()
    return render_template("os_form.html", o=o, eq=eq, tecs=tecs, pads=pads, res=res, editavel=editavel)


@app.route("/os/<int:oid>/calcular", methods=["POST"])
def os_calcular(oid):
    c = con()
    o = sv.carregar_os(c, oid) or abort(404)
    res, _ = sv.calcular(c, o, dados_do_form(o["snap"]), padroes_do_form(o["snap"]), request.form.get("regra") or o["regra"])
    return render_template("_resultado.html", res=res, tipo=o["tipo"])


@app.route("/os/<int:oid>/reabrir", methods=["POST"])
def os_reabrir(oid):
    c = con()
    sv.reabrir_os(c, oid)
    flash("OS reaberta para revisão. O certificado emitido continua valendo até você emitir a nova revisão.", "ok")
    return redirect(url_for("os_editar", oid=oid))


@app.route("/os/<int:oid>/descartar", methods=["POST"])
def os_descartar(oid):
    c = con()
    if sv.descartar_revisao(c, oid):
        flash("Alterações descartadas. A OS voltou aos dados do certificado vigente.", "ok")
    return redirect(url_for("os_editar", oid=oid))


@app.route("/os/<int:oid>/cancelar", methods=["POST"])
def os_cancelar(oid):
    c = con()
    o = sv.carregar_os(c, oid) or abort(404)
    if o.get("cert") or o["revisoes"]:
        flash("Esta OS já gerou certificado e não pode ser cancelada.", "erro")
        return redirect(url_for("os_editar", oid=oid))
    c.execute("UPDATE ordens_servico SET status='cancelada', motivo_cancelamento=?, atualizado_em=CURRENT_TIMESTAMP "
              "WHERE id=?", ((request.form.get("motivo") or "").strip(), oid))
    c.commit()
    flash(f"OS {o['numero']} cancelada.", "ok")
    return redirect(url_for("equip_ver", eid=o["equipamento_id"], aba="os"))


# ------------------------------------------------------------------ certificados
def filtro_certificados(c, f):
    sql = """SELECT ce.*, cl.nome cliente, e.descricao equip, e.tag, e.serie, e.localizacao, o.numero os_numero,
                    pr.nome proc_nome FROM certificados ce
             JOIN clientes cl ON cl.id=ce.cliente_id JOIN equipamentos e ON e.id=ce.equipamento_id
             LEFT JOIN ordens_servico o ON o.id=ce.os_id LEFT JOIN procedimentos pr ON pr.id=ce.procedimento_id WHERE 1=1"""
    par = []
    if f.get("q"):
        sql += (" AND (ce.numero LIKE ? OR cl.nome LIKE ? OR e.tag LIKE ? OR e.serie LIKE ? OR e.patrimonio LIKE ?"
                " OR e.descricao LIKE ? OR o.numero LIKE ?)")
        par += [f"%{f['q']}%"] * 7
    if f.get("cliente_id"):
        sql += " AND ce.cliente_id=?"
        par.append(f["cliente_id"])
    if f.get("tipo"):
        sql += " AND ce.tipo=?"
        par.append(f["tipo"])
    if f.get("situacao", "vigente") == "vigente":
        sql += " AND ce.status='vigente'"
    elif f.get("situacao") == "substituido":
        sql += " AND ce.status='substituido'"
    if f.get("validade") == "validos":
        sql += " AND ce.validade >= date('now','localtime')"
    elif f.get("validade") == "vencidos":
        sql += " AND ce.validade < date('now','localtime')"
    elif f.get("validade") == "30":
        sql += " AND ce.validade BETWEEN date('now','localtime') AND date('now','localtime','+30 day')"
    if f.get("resultado") == "conforme":
        sql += " AND ce.resultado LIKE 'CONFORME%'"
    elif f.get("resultado") == "nao":
        sql += " AND ce.resultado LIKE 'NÃO%'"
    if f.get("de"):
        sql += " AND ce.data_execucao>=?"
        par.append(f["de"])
    if f.get("ate"):
        sql += " AND ce.data_execucao<=?"
        par.append(f["ate"])
    sql += " ORDER BY ce.data_execucao DESC, ce.numero DESC, ce.revisao DESC LIMIT 3000"
    return c.execute(sql, par).fetchall()


CAMPOS_FILTRO_CERT = ["q", "cliente_id", "tipo", "situacao", "validade", "resultado", "de", "ate"]


@app.route("/certificados")
def certificados():
    c = con()
    f = {k: request.args.get(k, "").strip() for k in CAMPOS_FILTRO_CERT}
    if "situacao" not in request.args:
        f["situacao"] = "vigente"
    lista = [dict(r) for r in filtro_certificados(c, f)]
    for r in lista:
        r["dias"] = sv.dias_ate(r["validade"])
    clientes_ = c.execute("SELECT id, nome FROM clientes ORDER BY nome").fetchall()
    return render_template("certificados.html", certs=lista, f=f, clientes=clientes_)


@app.route("/certificados/exportar")
def certificados_exportar():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    c = con()
    f = {k: request.args.get(k, "").strip() for k in CAMPOS_FILTRO_CERT}
    f.setdefault("situacao", "vigente")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Certificados"
    cab = ["Número", "Revisão", "Tipo", "Cliente", "Equipamento", "TAG", "Série", "Localização", "OS", "Execução",
           "Emissão", "Validade", "Resultado", "Situação", "Arquivo"]
    ws.append(cab)
    for cel in ws[1]:
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor="111111")
    for r in filtro_certificados(c, f):
        ws.append([r["numero"], r["revisao"], db.TIPOS_CURTOS.get(r["tipo"], r["tipo"]), r["cliente"], r["equip"], r["tag"],
                   r["serie"], r["localizacao"], r["os_numero"], f_data(r["data_execucao"]), f_data(r["data_emissao"]),
                   f_data(r["validade"]), r["resultado"], "Vigente" if r["status"] == "vigente" else "Substituído",
                   r["pdf_path"]])
    for col, larg in zip("ABCDEFGHIJKLMNO", [12, 8, 16, 34, 30, 14, 14, 18, 12, 11, 11, 11, 16, 12, 60]):
        ws.column_dimensions[col].width = larg
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"certificados_{datetime.now():%Y%m%d_%H%M}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/certificados/<int:cid>")
def cert_ver(cid):
    c = con()
    ce = sv.row(c.execute("SELECT * FROM certificados WHERE id=?", (cid,)).fetchone()) or abort(404)
    ct = json.loads(ce["conteudo"] or "{}")
    revisoes = c.execute("SELECT * FROM certificados WHERE numero=? ORDER BY revisao DESC", (ce["numero"],)).fetchall()
    eq = c.execute("SELECT e.*, cl.nome cliente FROM equipamentos e JOIN clientes cl ON cl.id=e.cliente_id WHERE e.id=?",
                   (ce["equipamento_id"],)).fetchone()
    o = c.execute("SELECT * FROM ordens_servico WHERE id=?", (ce["os_id"] or 0,)).fetchone()
    existe = bool(ce.get("pdf_path") and os.path.exists(ce["pdf_path"]))
    return render_template("cert_ver.html", ce=ce, ct=ct, res=ct.get("resultado") or {"secoes": [], "avisos": [], "geral": ""},
                           revisoes=revisoes, eq=eq, o=o, existe=existe, dias=sv.dias_ate(ce["validade"]))


@app.route("/certificados/<int:cid>/pdf")
def cert_pdf(cid):
    c = con()
    ce = c.execute("SELECT * FROM certificados WHERE id=?", (cid,)).fetchone() or abort(404)
    if not ce["pdf_path"] or not os.path.exists(ce["pdf_path"]):
        flash("Arquivo PDF não encontrado. Use 'Gerar PDF novamente'.", "erro")
        return redirect(url_for("cert_ver", cid=cid))
    return send_file(ce["pdf_path"], mimetype="application/pdf")


@app.route("/certificados/<int:cid>/regerar", methods=["POST"])
def cert_regerar(cid):
    c = con()
    try:
        caminho = sv.regerar_pdf(c, cid)
        flash(f"PDF gerado novamente em: {caminho}", "ok")
    except PermissionError:
        flash("Não consegui gravar o PDF: feche o arquivo se ele estiver aberto e tente de novo.", "erro")
    return redirect(url_for("cert_ver", cid=cid))


@app.route("/certificados/<int:cid>/pasta", methods=["POST"])
def cert_pasta(cid):
    ce = con().execute("SELECT pdf_path FROM certificados WHERE id=?", (cid,)).fetchone() or abort(404)
    pasta = os.path.dirname(ce["pdf_path"] or "")
    if pasta and os.path.isdir(pasta) and sys.platform.startswith("win"):
        os.startfile(pasta)  # noqa: S606
    else:
        flash(f"Pasta: {pasta}", "ok")
    return redirect(url_for("cert_ver", cid=cid))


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
    pr = sv.row(c.execute("SELECT * FROM procedimentos WHERE id=?", (pid,)).fetchone()) if pid else \
        {"tipo": request.args.get("tipo", "CAL"), "validade_meses": int(db.cfg(c, "validade_padrao_meses", "12") or 12),
         "regra": db.cfg(c, "regra_padrao", "banda_guarda"), "estrutura": json.dumps({"secoes": []}), "ativo": 1,
         "versao": "1.0", "data_revisao": date.today().isoformat()}
    grandezas = sorted({r[0] for r in c.execute("SELECT DISTINCT grandeza FROM padrao_pontos")})
    if request.method == "POST":
        campos = ["codigo", "nome", "tipo", "versao", "data_revisao", "tipo_equipamento", "validade_meses", "regra",
                  "estrutura", "ativo"]
        d = form_dict(campos[:-2])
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
            return render_template("proc_form.html", pr=d, grandezas=grandezas)
        salvar(c, "procedimentos", campos, d, pid)
        c.commit()
        flash("Procedimento salvo. Certificados já emitidos e OS abertas não mudam (cada OS guarda a versão usada).", "ok")
        return redirect(url_for("procedimentos"))
    return render_template("proc_form.html", pr=pr, grandezas=grandezas)


@app.route("/procedimentos/<int:pid>/duplicar", methods=["POST"])
def proc_duplicar(pid):
    c = con()
    pr = sv.row(c.execute("SELECT * FROM procedimentos WHERE id=?", (pid,)).fetchone()) or abort(404)
    pr.pop("id")
    pr["nome"] = pr["nome"] + " (CÓPIA)"
    nid = salvar(c, "procedimentos", list(pr), pr)
    c.commit()
    return redirect(url_for("proc_form", pid=nid))


# ------------------------------------------------------------------ configurações
CAMPOS_CFG_CERT = ["proximo_numero", "proximo_os", "pasta_laudos", "validade_padrao_meses", "regra_padrao", "obs_padrao"]
CAMPOS_EMPRESA = ["empresa_nome", "empresa_cnpj", "empresa_endereco", "empresa_telefone", "empresa_email"]


def salvar_imagem(campo, nome_arquivo):
    f = request.files.get(campo)
    if f and f.filename:
        if not f.filename.lower().endswith((".png", ".jpg", ".jpeg")):
            flash("Use imagens PNG ou JPG.", "erro")
            return
        from reportlab.lib.utils import ImageReader
        dados = f.read()
        try:
            ImageReader(io.BytesIO(dados))
        except Exception:  # noqa: BLE001
            flash("Imagem inválida.", "erro")
            return
        with open(os.path.join(db.DADOS, nome_arquivo), "wb") as fh:
            fh.write(dados)
    if request.form.get(f"remover_{campo}"):
        p = os.path.join(db.DADOS, nome_arquivo)
        if os.path.exists(p):
            os.remove(p)


@app.route("/configuracoes/certificados", methods=["GET", "POST"])
def config_cert():
    c = con()
    if request.method == "POST":
        for k in CAMPOS_CFG_CERT:
            db.set_cfg(c, k, (request.form.get(k) or "").strip())
        c.commit()
        flash("Configurações de certificado salvas.", "ok")
        return redirect(url_for("config_cert"))
    return render_template("config_cert.html", cfg=sv.empresa(c))


@app.route("/configuracoes/empresa", methods=["GET", "POST"])
def config_empresa():
    c = con()
    if request.method == "POST":
        for k in CAMPOS_EMPRESA:
            db.set_cfg(c, k, (request.form.get(k) or "").strip())
        salvar_imagem("logo", "logo.png")
        c.commit()
        flash("Dados da empresa salvos.", "ok")
        return redirect(url_for("config_empresa"))
    return render_template("config_empresa.html", cfg=sv.empresa(c),
                           tem_logo=os.path.exists(os.path.join(db.DADOS, "logo.png")))


@app.route("/usuarios", methods=["GET", "POST"])
def usuarios():
    c = con()
    if request.method == "POST":
        if request.form.get("acao") == "rt":
            for k in ("rt_nome", "rt_registro"):
                db.set_cfg(c, k, (request.form.get(k) or "").strip())
            salvar_imagem("assinatura", "assinatura.png")
            c.commit()
            flash("Responsável técnico salvo.", "ok")
            return redirect(url_for("usuarios"))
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
        return redirect(url_for("usuarios"))
    return render_template("usuarios.html", cfg=sv.empresa(c),
                           tecnicos=c.execute("SELECT * FROM tecnicos ORDER BY ativo DESC, nome").fetchall(),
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
    return send_file(db.DB_PATH, as_attachment=True, download_name=f"backup_gareport_{datetime.now():%Y%m%d_%H%M}.db")


# compatibilidade com endereços da versão 1
@app.route("/laudos")
@app.route("/vencimentos")
def antigos():
    return redirect(url_for("certificados"))


@app.route("/tecnicos")
@app.route("/config")
def antigos_cfg():
    return redirect(url_for("usuarios") if request.path == "/tecnicos" else url_for("config_empresa"))


if __name__ == "__main__":
    db.inicializar()
    if "--sem-navegador" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{PORTA}")).start()
    print(f"\n  G&A Report {VERSAO} rodando em http://127.0.0.1:{PORTA}\n  Feche esta janela para encerrar.\n")
    app.run(host="127.0.0.1", port=PORTA, debug=False)
