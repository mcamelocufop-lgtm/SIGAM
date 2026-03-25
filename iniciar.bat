@echo off
echo SIGAM - Sistema Integrado de Gestao de Moradias
python --version >nul 2>&1
if errorlevel 1 (echo [ERRO] Python nao encontrado! & pause & exit /b)
if not exist "venv" (echo Criando ambiente virtual... & python -m venv venv)
call venv\Scripts\activate.bat
pip install -r requirements.txt -q
echo Acesse: http://localhost:5000
echo Login: matheus.cruz@samarco.com / admin123
python app.py
