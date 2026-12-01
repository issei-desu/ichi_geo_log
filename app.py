import base64
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests
from flask import Flask, jsonify, request

from db import get_latest_location, get_location_history, get_stats, init_db, save_location

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def load_env_file(env_path: Optional[str] = None) -> None:
    path = env_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


load_env_file()

app = Flask(__name__)

LINE_REPLY_ENDPOINT = "https://api.line.me/v2/bot/message/reply"


def get_config() -> Dict[str, Any]:
    allowed_raw = os.environ.get("ALLOWED_LINE_USER_IDS", "").strip()
    allowed_ids = [uid.strip() for uid in allowed_raw.split(",") if uid.strip()]
    return {
        "location_api_token": os.environ.get("LOCATION_API_TOKEN", "").strip(),
        "line_channel_secret": os.environ.get("LINE_CHANNEL_SECRET", "").strip(),
        "line_channel_access_token": os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip(),
        "allowed_line_user_ids": allowed_ids,
    }


def verify_api_token(req) -> bool:
    expected = get_config()["location_api_token"]
    if not expected:
        # トークン未設定時は警告を出した上で許可しない（安全のため）
        logger.warning("LOCATION_API_TOKEN is not configured.")
        return False

    # 1. Query param: ?token=...
    query_token = req.args.get("token", "")
    if query_token and hmac.compare_digest(query_token, expected):
        return True

    # 2. X-API-Token header
    header_token = req.headers.get("X-API-Token", "")
    if header_token and hmac.compare_digest(header_token, expected):
        return True

    # 3. Authorization header (Bearer or Basic for OwnTracks)
    auth_header = req.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[len("Bearer ") :].strip()
        if hmac.compare_digest(token, expected):
            return True
    elif auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[len("Basic ") :].strip()).decode("utf-8")
            if ":" in decoded:
                _, password = decoded.split(":", 1)
                if hmac.compare_digest(password, expected):
                    return True
        except Exception:
            pass

    return False


def verify_line_signature(body_bytes: bytes, signature: str) -> bool:
    secret = get_config()["line_channel_secret"]
    if not secret or not signature:
        return False
    mac = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).digest()
    expected_sig = base64.b64encode(mac).decode("utf-8")
    return hmac.compare_digest(signature, expected_sig)


def format_google_maps_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"


def format_datetime_readable(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return iso_str


def build_command_messages(text: str, user_id: str) -> List[Dict[str, Any]]:
    parts = text.strip().split()
    cmd = parts[0].lower() if parts else ""
    arg = parts[1] if len(parts) > 1 else None

    if cmd in ("現在地", "どこ", "now", "location", "loc"):
        latest = get_latest_location(device_id=arg)
        if not latest:
            msg = "まだ位置情報が記録されていません。"
            if arg:
                msg = f"デバイス「{arg}」の位置情報はまだ記録されていません。"
            return [{"type": "text", "text": msg}]

        lat = latest["latitude"]
        lon = latest["longitude"]
        recorded = format_datetime_readable(latest["recorded_at"])
        maps_url = format_google_maps_url(lat, lon)

        details = [
            f"📍 現在地情報 ({latest['device_id']})",
            f"日時: {recorded}",
            f"座標: {lat:.6f}, {lon:.6f}",
        ]
        if latest.get("accuracy") is not None:
            details.append(f"精度: ±{latest['accuracy']:.0f}m")
        if latest.get("battery") is not None:
            details.append(f"バッテリー: {latest['battery']}%")
        details.append(f"\n🗺 Googleマップ:\n{maps_url}")

        return [
            {
                "type": "location",
                "title": f"現在地 ({latest['device_id']})",
                "address": f"記録日時: {recorded}",
                "latitude": lat,
                "longitude": lon,
            },
            {
                "type": "text",
                "text": "\n".join(details),
            },
        ]

    if cmd in ("履歴", "history", "hist", "log"):
        limit = 5
        device_id = None
        if arg:
            if arg.isdigit():
                limit = int(arg)
            else:
                device_id = arg
                if len(parts) > 2 and parts[2].isdigit():
                    limit = int(parts[2])

        records = get_location_history(limit=limit, device_id=device_id)
        if not records:
            return [{"type": "text", "text": "履歴データがありません。"}]

        lines = [f"🕓 直近の位置情報履歴 ({len(records)}件)"]
        for idx, rec in enumerate(records, start=1):
            t_str = format_datetime_readable(rec["recorded_at"])
            url = format_google_maps_url(rec["latitude"], rec["longitude"])
            batt_str = f" 🔋{rec['battery']}%" if rec.get("battery") is not None else ""
            lines.append(f"\n[{idx}] {t_str} ({rec['device_id']}){batt_str}\n{url}")

        return [{"type": "text", "text": "\n".join(lines)}]

    if cmd in ("ステータス", "統計", "status", "stats"):
        stats = get_stats()
        lines = [
            "📊 サーバー統計情報",
            f"総記録件数: {stats['total_records']}件",
        ]
        if stats["devices"]:
            lines.append("\n📱 登録デバイス一覧:")
            for dev in stats["devices"]:
                last_seen = format_datetime_readable(dev["last_seen"])
                lines.append(f"・{dev['device_id']}: {dev['count']}件 (最終: {last_seen})")
        else:
            lines.append("登録されたデバイスはまだありません。")
        return [{"type": "text", "text": "\n".join(lines)}]

    if cmd in ("id", "userid", "ユーザーid"):
        return [{"type": "text", "text": f"あなたのLINE User ID:\n{user_id}"}]

    help_text = (
        "📖 位置情報管理Bot 使い方\n\n"
        "・「現在地」または「どこ」\n"
        "  最新の位置情報とGoogleマップを表示します\n"
        "・「履歴」または「履歴 10」\n"
        "  直近の位置情報履歴を表示します（最大20件）\n"
        "・「ステータス」\n"
        "  記録件数やデバイスの最終通信日時を表示します\n"
        "・「ID」\n"
        "  あなたのLINE User IDを表示します\n"
        "・LINEの位置情報メッセージを送信\n"
        "  手動で現在地を記録することもできます"
    )
    return [{"type": "text", "text": help_text}]


def send_line_reply(reply_token: str, messages: List[Dict[str, Any]]) -> Tuple[bool, str]:
    access_token = get_config()["line_channel_access_token"]
    if not access_token:
        logger.warning("LINE_CHANNEL_ACCESS_TOKEN is not set; skipping reply API call.")
        return False, "LINE_CHANNEL_ACCESS_TOKEN not set"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {access_token}",
    }
    payload = {
        "replyToken": reply_token,
        "messages": messages[:5],
    }
    try:
        resp = requests.post(LINE_REPLY_ENDPOINT, headers=headers, json=payload, timeout=10)
        if resp.status_code >= 400:
            logger.error("LINE reply error (%s): %s", resp.status_code, resp.text)
            return False, resp.text
        return True, "ok"
    except Exception as e:
        logger.exception("Failed to call LINE Reply API: %s", e)
        return False, str(e)


