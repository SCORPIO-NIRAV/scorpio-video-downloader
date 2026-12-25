import os
import uuid
import shutil
import threading
import time
import ipaddress
import hmac
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, render_template, request, jsonify, send_file, abort
import yt_dlp

BASE = Path(__file__).resolve().parent
DOWNLOAD_DIR = BASE / "downloads"
DOWNLOAD_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

# Temporary in-memory jobs. Use Redis/a durable queue for multi-worker production.
TASKS = {}
LOCK = threading.Lock()
TASK_TTL_SECONDS = 2 * 60 * 60
ALLOWED_DOMAINS = {
    "youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch",
    "tiktok.com", "x.com", "twitter.com",
}
ALLOWED_QUALITIES = {"best", "1080", "720", "480", "audio"}


def valid_url(raw):
    try:
        parsed = urlparse(raw.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password:
            return False
        # Only supported platforms; do not accept arbitrary URLs or literal IP addresses.
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        return any(host == domain or host.endswith("." + domain) for domain in ALLOWED_DOMAINS)
    except Exception:
        return False


def cleanup_task(task_id):
    with LOCK:
        TASKS.pop(task_id, None)
    shutil.rmtree(DOWNLOAD_DIR / task_id, ignore_errors=True)


def cleanup_expired():
    cutoff = time.time() - TASK_TTL_SECONDS
    with LOCK:
        expired = [tid for tid, task in TASKS.items()
                   if task.get("created_at", time.time()) < cutoff
                   and task.get("status") != "processing"]
    for tid in expired:
        cleanup_task(tid)
    # Also remove abandoned directories left by a restarted process.
    for folder in DOWNLOAD_DIR.iterdir():
        try:
            if folder.is_dir() and folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def run_download(task_id, url, quality, private_mode=False):
    task_dir = DOWNLOAD_DIR / task_id
    task_dir.mkdir(exist_ok=True)
    try:
        formats = {
            "best": "bestvideo*+bestaudio/best",
            "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
            "720": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
            "480": "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
            "audio": "bestaudio/best",
        }
        opts = {
            "format": formats[quality],
            "outtmpl": str(task_dir / "%(title).100s-%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "merge_output_format": "mp4" if quality != "audio" else "mp3",
            "restrictfilenames": True,
            "max_filesize": 500 * 1024 * 1024,
            "socket_timeout": 20,
        }
        host = (urlparse(url).hostname or "").lower().rstrip(".")
        is_instagram = host == "instagram.com" or host.endswith(".instagram.com")
        is_youtube = host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com")
        is_instagram_story = is_instagram and "/stories/" in urlparse(url).path.lower()
        use_instagram_cookies = private_mode or is_instagram_story
        cookie_path = None
        if use_instagram_cookies:
            cookie_text = os.environ.get("INSTAGRAM_COOKIES", "").strip()
            if not cookie_text:
                raise RuntimeError("Instagram cookies are not configured. Add INSTAGRAM_COOKIES in the server environment.")
            cookie_path = task_dir / "private-cookies.txt"
            cookie_path.write_text(cookie_text, encoding="utf-8")
            opts["cookiefile"] = str(cookie_path)
            opts["retries"] = 3
            opts["fragment_retries"] = 10
            opts["user_agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
        elif is_youtube:
            yt_cookie_text = os.environ.get("YOUTUBE_COOKIES", "").strip()
            if yt_cookie_text:
                cookie_path = task_dir / "youtube-cookies.txt"
                cookie_path.write_text(yt_cookie_text, encoding="utf-8")
                opts["cookiefile"] = str(cookie_path)
                opts["retries"] = 3
                opts["fragment_retries"] = 10
        if quality == "audio":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"
            }]
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = info.get("title", "Your video")
        if cookie_path is not None:
            cookie_path.unlink(missing_ok=True)
        outputs = [p for p in task_dir.iterdir()
                   if p.is_file() and not p.name.endswith((".part", ".ytdl"))]
        if not outputs:
            raise RuntimeError("No downloadable file was produced.")
        chosen = max(outputs, key=lambda p: p.stat().st_size)
        with LOCK:
            TASKS[task_id].update(status="done", title=title, filename=chosen.name,
                                  created_at=time.time())
    except Exception as exc:
        shutil.rmtree(task_dir, ignore_errors=True)
        message = str(exc)
        if "Sign in to confirm" in message and "not a bot" in message:
            message = (
                "YouTube requires sign-in cookies on this server. "
                "Export YouTube cookies in Netscape format, add them to the "
                "YOUTUBE_COOKIES environment variable, and redeploy."
            )
        with LOCK:
            TASKS[task_id].update(status="error", message=message[:350],
                                  created_at=time.time())


@app.get("/")
def home():
    return render_template("index.html")


@app.post("/api/download")
def create_download():
    cleanup_expired()
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    quality = data.get("quality", "best")
    private_mode = bool(data.get("private_mode"))
    if not valid_url(url):
        return jsonify(error="Please enter a valid public link from a supported platform."), 400
    if quality not in ALLOWED_QUALITIES:
        return jsonify(error="Please select a supported quality."), 400
    if private_mode:
        owner_password = os.environ.get("SCORPIO_OWNER_PASSWORD", "")
        supplied_password = str(data.get("private_password") or "")
        host = (urlparse(url).hostname or "").lower().rstrip(".")
        if not owner_password or not hmac.compare_digest(supplied_password, owner_password):
            return jsonify(error="Private Mode owner password is incorrect or not configured."), 401
        if not (host == "instagram.com" or host.endswith(".instagram.com")):
            return jsonify(error="Private Mode is currently only for Instagram links."), 400
    task_id = uuid.uuid4().hex
    with LOCK:
        TASKS[task_id] = {"status": "processing", "created_at": time.time()}
    threading.Thread(target=run_download, args=(task_id, url, quality, private_mode), daemon=True).start()
    return jsonify(task_id=task_id)


@app.get("/api/status/<task_id>")
def download_status(task_id):
    with LOCK:
        task = TASKS.get(task_id)
        if not task:
            return jsonify(error="Download task not found. Please start again."), 404
        result = dict(task)
    if result.get("status") == "done":
        result["download_url"] = f"/api/file/{task_id}"
    result.pop("created_at", None)
    return jsonify(result)


@app.get("/api/file/<task_id>")
def get_file(task_id):
    with LOCK:
        task = TASKS.get(task_id)
        if not task or task.get("status") != "done":
            abort(404)
        filename = task["filename"]
    path = DOWNLOAD_DIR / task_id / filename
    if not path.is_file():
        abort(404)
    response = send_file(path, as_attachment=True, download_name=path.name,
                         conditional=True, max_age=0)
    # The browser receives the attachment and saves it on the user's device.
    # Remove the server's temporary copy once the response has finished/closed.
    response.call_on_close(lambda: cleanup_task(task_id))
    return response


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
