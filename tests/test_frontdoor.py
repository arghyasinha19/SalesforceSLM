import os
import requests
from dotenv import load_dotenv

load_dotenv()
token = os.getenv("access_token")
instance_url = os.getenv("instance_url")

url = f"{instance_url}/secur/frontdoor.jsp?sid={token}"
print(f"Requesting: {url}")
res = requests.get(url, allow_redirects=True)
print(f"Final URL: {res.url}")
for h in res.history:
    print(f"Redirect: {h.status_code} {h.url}")
