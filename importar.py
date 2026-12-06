"""Importação de clientes exportados do ERP (xlsx ou csv)."""
import csv
import io
import unicodedata

import openpyxl


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return "".join(c for c in t if c.isalnum())


# cabeçalho do ERP (normalizado) -> campo do sistema
MAPA = {
    "codigo": "codigo_erp", "cod": "codigo_erp", "tipo": "tipo", "nomenomefantasia": "nome", "nome": "nome",
    "nomefantasia": "nome", "razaosocial": "razao_social", "cpf": "cpf", "cnpj": "cnpj", "cpfcnpj": "documento",
    "ie": "ie", "inscricaoestadual": "ie", "ativo": "ativo", "telefone": "telefone", "celular": "celular",
    "email": "email", "cep": "cep", "logradouro": "logradouro", "endereco": "logradouro", "numero": "numero",
    "complemento": "complemento", "bairro": "bairro", "cidade": "cidade", "municipio": "cidade",
    "estado": "uf", "uf": "uf",
}


def _linhas(nome_arquivo, conteudo):
    if nome_arquivo.lower().endswith((".xlsx", ".xlsm")):
        wb = openpyxl.load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        for r in ws.iter_rows(values_only=True):
            yield list(r)
    else:
        for enc in ("utf-8-sig", "latin-1"):
            try:
                texto = conteudo.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        dialect = csv.Sniffer().sniff(texto[:4000], delimiters=";,\t")
        for r in csv.reader(io.StringIO(texto), dialect):
            yield r


def _txt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def importar_clientes(con, nome_arquivo, conteudo):
    linhas = _linhas(nome_arquivo, conteudo)
    cab = None
    novos = atualizados = ignorados = 0
    for linha in linhas:
        if cab is None:
            cab = [MAPA.get(_norm(c)) for c in linha]
            if "nome" not in cab and "razao_social" not in cab:
                raise ValueError("Não encontrei a coluna de nome/razão social na primeira linha do arquivo.")
            continue
        reg = {}
        for campo, valor in zip(cab, linha):
            if campo and campo not in reg:
                reg[campo] = _txt(valor)
        nome = reg.get("nome") or reg.get("razao_social")
        if not nome:
            ignorados += 1
            continue
        doc = reg.get("documento") or reg.get("cnpj") or reg.get("cpf") or ""
        tipo = (reg.get("tipo") or ("PF" if reg.get("cpf") and not reg.get("cnpj") else "PJ")).upper()[:2]
        tel = " / ".join(x for x in [reg.get("telefone"), reg.get("celular")] if x)
        ativo = 0 if reg.get("ativo", "").lower() in ("nao", "não", "n", "0", "false") else 1
        dados = dict(codigo_erp=reg.get("codigo_erp", ""), tipo=tipo, nome=nome, razao_social=reg.get("razao_social", ""),
                     documento=doc, ie=reg.get("ie", ""), telefone=tel, email=reg.get("email", ""), cep=reg.get("cep", ""),
                     logradouro=reg.get("logradouro", ""), numero=reg.get("numero", ""),
                     complemento=reg.get("complemento", ""), bairro=reg.get("bairro", ""), cidade=reg.get("cidade", ""),
                     uf=reg.get("uf", ""), ativo=ativo)
        existente = None
        if dados["codigo_erp"]:
            existente = con.execute("SELECT id FROM clientes WHERE codigo_erp=?", (dados["codigo_erp"],)).fetchone()
        if not existente and doc:
            existente = con.execute("SELECT id FROM clientes WHERE documento=?", (doc,)).fetchone()
        cols = list(dados)
        if existente:
            con.execute(f"UPDATE clientes SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                        [dados[c] for c in cols] + [existente["id"]])
            atualizados += 1
        else:
            con.execute(f"INSERT INTO clientes({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                        [dados[c] for c in cols])
            novos += 1
    con.commit()
    return novos, atualizados, ignorados
