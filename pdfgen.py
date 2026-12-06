"""Geração do PDF do certificado (ReportLab) - paleta preto e branco com azul de destaque."""
import os
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from calc import INF, REGRAS_CURTAS, fmt, fmt_auto, texto_limite
from db import TIPOS

# Fonte com suporte a µ, Ω, ≤, ≥, ∞ (Arial no Windows; DejaVu no Linux; senão Helvetica)
FONTE, FONTE_B = "Helvetica", "Helvetica-Bold"
for normal, negrito in [
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]:
    if os.path.exists(normal) and os.path.exists(negrito):
        pdfmetrics.registerFont(TTFont("Laudo", normal))
        pdfmetrics.registerFont(TTFont("Laudo-B", negrito))
        FONTE, FONTE_B = "Laudo", "Laudo-B"
        break

PRETO = colors.HexColor("#111111")
AZUL = colors.HexColor("#3B8FE0")        # destaque: azul médio-claro
CINZA = colors.HexColor("#EDEDED")
CINZA_LINHA = colors.HexColor("#9A9A9A")
BRANCO = colors.white

ss = getSampleStyleSheet()
P = ParagraphStyle("p", parent=ss["Normal"], fontName=FONTE, fontSize=8, leading=10, textColor=PRETO)
PB = ParagraphStyle("pb", parent=P, fontName=FONTE_B)
PC = ParagraphStyle("pc", parent=P, alignment=TA_CENTER)
PCB = ParagraphStyle("pcb", parent=PB, alignment=TA_CENTER)
TIT = ParagraphStyle("tit", parent=PB, fontSize=12.5, leading=15, alignment=TA_CENTER, textColor=PRETO)
NUM = ParagraphStyle("num", parent=PB, fontSize=10, leading=12, alignment=TA_CENTER)
SEC = ParagraphStyle("sec", parent=PB, fontSize=8.5, textColor=BRANCO)
PEQ = ParagraphStyle("peq", parent=P, fontSize=6.5, leading=8)
PEQC = ParagraphStyle("peqc", parent=PEQ, alignment=TA_CENTER)
PEQCB = ParagraphStyle("peqcb", parent=PEQC, fontName=FONTE_B)
PEQCB_BR = ParagraphStyle("peqcbbr", parent=PEQCB, textColor=BRANCO)
CABQ = ParagraphStyle("cabq", parent=PEQCB, fontSize=6, leading=7)
PDIR = ParagraphStyle("pdir", parent=PEQ, alignment=TA_RIGHT)

LARG = 182 * mm


def esc(t):
    return (str(t or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def data_br(iso):
    if not iso:
        return ""
    try:
        return datetime.strptime(str(iso)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return iso


def faixa_secao(titulo):
    t = Table([[Paragraph(esc(titulo), SEC)]], colWidths=[LARG])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PRETO), ("LINEBELOW", (0, 0), (-1, -1), 1.2, AZUL),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
    return t


def campos(pares, cols=3):
    linhas, linha = [], []
    for rot, val in pares:
        linha.append(Paragraph(f"<b>{esc(rot)}:</b> {esc(val)}", P))
        if len(linha) == cols:
            linhas.append(linha)
            linha = []
    if linha:
        linha += [""] * (cols - len(linha))
        linhas.append(linha)
    t = Table(linhas, colWidths=[LARG / cols] * cols)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                           ("TOPPADDING", (0, 0), (-1, -1), 1)]))
    return t


def estilo_status(s):
    """(estilo do parágrafo, cor de fundo da célula) para cada situação."""
    if s.startswith("NÃO"):
        return PEQCB_BR, PRETO
    if "CONDICIONAL" in s:
        return PEQCB, AZUL
    return PEQCB, None


def tabela(dados, larguras, col_status=None, status=None):
    t = Table(dados, colWidths=larguras, repeatRows=1)
    st = [("GRID", (0, 0), (-1, -1), 0.4, CINZA_LINHA), ("BACKGROUND", (0, 0), (-1, 0), CINZA),
          ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 1.5),
          ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
    if col_status is not None and status:
        for i, s in enumerate(status, start=1):
            _, fundo = estilo_status(s)
            if fundo is not None:
                st.append(("BACKGROUND", (col_status, i), (col_status, i), fundo))
    t.setStyle(TableStyle(st))
    return t


