import json
import os
from eth_account import Account
import secrets

def generate():
    priv = secrets.token_hex(32)
    private_key = "0x" + priv
    acct = Account.from_key(private_key)
    address = acct.address
    
    wallet = {
        "address": address,
        "private_key": private_key
    }
    
    wallet_path = os.path.expanduser("~/.polyflup_wallet.json")
    
    # Don't overwrite existing
    if os.path.exists(wallet_path):
        print(f"Wallet already exists at {wallet_path}")
        with open(wallet_path, "r") as f:
            print(json.dumps(json.load(f), indent=2))
        return
        
    with open(wallet_path, "w") as f:
        json.dump(wallet, f, indent=2)
        
    os.chmod(wallet_path, 0o600)
    print(f"Generated new wallet and saved to {wallet_path} with 600 permissions.")
    print("Address:", address)

if __name__ == "__main__":
    generate()
