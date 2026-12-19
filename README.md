# Northstar AI — Multi-User MT5 Trading SaaS Platform

A full-stack, multi-tenant AI trading SaaS platform built with **React + TypeScript + Tailwind CSS**, **FastAPI + WebSockets**, **PostgreSQL + Alembic**, **Redis**, **XGBoost + Scikit-learn**, and **MetaTrader 5** Windows VPS execution workers.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full system diagram, database schema, leverage-aligned margin math, and 14-stage roadmap.

## Local Installation & Running

### 1. Backend
```bash
cd backend
cp .env.example .env
../.venv/Scripts/python.exe -m pip install -r requirements.txt
../.venv/Scripts/python.exe -m alembic upgrade head
../.venv/Scripts/python.exe -m uvicorn app.main:app --reload --env-file .env
```
API docs are available at `http://127.0.0.1:8000/docs`.

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

## Production Cloud Deployment
1. **Control Plane + DB + Redis**: Run `docker compose -f deploy/docker-compose.yml up -d` behind an HTTPS reverse proxy (Caddy/Nginx/Cloudflare).
2. **Windows VPS MT5 Execution Node**: Run the FastAPI/MT5 worker on a Windows Server VPS where 64-bit MetaTrader 5 (`terminal64.exe`) is installed. Each connected account uses isolated `/portable` terminal directories (`MT5_INSTANCES_DIR/<account_id>/terminal64.exe`).
3. **Secret Rotation**: Generate a new Fernet key and prepend it to `FERNET_KEYS=new_key,old_key` in `.env` so `MultiFernet` transparently decrypts existing credentials and rotates them on re-save.

## Running Tests
```bash
cd backend
../.venv/Scripts/python.exe -m pytest tests -v
```
