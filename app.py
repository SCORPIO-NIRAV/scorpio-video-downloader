import os
import json
import re
import uuid
import shutil
import threading
import time
import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlparse, urljoin

import requests
from flask import Flask, render_template, request, jsonify, send_file, abort
import yt_dlp

BASE = Path(__file__).resolve().parent
DOWNLOAD_DIR = BASE / "downloads"
DOWNLOAD_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
TASKS = {}
LOCK = threading.Lock()
TASK_TTL_SECONDS = 2 * 60 * 60
ALLOWED_DOMAINS = {
    "youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch",
    "tiktok.com", "x.com", "twitter.com", "threads.net",
}
ALLOWED_QUALITIES = {"best", "1080", "720", "480", "audio"}
MAX_FILE_BYTES = 500 * 1024 * 1024


def public_http_url(raw):
    """Allow only public HTTP(S) hosts; reject local/private destinations."""
    try:
        parsed = urlparse(raw.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password:
            return False
        if parsed.port not in (None, 80, 443):
            return False
        try:
            ip = ipaddress.ip_address(host)
            return ip.is_global
        except ValueError:
            pass
        addresses = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
    except Exception:
        return False


def platform_url(raw):
    try:
        host = (urlparse(raw).hostname or "").lower().rstrip(".")
        return any(host == domain or host.endswith("." + domain) for domain in ALLOWED_DOMAINS)
    except Exception:
        return False


def is_youtube_url(raw):
    try:
        host = (urlparse(raw).hostname or "").lower().rstrip(".")
        return host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com"}
    except Exception:
        return False


def direct_media_url(raw):
    try:
        path = urlparse(raw).path.lower()
        return path.endswith((".mp4", ".m4v", ".webm", ".mov"))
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
    for folder in DOWNLOAD_DIR.iterdir():
        try:
            if folder.is_dir() and folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def download_direct_media(url, task_dir):
    current = url
    response = None
    headers = {"User-Agent": "SCORPIO-Video-Downloader/1.0"}
    for _ in range(6):
        if not public_http_url(current):
            raise RuntimeError("This direct link is not a safe public HTTP(S) address.")
        response = requests.get(current, headers=headers, stream=True, timeout=(10, 30),
                                allow_redirects=False)
        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise RuntimeError("The media server returned an invalid redirect.")
            current = urljoin(current, location)
            continue
        break
    else:
        raise RuntimeError("Too many redirects while opening the media link.")

    try:
        if response.status_code >= 400:
            raise RuntimeError(f"Media server returned HTTP {response.status_code}.")
        content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
        if not (content_type.startswith("video/") or content_type == "application/octet-stream"):
            raise RuntimeError("This link did not return a video file. Use a direct MP4/WebM file URL.")
        length = int(response.headers.get("Content-Length") or 0)
        if length > MAX_FILE_BYTES:
            raise RuntimeError("The video is larger than the 500 MB limit.")
        ext = Path(urlparse(current).path).suffix.lower()
        if ext not in (".mp4", ".m4v", ".webm", ".mov"):
            ext = ".mp4"
        output = task_dir / ("scorpio-video" + ext)
        total = 0
        with output.open("wb") as stream:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise RuntimeError("The video is larger than the 500 MB limit.")
                stream.write(chunk)
        if total == 0:
            raise RuntimeError("The direct video file is empty.")
        return output
    finally:
        response.close()


def friendly_error(exc, is_platform, is_youtube=False):
    message = str(exc)
    low = message.lower()
    if "this content isn't available to everyone" in low or "can't be seen by certain audiences" in low:
        return ("Instagram is restricting this Reel for some audiences, or it requires an eligible "
                "viewer session. Try another publicly accessible Reel. SCORPIO cannot access private "
                "or audience-restricted content.")
    if is_youtube and ("sign in to confirm" in low or "not a bot" in low or "cookies" in low):
        return ("YouTube is asking for sign-in / bot verification. This hosting server cannot "
                "complete that check. Try an authorized direct MP4/WebM file link, or use "
                "YouTube Studio / Google Takeout to download your own original video.")
    if "private" in low or "not a safe public" in low:
        return "This link points to a private or unsupported network address. Use a public media link."
    if "timed out" in low or "timeout" in low:
        return "The source server took too long to respond. Please try again later."
    if "unsupported url" in low:
        return "This platform link is not currently supported by the source extractor."
    return message[:300] or "Download failed. Please check the link and try again."


def run_download(task_id, url, quality, is_platform):
    task_dir = DOWNLOAD_DIR / task_id
    task_dir.mkdir(exist_ok=True)
    try:
        if not is_platform:
            chosen = download_direct_media(url, task_dir)
            title = chosen.name
        else:
            formats = {
                "best": "bestvideo+bestaudio/best",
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
                "max_filesize": MAX_FILE_BYTES,
                "retries": 5,
                "fragment_retries": 10,
                "socket_timeout": 30,
                "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
            }
            if quality == "audio":
                opts["postprocessors"] = [{
                    "key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"
                }]
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                title = info.get("title", "Your video")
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
        with LOCK:
            TASKS[task_id].update(status="error",
                                  message=friendly_error(exc, is_platform, is_youtube_url(url)),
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
    is_platform = platform_url(url)
    is_direct = direct_media_url(url) and public_http_url(url)
    if is_youtube_url(url) and quality != "audio":
        return jsonify(error="YouTube links are audio-only here. Select Audio (MP3)."), 400
    if not (is_platform or is_direct):
        return jsonify(error=("Enter a supported platform link or a direct public MP4, M4V, MOV or WebM file URL.")), 400
    if quality not in ALLOWED_QUALITIES:
        return jsonify(error="Please select a supported quality."), 400
    task_id = uuid.uuid4().hex
    with LOCK:
        TASKS[task_id] = {"status": "processing", "created_at": time.time()}
    threading.Thread(target=run_download, args=(task_id, url, quality, is_platform), daemon=True).start()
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
    response.call_on_close(lambda: cleanup_task(task_id))
    return response


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)


@app.post("/api/preview")
def preview_link():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    youtube_hosts = {"youtube.com", "www.youtube.com", "m.youtube.com",
                     "music.youtube.com", "youtu.be", "www.youtu.be",
                     "youtube-nocookie.com", "www.youtube-nocookie.com"}
    if parsed.scheme not in ("http", "https") or host not in youtube_hosts:
        return jsonify(error="Preview supports public YouTube links only."), 400

    # Normalize common YouTube URL shapes without accepting browser session cookies.
    video_id = None
    if host.endswith("youtu.be"):
        video_id = parsed.path.strip("/").split("/")[0]
    elif parsed.path == "/watch":
        from urllib.parse import parse_qs
        video_id = (parse_qs(parsed.query).get("v") or [None])[0]
    else:
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
            video_id = parts[1]

    if not video_id or not __import__("re").fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return jsonify(error="Enter a valid YouTube video URL."), 400
    canonical_url = "https://www.youtube.com/watch?v=" + video_id
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": canonical_url, "format": "json"},
            headers={"User-Agent": "SCORPIO-Video-Downloader/1.0"},
            timeout=12,
        )
        if response.status_code == 200:
            info = response.json()
            return jsonify(
                platform="youtube",
                title=info.get("title", "YouTube video"),
                author=info.get("author_name", "YouTube creator"),
                thumbnail=info.get("thumbnail_url", ""),
                url=canonical_url,
                metadata_source="oembed",
            )

        # Public-page fallback: inspect only non-sensitive player metadata.
        # No browser cookies are accepted, stored, or forwarded, and no stream
        # URLs or signature data are extracted or returned.
        page = requests.get(
            canonical_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; SCORPIOPreview/1.0)"},
            timeout=12,
        )
        if page.status_code != 200:
            return jsonify(error="YouTube could not provide public preview details for this link."), 400

        match = re.search(
            r"ytInitialPlayerResponse\\s*=\\s*(\\{.*?\\})\\s*;",
            page.text,
            re.DOTALL,
        )
        if not match:
            return jsonify(error="YouTube did not expose public player metadata for this video."), 400

        try:
            player = json.loads(match.group(1))
        except ValueError:
            return jsonify(error="YouTube returned unreadable public player metadata."), 502

        details = player.get("videoDetails") or {}
        thumbs = ((details.get("thumbnail") or {}).get("thumbnails") or [])
        thumbnail = thumbs[-1].get("url", "") if thumbs else ""
        if not details.get("title"):
            status = (player.get("playabilityStatus") or {}).get("status", "")
            if status in {"LOGIN_REQUIRED", "UNPLAYABLE", "AGE_CHECK_REQUIRED"}:
                return jsonify(error="This video is not available for public preview. Sign-in or age restrictions may apply."), 400
            return jsonify(error="Public video details were not available."), 400

        return jsonify(
            platform="youtube",
            title=details.get("title", "YouTube video"),
            author=details.get("author", "YouTube creator"),
            thumbnail=thumbnail,
            url=canonical_url,
            metadata_source="public_player_response",
            is_live=bool(details.get("isLiveContent", False)),
        )
    except requests.RequestException:
        return jsonify(error="Could not reach YouTube to load preview details. Please try again."), 502
    except ValueError:
        return jsonify(error="YouTube returned an invalid preview response."), 502
