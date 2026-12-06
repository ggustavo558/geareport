# G&A Report

Sistema de laudos da **G&A MEDTECH**.

Sistema local (Python + Flask + SQLite + ReportLab) para emissão de laudos de **calibração**, **manutenção preventiva** e **teste de segurança elétrica (ABNT NBR IEC 62353)** de equipamentos médico-hospitalares.

- Cadastro de clientes (com importação do ERP), equipamentos, técnicos, padrões (pontos do certificado: tendência, U, k) e procedimentos modelo com tolerância por ponto.
- Cálculo de incerteza pelo GUM (tipo A, resolução, padrão; Welch-Satterthwaite; k t-Student 95,45 %) e regra de decisão configurável (ILAC-G8:09/2019).
- PDF salvo em `Pasta\Cliente\Equipamento - TAG\Ano\TIPO_numero.pdf`.

Instalação e uso no Windows: veja `LEIA-ME.txt` (INSTALAR.bat / INICIAR.bat).

Dados (`dados/`) e laudos gerados (`Laudos/`) **não** vão para o repositório.

## Arquivos
| Arquivo | Conteúdo |
|---|---|
| `app.py` | rotas e telas (Flask) |
| `calc.py` | cálculos metrológicos, regras de decisão, limites IEC 62353 |
| `db.py` | banco SQLite e dados iniciais (procedimentos e padrões modelo) |
| `pdfgen.py` | geração do PDF |
| `importar.py` | importação de clientes do ERP |

## Próximos passos (ideias)
- Mais procedimentos modelo a partir da tabela de critérios de aceitação
- Importar leituras exportadas pelos analisadores
