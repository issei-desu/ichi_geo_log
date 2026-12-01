#!/usr/bin/env python3
"""
SQLite (geo_log.db) の位置情報データを AES-256-GCM で暗号化して
docs/data.enc.json に書き出し、GitHub (origin main) へ自動 push するバッチスクリプト。
"""

import argparse
import base64
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from db import JST, get_locations_for_export, get_stats, init_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTPUT_PATH = os.path.join(BASE_DIR, "docs", "data.enc.json")
DEFAULT_STATE_PATH = os.path.join(BASE_DIR, ".last_publish_state.json")
PBKDF2_ITERATIONS = 210000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def load_env_file(env_path: Optional[str] = None) -> None:
    path = env_path or os.path.join(BASE_DIR, ".env")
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


def derive_aes_key(passphrase: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_payload(
    payload: Dict[str, Any],
    passphrase: str,
    iterations: int = PBKDF2_ITERATIONS,
    updated_at: Optional[str] = None,
) -> Dict[str, Any]:
    if not passphrase:
        raise ValueError("WEB_VIEW_TOKEN (passphrase) must not be empty.")

    salt = os.urandom(16)
    iv = os.urandom(12)
    key = derive_aes_key(passphrase, salt, iterations=iterations)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)

    return {
        "version": 1,
        "kdf": "PBKDF2-HMAC-SHA256",
        "iterations": iterations,
        "cipher": "AES-256-GCM",
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "updated_at": updated_at or datetime.now(JST).isoformat(timespec="seconds"),
    }


def decrypt_payload(envelope: Dict[str, Any], passphrase: str) -> Dict[str, Any]:
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ciphertext"])
    iterations = int(envelope.get("iterations", PBKDF2_ITERATIONS))
    key = derive_aes_key(passphrase, salt, iterations=iterations)
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
    return json.loads(plaintext.decode("utf-8"))


def build_export_payload(
    days: Optional[int] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    init_db(db_path=db_path)
    stats = get_stats(db_path=db_path)
    locations = get_locations_for_export(days=days, db_path=db_path)
    now_jst = datetime.now(JST).isoformat(timespec="seconds")

    return {
        "generated_at": now_jst,
        "stats": {
            "total_records": stats["total_records"],
            "devices": stats["devices"],
        },
        "locations": locations,
    }


def load_last_state(state_path: str = DEFAULT_STATE_PATH) -> Optional[Dict[str, Any]]:
    if not os.path.exists(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_last_state(state: Dict[str, Any], state_path: str = DEFAULT_STATE_PATH) -> None:
    tmp_path = f"{state_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, state_path)


def write_encrypted_file(
    passphrase: str,
    output_path: str = DEFAULT_OUTPUT_PATH,
    days: Optional[int] = None,
    db_path: Optional[str] = None,
    skip_if_unchanged: bool = False,
    state_path: str = DEFAULT_STATE_PATH,
) -> Dict[str, Any]:
    payload = build_export_payload(days=days, db_path=db_path)
    locations = payload["locations"]
    current_state = {
        "total_records": payload["stats"]["total_records"],
        "latest_id": locations[0]["id"] if locations else None,
        "latest_recorded_at": locations[0]["recorded_at"] if locations else None,
    }

    if skip_if_unchanged and os.path.exists(output_path):
        prev = load_last_state(state_path)
        if prev == current_state:
            logger.info("No new location records since last publish; skipping.")
            return {"skipped": True, "state": current_state, "output_path": output_path}

    envelope = encrypt_payload(
        payload=payload,
        passphrase=passphrase,
        updated_at=payload["generated_at"],
    )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    tmp_path = f"{output_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(envelope, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, output_path)

    save_last_state(current_state, state_path=state_path)
    logger.info(
        "Wrote encrypted data to %s (records=%s)",
        output_path,
        len(locations),
    )
    return {
        "skipped": False,
        "state": current_state,
        "output_path": output_path,
        "updated_at": envelope["updated_at"],
    }


def git_publish_docs(repo_dir: str = BASE_DIR, branch: str = "main") -> bool:
    def run_git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        cmd = ["git", "-C", repo_dir, *args]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if check and result.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed (code {result.returncode}): {result.stderr.strip()}"
            )
        return result

    # 公開対象ファイルのみを明示的にステージ（.env や geo_log.db は絶対に巻き込まない）
    files_to_stage = [
        p
        for p in ("docs/data.enc.json", "docs/index.html", "docs/.nojekyll")
        if os.path.exists(os.path.join(repo_dir, p))
    ]
    if not files_to_stage:
        raise RuntimeError("No docs files found to publish.")

    run_git("add", "--", *files_to_stage)

    diff_check = run_git("diff", "--cached", "--quiet", check=False)
    if diff_check.returncode == 0:
        logger.info("No staged changes in docs/; nothing to commit.")
        return False

    now_label = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    run_git("commit", "-m", f"chore: daily geo log update ({now_label})")
    run_git("push", "origin", branch)
    logger.info("Pushed docs update to origin/%s.", branch)
    return True


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Encrypt geo_log.db locations and publish to GitHub Pages (docs/)."
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="暗号化JSONを生成するだけで git commit/push は行わない",
    )
    parser.add_argument(
        "--skip-if-unchanged",
        action="store_true",
        help="前回公開時からレコード数・最新IDが変わっていない場合は更新をスキップ",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="公開対象とする直近の日数（未指定時は環境変数 GITHUB_PUBLISH_DAYS または全期間）",
    )
    parser.add_argument(
        "--db",
        type=str,
        default=None,
        help="SQLite DB ファイルパス",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=DEFAULT_OUTPUT_PATH,
        help="出力する暗号化JSONファイルパス",
    )
    parser.add_argument(
        "--branch",
        type=str,
        default="main",
        help="push 先ブランチ名（デフォルト: main）",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    load_env_file()
    args = parse_args(argv)

    token = os.environ.get("WEB_VIEW_TOKEN", "").strip()
    if not token or "change-me" in token:
        logger.error("WEB_VIEW_TOKEN is not configured in .env or environment.")
        return 1

    days = args.days
    if days is None:
        env_days = os.environ.get("GITHUB_PUBLISH_DAYS", "").strip()
        if env_days.isdigit() and int(env_days) > 0:
            days = int(env_days)

    res = write_encrypted_file(
        passphrase=token,
        output_path=args.output,
        days=days,
        db_path=args.db,
        skip_if_unchanged=args.skip_if_unchanged,
    )

    if res["skipped"]:
        return 0

    if not args.no_push:
        git_publish_docs(repo_dir=BASE_DIR, branch=args.branch)

    return 0


if __name__ == "__main__":
    sys.exit(main())
