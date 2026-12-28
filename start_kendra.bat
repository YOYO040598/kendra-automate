@echo off
rem Runs Kendra Automate on this Windows computer. Set up .env first (see DESKTOP_SETUP.md).
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt || goto :fail
python manage.py migrate --noinput || goto :fail
python manage.py collectstatic --noinput || goto :fail
python manage.py purge_expired_docs || goto :fail
waitress-serve --listen=127.0.0.1:8000 --trusted-proxy=127.0.0.1 --trusted-proxy-headers=x-forwarded-proto config.wsgi:application
:fail
pause
