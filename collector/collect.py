"""
DonDive — Wellington Harbour Webcam & Forecast Collector

Archives a snapshot of:
  • 6 GW Beacon Hill webcam images
  • Tora–Martinborough weather image
  • SwellMap forecast page screenshot (requires Playwright)

All files are stored in Cloudflare R2 under the key pattern (UTC):
  YYYY/MM-DD/HH-MM_beacon{1-6}.jpg
  YYYY/MM-DD/HH-MM_tora.jpg
  YYYY/MM-DD/HH-MM_swellmap.jpg

Required environment variables for R2:
  R2_ACCOUNT_ID        — Cloudflare account ID
  R2_ACCESS_KEY_ID     — R2 API token (Access Key ID)
  R2_SECRET_ACCESS_KEY — R2 API token (Secret Access Key)
  R2_BUCKET            — R2 bucket name, e.g. "dondive-webcams"

Optional:
  DATA_DIR             — local fallback path when R2 is not configured
"""

import argparse
import asyncio
import io
import logging
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

import boto3
from botocore.config import Config

# ── Configuration ──────────────────────────────────────────────────────────

GW_BASE      = "https://www.gw.govt.nz/assets/_webcam-captures-60"
TORA_URL     = "https://mynetwork.co.nz/Sites/Tora-martinborough.jpg"
SWELLMAP_URL = (
    "https://www.swellmap.com/boat-forecasts/new-zealand/on-demand"
    "?lon=174.854&lat=-41.347&dataset=ECMWF"
)

NUM_CAMS  = 6
STEP      = 900   # GW publishes every 15 minutes
OFFSET    = 8     # timestamps are +8 s from 900-s boundaries
MAX_DELTA = 5     # probe up to 5 windows back before giving up

DATA_DIR  = os.environ.get("DATA_DIR", "./data")

R2_ENV_VARS = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
log = logging.getLogger("collector")


# ── R2 client ──────────────────────────────────────────────────────────────

def missing_r2_env_vars() -> list[str]:
    return [name for name in R2_ENV_VARS if not os.environ.get(name)]


def make_r2_client():
    account_id = os.environ.get("R2_ACCOUNT_ID")
    access_key = os.environ.get("R2_ACCESS_KEY_ID")
    secret_key = os.environ.get("R2_SECRET_ACCESS_KEY")
    if not all([account_id, access_key, secret_key]):
        return None
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(signature_version="s3v4"),
        region_name="auto",
    )


# ── Helpers ────────────────────────────────────────────────────────────────

def cam_url(ts: int, n: int) -> str:
    return f"{GW_BASE}/{ts}/beacon{n}_c1-{ts}.jpg"


def current_gw_timestamp() -> int | None:
    base = int(time.time())
    candidate = math.floor((base - OFFSET) / STEP) * STEP + OFFSET
    for i in range(MAX_DELTA + 1):
        ts = candidate - i * STEP
        req = urllib.request.Request(
            cam_url(ts, 1), headers={"User-Agent": "DonDive-Collector/1.0"}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                if r.status == 200:
                    return ts
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
            pass
    return None


def fetch_url(url: str, label: str = "resource") -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "DonDive-Collector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()
    except Exception as exc:
        log.warning("Failed to fetch %s: %s", label, exc)
        return None


def save(r2_client, bucket: str | None, key: str, data: bytes) -> bool:
    if r2_client and bucket:
        try:
            r2_client.put_object(
                Bucket=bucket, Key=key,
                Body=io.BytesIO(data), ContentType="image/jpeg",
            )
            return True
        except Exception as exc:
            log.error("R2 upload failed for %s: %s", key, exc)
            return False
    else:
        path = os.path.join(DATA_DIR, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, "wb") as f:
                f.write(data)
            return True
        except OSError as exc:
            log.error("Local save failed for %s: %s", key, exc)
            return False


# ── SwellMap screenshot (Playwright) ──────────────────────────────────────

async def screenshot_swellmap() -> bytes | None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        log.warning("playwright not installed — skipping SwellMap screenshot")
        return None
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            page = await browser.new_page(viewport={"width": 1440, "height": 900})
            await page.goto(SWELLMAP_URL, wait_until="networkidle", timeout=30_000)
            await page.wait_for_timeout(4_000)  # extra wait for charts to render
            data = await page.screenshot(type="jpeg", quality=82)
            await browser.close()
            return data
    except Exception as exc:
        log.warning("SwellMap screenshot failed: %s", exc)
        return None


# ── Collection run ─────────────────────────────────────────────────────────

def collect_once(r2_client, bucket: str | None) -> bool:
    ts = current_gw_timestamp()
    if ts is None:
        log.error("Could not find a live GW timestamp — aborting run")
        return False

    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    day       = f"{dt:%Y/%m-%d}"
    time_slot = f"{dt:%H-%M}"
    log.info("Collecting  ts=%d  %s/%s", ts, day, time_slot)

    saved = 0
    save_errors = 0

    def store(label: str, key: str, data: bytes | None):
        nonlocal saved, save_errors
        if data is None:
            return
        if save(r2_client, bucket, key, data):
            saved += 1
            log.info("  %s  %d KB", label, len(data) // 1024)
        else:
            save_errors += 1

    # GW Beacon cameras
    for n in range(1, NUM_CAMS + 1):
        data = fetch_url(cam_url(ts, n), f"beacon{n}")
        store(f"beacon{n}", f"{day}/{time_slot}_beacon{n}.jpg", data)

    # Tora–Martinborough image
    tora = fetch_url(f"{TORA_URL}?_t={ts}", "tora")
    store("tora", f"{day}/{time_slot}_tora.jpg", tora)

    # SwellMap screenshot
    swellmap = asyncio.run(screenshot_swellmap())
    store("swellmap", f"{day}/{time_slot}_swellmap.jpg", swellmap)

    log.info("Run complete for %s/%s — %d saved, %d save errors", day, time_slot, saved, save_errors)
    return saved > 0 and save_errors == 0


# ── Scheduler ──────────────────────────────────────────────────────────────

def seconds_until_next_window() -> float:
    now = time.time()
    next_ts = (math.floor((now - OFFSET) / STEP) + 1) * STEP + OFFSET
    return max(next_ts - now + 5, 10)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DonDive webcam and forecast collector")
    parser.add_argument(
        "--require-r2",
        action="store_true",
        help="Exit with an error if R2 environment variables are not configured",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Run continuously on every 15-minute window instead of a single collection",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    r2_client = make_r2_client()
    bucket    = os.environ.get("R2_BUCKET")

    if r2_client and bucket:
        log.info("Storage: Cloudflare R2 bucket '%s'", bucket)
    elif args.require_r2:
        missing = ", ".join(missing_r2_env_vars())
        log.error("Missing required R2 environment variables: %s", missing)
        sys.exit(1)
    else:
        log.info("Storage: local directory '%s'  (set R2_* env vars to use R2)", DATA_DIR)

    if args.loop:
        while True:
            collect_once(r2_client, bucket)
            wait = seconds_until_next_window()
            log.info("Next run in %.0f s", wait)
            time.sleep(wait)
    else:
        ok = collect_once(r2_client, bucket)
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
