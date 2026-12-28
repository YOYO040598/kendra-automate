const baseUrlInput = document.getElementById("baseUrl");
const appSelect = document.getElementById("appSelect");
const manualIdInput = document.getElementById("manualId");
const refreshBtn = document.getElementById("refreshBtn");
const fillBtn = document.getElementById("fillBtn");
const statusBox = document.getElementById("statusBox");
const logList = document.getElementById("logList");

function setStatus(message, kind = "info") {
  statusBox.hidden = false;
  statusBox.className = "status" + (kind === "warn" ? " warn" : kind === "error" ? " error" : "");
  statusBox.textContent = message;
}

function setLogs(items) {
  logList.innerHTML = "";
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    logList.appendChild(li);
  }
}

async function ensureBackendPermission(baseUrl) {
  let parsed;
  try { parsed = new URL(baseUrl); } catch { throw new Error("Enter a valid backend URL."); }
  if (!["http:", "https:"].includes(parsed.protocol)) throw new Error("Backend URL must use HTTP or HTTPS.");
  if (parsed.protocol === "http:" && !["localhost", "127.0.0.1"].includes(parsed.hostname)) throw new Error("Use HTTPS for a remote backend.");
  const granted = await chrome.permissions.request({ origins: [parsed.origin + "/*"] });
  if (!granted) throw new Error("Permission to access the backend was not granted.");
}

async function loadApplications() {
  const baseUrl = baseUrlInput.value.trim().replace(/\/+$/, "");
  try { await ensureBackendPermission(baseUrl); } catch (err) { setStatus(err.message, "error"); return; }
  await chrome.storage.local.set({ baseUrl });
  setStatus("Loading applications from Django...");
  setLogs([]);

  try {
    const res = await fetch(`${baseUrl}/api/applications/`, { credentials: "include" });
    if (!res.ok) throw new Error(`HTTP ${res.status}${res.status === 401 ? " — open the backend and sign in first" : ""}`);
    if (!(res.headers.get("content-type") || "").includes("application/json")) throw new Error("Backend returned a login page; sign in to the backend first.");
    const data = await res.json();
    const apps = data.applications || [];

    appSelect.innerHTML = "";
    if (apps.length === 0) {
      appSelect.innerHTML = '<option value="">No approved/review apps found</option>';
      setStatus("No applications ready. Create one on the dashboard first.", "warn");
      return;
    }

    for (const app of apps) {
      const opt = document.createElement("option");
      opt.value = app.id;
      opt.textContent = `${app.applicant_name_en} — ${app.service_name_en} (${app.status})`;
      appSelect.appendChild(opt);
    }
    setStatus(`Loaded ${apps.length} application(s).`);
  } catch (err) {
    setStatus(`Failed to connect to Django: ${err.message}`, "error");
  }
}

async function autoFillActiveTab() {
  const baseUrl = baseUrlInput.value.trim().replace(/\/+$/, "");
  const appId = manualIdInput.value.trim() || appSelect.value;
  if (!appId) {
    setStatus("Select an application or paste its UUID first.", "warn");
    return;
  }

  try { await ensureBackendPermission(baseUrl); } catch (err) { setStatus(err.message, "error"); return; }
  setStatus("Fetching verified payload from Django...");
  setLogs([]);

  try {
    const res = await fetch(`${baseUrl}/api/applications/${appId}/autofill/`, { credentials: "include" });
    if (!res.ok) throw new Error(`HTTP ${res.status}${res.status === 401 ? " — open the backend and sign in first" : ""}`);
    if (!(res.headers.get("content-type") || "").includes("application/json")) throw new Error("Backend returned a login page; open the backend and sign in first.");
    const payload = await res.json();

    // Download private files in the extension context, where the authenticated session is available.
    for (const doc of payload.documents || []) {
      const downloadUrl = new URL(doc.download_url, baseUrl);
      if (downloadUrl.origin !== new URL(baseUrl).origin) throw new Error("Backend returned an unexpected document host.");
      const fileResponse = await fetch(downloadUrl.href, { credentials: "include" });
      if (!fileResponse.ok) throw new Error(`Could not download ${doc.filename} (HTTP ${fileResponse.status}).`);
      const blob = await fileResponse.blob();
      doc.download_url = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("Could not prepare a document for the portal."));
        reader.readAsDataURL(blob);
      });
    }

    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) throw new Error("No active browser tab found.");

    // Ensure content script is available even if user opened page before reloading extension
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content.js"],
    });

    const result = await chrome.tabs.sendMessage(tab.id, {
      type: "KENDRA_AUTOFILL",
      payload,
    });

    if (result && result.ok) {
      setStatus(
        "PAUSED: Complete CAPTCHA, Aadhaar OTP, and Payment manually.",
        "warn"
      );
      setLogs(result.logs || []);
    } else {
      setStatus((result && result.error) || "Auto-fill did not complete.", "error");
    }
  } catch (err) {
    setStatus(`Error: ${err.message}`, "error");
  }
}

refreshBtn.addEventListener("click", loadApplications);
fillBtn.addEventListener("click", autoFillActiveTab);

chrome.storage.local.get(["baseUrl"], (data) => {
  if (data.baseUrl) baseUrlInput.value = data.baseUrl;
});
