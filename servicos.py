"""Regras do anel Plano -> Ordem de serviço -> Certificado -> Equipamento.

- Um PLANO aplica um procedimento a um ou vários equipamentos, com periodicidade.
- Uma ORDEM DE SERVIÇO (OS) é criada à mão (no equipamento) ou a partir de um plano.
  É nela que as leituras são lançadas.
- Ao emitir, a OS gera um CERTIFICADO (documento fechado, com PDF), guardado no equipamento.
- Para corrigir: reabre-se a OS (o certificado vigente não muda). Ao emitir de novo,
  nasce a revisão seguinte do mesmo número e a anterior fica como "substituída".
- A próxima data de cada equipamento no plano é calculada a partir da última execução
  certificada daquele procedimento.
"""
import json
import os
import re
from datetime import date, datetime, timedelta

import calc
import db
from pdfgen import gerar_pdf

ABERTAS = ("aberta", "em_execucao", "em_revisao")


# ------------------------------------------------------------------ utilidades
def hoje():
    return date.today().isoformat()


def add_meses(iso, meses):
    d = datetime.strptime(iso[:10], "%Y-%m-%d").date()
    m = d.month - 1 + int(meses)
    ano, mes = d.year + m // 12, m % 12 + 1
    bis = ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0)
    dias = [31, 29 if bis else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return date(ano, mes, min(d.day, dias[mes - 1])).isoformat()


def add_dias(iso, dias):
    return (datetime.strptime(iso[:10], "%Y-%m-%d").date() + timedelta(days=int(dias))).isoformat()


def dias_ate(iso):
    if not iso:
        return None
    return (datetime.strptime(iso[:10], "%Y-%m-%d").date() - date.today()).days


def limpar_nome(t):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(t or "")).strip().rstrip(".")
    return re.sub(r"\s+", " ", t)[:80] or "SEM NOME"


def row(r):
    return dict(r) if r else None


def empresa(con):
    return {r["chave"]: r["valor"] for r in con.execute("SELECT * FROM config")}


def proximo_numero(con, chave, data_ref=None, tabela=None, coluna="numero"):
    """Número no formato AAAA + sequencial de 5 dígitos, sem repetir números existentes."""
    ano = (data_ref or hoje())[:4]
    seq = int(db.cfg(con, chave, "1") or 1)
    while True:
        numero = f"{ano}{seq:05d}"
        if not tabela or not con.execute(f"SELECT 1 FROM {tabela} WHERE {coluna}=?", (numero,)).fetchone():
            break
        seq += 1
    db.set_cfg(con, chave, str(seq + 1))
    return numero


def procedimento_snapshot(pr):
    return {"codigo": pr["codigo"], "nome": pr["nome"], "versao": pr["versao"], "data_revisao": pr["data_revisao"],
            "tipo": pr["tipo"], "validade_meses": pr["validade_meses"], **json.loads(pr["estrutura"])}


def procs_aplicaveis(con, descricao):
    """Procedimentos cujo 'tipo de equipamento' combina com a descrição do equipamento."""
    d = (descricao or "").upper()
    out = []
    for p in con.execute("SELECT * FROM procedimentos WHERE ativo=1 ORDER BY tipo, nome"):
        t = (p["tipo_equipamento"] or "").upper()
        if not t or (t in d or d in t) or _parecido(t, d):
            out.append(dict(p, especifico=bool(t)))
    return out


def _parecido(a, b):
    """MONITOR MULTIPARÂMETRO x MONITOR MULTIPARÂMETROS etc."""
    if not a or not b:
        return False
    pa, pb = a.split()[0], b.split()[0]
    return pa == pb and len(pa) >= 5