def st_par(s):
    estilo, _ = estilo_status(s)
    return Paragraph(esc(s), estilo)


def veff_txt(v):
    if v is None or v == INF or (isinstance(v, str) and v.lower().startswith("inf")):
        return "∞"
    return ">100" if v > 100 else str(int(v))


def tabela_quant(rsec):
    sec = rsec["secao"]
    cab = ["Nominal", "Média", "Referência", "Tendência", "U", "k", "Veff",
           "Média − U", "Média + U", "Tolerância", "Conformidade"]
    dados = [[Paragraph(c, CABQ) for c in cab]]
    sts = []
    for r in rsec["itens"]:
        sts.append(r["status"])
        if r.get("status") in ("PENDENTE", "SEM TOLERÂNCIA"):
            dados.append([Paragraph(fmt(r.get("nominal")), PEQC)] + [Paragraph("—", PEQC)] * 9 + [st_par(r["status"])])
            continue
        dados.append([Paragraph(x, PEQC) for x in [
            fmt(r["nominal"]), fmt(r["media"]), fmt(r["referencia"]), fmt(r["tendencia"]), fmt(r["U"]),
            fmt(r["k"], 2), veff_txt(r["veff"]), fmt(r["min_u"]), fmt(r["max_u"]),
            f"{fmt(r['li'])} a {fmt(r['ls'])}"]] + [st_par(r["status"])])
    w = [15, 15, 18, 17, 13, 10, 10, 16, 16, 28, 24]
    tab = tabela(dados, [x * mm for x in w], col_status=10, status=sts)
    info = Paragraph(
        f"<b>Unidade:</b> {esc(sec.get('unidade', ''))} &nbsp;&nbsp; <b>Leituras por ponto:</b> {esc(sec.get('n_leituras', ''))}"
        f" &nbsp;&nbsp; <b>Resolução:</b> {esc(fmt(float(sec.get('resolucao') or 0), 3) if sec.get('resolucao') else '—')}"
        f" &nbsp;&nbsp; <b>Padrão:</b> {esc(rsec.get('padrao_txt', '—'))}", PEQ)
    return [info, Spacer(1, 1 * mm), tab]


def tabela_valor(rsec):
    dados = [[Paragraph(c, PEQCB) for c in ["Descrição", "Leitura", "Limite", "Conformidade"]]]
    sts = []
    for r in rsec["itens"]:
        it = r["item"]
        sts.append(r["status"])
        leitura = "—" if r.get("leitura") is None else fmt_auto(r["leitura"])
        if r["status"] == "N/A":
            leitura = "N/A"
        lim = texto_limite(r) if r["status"] != "N/A" else (r.get("nota") or "N/A")
        desc = esc(it.get("descricao", ""))
        if r.get("obs"):
            desc += f"<br/><i>Obs.: {esc(r['obs'])}</i>"
        dados.append([Paragraph(desc, PEQ), Paragraph(leitura, PEQC), Paragraph(esc(lim), PEQC), st_par(r["status"])])
    return [tabela(dados, [92 * mm, 28 * mm, 34 * mm, 28 * mm], col_status=3, status=sts)]


def tabela_check(rsec):
    dados = [[Paragraph(c, PEQCB) for c in ["Item", "Conforme", "Não conforme", "N/A", "Observação"]]]
    st = []
    for i, r in enumerate(rsec["itens"], start=1):
        c = r.get("check", "")
        dados.append([Paragraph(esc(r["item"].get("descricao", "")), PEQ),
                      Paragraph("X" if c == "C" else "", PEQCB),
                      Paragraph("X" if c == "NC" else "", PEQCB_BR if c == "NC" else PEQCB),
                      Paragraph("X" if c == "NA" else "", PEQCB), Paragraph(esc(r.get("obs", "")), PEQ)])
        if c == "NC":
            st.append(("BACKGROUND", (2, i), (2, i), PRETO))
    t = tabela(dados, [80 * mm, 18 * mm, 20 * mm, 12 * mm, 52 * mm])
    if st:
        t.setStyle(TableStyle(st))
    return [t]


