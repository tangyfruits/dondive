"""
DonDive — Wellington Harbour Webcam Collector
Runs continuously, waking every 15 min to archive:
  • 6 GW Beacon Hill webcam images
  • Tora–Martinborough image
  • SwellMap page screenshot (requires Playwright)

All files are stored in Cloudflare R2 under the key pattern:
  YYYY/MM-DD/HH-MM/beacon{1-6}.jpg
  YYYY/MM-DD/HH-MM/tora.jpg
  YYYY/MM-DD/HH-MM/swellmap.jpg  (timestamps are UTC)

Required environment variables:
  R2_ACCOUNT_ID        — Cloudflare account ID
  R2_ACCESS_KEY_ID     — R2 API token (Access Key ID)
  R2_SECRET_ACCESS_KEY — R2 API token (Secret Access Key)
  R2_BUCKET            — R2 bucket name, e.g. "dondive-webcams"

Optional:
  DATA_DIR             — local fallback path when R2 is not configured
"""

import asyncio
import io
import logging
import math
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

try:
    from dotenv import load_dotenv
    from pathlib import Path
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
log = logging.getLogger("collector")


# ── R2 client ──────────────────────────────────────────────────────────────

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

def collect_once(r2_client, bucket: str | None):
    ts = current_gw_timestamp()
    if ts is None:
        log.warning("Could not find a live GW timestamp — skipping this run")
        return

    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    day  = f"{dt:%Y/%m-%d}"
    time_slot = f"{dt:%H-%M}"
    log.info("Collecting  ts=%d  %s/%s", ts, day, time_slot)

    # GW Beacon cameras
    for n in range(1, NUM_CAMS + 1):
        data = fetch_url(cam_url(ts, n), f"beacon{n}")
        if data and save(r2_client, bucket, f"{day}/{time_slot}_beacon{n}.jpg", data):
            log.info("  beacon%d  %d KB", n, len(data) // 1024)

    # Tora–Martinborough image
    tora = fetch_url(f"{TORA_URL}?_t={ts}", "tora")
    if tora and save(r2_client, bucket, f"{day}/{time_slot}_tora.jpg", tora):
        log.info("  tora  %d KB", len(tora) // 1024)

    # SwellMap screenshot
    swellmap = asyncio.run(screenshot_swellmap())
    if swellmap and save(r2_client, bucket, f"{day}/{time_slot}_swellmap.jpg", swellmap):
        log.info("  swellmap  %d KB", len(swellmap) // 1024)

    log.info("Run complete for %s/%s", day, time_slot)


# ── Scheduler ──────────────────────────────────────────────────────────────

def seconds_until_next_window() -> float:
    now = time.time()
    next_ts = (math.floor((now - OFFSET) / STEP) + 1) * STEP + OFFSET
    return max(next_ts - now + 5, 10)


def main():
    r2_client = make_r2_client()
    bucket    = os.environ.get("R2_BUCKET")

    if r2_client and bucket:
        log.info("Storage: Cloudflare R2 bucket '%s'", bucket)
    else:
        log.info("Storage: local directory '%s'  (set R2_* env vars to use R2)", DATA_DIR)

    while True:
        collect_once(r2_client, bucket)
        wait = seconds_until_next_window()
        log.info("Next run in %.0f s", wait)
        time.sleep(wait)


if __name__ == "__main__":
    main()


import io
import logging
import math
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import boto3
from botocore.config import Config

# ── Configuration ──────────────────────────────────────────────────────────

GW_BASE   = "https://www.gw.govt.nz/assets/_webcam-captures-60"
NUM_CAMS  = 6
STEP      = 900   # GW publishes every 15 minutes
OFFSET    = 8     # timestamps are +8 s from 900-s boundaries
MAX_DELTA = 5     # probe up to 5 windows back before giving up

DATA_DIR  = os.environ.get("DATA_DIR", "./data")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
log = logging.getLogger("collector")


# ── R2 client ──────────────────────────────────────────────────────────────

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
    """Return the most recent valid GW timestamp, or None if all probes fail."""
    base = int(time.time())
    candidate = math.floor((base - OFFSET) / STEP) * STEP + OFFSET
    for i in range(MAX_DELTA + 1):
        ts = candidate - i * STEP
        url = cam_url(ts, 1)
        req = urllib.request.Request(url, headers={"User-Agent": "DonDive-Collector/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                if r.status == 200:
                    return ts
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
            pass
    return None


def fetch_image(ts: int, n: int) -> bytes | None:
    url = cam_url(ts, n)
    req = urllib.request.Request(url, headers={"User-Agent": "DonDive-Collector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()
    except Exception as exc:
        log.warning("Failed to fetch cam %d: %s", n, exc)
        return None


def object_key(ts: int, n: int) -> str:
    """R2 / local path: YYYY/MM-DD/HH-MM/beacon{n}.jpg"""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return f"{dt:%Y/%m-%d/%H-%M}/beacon{n}.jpg"


def save_to_r2(client, bucket: str, key: str, data: bytes) -> bool:
    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=io.BytesIO(data),
            ContentType="image/jpeg",
        )
        return True
    except Exception as exc:
        log.error("R2 upload failed for %s: %s", key, exc)
        return False


def save_locally(key: str, data: bytes) -> bool:
    path = os.path.join(DATA_DIR, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "wb") as f:
            f.write(data)
        return True
    except OSError as exc:
        log.error("Local save failed for %s: %s", key, exc)
        return False


# ── Collection run ─────────────────────────────────────────────────────────

def collect_once(r2_client, bucket: str | None):
    ts = current_gw_timestamp()
    if ts is None:
        log.warning("Could not find a live GW timestamp — skipping this run")
        return

    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    log.info("Collecting timestamp %d  (%s UTC)", ts, dt.strftime("%Y-%m-%d %H:%M"))

    saved = 0
    for n in range(1, NUM_CAMS + 1):
        data = fetch_image(ts, n)
        if data is None:
            continue
        key = object_key(ts, n)
        if r2_client and bucket:
            ok = save_to_r2(r2_client, bucket, key, data)
        else:
            ok = save_locally(key, data)
        if ok:
            saved += 1
            log.info("  Saved beacon%d → %s  (%d KB)", n, key, len(data) // 1024)

    log.info("Run complete — %d/%d images saved", saved, NUM_CAMS)


# ── Scheduler ──────────────────────────────────────────────────────────────

def seconds_until_next_window() -> float:
    """Sleep until just after the next 15-min boundary + offset."""
    now = time.time()
    next_ts = (math.floor((now - OFFSET) / STEP) + 1) * STEP + OFFSET
    wait = next_ts - now + 5   # +5 s buffer so GW has time to publish
    return max(wait, 10)


def main():
    r2_client = make_r2_client()
    bucket    = os.environ.get("R2_BUCKET")

    if r2_client and bucket:
        log.info("Storage: Cloudflare R2 bucket '%s'", bucket)
    else:
        log.info("Storage: local directory '%s'  (set R2_* env vars to use R2)", DATA_DIR)

    # Run immediately on startup, then on every subsequent 15-min window
    while True:
        collect_once(r2_client, bucket)
        wait = seconds_until_next_window()
        log.info("Next run in %.0f s", wait)
        time.sleep(wait)


if __name__ == "__main__":
    main()
