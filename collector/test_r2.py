"""
Quick sanity-check for R2 credentials.
Uploads a tiny test file, reads it back, then deletes it.

Usage:
  cd collector
  pip install -r requirements.txt python-dotenv
  python test_r2.py
"""

import os
import sys

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # env vars already set in shell

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

account_id = os.environ.get("R2_ACCOUNT_ID")
access_key = os.environ.get("R2_ACCESS_KEY_ID")
secret_key = os.environ.get("R2_SECRET_ACCESS_KEY")
bucket     = os.environ.get("R2_BUCKET")

missing = [k for k, v in {
    "R2_ACCOUNT_ID": account_id,
    "R2_ACCESS_KEY_ID": access_key,
    "R2_SECRET_ACCESS_KEY": secret_key,
    "R2_BUCKET": bucket,
}.items() if not v]

if missing:
    print(f"ERROR: missing environment variables: {', '.join(missing)}")
    print("Make sure collector/.env exists and is filled in.")
    sys.exit(1)

client = boto3.client(
    "s3",
    endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
    aws_access_key_id=access_key,
    aws_secret_access_key=secret_key,
    config=Config(signature_version="s3v4"),
    region_name="auto",
)

TEST_KEY  = "_dondive_test.txt"
TEST_DATA = b"dondive r2 connection ok"

print(f"Bucket : {bucket}")
print(f"Account: {account_id}")
print()

# 1. Upload
print("1. Uploading test object...", end=" ")
client.put_object(Bucket=bucket, Key=TEST_KEY, Body=TEST_DATA, ContentType="text/plain")
print("OK")

# 2. Read back
print("2. Reading test object back...", end=" ")
resp = client.get_object(Bucket=bucket, Key=TEST_KEY)
body = resp["Body"].read()
assert body == TEST_DATA, f"Data mismatch: {body!r}"
print("OK")

# 3. Delete
print("3. Deleting test object...", end=" ")
client.delete_object(Bucket=bucket, Key=TEST_KEY)
print("OK")

print()
print("All checks passed — R2 credentials are working correctly.")
