# SCORPIO VIDEO DOWNLOADER

A mobile-friendly Flask + yt-dlp starter project. Use it only for videos you own or are authorized to download, and follow each platform's terms and copyright rules.

## Device-local downloads

The server temporarily processes the requested media, then sends it to the browser as an attachment. The browser saves the file on the visitor's device:

- Android/iPhone: normally the browser's Downloads folder (or the location selected in browser settings).
- PC/laptop: normally the browser's Downloads folder, or the folder chosen in its Save dialog/settings.

The website cannot force a browser to show a Save As dialog or choose a particular folder; that is controlled by the user's browser and device settings. After the response closes, the server deletes its temporary copy. Abandoned completed/error jobs are also cleaned after two hours, and old orphaned folders are cleaned on the next new request.

## Run locally

```bash
python -m venv .venv
# Activate the environment, then:
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`. FFmpeg must be installed and available on PATH for merging formats and MP3 conversion.

## Deploy

Use a Python hosting service that supports FFmpeg and sufficient temporary disk space. `render.yaml` is only a starter deployment configuration. This starter uses in-memory tasks and local temporary files; it is suitable for a small single-process test, not a production multi-worker service. For public deployment add a durable queue, per-IP rate limits, authentication/abuse controls, robust SSRF/network egress protections, monitoring, and platform-compliant handling. Keep yt-dlp and FFmpeg updated.

Only supported platform domains are accepted by the URL form. Platform availability and extraction behavior can change over time.
