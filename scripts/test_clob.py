import json
import os
from py_clob_client.client import ClobClient
from py_clob_client.clob_types import ApiCreds

wallet_path = os.path.expanduser("~/.polyflup_wallet.json")
with open(wallet_path, "r") as f:
    wallet = json.load(f)

creds_path = os.path.expanduser("~/.polyflup_api_keys.json")
with open(creds_path, "r") as f:
    c = json.load(f)

creds = ApiCreds(
    api_key=c["api_key"],
    api_secret=c["api_secret"],
    api_passphrase=c["api_passphrase"]
)

client = ClobClient(
    "https://clob.polymarket.com",
    key=wallet["private_key"],
    chain_id=137,
    creds=creds,
    signature_type=2
)

try:
    print("Checking allowance and proxy wallet...")
    has_allowance = client.has_allowance()
    print(f"Has allowance for USDC: {has_allowance}")
    
    if not has_allowance:
        print("Approving USDC...")
        # We need web3 for this or client.approve()
        
    print("Fetching CLOB orders...")
    orders = client.get_open_orders()
    print("Orders API successful!")
except Exception as e:
    print(f"Error: {e}")
