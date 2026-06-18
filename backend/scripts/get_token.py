import os
from simple_salesforce import Salesforce
from dotenv import load_dotenv

load_dotenv()
username = os.getenv("username")
password = os.getenv("password")

try:
    sf = Salesforce(username=username, password=password, security_token="", domain="login")
    print("SESSION_ID:", sf.session_id)
except Exception as e:
    print("ERROR:", e)
