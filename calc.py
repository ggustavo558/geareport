"""Cálculos metrológicos do sistema de laudos.

Referências:
- JCGM 100:2008 (GUM) / Avaliação de dados de medição - Guia para a expressão de incerteza
  de medição (Inmetro): incerteza tipo A, tipo B, incerteza combinada, Welch-Satterthwaite.
- JCGM 106:2012 / ILAC-G8:09/2019: regras de decisão e declaração de conformidade.
- ABNT NBR IEC 62353: limites para ensaio recorrente e após reparo (TSE).
"""
import math
import statistics

# Fator de abrangência k (t-Student) para probabilidade de abrangência de ~95,45 %,
# conforme tabela G.2 do GUM. Usa-se o veff truncado para inteiro (prática conservadora).
_T9545 = {
    1: 13.97, 2: 4.53, 3: 3.31, 4: 2.87, 5: 2.65, 6: 2.52, 7: 2.43, 8: 2.37, 9: 2.32,
    10: 2.28, 11: 2.25, 12: 2.23, 13: 2.21, 14: 2.20, 15: 2.18, 16: 2.17, 17: 2.16,
    18: 2.15, 19: 2.14, 20: 2.13, 25: 2.11, 30: 2.09, 35: 2.07, 40: 2.06, 45: 2.06,
    50: 2.05, 100: 2.025,
}

INF = float("inf")


def k_95(veff):
    """Fator de abrangência para ~95,45 % a partir dos graus de liberdade efetivos."""
    if veff is None or veff == INF or veff > 100:
        return 2.00
    v = max(1, int(math.floor(veff)))
    if v in _T9545:
        return _T9545[v]
    # valor tabelado imediatamente inferior (conservador)
    chaves = sorted(_T9545)
    menor = max(c for c in chaves if c <= v)
    return _T9545[menor]


def num(txt):
    """Converte texto em número aceitando vírgula decimal. Retorna None se vazio."""
    if txt is None:
        return None
    if isinstance(txt, (int, float)):
        return float(txt)
    s = str(txt).strip().replace(" ", "")
    if s == "":
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def interpolar_padrao(pontos, valor):
    """Retorna (tendência, U, k, aviso) do padrão no valor pedido.

    pontos: lista de dicts com nominal, tendencia, U, k (já da grandeza certa).
    Interpola linearmente a tendência; para U usa o maior U dos pontos vizinhos (conservador).
    """
    pts = sorted([p for p in pontos if p.get("nominal") is not None], key=lambda p: p["nominal"])
    if not pts:
        return 0.0, 0.0, 2.0, "Padrão sem pontos cadastrados para esta grandeza"
    for p in pts:
        if abs(p["nominal"] - valor) < 1e-12:
            return p["tendencia"] or 0.0, p["U"] or 0.0, p["k"] or 2.0, None
    if valor < pts[0]["nominal"]:
        p = pts[0]
        return p["tendencia"] or 0.0, p["U"] or 0.0, p["k"] or 2.0, "Valor abaixo da faixa calibrada do padrão"
    if valor > pts[-1]["nominal"]:
        p = pts[-1]
        return p["tendencia"] or 0.0, p["U"] or 0.0, p["k"] or 2.0, "Valor acima da faixa calibrada do padrão"
    for a, b in zip(pts, pts[1:]):
        if a["nominal"] <= valor <= b["nominal"]:
            f = (valor - a["nominal"]) / (b["nominal"] - a["nominal"])
            tend = (a["tendencia"] or 0) + f * ((b["tendencia"] or 0) - (a["tendencia"] or 0))
            ua = (a["U"] or 0) / (a["k"] or 2)
            ub = (b["U"] or 0) / (b["k"] or 2)
            # devolve U equivalente com k=2 a partir da maior incerteza padrão
            u = max(ua, ub)
            return tend, u * 2.0, 2.0, None
    p = pts[-1]
    return p["tendencia"] or 0.0, p["U"] or 0.0, p["k"] or 2.0, None


def emp_do_item(item, nominal):
    """Erro máximo permissível (meia-largura) para tolerâncias simétricas.
    Retorna None quando a tolerância é faixa absoluta (tol_tipo == 'faixa')."""
    t = item.get("tol_tipo", "abs")
    v = num(item.get("tol_valor")) or 0.0
    v2 = num(item.get("tol_valor2")) or 0.0
    if t == "abs":
        return abs(v)
    if t == "pct":
        return abs(nominal) * abs(v) / 100.0
    if t == "maior":  # maior entre ± valor absoluto e ± %
        return max(abs(v), abs(nominal) * abs(v2) / 100.0)
    return None


