# Run on the Kendra computer (Windows, no server)

WhatsApp -> Cloudflare Tunnel (HTTPS) -> this computer -> Desktop\\Kendra Customers

## 1. Settings
Copy `.env.example` to `.env` and set:

    DJANGO_DEBUG=False
    DJANGO_SECRET_KEY=<50 or more random characters>
    DJANGO_ALLOWED_HOSTS=.trycloudflare.com
    DJANGO_CSRF_TRUSTED_ORIGINS=https://*.trycloudflare.com
    KENDRA_DESKTOP_DIR=auto
    GEMINI_API_KEY=<from Google AI Studio>
    GEMINI_MODEL=gemini-3.8-flash
    WHATSAPP_VERIFY_TOKEN=<any secret word you choose>
    WHATSAPP_APP_SECRET=<Meta app > Settings > Basic>
    WHATSAPP_PHONE_NUMBER_ID=<Meta app > WhatsApp > API setup>
    WHATSAPP_ACCESS_TOKEN=<Meta access token>

## 2. Start
Double-click `start_kendra.bat`. The first time, in a second window:

    .venv\\Scripts\\activate
    python manage.py seed_demo
    python manage.py createsuperuser

In a third window (install `cloudflared` first):

    cloudflared tunnel --url http://127.0.0.1:8000

Open the printed `https://....trycloudflare.com` address. Use it instead of 127.0.0.1.

## 3. Connect WhatsApp
- Meta app > WhatsApp > Configuration: callback URL `https://<that address>/webhooks/whatsapp/`,
  verify token the same as `.env`, subscribe to `messages`.
- In `/admin/`, set your Kendra's WhatsApp number to the business number.

## Know before real use
- A trycloudflare address changes on every restart and is for testing. For daily use,
  make a named tunnel with your own domain and update the two host settings.
- The computer must stay on and online to receive messages.
- Desktop folders hold real ID documents. Use a password, turn on disk encryption,
  and keep the folder out of OneDrive or other cloud sync.
- Run `start_kendra.bat` daily: it deletes expired documents when it starts.