# ------------------------------------------------------------------ planos
def itens_plano(con, plano_id=None, equipamento_id=None, cliente_id=None, somente_ativos=True):
    """Lista (plano x equipamento) com última execução, próxima data e situação."""
    sql = """SELECT pe.id pe_id, pe.data_base, p.id plano_id, p.nome plano, p.periodicidade_meses, p.antecedencia_dias,
                    p.data_inicio, p.gerar_auto, p.procedimento_id, pr.codigo proc_codigo, pr.nome proc_nome, pr.tipo,
                    e.id equipamento_id, e.descricao equip, e.tag, e.serie, e.localizacao, e.cliente_id, cl.nome cliente
             FROM plano_equipamentos pe JOIN planos p ON p.id=pe.plano_id
             JOIN procedimentos pr ON pr.id=p.procedimento_id
             JOIN equipamentos e ON e.id=pe.equipamento_id JOIN clientes cl ON cl.id=e.cliente_id WHERE 1=1"""
    par = []
    if somente_ativos:
        sql += " AND p.ativo=1 AND e.ativo=1"
    if plano_id:
        sql += " AND p.id=?"
        par.append(plano_id)
    if equipamento_id:
        sql += " AND e.id=?"
        par.append(equipamento_id)
    if cliente_id:
        sql += " AND e.cliente_id=?"
        par.append(cliente_id)
    sql += " ORDER BY cl.nome, e.descricao, e.tag"
    itens = []
    h = hoje()
    for r in con.execute(sql, par).fetchall():
        it = dict(r)
        ult = con.execute(
            """SELECT c.* FROM certificados c LEFT JOIN procedimentos pr ON pr.id=c.procedimento_id
               LEFT JOIN ordens_servico o ON o.id=c.os_id
               WHERE c.equipamento_id=? AND c.status='vigente'
                 AND (c.procedimento_id=? OR pr.codigo=? OR o.plano_id=?)
               ORDER BY c.data_execucao DESC, c.id DESC LIMIT 1""",
            (it["equipamento_id"], it["procedimento_id"], it["proc_codigo"] or "\x00sem-codigo", it["plano_id"])).fetchone()
        it["ultimo_cert"] = row(ult)
        if ult and ult["data_execucao"]:
            it["proxima"] = add_meses(ult["data_execucao"], it["periodicidade_meses"] or 12)
        else:
            it["proxima"] = it["data_base"] or it["data_inicio"] or h
        os_ab = con.execute(
            f"""SELECT * FROM ordens_servico WHERE equipamento_id=? AND status IN ({",".join("?" * len(ABERTAS))})
                AND (plano_id=? OR procedimento_id=?) ORDER BY id DESC LIMIT 1""",
            (it["equipamento_id"], *ABERTAS, it["plano_id"], it["procedimento_id"])).fetchone()
        it["os_aberta"] = row(os_ab)
        it["dias"] = dias_ate(it["proxima"])
        if os_ab:
            it["situacao"] = "os_aberta"
        elif it["proxima"] < h:
            it["situacao"] = "vencido"
        elif it["proxima"] <= add_dias(h, it["antecedencia_dias"] or 0):
            it["situacao"] = "programar"
        else:
            it["situacao"] = "em_dia"
        itens.append(it)
    return itens


SITUACAO_PLANO = {"vencido": "Vencido", "programar": "A programar", "os_aberta": "OS aberta", "em_dia": "Em dia"}


def gerar_os_do_plano(con, plano_id, equipamento_ids=None, somente_devidos=True):
    """Cria OS para os itens do plano. Retorna quantas foram criadas."""
    n = 0
    for it in itens_plano(con, plano_id=plano_id):
        if equipamento_ids is not None and it["equipamento_id"] not in equipamento_ids:
            continue
        if it["os_aberta"]:
            continue
        if somente_devidos and it["situacao"] not in ("vencido", "programar"):
            continue
        criar_os(con, it["equipamento_id"], it["procedimento_id"], origem="plano", plano_id=plano_id,
                 data_prevista=it["proxima"])
        n += 1
    return n


def gerar_os_automaticas(con):
    """Para planos com 'gerar automaticamente', abre OS dos itens vencidos ou dentro da antecedência."""
    n = 0
    for p in con.execute("SELECT id FROM planos WHERE ativo=1 AND gerar_auto=1").fetchall():
        n += gerar_os_do_plano(con, p["id"])
    if n:
        con.commit()
    return n