REGRAS = {
    "banda_guarda": "Banda de guarda (w = U): conforme somente se Média ± U estiver inteiramente dentro da tolerância",
    "simples": "Aceitação simples (risco compartilhado, w = 0): conforme se a média estiver dentro da tolerância",
    "nao_binaria": "Declaração não binária: Conforme / Conforme condicional / Não conforme condicional / Não conforme",
}

REGRAS_CURTAS = {
    "banda_guarda": "banda de guarda w = U (ILAC-G8:09/2019, 4.2.3)",
    "simples": "aceitação simples, w = 0 (ILAC-G8:09/2019, 4.2.1)",
    "nao_binaria": "declaração não binária (ILAC-G8:09/2019, 4.2.3)",
}


def decidir(media, U, li, ls, regra):
    dentro = li - 1e-12 <= media <= ls + 1e-12
    com_u = (media - U) >= li - 1e-12 and (media + U) <= ls + 1e-12
    toca = (media + U) >= li and (media - U) <= ls
    if regra == "simples":
        return "CONFORME" if dentro else "NÃO CONFORME"
    if regra == "nao_binaria":
        if com_u:
            return "CONFORME"
        if dentro:
            return "CONFORME CONDICIONAL"
        if toca:
            return "NÃO CONFORME CONDICIONAL"
        return "NÃO CONFORME"
    # banda de guarda (padrão)
    return "CONFORME" if com_u else "NÃO CONFORME"


def calcular_ponto(item, leituras, secao, pontos_padrao, regra):
    """Calcula um ponto de calibração.

    secao['modo']:
      'padrao_fonte'   -> o padrão gera o valor (simulador); as leituras são do equipamento.
                          Valor de referência = nominal + tendência do padrão.
      'padrao_medidor' -> o equipamento gera o valor (ex.: bisturi, desfibrilador);
                          as leituras são do padrão, corrigidas pela tendência do padrão.
                          Valor de referência = nominal ajustado no equipamento.
    """
    nominal = num(item.get("nominal"))
    vals = [num(x) for x in leituras]
    vals = [v for v in vals if v is not None]
    res = {"nominal": nominal, "leituras": vals, "aviso": None}
    n_esp = int(secao.get("n_leituras") or 1)
    if nominal is None or len(vals) < n_esp:
        res["status"] = "PENDENTE"
        return res
    n = len(vals)
    media_bruta = statistics.fmean(vals)
    s = statistics.stdev(vals) if n >= 2 else 0.0
    resolucao = num(secao.get("resolucao")) or 0.0
    modo = secao.get("modo", "padrao_fonte")

    if modo == "padrao_medidor":
        tend_p, U_p, k_p, aviso = interpolar_padrao(pontos_padrao, media_bruta)
        media = media_bruta + tend_p           # leitura do padrão corrigida
        referencia = nominal                    # valor ajustado no equipamento
    else:
        tend_p, U_p, k_p, aviso = interpolar_padrao(pontos_padrao, nominal)
        media = media_bruta
        referencia = nominal + tend_p           # valor efetivamente gerado pelo padrão
    res["aviso"] = aviso if pontos_padrao is not None else None

    # Componentes de incerteza (incerteza padrão, graus de liberdade)
    u_a = s / math.sqrt(n) if n >= 2 else 0.0
    nu_a = n - 1 if n >= 2 else INF
    u_res = resolucao / (2 * math.sqrt(3)) if resolucao else 0.0
    u_pad = (U_p / k_p) if k_p else 0.0
    uc = math.sqrt(u_a ** 2 + u_res ** 2 + u_pad ** 2)
    if u_a > 0 and uc > 0:
        veff = uc ** 4 / (u_a ** 4 / nu_a)
    else:
        veff = INF
    k = k_95(veff)
    U = k * uc

    tendencia = media - referencia
    if item.get("tol_tipo") == "faixa":
        li = num(item.get("tol_valor"))
        ls = num(item.get("tol_valor2"))
        if li is None or ls is None:
            res["status"] = "SEM TOLERÂNCIA"
            return res
        # faixa absoluta deslocada pela tendência do padrão quando o padrão é a fonte
        if modo != "padrao_medidor":
            li, ls = li + tend_p, ls + tend_p
    else:
        emp = emp_do_item(item, nominal)
        li, ls = referencia - emp, referencia + emp

    status = decidir(media, U, li, ls, regra)
    meia = (ls - li) / 2.0
    res.update({
        "n": n, "media": media, "media_bruta": media_bruta, "desvio": s,
        "referencia": referencia, "tend_padrao": tend_p, "tendencia": tendencia,
        "u_a": u_a, "u_res": u_res, "u_pad": u_pad, "uc": uc, "veff": veff, "k": k, "U": U,
        "li": li, "ls": ls, "min_u": media - U, "max_u": media + U,
        "razao_U_tol": (U / meia) if meia > 0 else None,
        "status": status,
    })
    return res


