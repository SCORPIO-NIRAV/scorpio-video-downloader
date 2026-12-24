const urlInput = document.getElementById("videoUrl");
const quality = document.getElementById("quality");
const button = document.getElementById("downloadBtn");
const pasteBtn = document.getElementById("pasteBtn");
const area = document.getElementById("progressArea");
const statusText = document.getElementById("statusText");
const resultText = document.getElementById("resultText");

pasteBtn.addEventListener("click", async () => {
  try { urlInput.value = await navigator.clipboard.readText(); }
  catch { urlInput.focus(); statusText.textContent = "Please paste the link into the field."; area.hidden = false; }
});

button.addEventListener("click", async () => {
  const url = urlInput.value.trim();
  if (!url) { urlInput.focus(); return; }
  button.disabled = true;
  area.hidden = false;
  statusText.textContent = "Preparing your download…";
  resultText.textContent = "This may take a little while depending on the source.";
  try {
    const response = await fetch("/api/download", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({url, quality: quality.value})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not start download.");
    await poll(data.task_id);
  } catch (err) {
    showError(err.message);
  }
});

async function poll(id) {
  for (let i = 0; i < 180; i++) {
    const response = await fetch(`/api/status/${id}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Download task expired. Please start again.");
    if (data.status === "done") {
      statusText.textContent = "Your file is ready";
      resultText.innerHTML = `${escapeHtml(data.title)} · <a href="${data.download_url}">DOWNLOAD FILE ↓</a>`;
      button.disabled = false;
      return;
    }
    if (data.status === "error") throw new Error(data.message || "Download failed.");
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
  throw new Error("Processing timed out. Please try again.");
}

function showError(message) {
  statusText.textContent = "Unable to process link";
  resultText.textContent = message;
  button.disabled = false;
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
