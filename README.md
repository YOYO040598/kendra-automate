# Kendra Automate — Aaple Sarkar / SETU Automation Platform

A complete **5-week automation & learning project** for Maharashtra **Aaple Sarkar / MahaOnline / SETU Kendras**, built with **Django, Pillow, PyMuPDF, Pydantic, Gemini Flash API, Chrome Extension (Manifest V3), Meta WhatsApp Business Cloud API, PostgreSQL, and Docker Compose**.

## End-to-End Architecture

```mermaid
flowchart LR
  Citizen["Citizen (WhatsApp)"] -->|Marathi menu / docs| WA["Django Webhook (/webhooks/whatsapp/)"]
  WA --> DB["Multi-Tenant DB (SQLite / PostgreSQL)"]
  WA --> Proc["Resizer & Compressor (Pillow + PyMuPDF)"]
  WA --> AI["Gemini Flash Structured OCR (Pydantic)"]
  Proc --> Store["private_media/ (Non-public)"]
  AI --> Mismatch["Aadhaar Masking & Mismatch Check"]
  Mismatch --> Dash["Operator Review Dashboard"]
  Dash -->|JSON API + Selector Map| Ext["Chrome Extension (MV3)"]
  Ext -->|Synthetic Events + DataTransfer| Portal["Mock / Web Portal"]
  Portal -->|Pause: CAPTCHA / OTP / Payment| Operator["Operator Completes & Logs ID"]
  Operator -->|Marathi Receipt / PDF Alert| Citizen
  Purge["Daily privacy-purge Job (DPDP Act)"] -->|Deletes expired raw IDs| Store
```

## What’s Included (Weeks 1–5)

| Week | Module | Key Files |
| :--- | :--- | :--- |
| **1** | Multi-tenant models, Aaple Sarkar preset resizer (`160×212` Photo, `256×64` Signature, `<256 KB` grayscale PDF), Gemini Flash OCR (with ₹0 mock fallback), Aadhaar masking, mismatch detector, DPDP auto-delete command | `core/models.py`, `core/services/document_processor.py`, `core/services/ocr_service.py`, `core/services/mismatch_detector.py`, `core/management/commands/purge_expired_docs.py` |
| **2** | Operator Review Dashboard (metrics, search, Marathi consent intake, side-by-side upload/review/approve, SLA overdue & mismatch badges, audit log, manual raw ID purge) | `core/views.py`, `core/templates/core/` |
| **3** | Local **Mock Aaple Sarkar Portal** (`/mock-portal/` with async cascading `District → Taluka → Village` dropdowns + fake CAPTCHA gate) & **Chrome Extension (MV3)** | `core/templates/core/mock_portal.html`, `chrome_extension/` |
| **4** | **Meta WhatsApp Cloud API** webhook (`/webhooks/whatsapp/` with HMAC-SHA256 verification + idempotency via `WhatsAppMessage`), Marathi menu/checklists, receipt & certificate-ready alerts, `माझे दाखले` lookup, and browser simulator (`/whatsapp-simulator/`) | `core/services/whatsapp_service.py`, `core/templates/core/whatsapp_simulator.html` |
| **5** | Production hardening: optional PostgreSQL, WhiteNoise static serving, `/healthz/` liveness probe, security headers, non-root `Dockerfile`, and `docker-compose.yml` with daily `privacy-purge` worker | `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `config/settings.py` |

## Local Quick Start (₹0 Cost)

```bash
cd /home/antigravity/kendra_automate
cp .env.example .env
source .venv/bin/activate
python manage.py migrate
python manage.py seed_demo
python manage.py test
python manage.py runserver
```

- **Dashboard:** `http://127.0.0.1:8000/`
- **WhatsApp Marathi Simulator:** `http://127.0.0.1:8000/whatsapp-simulator/`
- **Mock Aaple Sarkar Portal:** `http://127.0.0.1:8000/mock-portal/`
- **Health Check:** `http://127.0.0.1:8000/healthz/`

## Load the Chrome Extension (Manifest V3)

1. Open Chrome → `chrome://extensions`
2. Enable **Developer mode** → **Load unpacked** → select `/home/antigravity/kendra_automate/chrome_extension`
3. Open `http://127.0.0.1:8000/mock-portal/`, click the extension icon → **Load Approved Applications** → **Auto-Fill Portal Form**.

## Production Deployment (Docker Compose)

```bash
cp .env.example .env
# Set DJANGO_DEBUG=False, a unique DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, POSTGRES_PASSWORD,
# DJANGO_CSRF_TRUSTED_ORIGINS, and a unique WHATSAPP_VERIFY_TOKEN in .env.
# Never keep example credentials.
docker compose up -d --build
# Create the first administrator:
docker compose exec web python manage.py createsuperuser
# Set Kendra.whatsapp_number to the matching Meta business display number.
# Create operator accounts and KendraMembership records in Django admin.
# Operators sign in at https://YOUR_HOST/operator-login/ before using the extension.
```

Production notes:
- Docker Compose forces `DJANGO_DEBUG=False` and binds the web container to loopback; put an HTTPS reverse proxy in front.
- Production startup rejects placeholder secrets and local-only hosts.
- The Chrome extension requests access only to the configured backend origin and uses the signed-in operator session.
- WhatsApp webhooks are routed using `Kendra.whatsapp_number`; only a mapped workspace processes intake.
- Demo records are not seeded automatically; run `seed_demo` only in a non-production environment.

Services started:
- `db`: PostgreSQL 16 (persistent `pgdata` volume)
- `web`: Django + Gunicorn (non-root `appuser`, persistent `private_media` volume, healthcheck on `/healthz/`)
- `privacy-purge`: runs `python manage.py purge_expired_docs` every 24 hours to delete expired raw identity photos while keeping final certificates.
