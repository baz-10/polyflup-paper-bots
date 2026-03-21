import json
import os
from py_clob_client.client import ClobClient
from py_clob_client.clob_types import ApiCreds
from eth_account import Account
import logging

logging.basicConfig(level=logging.INFO)

# Load wallet
wallet_path = os.path.expanduser("~/.polyflup_wallet.json")
with open(wallet_path, "r") as f:
    wallet = json.load(f)

private_key = wallet["private_key"]
address = wallet["address"]

host = "https://clob.polymarket.com"
chain_id = 137

print(f"Registering L2 keys for {address} on Polymarket...")

try:
    client = ClobClient(
        host,
        key=private_key,
        chain_id=chain_id,
        signature_type=2, # POLYGON_GPM
    )

    creds = client.create_or_derive_api_creds()
    print("API Keys generated successfully.")
    
    # Save the creds securely
    creds_path = os.path.expanduser("~/.polyflup_api_keys.json")
    with open(creds_path, "w") as f:
        json.dump({
            "api_key": creds.api_key,
            "api_secret": creds.api_secret,
            "api_passphrase": creds.api_passphrase
        }, f, indent=2)
    
    print(f"Saved API credentials to {creds_path}")
    
    # Re-initialize client with creds to create proxy wallet
    client = ClobClient(
        host,
        key=private_key,
        chain_id=chain_id,
        creds=creds,
        signature_type=2
    )
    
    # Derive proxy wallet
    print("Deriving proxy wallet...")
    client.derive_proxy_wallet()
    
    proxy_address = client.get_proxy_address()
    print(f"Proxy wallet derived/created: {proxy_address}")
    
    print("\nRegistration complete! The bot is ready to trade.")

except Exception as e:
    print(f"Error during registration: {e}")

