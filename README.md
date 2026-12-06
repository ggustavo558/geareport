# G&A Report

Sistema de certificados da **G&A MEDTECH**: calibração, manutenção preventiva e teste de segurança elétrica (ABNT NBR IEC 62353) de equipamentos médico-hospitalares. Roda localmente no Windows (Python + Flask + SQLite + ReportLab) e abre no navegador.

## Versão 2.0
- Interface preto e branco com azul de destaque e menu lateral com a logo (Cadastros, Manutenção, Certificados, Configurações e usuários).
- **Anel plano → OS → certificado → equipamento**: planos de manutenção aplicam um procedimento a vários equipamentos com periodicidade; as OS saem do plano (automático ou manual) ou são abertas à mão; ao emitir, o certificado fica no histórico do equipamento e a próxima data do plano é recalculada.
- **Revisão de certificados**: a OS concluída pode ser reaberta sem alterar o certificado vigente; a nova emissão gera a revisão seguinte do mesmo número (Rev. 01, 02…), com motivo, e a anterior fica como substituída (ISO/IEC 17025, 7.8.8).
- Página do equipamento com abas: visão geral (dados, válidos, pendentes, em emissão, próxima manutenção), certificados, ordens de serviço e planos.
- Consulta única de certificados (todos os tipos), com filtros e exportação para Excel.
- Migração automática do banco da versão 1 (com cópia de segurança).

## Arquivos
| Arquivo | Conteúdo |
|---|---|
| `app.py` | rotas e telas (Flask) |
| `servicos.py` | regras do anel plano/OS/certificado, emissão e revisão |
| `calc.py` | cálculos metrológicos, regras de decisão, limites IEC 62353 |
| `db.py` | banco SQLite, migração v1→v2 e dados iniciais |
| `pdfgen.py` | geração do PDF do certificado |
| `importar.py` | importação de clientes do ERP |

Instalação e uso: veja `LEIA-ME.txt`. Os dados (`dados/`) e os PDFs (`Certificados/`) não vão para o repositório.
