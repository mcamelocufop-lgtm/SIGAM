#!/bin/bash
echo "SIGAM - Sistema Integrado de Gestão de Moradias"
if ! command -v python3 &> /dev/null; then echo "[ERRO] Python3 não encontrado!"; exit 1; fi
if [ ! -d "venv" ]; then python3 -m venv venv; fi
source venv/bin/activate
pip install -r requirements.txt -q
echo "Acesse: http://localhost:5000"
python app.py
