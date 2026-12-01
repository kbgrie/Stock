import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from flask import Flask, jsonify

app = Flask(__name__)

TARGET_URL = os.getenv("TARGET_URL", "https://shopcloneroblox.store/").strip()
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").strip()
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "120"))  # giây
STATE_FILE = os.getenv("STATE_FILE", "state_snapshot.json")
CUSTOM_TITLE = os.getenv("EMBED_TITLE", "🚀 CẬP NHẬT KHO ACC MỚI").strip()
EMBED_COLOR = int(os.getenv("EMBED_COLOR", "0x00F5D4"), 16)  # cyan neon mặc định

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}

status_info = {
    "running": True,
    "target_url": TARGET_URL,
    "interval_seconds": CHECK_INTERVAL,
    "last_check": None,
    "last_status": "Starting...",
    "last_hash": None,
    "alerts_sent": 0,
    "last_error": None,
}


def load_previous_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return None


def save_state(data: dict):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[WARN] Cannot save state file: {e}")


def extract_page_snapshot(html: str) -> dict:
    """
    Trích xuất các khối nội dung/sản phẩm/số lượng có ý nghĩa từ HTML
    để phát hiện khi admin up thêm acc hoặc đổi tồn kho.
    """
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    title = soup.title.string.strip() if soup.title and soup.title.string else "Shop Clone Roblox"

    # Gom các dòng text sạch, bỏ dòng trống lặp
    lines = []
    seen = set()
    for line in soup.get_text("\n", strip=True).splitlines():
        cleaned = " ".join(line.split())
        if len(cleaned) >= 2 and cleaned not in seen:
            seen.add(cleaned)
            lines.append(cleaned)

    # Tìm các link sản phẩm / danh mục nếu có
    links = []
    for a in soup.find_all("a", href=True):
        txt = " ".join(a.get_text(" ", strip=True).split())
        href = a["href"].strip()
        if txt and len(txt) <= 80:
            item = f"{txt} -> {href}"
            if item not in links:
                links.append(item)

    payload = {
        "title": title,
        "lines": lines[:250],
        "links": links[:80],
    }
    raw_str = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(raw_str.encode("utf-8")).hexdigest()

    return {
        "hash": digest,
        "title": title,
        "lines": payload["lines"],
        "links": payload["links"],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def build_diff_summary(old_snap: dict, new_snap: dict) -> list[str]:
    old_set = set(old_snap.get("lines", []))
    new_lines = new_snap.get("lines", [])
    added = [x for x in new_lines if x not in old_set]
    return added[:8]


def send_discord_embed(new_snap: dict, added_lines: list[str], is_first_run: bool = False):
    if not WEBHOOK_URL:
        print("[WARN] WEBHOOK_URL is not set.")
        return

    now_iso = datetime.now(timezone.utc).isoformat()

    if is_first_run:
        desc = (
            f"Hệ thống đã khởi động và lưu snapshot ban đầu cho **{new_snap['title']}**.\n"
            f"Từ giờ mình sẽ báo ngay khi có thay đổi / cập nhật mới trên web."
        )
        fields = [
            {"name": "🌐 Mục tiêu", "value": f"[Mở trang web]({TARGET_URL})", "inline": True},
            {"name": "⏱️ Chu kỳ quét", "value": f"`{CHECK_INTERVAL}s`", "inline": True},
            {"name": "📦 Dòng dữ liệu ghi nhận", "value": f"`{len(new_snap['lines'])}` mục", "inline": True},
        ]
    else:
        if added_lines:
            preview = "\n".join(f"• {item[:110]}" for item in added_lines[:6])
        else:
            preview = "Phát hiện nội dung/số lượng trên trang vừa thay đổi (có thể do cập nhật kho hoặc giá)."

        desc = (
            f"Phát hiện biến động mới trên **{new_snap['title']}**!\n"
            f"Truy cập ngay: **[Xem kho acc]({TARGET_URL})**"
        )
        fields = [
            {"name": "🆕 Nội dung / Dữ liệu mới phát hiện", "value": f"```text\n{preview[:980]}\n```", "inline": False},
            {"name": "🔍 Mã Snapshot", "value": f"`{new_snap['hash'][:12]}`", "inline": True},
            {"name": "⚡ Trạng thái", "value": "`Có cập nhật mới`", "inline": True},
        ]

    embed_payload = {
        "username": "Clone Stock Watcher",
        "embeds": [
            {
                "title": CUSTOM_TITLE if not is_first_run else "🟢 KÍCH HOẠT THEO DÕI KHO ACC",
                "description": desc,
                "url": TARGET_URL,
                "color": EMBED_COLOR if not is_first_run else 0x7B2CBF,
                "fields": fields,
                "footer": {
                    "text": "Render Stock Monitor • Tự động theo dõi",
                },
                "timestamp": now_iso,
            }
        ],
    }

    resp = requests.post(WEBHOOK_URL, json=embed_payload, timeout=15)
    resp.raise_for_status()
    status_info["alerts_sent"] += 1


def monitor_loop():
    prev_state = load_previous_state()
    if prev_state:
        status_info["last_hash"] = prev_state.get("hash")

    while True:
        try:
            status_info["last_check"] = datetime.now(timezone.utc).isoformat()
            res = requests.get(TARGET_URL, headers=HEADERS, timeout=20)
            res.raise_for_status()

            current_snap = extract_page_snapshot(res.text)
            current_hash = current_snap["hash"]

            if prev_state is None:
                save_state(current_snap)
                prev_state = current_snap
                status_info["last_hash"] = current_hash
                status_info["last_status"] = "Baseline snapshot saved"
                status_info["last_error"] = None
                try:
                    send_discord_embed(current_snap, [], is_first_run=True)
                except Exception as w_err:
                    print(f"[WARN] Startup webhook failed: {w_err}")

            elif current_hash != prev_state.get("hash"):
                added = build_diff_summary(prev_state, current_snap)
                save_state(current_snap)
                send_discord_embed(current_snap, added, is_first_run=False)
                prev_state = current_snap
                status_info["last_hash"] = current_hash
                status_info["last_status"] = "Change detected & webhook sent"
                status_info["last_error"] = None

            else:
                status_info["last_status"] = "No changes"
                status_info["last_error"] = None

        except Exception as e:
            status_info["last_status"] = "Error checking target"
            status_info["last_error"] = str(e)
            print(f"[ERROR] {e}")

        time.sleep(max(15, CHECK_INTERVAL))


# Khởi chạy thread theo dõi ngay khi module được import (kể cả dưới gunicorn)
watcher_thread = threading.Thread(target=monitor_loop, daemon=True)
watcher_thread.start()


@app.route("/")
def index():
    return jsonify({
        "ok": True,
        "service": "Roblox Shop Stock Webhook Monitor",
        "status": status_info,
    })


@app.route("/health")
def health():
    return "OK", 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    app.run(host="0.0.0.0", port=port)