# ---------------------------------------------------------------- TSE (IEC 62353)
# Limites da ABNT NBR IEC 62353 (Tabela 2, Tabela 3 e 5.3.2).
def limite_iec62353(chave, equip):
    """Retorna (tipo, limite, aplicavel, nota). tipo: 'max' ou 'min'."""
    classe = (equip.get("classe") or "I").upper()
    pa = (equip.get("parte_aplicada") or "").upper()
    cabo = (equip.get("cabo_destacavel") or "").upper()
    if chave == "terra":
        if classe != "I":
            return "max", None, False, "Aplicável apenas a Classe I"
        if cabo == "SIM":
            return "max", 0.300, True, "Cabo destacável medido junto (5.3.2 b)"
        return "max", 0.300, True, "5.3.2 a)"
    if chave == "terra_sem_cabo":
        if classe != "I":
            return "max", None, False, "Aplicável apenas a Classe I"
        return "max", 0.200, True, "Equipamento sem o cabo destacável (5.3.2 b)"
    if chave == "isol_rede_terra":
        if classe != "I":
            return "min", None, False, "Aplicável apenas a Classe I"
        return "min", 2.0, True, "Tabela 2"
    if chave == "isol_rede_acess":
        return "min", 7.0, True, "Tabela 2"
    if chave == "isol_rede_pa":
        if not pa:
            return "min", None, False, "Sem parte aplicada"
        if pa == "B":
            return "min", 2.0 if classe == "I" else 7.0, True, "Tabela 2"
        return "min", 70.0, True, "Tabela 2 (tipo F)"
    if chave == "fuga_equip_direto":
        return "max", 500.0 if classe == "I" else 100.0, True, "Tabela 3 - método direto/diferencial"
    if chave == "fuga_equip_alt":
        return "max", 1000.0 if classe == "I" else 500.0, True, "Tabela 3 - método alternativo"
    if chave == "corrente_toque":
        return "max", 100.0, True, "Tabela 3"
    if chave == "fuga_pa":
        if pa == "BF":
            return "max", 5000.0, True, "Tabela 3 - tipo BF"
        if pa == "CF":
            return "max", 50.0, True, "Tabela 3 - tipo CF"
        return "max", None, False, "Sem limite para tipo B/sem parte aplicada"
    if chave == "fuga_pa_desfib":
        if pa == "CF":
            return "max", 100.0, True, "Tabela 3 nota 2 - pás de desfibrilação CF"
        return limite_iec62353("fuga_pa", equip)
    return "max", None, True, ""


CHAVES_IEC = {
    "": "— limite manual —",
    "terra": "Resistência de aterramento (≤ 0,3 Ω, Classe I)",
    "terra_sem_cabo": "Aterramento sem o cabo destacável (≤ 0,2 Ω)",
    "isol_rede_terra": "Isolação rede-terra (≥ 2 MΩ, Classe I)",
    "isol_rede_acess": "Isolação rede-partes acessíveis (≥ 7 MΩ)",
    "isol_rede_pa": "Isolação rede-parte aplicada (B ≥ 2/7 MΩ; BF/CF ≥ 70 MΩ)",
    "fuga_equip_direto": "Fuga do equipamento - direto/diferencial (500/100 µA)",
    "fuga_equip_alt": "Fuga do equipamento - alternativo (1000/500 µA)",
    "corrente_toque": "Corrente de toque (100 µA)",
    "fuga_pa": "Fuga da parte aplicada (BF 5000 µA, CF 50 µA)",
    "fuga_pa_desfib": "Fuga parte aplicada - pás desfibrilador CF (100 µA)",
}


