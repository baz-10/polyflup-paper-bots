from web3 import Web3
import json

# Try ankr
w3 = Web3(Web3.HTTPProvider('https://rpc.ankr.com/polygon'))

address = "0x47aA2529f2150374DD49714de7181ba5BD97c2E8"

# MATIC/POL balance
matic_balance = w3.eth.get_balance(address)
print(f"POL/MATIC Balance: {w3.from_wei(matic_balance, 'ether')}")

# USDC.e (Bridged)
usdc_e_address = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
# Native USDC
usdc_native_address = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"

erc20_abi = json.loads('[{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"},{"constant":true,"inputs":[],"name":"decimals","outputs":[{"name":"","type":"uint8"}],"type":"function"}]')

usdc_e_contract = w3.eth.contract(address=w3.to_checksum_address(usdc_e_address), abi=erc20_abi)
usdc_e_balance = usdc_e_contract.functions.balanceOf(address).call()
print(f"USDC.e Balance: {usdc_e_balance / 10**6}")

usdc_native_contract = w3.eth.contract(address=w3.to_checksum_address(usdc_native_address), abi=erc20_abi)
usdc_native_balance = usdc_native_contract.functions.balanceOf(address).call()
print(f"Native USDC Balance: {usdc_native_balance / 10**6}")

