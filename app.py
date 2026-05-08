from flask import Flask, request, render_template, jsonify, send_file, abort
import os
import tempfile
import requests
import re
from datetime import datetime
from pathlib import Path
import zipfile
import shutil
import yt_dlp
import instaloader

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key")

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", BASE_DIR / "downloads")).resolve()
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

MAX_BULK_URLS = int(os.environ.get("MAX_BULK_URLS", "5"))
MAX_PROFILE_POSTS = int(os.environ.get("MAX_PROFILE_POSTS", "5"))

class UniversalDownloader:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0 Safari/537.36"
        })

    def detect_platform(self, url: str) -> str:
        url = (url or "").lower()
        if "youtube.com" in url or "youtu.be" in url:
            return "youtube"
        if "instagram.com" in url:
            return "instagram"
        if "facebook.com" in url or "fb.watch" in url:
            return "facebook"
        if "twitter.com" in url or "x.com" in url:
            return "twitter"
        if "tiktok.com" in url:
            return "tiktok"
        if "reddit.com" in url:
            return "reddit"
        if "twitch.tv" in url:
            return "twitch"
        return "unknown"

    def _safe_folder(self, platform: str) -> Path:
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        folder = DOWNLOAD_DIR / f"{platform}_{timestamp}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _ydl_opts(self, outtmpl: str, extra=None):
        opts = {
            "outtmpl": outtmpl,
            # Prefer single-file progressive formats to reduce ffmpeg dependency problems on Railway.
            "format": "best[ext=mp4][height<=720]/best[height<=720]/best",
            "noplaylist": False,
            "ignoreerrors": True,
            "socket_timeout": 30,
            "retries": 2,
            "fragment_retries": 2,
            "quiet": True,
            "no_warnings": True,
            "restrictfilenames": True,
        }
        if extra:
            opts.update(extra)
        return opts

    def download_ytdlp(self, url: str, folder: Path, prefix: str):
        try:
            opts = self._ydl_opts(str(folder / f"{prefix}_%(uploader)s_%(title).80s.%(ext)s"))
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)

            if not info:
                return {"status": "error", "message": "No downloadable media found or platform blocked the request."}

            if isinstance(info, dict) and "entries" in info:
                entries = [e for e in info.get("entries", []) if e]
                return {
                    "status": "success",
                    "message": f"Downloaded playlist/items: {len(entries)}",
                    "type": "playlist",
                    "folder": folder.name,
                }

            return {
                "status": "success",
                "message": "Content downloaded successfully.",
                "title": info.get("title", "Unknown") if isinstance(info, dict) else "Unknown",
                "uploader": info.get("uploader", "Unknown") if isinstance(info, dict) else "Unknown",
                "type": "media",
                "folder": folder.name,
            }
        except Exception as e:
            return {"status": "error", "message": f"Download error: {e}"}

    def extract_instagram_shortcode(self, url: str):
        for pattern in [r"/p/([^/?#]+)", r"/reel/([^/?#]+)", r"/tv/([^/?#]+)"]:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None

    def extract_instagram_username(self, url: str):
        match = re.search(r"instagram\.com/([^/?#]+)", url)
        if match:
            username = match.group(1)
            if username not in {"p", "reel", "tv", "stories"}:
                return username
        return None

    def download_instagram(self, url: str, folder: Path):
        # First try yt-dlp. It often works better for public reels/posts than Instaloader on cloud hosts.
        ytdlp_result = self.download_ytdlp(url, folder, "Instagram")
        if ytdlp_result.get("status") == "success":
            return ytdlp_result

        try:
            loader = instaloader.Instaloader(
                dirname_pattern=str(folder),
                filename_pattern="{profile}_{mediaid}_{date_utc}",
                download_videos=True,
                download_video_thumbnails=False,
                download_geotags=False,
                download_comments=False,
                save_metadata=True,
                compress_json=False,
                quiet=True,
            )

            shortcode = self.extract_instagram_shortcode(url)
            if shortcode:
                post = instaloader.Post.from_shortcode(loader.context, shortcode)
                loader.download_post(post, target=post.owner_username)
                return {
                    "status": "success",
                    "message": "Instagram post/reel downloaded successfully.",
                    "username": post.owner_username,
                    "type": "instagram",
                    "folder": folder.name,
                }

            username = self.extract_instagram_username(url)
            if username:
                profile = instaloader.Profile.from_username(loader.context, username)
                count = 0
                for post in profile.get_posts():
                    if count >= MAX_PROFILE_POSTS:
                        break
                    loader.download_post(post, target=username)
                    count += 1
                return {
                    "status": "success",
                    "message": f"Downloaded {count} recent Instagram posts from {username}.",
                    "type": "instagram_profile",
                    "folder": folder.name,
                }

            return {"status": "error", "message": "Unsupported Instagram URL."}
        except Exception as e:
            return {"status": "error", "message": f"Instagram error: {e}. First yt-dlp attempt: {ytdlp_result.get('message')}"}

    def download_content(self, url: str):
        platform = self.detect_platform(url)
        folder = self._safe_folder(platform)

        if platform == "instagram":
            result = self.download_instagram(url, folder)
        else:
            result = self.download_ytdlp(url, folder, platform.capitalize())

        result["platform"] = platform
        result["folder"] = result.get("folder", folder.name)
        return result


