import os
import sys
import yt_dlp


def download_instagram_story(url, cookie_file="cookies.txt"):
    """
    Instagram Story ko download karne ke liye function.
    Ye function cookies ka use karega taaki 'Sign-in required' error na aaye.
    """
    if not os.path.exists(cookie_file):
        print(f"[ERROR] Cookie file '{cookie_file}' nahi mili.")
        print("Kripya pehle cookies export karke is file ko banayein.")
        return False

    ydl_opts = {
        "cookiefile": cookie_file,
        "format": "best",
        "outtmpl": "%(title)s_%(id)s.%(ext)s",
        "quiet": True,
        "no_warnings": True,
        "overwrites": False,
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/91.0.4472.124 Safari/537.36"
        ),
        "retries": 3,
        "fragment_retries": 10,
    }

    try:
        print("[INFO] Instagram story download shuru...")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info_dict = ydl.extract_info(url, download=True)

            if info_dict and "title" in info_dict and "id" in info_dict:
                ext = info_dict.get("ext", "mp4")
                filename = f"{info_dict['title']}_{info_dict['id']}.{ext}"
                print(f"[SUCCESS] Download complete: {filename}")
                return True

            print("[ERROR] Video details extract nahi ho paaye.")
            return False

    except Exception as e:
        print(f"[ERROR] Kuch galat hua: {str(e)}")
        return False


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python instagram_downloader.py <URL>")
    else:
        target_url = sys.argv[1]
        download_instagram_story(target_url)
