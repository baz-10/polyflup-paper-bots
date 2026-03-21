import json
import os
import requests

address = "0x47aA2529f2150374DD49714de7181ba5BD97c2E8"
print(f"Checking {address} via Polygonscan...")
url = f"https://api.polygonscan.com/api?module=account&action=balance&address={address}&tag=latest"
r = requests.get(url)
if r.status_code == 200:
    data = r.json()
    if data["status"] == "1":
        bal = int(data["result"]) / 10**18
        print(f"POL Balance: {bal}")
    else:
        print(f"Error: {data['message']}")

usdc_e = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
url2 = f"https://api.polygonscan.com/api?module=account&action=tokenbalance&contractaddress={usdc_e}&address={address}&tag=latest"
r2 = requests.get(url2)
if r2.status_code == 200:
    data2 = r2.json()
    if data2["status"] == "1":
        bal2 = int(data2["result"]) / 10**6
        print(f"USDC.e Balance: {bal2}")

usdc = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
url3 = f"https://api.polygonscan.com/api?module=account&action=tokenbalance&contractaddress={usdc}&address={address}&tag=latest"
r3 = requests.get(url3)
if r3.status_code == 200:
    data3 = r3.json()
    if data3["status"] == "1":
        bal3 = int(data3["result"]) / 10**6
        print(f"Native USDC Balance: {bal3}")