downloader = UniversalDownloader()


def safe_download_path(name: str) -> Path:
    # Allow only items inside DOWNLOAD_DIR.
    requested = (DOWNLOAD_DIR / name).resolve()
    if DOWNLOAD_DIR not in requested.parents and requested != DOWNLOAD_DIR:
        abort(403)
    return requested


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/download", methods=["POST"])
def download():
    try:
        data = request.get_json(silent=True) or {}
        url = (data.get("url") or "").strip()
        if not url:
            return jsonify({"status": "error", "message": "URL is required."}), 400
        if not re.match(r"^https?://", url, re.I):
            return jsonify({"status": "error", "message": "URL must start with http:// or https://."}), 400
        return jsonify(downloader.download_content(url))
    except Exception as e:
        return jsonify({"status": "error", "message": f"Server error: {e}"}), 500


@app.route("/bulk-download", methods=["POST"])
def bulk_download():
    try:
        data = request.get_json(silent=True) or {}
        urls = [u.strip() for u in data.get("urls", []) if isinstance(u, str) and u.strip()]
        if not urls:
            return jsonify({"status": "error", "message": "URLs list is required."}), 400
        urls = urls[:MAX_BULK_URLS]
        results = []
        for url in urls:
            if not re.match(r"^https?://", url, re.I):
                results.append({"url": url, "status": "error", "message": "Invalid URL."})
                continue
            result = downloader.download_content(url)
            result["url"] = url
            results.append(result)
        return jsonify({"status": "success", "message": f"Processed {len(results)} URLs.", "results": results})
    except Exception as e:
        return jsonify({"status": "error", "message": f"Bulk download error: {e}"}), 500


@app.route("/downloads")
def list_downloads():
    try:
        items = []
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        for item in sorted(DOWNLOAD_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if item.is_file():
                items.append({"name": item.name, "type": "file", "size": item.stat().st_size})
            elif item.is_dir():
                files = [p for p in item.rglob("*") if p.is_file()]
                items.append({"name": item.name, "type": "folder", "file_count": len(files)})
        return jsonify({"items": items})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/download-file/<path:filename>")
def download_file(filename):
    file_path = safe_download_path(filename)
    if file_path.exists() and file_path.is_file():
        return send_file(file_path, as_attachment=True)
    return jsonify({"error": "File not found."}), 404


@app.route("/download-folder/<foldername>")
def download_folder(foldername):
    folder_path = safe_download_path(foldername)
    if not folder_path.exists() or not folder_path.is_dir():
        return jsonify({"error": "Folder not found."}), 404

    temp_zip = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    temp_zip.close()
    with zipfile.ZipFile(temp_zip.name, "w", zipfile.ZIP_DEFLATED) as zipf:
        for file_path in folder_path.rglob("*"):
            if file_path.is_file():
                zipf.write(file_path, file_path.relative_to(folder_path))
    return send_file(temp_zip.name, as_attachment=True, download_name=f"{folder_path.name}.zip")


@app.route("/clear-downloads", methods=["POST"])
def clear_downloads():
    try:
        if DOWNLOAD_DIR.exists():
            shutil.rmtree(DOWNLOAD_DIR)
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        return jsonify({"status": "success", "message": "Downloads cleared successfully."})
    except Exception as e:
        return jsonify({"status": "error", "message": f"Error clearing downloads: {e}"}), 500


@app.route("/supported-platforms")
def supported_platforms():
    return jsonify({
        "video_platforms": ["YouTube", "TikTok", "Twitter/X", "Facebook", "Instagram", "Reddit", "Twitch", "Vimeo", "Dailymotion"],
        "features": ["Auto-platform detection", "Bulk downloads", "Playlist support", "ZIP folder download", "Metadata where supported"],
        "limits": ["Cloud IPs can be blocked by platforms", "Railway filesystem is temporary unless a volume is attached"]
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
