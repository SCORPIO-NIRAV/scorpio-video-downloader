const urlInput = document.getElementById("videoUrl");
const quality = document.getElementById("quality");
const button = document.getElementById("downloadBtn");
const previewBtn = document.getElementById("previewBtn");
const pasteBtn = document.getElementById("pasteBtn");
const area = document.getElementById("progressArea");
const statusText = document.getElementById("statusText");
const resultText = document.getElementById("resultText");
const previewCard = document.getElementById("previewCard");

pasteBtn.addEventListener("click", async () => {
  try { urlInput.value = await navigator.clipboard.readText(); }
  catch { urlInput.focus(); showMessage("Paste the copied video link into the box."); }
});

previewBtn.addEventListener("click", async () => {
  const url = urlInput.value.trim();
  if (!url) { urlInput.focus(); return; }
  previewBtn.disabled = true;
  previewBtn.textContent = "CHECKING LINK…";
  previewCard.hidden = true;
  try {
    const response = await fetch("/api/preview", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({url})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not preview this link.");
    document.getElementById("previewTitle").textContent = data.title;
    document.getElementById("previewAuthor").textContent = data.author;
    document.getElementById("previewThumb").src = data.thumbnail;
    document.getElementById("previewOpen").href = data.url;
    previewCard.hidden = false;
    if (data.platform === "youtube") {
      showMessage("YouTube link identified. This preview does not download the video. For your own uploads, use YouTube Studio or Google Takeout to obtain the original file.");
    } else {
      showMessage("Link preview ready.");
    }
  } catch (err) {
    showMessage(err.message);
  } finally {
    previewBtn.disabled = false;
    previewBtn.textContent = "PREVIEW LINK";
  }
});

button.addEventListener("click", async () => {
  const url = urlInput.value.trim();
  if (!url) { urlInput.focus(); return; }
  button.disabled = true;
  area.hidden = false;
  statusText.textContent = "Preparing your download…";
  resultText.textContent = "Checking the media link.";
  try {
    const response = await fetch("/api/download", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({url, quality: quality.value})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not start download.");
    await poll(data.task_id);
  } catch (err) { showMessage(err.message); button.disabled = false; }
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
function showMessage(message) {
  area.hidden = false;
  statusText.textContent = "SCORPIO";
  resultText.textContent = message;
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
