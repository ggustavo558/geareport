import json
import os
import sqlite3
from datetime import date

BASE = os.path.dirname(os.path.abspath(__file__))
DADOS = os.path.join(BASE, "dados")
DB_PATH = os.path.join(DADOS, "sistema.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT);

CREATE TABLE IF NOT EXISTS clientes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  codigo_erp TEXT, tipo TEXT DEFAULT 'PJ', nome TEXT NOT NULL, razao_social TEXT,
  documento TEXT, ie TEXT, telefone TEXT, email TEXT, cep TEXT, logradouro TEXT,
  numero TEXT, complemento TEXT, bairro TEXT, cidade TEXT, uf TEXT,
  ativo INTEGER DEFAULT 1, criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS equipamentos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  descricao TEXT NOT NULL, fabricante TEXT, modelo TEXT, tag TEXT, serie TEXT,
  patrimonio TEXT, localizacao TEXT,
  classe TEXT DEFAULT 'I', parte_aplicada TEXT DEFAULT '', cabo_destacavel TEXT DEFAULT 'NÃO',
  observacoes TEXT, ativo INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tecnicos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL, registro TEXT, ativo INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS padroes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  descricao TEXT NOT NULL, fabricante TEXT, modelo TEXT, tag TEXT, serie TEXT, patrimonio TEXT,
  certificado TEXT, emissor TEXT, data_calibracao TEXT, validade TEXT, rastreabilidade TEXT,
  ativo INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS padrao_pontos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  padrao_id INTEGER NOT NULL REFERENCES padroes(id) ON DELETE CASCADE,
  grandeza TEXT NOT NULL, unidade TEXT, nominal REAL, tendencia REAL DEFAULT 0, U REAL DEFAULT 0, k REAL DEFAULT 2
);

CREATE TABLE IF NOT EXISTS procedimentos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  codigo TEXT, nome TEXT NOT NULL, tipo TEXT NOT NULL, versao TEXT, data_revisao TEXT,
  tipo_equipamento TEXT, validade_meses INTEGER DEFAULT 12, regra TEXT DEFAULT 'banda_guarda',
  estrutura TEXT NOT NULL, ativo INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS laudos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numero TEXT, tipo TEXT NOT NULL, status TEXT DEFAULT 'rascunho',
  cliente_id INTEGER REFERENCES clientes(id), equipamento_id INTEGER REFERENCES equipamentos(id),
  procedimento_id INTEGER REFERENCES procedimentos(id), tecnico_id INTEGER REFERENCES tecnicos(id),
  os_numero TEXT, local TEXT, data_execucao TEXT, data_emissao TEXT, validade TEXT,
  observacoes TEXT, resultado TEXT, regra TEXT,
  snapshot TEXT, dados TEXT, padroes TEXT, pdf_path TEXT,
  criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

TIPOS = {"CAL": "CERTIFICADO DE CALIBRAÇÃO", "PREV": "CERTIFICADO DE PREVENTIVA",
         "TSE": "TESTE DE SEGURANÇA ELÉTRICA"}
TIPOS_CURTOS = {"CAL": "Calibração", "PREV": "Preventiva", "TSE": "Segurança elétrica"}