# ------------------------------------------------------------------ ordens de serviço
def criar_os(con, equipamento_id, procedimento_id, origem="manual", plano_id=None, data_prevista=None):
    eq = con.execute("SELECT * FROM equipamentos WHERE id=?", (equipamento_id,)).fetchone()
    pr = con.execute("SELECT * FROM procedimentos WHERE id=?", (procedimento_id,)).fetchone()
    if not eq or not pr:
        raise ValueError("Equipamento ou procedimento não encontrado.")
    cli = con.execute("SELECT * FROM clientes WHERE id=?", (eq["cliente_id"],)).fetchone()
    snap = procedimento_snapshot(pr)
    # sugere os padrões usados na última OS do mesmo procedimento
    pad = {"lista": [], "secoes": {}}
    ult = con.execute("SELECT padroes FROM ordens_servico WHERE procedimento_id=? AND padroes IS NOT NULL "
                      "AND padroes NOT IN ('', '{}') ORDER BY id DESC LIMIT 1", (procedimento_id,)).fetchone()
    if ult and ult[0]:
        pad = json.loads(ult[0])
    tec = con.execute("SELECT tecnico_id FROM ordens_servico WHERE tecnico_id IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    numero = proximo_numero(con, "proximo_os", hoje(), "ordens_servico")
    oid = con.execute(
        """INSERT INTO ordens_servico(numero, origem, plano_id, status, tipo, cliente_id, equipamento_id, procedimento_id,
           tecnico_id, local, data_prevista, regra, snapshot, dados, padroes, atualizado_em)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
        (numero, origem, plano_id, "aberta", pr["tipo"], eq["cliente_id"], eq["id"], pr["id"],
         tec[0] if tec else None, (cli["nome"] if cli else ""), data_prevista or hoje(), pr["regra"] or "banda_guarda",
         json.dumps(snap, ensure_ascii=False), json.dumps({"secoes": {}}), json.dumps(pad))).lastrowid
    con.commit()
    return oid


def carregar_os(con, oid):
    o = row(con.execute("SELECT * FROM ordens_servico WHERE id=?", (oid,)).fetchone())
    if not o:
        return None
    o["snap"] = json.loads(o["snapshot"])
    o["d"] = json.loads(o["dados"] or "{}")
    o["p"] = json.loads(o["padroes"] or "{}") or {}
    o["p"].setdefault("lista", [])
    o["p"].setdefault("secoes", {})
    o["cert"] = row(con.execute("SELECT * FROM certificados WHERE os_id=? AND status='vigente' ORDER BY revisao DESC "
                                "LIMIT 1", (oid,)).fetchone())
    o["revisoes"] = [dict(r) for r in con.execute("SELECT * FROM certificados WHERE os_id=? ORDER BY revisao DESC", (oid,))]
    o["plano"] = row(con.execute("SELECT * FROM planos WHERE id=?", (o["plano_id"] or 0,)).fetchone())
    return o


def tem_lancamentos(dados):
    for sec in (dados.get("secoes") or {}).values():
        for it in (sec.get("itens") or {}).values():
            if any(str(x).strip() for x in it.get("leituras", [])) or str(it.get("valor") or "").strip() \
                    or it.get("check") or str(it.get("obs") or "").strip():
                return True
    return False


def pontos_por_secao(con, snap, pmap):
    out = {}
    for sec in snap.get("secoes", []):
        if sec["tipo"] != "quant":
            continue
        pid = (pmap.get("secoes") or {}).get(str(sec["id"]))
        if not pid:
            out[str(sec["id"])] = None
            continue
        out[str(sec["id"])] = [dict(r) for r in con.execute(
            "SELECT * FROM padrao_pontos WHERE padrao_id=? AND grandeza=?", (pid, sec.get("grandeza") or ""))]
    return out


def calcular(con, o, dados=None, pmap=None, regra=None):
    dados = o["d"] if dados is None else dados
    pmap = o["p"] if pmap is None else pmap
    eq = row(con.execute("SELECT * FROM equipamentos WHERE id=?", (o["equipamento_id"],)).fetchone()) or {}
    pts = pontos_por_secao(con, o["snap"], pmap)
    res = calc.calcular_laudo(o["snap"], dados, eq, pts, regra or o["regra"] or "banda_guarda")
    nomes = {r["id"]: r for r in con.execute("SELECT * FROM padroes")}
    for rsec in res["secoes"]:
        sid = str(rsec["secao"]["id"])
        if rsec["secao"]["tipo"] != "quant":
            continue
        pid = (pmap.get("secoes") or {}).get(sid)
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


def sugerir_padroes(o, pads):
    """Preenche o padrão de cada seção de calibração com um padrão que tenha a grandeza."""
    for sec in o["snap"].get("secoes", []):
        sid = str(sec["id"])
        if sec["tipo"] != "quant" or o["p"]["secoes"].get(sid):
            continue
        cand = [p for p in pads if sec.get("grandeza") in p["grandezas"] and p.get("ativo")]
        ref = o.get("data_execucao") or hoje()
        cand.sort(key=lambda p: ((p.get("validade") or "9999") < ref, p["id"] not in o["p"]["lista"]))
        if cand:
            o["p"]["secoes"][sid] = cand[0]["id"]
            if cand[0]["id"] not in o["p"]["lista"]:
                o["p"]["lista"].append(cand[0]["id"])


def validar_emissao(con, o, res):
    erros = []
    if not o.get("tecnico_id"):
        erros.append("Selecione o técnico executor.")
    if not o.get("data_execucao"):
        erros.append("Informe a data de execução.")
    pads = [row(con.execute("SELECT * FROM padroes WHERE id=?", (pid,)).fetchone()) for pid in o["p"].get("lista", [])]
    pads = [p for p in pads if p]
    for p in pads:
        p["vencido"] = bool(p.get("validade") and o.get("data_execucao") and p["validade"] < o["data_execucao"])
        if p["vencido"]:
            erros.append(f"Padrão {p['descricao']} ({p.get('tag') or p.get('serie')}) estava vencido em "
                         f"{_br(o['data_execucao'])} (validade {_br(p['validade'])}).")
    if o["tipo"] in ("CAL", "TSE") and not pads:
        erros.append("Selecione os padrões utilizados.")
    if res["geral"] == "PENDENTE":
        erros.append("Há itens sem preenchimento (marque N/A no que não se aplica).")
    if o.get("cert") and not (o.get("motivo_revisao") or "").strip():
        erros.append("Informe o motivo da revisão (sai no certificado).")
    return erros, pads


def _br(iso):
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return iso or ""


def caminho_pdf(con, tipo, numero, revisao, data_exec, cli, eq):
    base = db.cfg(con, "pasta_laudos") or os.path.join(db.BASE, "Certificados")
    ident = eq.get("tag") or eq.get("serie") or eq.get("patrimonio") or f"ID{eq.get('id')}"
    pasta = os.path.join(base, limpar_nome(cli.get("nome")), limpar_nome(f"{eq.get('descricao')} - {ident}"),
                         (data_exec or hoje())[:4])
    sufixo = f"_R{revisao:02d}" if revisao else ""
    return os.path.join(pasta, f"{tipo}_{numero}{sufixo}.pdf")


def logo_pdf():
    custom = os.path.join(db.DADOS, "logo.png")
    if os.path.exists(custom):
        return custom
    return os.path.join(db.BASE, "static", "img", "logo_preta_horizontal.png")


def emitir_certificado(con, oid, motivo=""):
    """Emite o certificado da OS (revisão 00) ou uma nova revisão. Retorna (cert_id, erros)."""
    o = carregar_os(con, oid)
    o["motivo_revisao"] = motivo
    # datas padrão: emissão hoje; validade = execução + validade do procedimento
    if not o.get("data_emissao"):
        o["data_emissao"] = hoje()
    if o.get("data_execucao") and not o.get("validade"):
        o["validade"] = add_meses(o["data_execucao"], o["snap"].get("validade_meses") or 12)
    con.execute("UPDATE ordens_servico SET data_emissao=?, validade=? WHERE id=?", (o["data_emissao"], o["validade"], oid))
    res, eq = calcular(con, o)
    erros, pads = validar_emissao(con, o, res)
    if erros:
        con.rollback()
        return None, erros
    cli = row(con.execute("SELECT * FROM clientes WHERE id=?", (o["cliente_id"],)).fetchone()) or {}
    tec = row(con.execute("SELECT * FROM tecnicos WHERE id=?", (o["tecnico_id"],)).fetchone()) or {}
    anterior = o.get("cert")
    if anterior:
        numero, revisao = anterior["numero"], anterior["revisao"] + 1
    else:
        numero = proximo_numero(con, "proximo_numero", o.get("data_emissao") or hoje(), "certificados")
        revisao = 0
    emp = empresa(con)
    cab = {k: o.get(k) for k in ("tipo", "local", "data_execucao", "data_emissao", "validade", "observacoes", "regra")}
    cab.update({"numero": numero, "revisao": revisao, "os_numero": o["numero"], "motivo_revisao": motivo or "",
                "rev_anterior_emissao": (anterior or {}).get("data_emissao")})
    caminho = caminho_pdf(con, o["tipo"], numero, revisao, o.get("data_execucao"), cli, eq)
    ctx = {"empresa": emp, "laudo": cab, "cliente": cli, "equip": eq, "proc": o["snap"], "padroes": pads,
           "resultado": res, "tecnico_nome": tec.get("nome", ""), "tecnico_registro": tec.get("registro", ""),
           "logo": logo_pdf(), "assinatura": os.path.join(db.DADOS, "assinatura.png")}
    try:
        gerar_pdf(caminho, ctx)
    except PermissionError:
        con.rollback()
        return None, ["Não consegui gravar o PDF: feche o arquivo se ele estiver aberto e tente de novo."]
    conteudo = {"cabecalho": cab, "cliente": cli, "equip": eq, "proc": o["snap"], "padroes": pads, "dados": o["d"],
                "pmap": o["p"], "resultado": res, "tecnico": tec, "empresa": emp}
    cid = con.execute(
        """INSERT INTO certificados(os_id, numero, revisao, tipo, status, cliente_id, equipamento_id, procedimento_id,
           plano_id, data_execucao, data_emissao, validade, resultado, pdf_path, conteudo, motivo_revisao)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (oid, numero, revisao, o["tipo"], "vigente", o["cliente_id"], o["equipamento_id"], o["procedimento_id"],
         o["plano_id"], o["data_execucao"], o["data_emissao"], o["validade"], res["geral"], caminho,
         json.dumps(conteudo, ensure_ascii=False, default=str), motivo or None)).lastrowid
    if anterior:
        con.execute("UPDATE certificados SET status='substituido', substituido_por=? WHERE id=?", (cid, anterior["id"]))
    con.execute("UPDATE ordens_servico SET status='concluida', cert_numero=?, atualizado_em=CURRENT_TIMESTAMP WHERE id=?",
                (numero, oid))
    con.commit()
    return cid, []


def regerar_pdf(con, cid):
    """Gera de novo o PDF de um certificado a partir do conteúdo congelado na emissão."""
    c = row(con.execute("SELECT * FROM certificados WHERE id=?", (cid,)).fetchone())
    ct = json.loads(c["conteudo"])
    cab = ct["cabecalho"]
    ctx = {"empresa": ct.get("empresa") or empresa(con), "laudo": cab, "cliente": ct["cliente"] or {},
           "equip": ct["equip"] or {}, "proc": ct["proc"], "padroes": ct.get("padroes") or [],
           "resultado": ct["resultado"], "tecnico_nome": (ct.get("tecnico") or {}).get("nome", ""),
           "tecnico_registro": (ct.get("tecnico") or {}).get("registro", ""), "logo": logo_pdf(),
           "assinatura": os.path.join(db.DADOS, "assinatura.png"), "substituido": c["status"] == "substituido"}
    caminho = c["pdf_path"] or caminho_pdf(con, c["tipo"], c["numero"], c["revisao"], c["data_execucao"],
                                           ct["cliente"] or {}, ct["equip"] or {})
    gerar_pdf(caminho, ctx)
    con.execute("UPDATE certificados SET pdf_path=? WHERE id=?", (caminho, cid))
    con.commit()
    return caminho


def reabrir_os(con, oid):
    con.execute("UPDATE ordens_servico SET status='em_revisao', atualizado_em=CURRENT_TIMESTAMP WHERE id=? "
                "AND status='concluida'", (oid,))
    con.commit()


def descartar_revisao(con, oid):
    """Desfaz as alterações da OS reaberta, voltando aos dados do certificado vigente."""
    o = carregar_os(con, oid)
    if not o or not o.get("cert"):
        return False
    ct = json.loads(o["cert"]["conteudo"])
    cab = ct.get("cabecalho", {})
    tec_id = (ct.get("tecnico") or {}).get("id") or o["tecnico_id"]
    con.execute("""UPDATE ordens_servico SET status='concluida', dados=?, padroes=?, data_execucao=?, data_emissao=?,
                   validade=?, observacoes=?, regra=?, local=?, tecnico_id=?, atualizado_em=CURRENT_TIMESTAMP WHERE id=?""",
                (json.dumps(ct.get("dados") or {}, ensure_ascii=False), json.dumps(ct.get("pmap") or o["p"]),
                 cab.get("data_execucao"), cab.get("data_emissao"), cab.get("validade"), cab.get("observacoes"),
                 cab.get("regra"), cab.get("local"), tec_id, oid))
    con.commit()
    return True


# ------------------------------------------------------------------ visão do equipamento
def resumo_equipamento(con, eid):
    certs = [dict(r) for r in con.execute(
        """SELECT c.*, o.numero os_numero, pr.codigo proc_codigo, pr.nome proc_nome FROM certificados c
           LEFT JOIN ordens_servico o ON o.id=c.os_id LEFT JOIN procedimentos pr ON pr.id=c.procedimento_id
           WHERE c.equipamento_id=? ORDER BY c.data_execucao DESC, c.numero DESC, c.revisao DESC""", (eid,))]
    for c in certs:
        c["dias"] = dias_ate(c["validade"])
    oss = [dict(r) for r in con.execute(
        """SELECT o.*, pr.nome proc_nome, pr.codigo proc_codigo, t.nome tecnico, p.nome plano FROM ordens_servico o
           LEFT JOIN procedimentos pr ON pr.id=o.procedimento_id LEFT JOIN tecnicos t ON t.id=o.tecnico_id
           LEFT JOIN planos p ON p.id=o.plano_id WHERE o.equipamento_id=? ORDER BY o.id DESC""", (eid,))]
    itens = itens_plano(con, equipamento_id=eid)
    # situação atual por tipo: último certificado vigente
    atual = {}
    for c in certs:
        if c["status"] == "vigente" and c["tipo"] not in atual:
            atual[c["tipo"]] = c
    vigentes_validos = [c for c in atual.values() if c["validade"] and c["validade"] >= hoje()]
    vencidos = [c for c in atual.values() if c["validade"] and c["validade"] < hoje()]
    em_emissao = [o for o in oss if o["status"] in ("em_execucao", "em_revisao")]
    abertas = [o for o in oss if o["status"] == "aberta"]
    pendentes = [i for i in itens if i["situacao"] == "vencido"] + \
                [o for o in abertas if (o.get("data_prevista") or "9999") < hoje()]
    proximas = sorted([i for i in itens], key=lambda i: i["proxima"])
    return {"certs": certs, "oss": oss, "itens": itens, "atual": atual, "vigentes_validos": vigentes_validos,
            "vencidos": vencidos, "em_emissao": em_emissao, "abertas": abertas, "pendentes": pendentes,
            "proxima": proximas[0] if proximas else None}