def _cabe(texto, largura, fonte=None, tam=6.5):
    """Corta o texto (com reticências) para caber na largura."""
    fonte = fonte or FONTE
    if pdfmetrics.stringWidth(texto, fonte, tam) <= largura:
        return texto
    while texto and pdfmetrics.stringWidth(texto + "…", fonte, tam) > largura:
        texto = texto[:-1]
    return texto.rstrip(" ·") + "…"


def _imagem(caminho, larg_max, alt_max):
    if not caminho or not os.path.exists(caminho):
        return None
    try:
        img = Image(caminho)
        r = min(larg_max / img.drawWidth, alt_max / img.drawHeight)
        img.drawWidth, img.drawHeight = img.drawWidth * r, img.drawHeight * r
        return img
    except Exception:  # noqa: BLE001
        return None


def gerar_pdf(caminho, ctx):
    """ctx: empresa, laudo (cabeçalho com numero/revisao), cliente, equip, proc, padroes, resultado,
    tecnico_nome, tecnico_registro, logo, assinatura, substituido (opcional)."""
    emp, la, cli, eq, proc = ctx["empresa"], ctx["laudo"], ctx["cliente"], ctx["equip"], ctx["proc"]
    titulo = TIPOS.get(la["tipo"], "CERTIFICADO")
    rev = int(la.get("revisao") or 0)
    num_txt = f"{la['numero']}" + (f" · Rev. {rev:02d}" if rev else "")
    os.makedirs(os.path.dirname(caminho), exist_ok=True)

    linha1 = " · ".join(x for x in [emp.get("empresa_nome"), f"CNPJ: {emp.get('empresa_cnpj')}" if emp.get("empresa_cnpj")
                                    else ""] if x)
    linha2 = " · ".join(x for x in [emp.get("empresa_endereco"), emp.get("empresa_telefone"), emp.get("empresa_email")] if x)
    dir1 = f"{titulo} Nº {num_txt}"
    dir2 = f"Proc. {proc.get('codigo', '')} V{proc.get('versao', '')}"
    marca = "REVISÃO SUBSTITUÍDA - SEM VALIDADE" if ctx.get("substituido") else ""

    class CanvasNumerado(canvas.Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._estados = []

        def showPage(self):
            self._estados.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._estados)
            for st in self._estados:
                self.__dict__.update(st)
                self.saveState()
                if marca:
                    self.setFont(FONTE_B, 28)
                    self.setFillColor(colors.Color(0, 0, 0, alpha=0.08))
                    self.translate(105 * mm, 148 * mm)
                    self.rotate(45)
                    self.drawCentredString(0, 0, marca)
                    self.rotate(-45)
                    self.translate(-105 * mm, -148 * mm)
                self.setFillColor(PRETO)
                self.setFont(FONTE, 6.5)
                self.setStrokeColor(AZUL)
                self.setLineWidth(1)
                self.line(14 * mm, 14 * mm, 196 * mm, 14 * mm)
                d2 = f"{dir2} · Pág. {self._pageNumber} de {total}"
                livre = 182 * mm - max(pdfmetrics.stringWidth(dir1, FONTE, 6.5), pdfmetrics.stringWidth(d2, FONTE, 6.5)) - 6 * mm
                self.drawString(14 * mm, 10.5 * mm, _cabe(linha1, livre))
                self.drawString(14 * mm, 7.5 * mm, _cabe(linha2, livre))
                self.drawRightString(196 * mm, 10.5 * mm, dir1)
                self.drawRightString(196 * mm, 7.5 * mm, d2)
                self.restoreState()
                super().showPage()
            super().save()

    doc = SimpleDocTemplate(caminho, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=18 * mm, title=f"{titulo} {num_txt}", author=emp.get("empresa_nome", ""))
    h = []

    # Cabeçalho: logo | título | número
    cel_logo = _imagem(ctx.get("logo"), 52 * mm, 16 * mm) or Paragraph(f"<b>{esc(emp.get('empresa_nome', ''))}</b>", P)
    cel_num = [Paragraph("Nº", PEQC), Paragraph(esc(la["numero"]), NUM)]
    if rev:
        cel_num.append(Paragraph(f"<b>Revisão {rev:02d}</b>", PEQC))
    cab = Table([[cel_logo, Paragraph(titulo, TIT), cel_num]], colWidths=[58 * mm, 92 * mm, 32 * mm])
    cab.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, PRETO), ("INNERGRID", (0, 0), (-1, -1), 0.5, CINZA_LINHA),
                             ("LINEBELOW", (0, 0), (-1, -1), 2, AZUL),
                             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, 0), "CENTER"),
                             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    h += [cab, Spacer(1, 3 * mm)]

    end_cli = ", ".join(x for x in [cli.get("logradouro"), cli.get("numero"), cli.get("complemento"),
                                     cli.get("bairro")] if x)
    end_cli += f" - {cli.get('cidade') or ''}/{cli.get('uf') or ''}" if cli.get("cidade") else ""
    h += [faixa_secao("CLIENTE"), campos([
        ("Nome", cli.get("razao_social") or cli.get("nome")), ("CNPJ/CPF", cli.get("documento")),
        ("Telefone", cli.get("telefone")), ("Endereço", end_cli), ("E-mail", cli.get("email")), ("CEP", cli.get("cep"))],
        cols=3), Spacer(1, 2 * mm)]

    h += [faixa_secao("EQUIPAMENTO"), campos([
        ("Descrição", eq.get("descricao")), ("Fabricante", eq.get("fabricante")), ("Modelo", eq.get("modelo")),
        ("TAG", eq.get("tag")), ("Nº de Série", eq.get("serie")), ("Patrimônio", eq.get("patrimonio")),
        ("Localização", eq.get("localizacao"))] + ([
            ("Classe de proteção", eq.get("classe")), ("Parte aplicada", eq.get("parte_aplicada") or "—")]
            if la["tipo"] == "TSE" else [])), Spacer(1, 2 * mm)]

    h += [faixa_secao("REALIZAÇÃO DO PROCEDIMENTO"), campos([
        ("Local", la.get("local")), ("Técnico executor", ctx.get("tecnico_nome", "")), ("Nº da OS", la.get("os_numero")),
        ("Procedimento", f"{proc.get('codigo', '')} - {proc.get('nome', '')} / V{proc.get('versao', '')}"),
        ("Data de execução", data_br(la.get("data_execucao"))), ("Data de emissão", data_br(la.get("data_emissao")))],
        cols=3), Spacer(1, 2 * mm)]

    if ctx.get("padroes"):
        h.append(faixa_secao("PADRÕES UTILIZADOS"))
        for i, p in enumerate(ctx["padroes"], 1):
            venc = " <b>(VENCIDO NA DATA DE EXECUÇÃO)</b>" if p.get("vencido") else ""
            txt = (f"<b>{i} - {esc(p['descricao'])}</b> {esc(p.get('fabricante') or '')} {esc(p.get('modelo') or '')} · "
                   f"TAG: {esc(p.get('tag') or '—')} · Série: {esc(p.get('serie') or '—')} · "
                   f"Certificado: {esc(p.get('certificado') or '—')} · Emissor: {esc(p.get('emissor') or '—')} · "
                   f"Calibração: {data_br(p.get('data_calibracao'))} · Validade: {data_br(p.get('validade'))}{venc}")
            if p.get("rastreabilidade"):
                txt += f"<br/>Rastreabilidade: {esc(p['rastreabilidade'])}"
            h.append(Paragraph(txt, P))
        h.append(Spacer(1, 2 * mm))

    h += [Spacer(1, 1 * mm), faixa_secao("RESULTADOS"), Spacer(1, 1.5 * mm)]
    for rsec in ctx["resultado"]["secoes"]:
        sec = rsec["secao"]
        if not rsec["itens"]:
            continue
        if sec["tipo"] == "valor" and all(r["status"] == "N/A" for r in rsec["itens"]):
            continue
        bloco = [Paragraph(f"<b>{esc(sec['titulo'])}</b>", P), Spacer(1, 1 * mm)]
        if sec["tipo"] == "quant":
            bloco += tabela_quant(rsec)
        elif sec["tipo"] == "valor":
            bloco += tabela_valor(rsec)
        else:
            bloco += tabela_check(rsec)
        h += [KeepTogether(bloco), Spacer(1, 3 * mm)]

    notas = []
    if rev:
        txt = (f"REVISÃO {rev:02d}: este certificado substitui integralmente a revisão anterior de mesmo número"
               + (f", emitida em {data_br(la.get('rev_anterior_emissao'))}" if la.get("rev_anterior_emissao") else "")
               + ", que perde a validade.")
        if la.get("motivo_revisao"):
            txt += f" Motivo: {la['motivo_revisao']}"
        notas.append(("b", txt))
    if la["tipo"] == "CAL":
        notas.append(("", "A incerteza expandida de medição (U) é declarada como a incerteza padrão combinada multiplicada "
                          "pelo fator de abrangência k, obtido da distribuição t-Student com Veff graus de liberdade efetivos "
                          "(Welch-Satterthwaite), para uma probabilidade de abrangência de aproximadamente 95,45 %. "
                          "Componentes: repetitividade (tipo A), resolução e incerteza do padrão (tipo B), conforme o GUM "
                          "(JCGM 100)."))
        notas.append(("", "Tendência = Média − Valor de referência. Quando o padrão é a fonte (simulador), o valor de "
                          "referência é o nominal corrigido pela tendência do certificado do padrão; quando o padrão é o "
                          "medidor, as leituras do padrão são corrigidas por sua tendência."))
        notas.append(("", f"Declaração de conformidade conforme regra de decisão: {REGRAS_CURTAS.get(la.get('regra'), '')}; "
                          "tolerâncias conforme critério de aceitação do procedimento."))
    if la["tipo"] == "TSE":
        notas.append(("", "Ensaio recorrente / após reparo conforme ABNT NBR IEC 62353. Limites aplicados de acordo com a "
                          "classe de proteção e o tipo de parte aplicada do equipamento (Tabelas 2 e 3 e item 5.3.2 da "
                          "norma). Conformidade declarada por comparação direta da leitura com o limite."))
    if la.get("observacoes"):
        notas.append(("", la["observacoes"]))
    if emp.get("obs_padrao"):
        notas.append(("", emp["obs_padrao"]))
    h.append(faixa_secao("OBSERVAÇÕES"))
    for estilo, n in notas:
        h.append(Paragraph(f"<b>{esc(n)}</b>" if estilo == "b" else esc(n), PEQ))
        h.append(Spacer(1, 0.8 * mm))
    h.append(Spacer(1, 2 * mm))

    geral = ctx["resultado"]["geral"]
    est_geral, fundo_geral = estilo_status(geral)
    cel_res = Paragraph(f"<b>RESULTADO: {esc(geral)}</b>",
                        ParagraphStyle("r", parent=P, textColor=BRANCO if fundo_geral is PRETO else PRETO))
    res_tab = Table([[cel_res,
                      Paragraph(f"<b>Data:</b> {data_br(la.get('data_execucao'))}", P),
                      Paragraph(f"<b>Emissão:</b> {data_br(la.get('data_emissao'))}", P),
                      Paragraph(f"<b>Próxima / Validade:</b> {data_br(la.get('validade'))}", P)]],
                    colWidths=[58 * mm, 34 * mm, 36 * mm, 54 * mm])
    res_tab.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, PRETO), ("BACKGROUND", (1, 0), (-1, -1), CINZA),
                                 ("BACKGROUND", (0, 0), (0, 0), fundo_geral if fundo_geral is not None else CINZA),
                                 ("LINEBELOW", (0, 0), (-1, -1), 2, AZUL)]))
    h += [res_tab, Spacer(1, 12 * mm)]

    cel_ass = _imagem(ctx.get("assinatura"), 55 * mm, 16 * mm) or ""
    linha = "_" * 42
    sig = Table([
        ["", cel_ass],
        [Paragraph(linha, PC), Paragraph(linha, PC)],
        [Paragraph(f"<b>{esc(ctx.get('tecnico_nome', ''))}</b><br/>Técnico Executor"
                   + (f"<br/>{esc(ctx.get('tecnico_registro'))}" if ctx.get("tecnico_registro") else ""), PC),
         Paragraph(f"<b>{esc(emp.get('rt_nome', ''))}</b><br/>Responsável Técnico"
                   + (f"<br/>{esc(emp.get('rt_registro'))}" if emp.get("rt_registro") else ""), PC)],
    ], colWidths=[LARG / 2, LARG / 2])
    sig.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, 0), "BOTTOM"),
                             ("BOTTOMPADDING", (0, 0), (-1, 0), 0), ("TOPPADDING", (0, 1), (-1, 1), 0)]))
    h.append(KeepTogether([sig]))

    doc.build(h, canvasmaker=CanvasNumerado)
    return caminho