def avaliar_valor(item, leitura, equip):
    """Item de leitura única (TSE, condições ambientais, etc.) - aceitação simples."""
    v = num(leitura)
    chave = item.get("auto_iec") or ""
    res = {"leitura": v, "aplicavel": True}
    li = ls = None
    nota = ""
    if chave:
        tipo, lim, aplic, nota = limite_iec62353(chave, equip)
        res["aplicavel"] = aplic
        if tipo == "max":
            ls = lim
        else:
            li = lim
    else:
        t = item.get("tol_tipo", "info")
        a, b = num(item.get("tol_valor")), num(item.get("tol_valor2"))
        if t == "max":
            ls = a
        elif t == "min":
            li = a
        elif t == "faixa":
            li, ls = a, b
    res.update({"li": li, "ls": ls, "nota": nota})
    if not res["aplicavel"]:
        res["status"] = "N/A"
        return res
    if v is None:
        res["status"] = "PENDENTE"
        return res
    if li is None and ls is None:
        res["status"] = "INFORMATIVO"
        return res
    ok = (li is None or v >= li - 1e-12) and (ls is None or v <= ls + 1e-12)
    res["status"] = "CONFORME" if ok else "NÃO CONFORME"
    return res


def fmt_auto(v, max_casas=3):
    """Formata sem zeros desnecessários: 2,000 -> 2 ; 0,120 -> 0,12 ; 1305 -> 1.305"""
    if v is None:
        return "—"
    if v == INF:
        return "∞"
    s = fmt(v, max_casas)
    if "," in s:
        s = s.rstrip("0").rstrip(",")
    return s


def texto_limite(res):
    li, ls = res.get("li"), res.get("ls")
    if li is not None and ls is not None:
        return f"{fmt_auto(li)} a {fmt_auto(ls)}"
    if ls is not None:
        return f"≤ {fmt_auto(ls)}"
    if li is not None:
        return f"≥ {fmt_auto(li)}"
    return "—"


def fmt(v, casas=3):
    if v is None:
        return "—"
    if v == INF:
        return "∞"
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def calcular_laudo(proc, dados, equip, padroes_por_secao, regra):
    """Executa todos os cálculos do laudo e devolve a estrutura de resultados.

    proc: procedimento (dict com 'secoes')
    dados: {'secoes': {sid: {'itens': {iid: {'leituras': [...], 'valor': x, 'check': 'C', 'obs': ''}}}}}
    padroes_por_secao: {sid: lista de pontos do padrão para a grandeza da seção}
    """
    resultado = {"secoes": [], "geral": "CONFORME", "avisos": []}
    piores = []
    for sec in proc.get("secoes", []):
        sid = str(sec["id"])
        dsec = (dados.get("secoes") or {}).get(sid, {})
        ditens = dsec.get("itens", {})
        rsec = {"secao": sec, "itens": []}
        for it in sec.get("itens", []):
            iid = str(it["id"])
            d = ditens.get(iid, {})
            if sec["tipo"] == "quant":
                r = calcular_ponto(it, d.get("leituras", []), sec, padroes_por_secao.get(sid), regra)
                if r.get("aviso"):
                    resultado["avisos"].append(f"{sec['titulo']} - {fmt(r['nominal'])}: {r['aviso']}")
            elif sec["tipo"] == "valor":
                r = avaliar_valor(it, d.get("valor"), equip)
            else:  # check
                c = d.get("check", "")
                r = {"check": c, "status": {"C": "CONFORME", "NC": "NÃO CONFORME", "NA": "N/A"}.get(c, "PENDENTE")}
            r["item"] = it
            r["obs"] = d.get("obs", "")
            rsec["itens"].append(r)
            piores.append(r["status"])
        resultado["secoes"].append(rsec)
    if any(s.startswith("NÃO CONFORME") for s in piores):
        resultado["geral"] = "NÃO CONFORME"
    elif "PENDENTE" in piores:
        resultado["geral"] = "PENDENTE"
    elif "CONFORME CONDICIONAL" in piores:
        resultado["geral"] = "CONFORME CONDICIONAL"
    return resultado
