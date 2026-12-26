/**
 * Kendra Automate — MV3 Content Script (Human-in-the-Loop Auto-Filler)
 *
 * Capabilities:
 * - JSON-driven CSS selector mapping (served by Django backend)
 * - Synthetic DOM events (input, change, blur) for ASP.NET / modern portals
 * - Async cascading dropdown waits (District -> Taluka -> Village)
 * - File attachment via fetch() + File + DataTransfer API
 * - Always STOPS before CAPTCHA, Aadhaar OTP/Biometrics, and Payment
 */

(() => {
  if (window.__kendraAutoFillLoaded) return;
  window.__kendraAutoFillLoaded = true;

  function fireEvents(el) {
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  function setInputValue(selector, value) {
    if (!selector || value === undefined || value === null || value === "") {
      return false;
    }
    const el = document.querySelector(selector);
    if (!el) return false;
    el.value = String(value);
    fireEvents(el);
    return true;
  }

  function waitForOption(selectEl, targetValue, timeoutMs = 4000) {
    return new Promise((resolve) => {
      const normalized = String(targetValue).trim().toLowerCase();
      const start = Date.now();

      function check() {
        if (!selectEl.disabled) {
          const match = Array.from(selectEl.options).find(
            (opt) =>
              opt.value.trim().toLowerCase() === normalized ||
              opt.textContent.trim().toLowerCase() === normalized
          );
          if (match) return resolve(match.value);
        }
        if (Date.now() - start >= timeoutMs) return resolve(null);
        setTimeout(check, 80);
      }
      check();
    });
  }

  async function selectDropdownAsync(selector, value, logs, label) {
    if (!selector || !value) return false;
    const el = document.querySelector(selector);
    if (!el) return false;
    const matchedVal = await waitForOption(el, value);
    if (matchedVal === null) {
      logs.push(`Dropdown option not found for ${label}: ${value}`);
      return false;
    }
    el.value = matchedVal;
    fireEvents(el);
    logs.push(`Selected ${label}: ${matchedVal}`);
    return true;
  }

  async function attachFile(selector, doc, logs) {
    const el = document.querySelector(selector);
    if (!el) return false;
    const res = await fetch(doc.download_url);
    if (!res.ok) {
      logs.push(`Failed to fetch ${doc.filename} (HTTP ${res.status})`);
      return false;
    }
    const blob = await res.blob();
    const file = new File([blob], doc.filename, {
      type: doc.mime_type || blob.type || "application/octet-stream",
    });
    const dt = new DataTransfer();
    dt.items.add(file);
    el.files = dt.files;
    fireEvents(el);
    logs.push(`Attached ${doc.doc_type}: ${doc.filename} (${doc.size_kb} KB)`);
    return true;
  }

  async function runAutoFill(payload) {
    const logs = [];
    const selectorMap = payload.selector_map || {};
    const fields = payload.fields || {};
    const fileSelectors = payload.file_selectors || {};
    const cascadeOrder = new Set(["district", "taluka", "village"]);

    // 1. Populate standard text/date/select fields
    let filledCount = 0;
    for (const [fieldKey, selector] of Object.entries(selectorMap)) {
      if (cascadeOrder.has(fieldKey)) continue;
      if (setInputValue(selector, fields[fieldKey])) {
        filledCount += 1;
      }
    }
    logs.push(`Filled ${filledCount} text/date/select field(s).`);

    // 2. Populate cascading location dropdowns in strict order
    if (fields.district) {
      await selectDropdownAsync(selectorMap.district, fields.district, logs, "District");
    }
    if (fields.taluka) {
      await selectDropdownAsync(selectorMap.taluka, fields.taluka, logs, "Taluka");
    }
    if (fields.village) {
      await selectDropdownAsync(selectorMap.village, fields.village, logs, "Village");
    }

    // 3. Attach portal-compliant resized files via DataTransfer API
    for (const doc of payload.documents || []) {
      const sel = fileSelectors[doc.doc_type];
      if (sel) {
        try {
          await attachFile(sel, doc, logs);
        } catch (err) {
          logs.push(`Could not attach ${doc.doc_type}: ${err.message}`);
        }
      }
    }

    // 4. STOP & highlight manual verification gate (CAPTCHA / OTP / Payment)
    const banner = document.getElementById("pause-banner");
    if (banner) banner.style.display = "block";
    const gate = document.getElementById("manual-gate");
    if (gate) gate.scrollIntoView({ behavior: "smooth", block: "center" });
    logs.push("Stopped before CAPTCHA / Aadhaar OTP / Payment for manual completion.");

    return { ok: true, logs };
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message && message.type === "KENDRA_AUTOFILL") {
      runAutoFill(message.payload)
        .then((res) => sendResponse(res))
        .catch((err) => sendResponse({ ok: false, error: err.message }));
      return true; // keep channel open for async response
    }
    return false;
  });
})();