def conectar():
    os.makedirs(DADOS, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def cfg(con, chave, padrao=""):
    r = con.execute("SELECT valor FROM config WHERE chave=?", (chave,)).fetchone()
    return r["valor"] if r and r["valor"] is not None else padrao


def set_cfg(con, chave, valor):
    con.execute("INSERT INTO config(chave, valor) VALUES(?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                (chave, valor))


def inicializar():
    con = conectar()
    con.executescript(SCHEMA)
    if not cfg(con, "inicializado"):
        semear(con)
        set_cfg(con, "inicializado", "1")
    con.commit()
    con.close()


# --------------------------------------------------------------------------- seed
def _sec(id_, titulo, tipo, itens, **kw):
    d = {"id": id_, "titulo": titulo, "tipo": tipo, "itens": itens}
    d.update(kw)
    return d


def _pontos(sid, nominais, tol_tipo, tol, tol2=None):
    return [{"id": f"{sid}-{i+1}", "nominal": n, "tol_tipo": tol_tipo, "tol_valor": tol,
             "tol_valor2": tol2} for i, n in enumerate(nominais)]


def _checks(sid, textos):
    return [{"id": f"{sid}-{i+1}", "descricao": t} for i, t in enumerate(textos)]


def _ambiente(sid):
    return _sec(sid, "CONDIÇÕES AMBIENTAIS", "valor", [
        {"id": f"{sid}-1", "descricao": "TEMPERATURA (°C)", "tol_tipo": "faixa", "tol_valor": 10, "tol_valor2": 40},
        {"id": f"{sid}-2", "descricao": "UMIDADE RELATIVA (%UR)", "tol_tipo": "faixa", "tol_valor": 30, "tol_valor2": 80},
    ])


def procedimentos_modelo():
    cal_monitor = {"secoes": [
        _ambiente("amb"),
        _sec("spo2", "OXIMETRIA DE PULSO - SpO2 (%)", "quant", _pontos("spo2", [80, 85, 90, 95, 100], "abs", 3),
             unidade="%", grandeza="SpO2", n_leituras=3, resolucao=1, modo="padrao_fonte"),
        _sec("fcspo2", "FREQUÊNCIA CARDÍACA (bpm) - SpO2", "quant", _pontos("fcspo2", [60, 120, 240], "abs", 7),
             unidade="bpm", grandeza="FC SpO2", n_leituras=3, resolucao=1, modo="padrao_fonte"),
        _sec("fcecg", "FREQUÊNCIA CARDÍACA (bpm) - ECG", "quant", _pontos("fcecg", [60, 120, 240], "abs", 7),
             unidade="bpm", grandeza="FC ECG", n_leituras=3, resolucao=1, modo="padrao_fonte"),
        _sec("pnis", "PRESSÃO NÃO INVASIVA - SISTÓLICA (mmHg)", "quant", _pontos("pnis", [60, 120, 255], "abs", 10),
             unidade="mmHg", grandeza="PNI", n_leituras=3, resolucao=1, modo="padrao_fonte"),
        _sec("pnid", "PRESSÃO NÃO INVASIVA - DIASTÓLICA (mmHg)", "quant", _pontos("pnid", [30, 80, 195], "abs", 10),
             unidade="mmHg", grandeza="PNI", n_leituras=3, resolucao=1, modo="padrao_fonte"),
        _sec("temp", "TEMPERATURA (°C)", "quant", _pontos("temp", [30, 36, 42], "abs", 2),
             unidade="°C", grandeza="Temperatura", n_leituras=3, resolucao=0.1, modo="padrao_fonte"),
    ]}
    prev_monitor = {"secoes": [
        _sec("tq", "TESTES QUALITATIVOS", "check", _checks("tq", [
            "GABINETE / PROTETOR", "ESTRUTURA / FIXADORES", "RECEPTÁCULOS / PLUGUE AC", "CABO DE ALIMENTAÇÃO",
            "ALIVIADORES DE PRESSÃO", "DISJUNTORES / FUSÍVEIS", "CABOS", "ENCAIXES / CONECTORES",
            "SENSORES / LINHAS DE AMOSTRAGEM", "CONTROLES / INTERRUPTORES", "BATERIA / CARREGADOR",
            "INDICADORES / DISPLAYS", "ALARMES", "SINAIS AUDÍVEIS", "ETIQUETAMENTO", "ACESSÓRIOS",
            "MODOS DE PRESSÃO (PI); VÁLVULA DE DEFLAÇÃO (PNI)"])),
        _sec("pni", "PNI - TESTES QUANTITATIVOS", "check", _checks("pni", [
            "FUGA DE AR", "PRECISÃO DA PRESSÃO (±3 mmHg EM 80, 120 E 200 mmHg)", "PULSO DE BATIMENTO CARDÍACO"])),
        _sec("tt", "TEMPERATURA - TESTES QUANTITATIVOS", "check", _checks("tt", [
            "PRECISÃO DA TEMPERATURA - UNIDADES COM CABOS/SENSORES (±0,3 °C)", "ALARMES DE TEMPERATURA (±0,6 °C)"])),
        _sec("mp", "MANUTENÇÃO PREVENTIVA", "check", _checks("mp", [
            "ECG - LIMPEZA DO EXTERIOR, SE NECESSÁRIO", "SPO2 - LIMPEZA DO EXTERIOR, SE NECESSÁRIO",
            "PI - LIMPEZA DO EXTERIOR E DOS ACESSÓRIOS", "PNI - LIMPEZA DO QUE FOR NECESSÁRIO"])),
    ]}
    tse = {"secoes": [
        _sec("iv", "INSPEÇÃO VISUAL", "check", _checks("iv", [
            "REALIZAR LIMPEZA/DESINFECÇÃO NO EQUIPAMENTO", "VERIFICAR INTEGRIDADE DA CARCAÇA DO EQUIPAMENTO",
            "VERIFICAR INTEGRIDADE DAS PARTES MECÂNICAS", "VERIFICAR SE NÃO HÁ PRESENÇA DE CONTAMINAÇÃO/VAZAMENTOS",
            "VERIFICAR INTEGRIDADE DO CABO DE FORÇA", "VERIFICAR INTEGRIDADE DOS ACESSÓRIOS",
            "VERIFICAR MARCAÇÕES E ETIQUETAS DE SEGURANÇA"])),
        _ambiente("amb"),
        _sec("rede", "TENSÃO DA REDE E CORRENTE FUNCIONAL", "valor", [
            {"id": "rede-1", "descricao": "TENSÃO DA REDE ELÉTRICA (V)", "tol_tipo": "faixa", "tol_valor": 108, "tol_valor2": 242},
            {"id": "rede-2", "descricao": "CORRENTE FUNCIONAL (A)", "tol_tipo": "info"},
            {"id": "rede-3", "descricao": "POTÊNCIA APARENTE (VA)", "tol_tipo": "info"},
        ]),
        _sec("terra", "RESISTÊNCIA DE ATERRAMENTO PARA PROTEÇÃO (Ω)", "valor", [
            {"id": "terra-1", "descricao": "RESISTÊNCIA DE ATERRAMENTO - CABO + EQUIPAMENTO (Ω)", "auto_iec": "terra"},
        ]),
        _sec("isol", "RESISTÊNCIA DE ISOLAÇÃO (MΩ) - 500 V c.c.", "valor", [
            {"id": "isol-1", "descricao": "REDE - TERRA DE PROTEÇÃO (MΩ)", "auto_iec": "isol_rede_terra"},
            {"id": "isol-2", "descricao": "REDE - PARTE APLICADA (MΩ)", "auto_iec": "isol_rede_pa"},
        ]),
        _sec("feq", "CORRENTE DE FUGA DO EQUIPAMENTO - MÉTODO DIRETO (µA)", "valor", [
            {"id": "feq-1", "descricao": "POLARIDADE NORMAL (µA)", "auto_iec": "fuga_equip_direto"},
            {"id": "feq-2", "descricao": "POLARIDADE INVERTIDA (µA)", "auto_iec": "fuga_equip_direto"},
        ]),
        _sec("fpa", "CORRENTE DE FUGA DA PARTE APLICADA - MÉTODO DIRETO (µA)", "valor", [
            {"id": "fpa-1", "descricao": "POLARIDADE NORMAL (µA)", "auto_iec": "fuga_pa"},
            {"id": "fpa-2", "descricao": "POLARIDADE INVERTIDA (µA)", "auto_iec": "fuga_pa"},
        ]),
    ]}
    cal_bisturi = {"secoes": [
        _ambiente("amb"),
        _sec("pcorte", "POTÊNCIA - CORTE PURO (W) EM CARGA NOMINAL", "quant",
             _pontos("pcorte", [40, 100, 200, 300], "pct", 20),
             unidade="W", grandeza="Potência", n_leituras=3, resolucao=1, modo="padrao_medidor"),
        _sec("pcoag", "POTÊNCIA - COAGULAÇÃO (W) EM CARGA NOMINAL", "quant",
             _pontos("pcoag", [40, 80, 120], "pct", 20),
             unidade="W", grandeza="Potência", n_leituras=3, resolucao=1, modo="padrao_medidor"),
    ]}
    return [
        ("1947", "CALIBRAÇÃO - MONITOR MULTIPARÂMETRO", "CAL", "1.2", "MONITOR MULTIPARÂMETROS", cal_monitor),
        ("282", "MANUTENÇÃO PREVENTIVA - MONITOR MULTIPARÂMETRO", "PREV", "2.1", "MONITOR MULTIPARÂMETROS", prev_monitor),
        ("1768", "TSE - TESTE DE SEGURANÇA ELÉTRICA (ABNT NBR IEC 62353)", "TSE", "1.5", "", tse),
        ("2010", "CALIBRAÇÃO - BISTURI ELETRÔNICO", "CAL", "1.0", "BISTURI ELÉTRICO", cal_bisturi),
    ]


def semear(con):
    for chave, valor in {
        "empresa_nome": "G&A MEDTECH", "empresa_cnpj": "", "empresa_endereco": "",
        "empresa_telefone": "", "empresa_email": "", "rt_nome": "", "rt_registro": "",
        "pasta_laudos": os.path.join(BASE, "Laudos"), "proximo_numero": "1", "regra_padrao": "banda_guarda",
        "obs_padrao": ("Este serviço foi executado pela empresa contratada e certifica que os equipamentos contidos na "
                       "listagem de \"Padrões Utilizados\", rastreáveis à Rede Brasileira de Calibração, foram utilizados "
                       "para avaliar o equipamento supracitado, de acordo com os procedimentos específicos, atendendo "
                       "às normas técnicas vigentes."),
    }.items():
        set_cfg(con, chave, valor)

    for cod, nome, tipo, ver, teq, est in procedimentos_modelo():
        con.execute("INSERT INTO procedimentos(codigo,nome,tipo,versao,data_revisao,tipo_equipamento,validade_meses,"
                    "regra,estrutura) VALUES(?,?,?,?,?,?,?,?,?)",
                    (cod, nome, tipo, ver, date.today().isoformat(), teq, 12,
                     "banda_guarda", json.dumps(est, ensure_ascii=False)))

    # Padrões a partir dos certificados enviados (conferir antes de usar!)
    padroes = [
        (("SIMULADOR DE SpO2", "STRAN LAB", "YAGI", "HRJP-0005", "A012F26B212", "", "2024008048",
          "SURGICAL TECNOLOGIA", "2024-10-03", "2026-10-03", "SIMULADOR DE OXIMETRIA PADRÃO CONTEC Nº 190701000230 - CERT. 2024003514"),
         [("SpO2", "%", 80, 1, 1, 2), ("SpO2", "%", 90, 1, 1, 2), ("SpO2", "%", 95, 0, 1, 2),
          ("SpO2", "%", 98, 0, 1, 2), ("SpO2", "%", 100, 0, 1, 2),
          ("FC SpO2", "bpm", 30, 0, 3, 2), ("FC SpO2", "bpm", 80, 0, 3, 2), ("FC SpO2", "bpm", 120, 0, 3, 2),
          ("FC SpO2", "bpm", 180, 0, 3, 2), ("FC SpO2", "bpm", 240, 0, 3, 2)]),
        (("SIMULADOR DE PACIENTE", "STRAN LAB", "WALLER", "MET-030", "82FFD124D5A", "", "2024008048",
          "SURGICAL TECNOLOGIA", "2024-10-03", "2026-10-03",
          "CALIBRADOR DE PRESSÃO PRESYS R1957.04.23 / CRONÔMETRO F0641/2022 / MULTÍMETRO FLUKE E1904a/2022 / OSCILOSCÓPIO AGILENT 2024-142890"),
         [("PNI", "mmHg", n, t, 0.06, 2) for n, t in
          [(0, 0), (40, -0.21), (80, 0.45), (120, 0.83), (160, 1.55), (200, 2.48), (240, 2.70), (280, 3.46)]] +
         [("PI", "mmHg", n, t, 0.58, 2) for n, t in [(60, -0.13), (120, -0.19), (180, -0.37), (240, -0.52), (300, -0.84)]] +
         [("FC ECG", "bpm", n, t, 0.6, 2) for n, t in [(60, 0), (120, 0), (180, -0.4), (240, 0), (300, 0)]] +
         [("Respiração", "rpm", n, 0, 1, 2) for n in [15, 45, 60, 80, 120]] +
         [("Temperatura", "°C", 25, 0.1, 0.6, 2), ("Temperatura", "°C", 39, 0, 0.6, 2), ("Temperatura", "°C", 45, 0, 0.6, 2)]),
        (("SIMULADOR MULTIPARÂMETRO", "CONTEC", "MS400", "MEGAMO0017", "", "P000068", "20250800560858",
          "MEGA SOLUÇÕES CIENTÍFICA", "2025-02-27", "2026-02-27", "SIMULADOR DE PACIENTE STRAN LAB Nº 9002202220150 - CERT. 2023003526"),
         [("FC ECG", "bpm", n, t, u, 1.96) for n, t, u in
          [(30, 0.1, 0.6), (60, 0.01, 0.57), (80, 0.02, 0.57), (120, 0.1, 0.6), (160, 0.1, 0.6),
           (190, 0.1, 0.6), (220, 0, 0.6), (240, 0, 0.6)]]),
        (("ANALISADOR DE SEGURANÇA ELÉTRICA", "STRAN LAB", "TESLA", "TSE-001", "5757F231DB7", "", "2024008039",
          "SURGICAL TECNOLOGIA", "2024-10-03", "2026-10-03", "MULTÍMETRO DIGITAL PADRÃO FLUKE Nº 36640064 - CERT. E1904a/2022 (LABELO/PUCRS)"),
         [("Corrente de fuga", "µA", n, t, u, 2) for n, t, u in
          [(30, -0.07, 0.02), (90, 0.87, 0.03), (300, 1.66, 0.08), (900, 6.24, 0.12), (1100, 7.83, 0.12)]] +
         [("Resistência", "Ω", n, t, 0.006, 2) for n, t in [(0.2, 0.001), (0.4, 0.002), (1, -0.009), (5, -0.013), (9, 0.981)]] +
         [("Tensão", "V", n, t, u, 2) for n, t, u in [(100, -0.72, 0.07), (120, 0.89, 0.08), (200, 7.76, 0.13), (220, 9.55, 0.14)]] +
         [("Isolação", "MΩ", n, t, 0.12, 2) for n, t in [(2, -0.05), (10, -0.11), (50, -0.54), (90, -0.19)]]),
        (("ANALISADOR DE BISTURI (WATTÍMETRO)", "WPR", "WM-01", "", "W2303004", "", "F 12.817/23",
          "", "2023-03-17", "2026-03-17", "MULTÍMETRO FLUKE 8050-A MPT-01 - CERT. 0L89NP23"),
         [("Potência", "W", 100, 0.06, 0.10, 2), ("Potência", "W", 200, 0.19, 0.10, 2), ("Potência", "W", 300, 0.28, 0.10, 2)]),
    ]
    for dados, pontos in padroes:
        cur = con.execute("INSERT INTO padroes(descricao,fabricante,modelo,tag,serie,patrimonio,certificado,emissor,"
                          "data_calibracao,validade,rastreabilidade) VALUES(?,?,?,?,?,?,?,?,?,?,?)", dados)
        pid = cur.lastrowid
        con.executemany("INSERT INTO padrao_pontos(padrao_id,grandeza,unidade,nominal,tendencia,U,k) VALUES(?,?,?,?,?,?,?)",
                        [(pid,) + p for p in pontos])
