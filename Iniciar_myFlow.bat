@echo off
title myFlow Monitor
cd /d "%~dp0"

echo ===================================================
echo               myFlow Auto-Restart Monitor
echo ===================================================
echo.
echo Este script garante que o myFlow reinicie automaticamente se fechar ou cair.
echo Para fechar definitivamente, feche esta janela do prompt ou aperte Ctrl+C.
echo.

:loop
echo [%time%] Iniciando myFlow...
python myflow.py
echo.
echo [%time%] myFlow encerrou ou travou. Reiniciando em 5 segundos...
echo Pressione Ctrl+C para cancelar o reinicio automatico.
timeout /t 5
goto loop
