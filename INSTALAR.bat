@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   G^&A Report - instalacao (so precisa 1 vez)
echo ============================================
set PY=
for %%v in (3.13 3.12 3.11 3.10) do (
  if not defined PY (
    py -%%v --version >nul 2>nul && set PY=py -%%v
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set PY=python
)
if not defined PY (
  echo.
  echo Nao encontrei Python 3.10 ou mais novo.
  echo Instale em https://www.python.org/downloads/ marcando "Add python.exe to PATH".
  pause
  exit /b 1
)
echo Usando:
%PY% --version
if exist .venv (
  echo Removendo ambiente antigo...
  rmdir /s /q .venv
)
%PY% -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Falha ao instalar as bibliotecas. Verifique a internet e tente de novo.
  pause
  exit /b 1
)
echo.
echo Instalacao concluida! Use INICIAR.bat para abrir o sistema.
pause
