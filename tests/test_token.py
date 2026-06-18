import os
import requests
from dotenv import load_dotenv

load_dotenv()
token = os.getenv("access_token")
instance_url = os.getenv("instance_url")

headers = {
    "Authorization": f"Bearer {token}",
    "Content-Type": "application/json"
}

print(f"Testing token: {token[:15]}...")
url = f"{instance_url}/services/data/v60.0/"
res = requests.get(url, headers=headers)
print(f"Status: {res.status_code}")
print(res.text[:200])
