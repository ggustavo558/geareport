@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist backups mkdir backups
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmm"') do set DT=%%i
copy /Y dados\sistema.db backups\sistema_%DT%.db >nul
echo Backup salvo em backups\sistema_%DT%.db
pause
