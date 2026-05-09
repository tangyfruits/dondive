FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Chromium + all system dependencies via Playwright's own installer
RUN playwright install --with-deps chromium

COPY collect.py .

CMD ["python", "-u", "collect.py"]
