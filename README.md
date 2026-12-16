# dondive
A single page app that tells you diving conditions — swell forecast, Wellington harbour webcams, and the Tora–Martinborough weather image.

## Running locally

```bash
python -m http.server 8080
# open http://localhost:8080
```

---

## Webcam & forecast collector

`collector/` is a Python script that runs hourly via **GitHub Actions** ([`.github/workflows/collect.yml`](.github/workflows/collect.yml)) to archive:
- 6 Greater Wellington Regional Council Beacon Hill webcam images
- The Tora–Martinborough weather image
- A SwellMap forecast page screenshot (via Playwright)

All images are uploaded to **Cloudflare R2** (S3-compatible object storage).

### 1. Create a Cloudflare R2 bucket

1. Log in to [dash.cloudflare.com](https://dash.cloudflare.com) → **R2**
2. Create a bucket, e.g. `dondive-webcams`
3. Go to **Manage R2 API tokens** → create a token with **Object Read & Write** on that bucket
4. Note your **Account ID**, **Access Key ID**, and **Secret Access Key**

### 2. Configure GitHub Actions secrets

In your GitHub repository go to **Settings** → **Secrets and variables** → **Actions** → **New repository secret**, and add:

| Secret | Value |
|---|---|
| `R2_ACCOUNT_ID` | Your Cloudflare account ID |
| `R2_ACCESS_KEY_ID` | R2 token access key |
| `R2_SECRET_ACCESS_KEY` | R2 token secret key |
| `R2_BUCKET` | `dondive-webcams` (or your bucket name) |

The workflow runs automatically every hour at `:02` UTC (`2 * * * *`) and can also be triggered manually from the **Actions** tab → **Collect webcams and forecast** → **Run workflow**.

> **Note:** GitHub Actions automatically disables scheduled workflows in public repositories after 60 days without repository activity. Re-enable it from the **Actions** tab if it pauses.

### 3. Stored layout

Images are saved under UTC timestamps with this key pattern:
```
YYYY/MM-DD/HH-MM_beacon{1-6}.jpg
YYYY/MM-DD/HH-MM_tora.jpg
YYYY/MM-DD/HH-MM_swellmap.jpg
```
Example:
```
2026/05-07/14-00_beacon1.jpg
2026/05-07/14-00_beacon2.jpg
...
2026/05-07/14-00_tora.jpg
2026/05-07/14-00_swellmap.jpg
```

### Running the collector locally

Without the `R2_*` environment variables set (or a `collector/.env` file), the collector falls back to saving a single capture under `./data/`:

```bash
cd collector
pip install -r requirements.txt
playwright install chromium
python collect.py
```

Pass `--loop` to run continuously on every 15-minute window, or `--require-r2` to fail if R2 credentials are missing. You can verify your R2 credentials with `python test_r2.py`.
