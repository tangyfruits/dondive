# dondive
A single page app that tells you diving conditions — swell forecast, Wellington harbour webcams, and the Tora–Martinborough weather image.

## Running locally

```bash
python -m http.server 8080
# open http://localhost:8080
```

---

## Webcam collector

`collector/` is a standalone Python service that archives the 6 Beacon Hill webcam images from Greater Wellington Regional Council every 15 minutes into **Cloudflare R2** (S3-compatible object storage).

### 1. Create a Cloudflare R2 bucket

1. Log in to [dash.cloudflare.com](https://dash.cloudflare.com) → **R2**
2. Create a bucket, e.g. `dondive-webcams`
3. Go to **Manage R2 API tokens** → create a token with **Object Read & Write** on that bucket
4. Note your **Account ID**, **Access Key ID**, and **Secret Access Key**

### 2. Deploy to Railway

1. Push this repo to GitHub
2. In [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**
3. Set the **Root Directory** to `collector`
4. Add these environment variables in the Railway service settings:

| Variable | Value |
|---|---|
| `R2_ACCOUNT_ID` | Your Cloudflare account ID |
| `R2_ACCESS_KEY_ID` | R2 token access key |
| `R2_SECRET_ACCESS_KEY` | R2 token secret key |
| `R2_BUCKET` | `dondive-webcams` (or your bucket name) |

No Volume needed — images go straight to R2.

### 3. Stored layout

Images are saved with this key pattern:
```
YYYY/MM-DD/HH-MM/beacon{1-6}.jpg
```
Example:
```
2026/05-07/14-30/beacon1.jpg
2026/05-07/14-30/beacon2.jpg
...
2026/05-07/14-45/beacon1.jpg
```

### Running the collector locally (without R2)

Without the `R2_*` environment variables set it falls back to saving files under `./data/`:

```bash
cd collector
pip install -r requirements.txt
python collect.py
```
