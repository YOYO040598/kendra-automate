# Kendra Automate — Chrome Extension (Manifest V3)

Human-in-the-loop auto-filler that reads verified application data + resized files from your local Django backend and populates the **Mock Aaple Sarkar Portal** (or any portal matching the JSON `portal_selector_map`).

## Load Unpacked in Chrome (30 seconds)

1. Start Django: `python manage.py runserver`
2. Open Chrome and go to `chrome://extensions`
3. Toggle **Developer mode** (top-right).
4. Click **Load unpacked** and select:
   `/home/antigravity/kendra_automate/chrome_extension`
5. Open `http://127.0.0.1:8000/mock-portal/`
6. Click the **Kendra Automate** extension icon → **Load Approved Applications** → **Auto-Fill Portal Form**.

Watch it populate Marathi + English fields, wait for the async cascading `District → Taluka → Village` dropdowns, attach resized files via `DataTransfer`, and pause at the CAPTCHA / OTP / Payment gate.