@app.route("/health", methods=["GET"])
def health_check():
    return jsonify({"status": "ok"}), 200


@app.route("/api/location", methods=["POST"])
def receive_location():
    if not verify_api_token(request):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body"}), 400

    # OwnTracksの非位置情報パケット（status, waypoint, lwt等）はそのまま200で空配列を返す
    msg_type = data.get("_type")
    if msg_type and msg_type != "location":
        return jsonify([]), 200

    lat = data.get("lat") if data.get("lat") is not None else data.get("latitude")
    lon = (
        data.get("lon")
        if data.get("lon") is not None
        else (data.get("lng") if data.get("lng") is not None else data.get("longitude"))
    )

    if lat is None or lon is None:
        return jsonify({"error": "Missing latitude (lat) or longitude (lon)"}), 400

    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return jsonify({"error": "Latitude and longitude must be numbers"}), 400

    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return jsonify({"error": "Latitude or longitude out of valid range"}), 400

    device_id = (
        data.get("device_id")
        or data.get("device")
        or request.headers.get("X-Limit-D")
        or data.get("tid")
        or "smartphone"
    )
    accuracy = data.get("acc") if data.get("acc") is not None else data.get("accuracy")
    altitude = data.get("alt") if data.get("alt") is not None else data.get("altitude")
    battery = data.get("batt") if data.get("batt") is not None else data.get("battery")
    timestamp = data.get("tst") if data.get("tst") is not None else data.get("timestamp")
    source = "owntracks" if msg_type == "location" else str(data.get("source", "api"))

    record_id = save_location(
        latitude=lat_f,
        longitude=lon_f,
        device_id=str(device_id),
        accuracy=float(accuracy) if accuracy is not None else None,
        altitude=float(altitude) if altitude is not None else None,
        battery=int(battery) if battery is not None else None,
        source=source,
        timestamp=int(timestamp) if timestamp is not None else None,
    )
    logger.info("Saved location id=%s device=%s lat=%s lon=%s", record_id, device_id, lat_f, lon_f)

    # OwnTracksはHTTPレスポンスとして配列 [] を期待するため互換レスポンスを返す
    if msg_type == "location":
        return jsonify([]), 200

    return jsonify({"status": "saved", "id": record_id}), 200


@app.route("/webhook/line", methods=["POST"])
def line_webhook():
    signature = request.headers.get("X-Line-Signature", "")
    body_bytes = request.get_data()

    if not verify_line_signature(body_bytes, signature):
        logger.warning("Invalid LINE signature")
        return jsonify({"error": "Invalid signature"}), 400

    payload = request.get_json(silent=True) or {}
    events = payload.get("events", [])
    allowed_ids = get_config()["allowed_line_user_ids"]

    for event in events:
        if event.get("type") != "message":
            continue

        reply_token = event.get("replyToken")
        source = event.get("source", {})
        user_id = source.get("userId", "unknown")
        message = event.get("message", {})
        msg_type = message.get("type")

        logger.info("LINE message from userId=%s type=%s", user_id, msg_type)

        # ALLOWED_LINE_USER_IDSが設定されている場合、許可ユーザー以外はブロック
        # （ただし自分のID確認用に「ID」と送られた場合のみログに残す）
        if allowed_ids and user_id not in allowed_ids:
            logger.warning("Blocked unauthorized LINE userId=%s", user_id)
            if reply_token:
                send_line_reply(
                    reply_token,
                    [{"type": "text", "text": f"アクセス権限がありません。\n(User ID: {user_id})"}],
                )
            continue

        if msg_type == "text" and reply_token:
            text = message.get("text", "")
            reply_messages = build_command_messages(text, user_id)
            send_line_reply(reply_token, reply_messages)

        elif msg_type == "location" and reply_token:
            lat = message.get("latitude")
            lon = message.get("longitude")
            if lat is not None and lon is not None:
                rec_id = save_location(
                    latitude=float(lat),
                    longitude=float(lon),
                    device_id="line-manual",
                    source="line",
                )
                maps_url = format_google_maps_url(float(lat), float(lon))
                send_line_reply(
                    reply_token,
                    [
                        {
                            "type": "text",
                            "text": f"✅ 現在地を手動記録しました (ID: {rec_id})\n{maps_url}",
                        }
                    ],
                )

    return jsonify({"status": "ok"}), 200


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="0.0.0.0", port=port)
