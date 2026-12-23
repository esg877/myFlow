@echo off
cd /d "%~dp0"
echo Iniciando myFlow em segundo plano...
start "" pythonw myflow.py
exit
