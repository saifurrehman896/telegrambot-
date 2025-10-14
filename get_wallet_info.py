#!/usr/bin/env python3
"""
Get wallet address from private key and help find token mint address
"""

import sys
import os
from dotenv import load_dotenv

load_dotenv()

print("=" * 70)
print("🔍 Wallet Info & Token Mint Finder")
print("=" * 70)
print()

# Check if solders is installed
try:
    from solders.keypair import Keypair
    from solders.pubkey import Pubkey
except ImportError:
    print("❌ Error: 'solders' package not installed")
    print("Install it with: pip install solders")
    sys.exit(1)

# Get private key from .env
ADMIN_PRIVATE_KEY_STR = os.getenv("ADMIN_PRIVATE_KEY")

if not ADMIN_PRIVATE_KEY_STR:
    print("❌ ADMIN_PRIVATE_KEY not found in .env file")
    print()
    print("Please add your private key to .env first:")
    print("1. Run: python convert_private_key.py")
    print("2. Add the output to your .env file")
    sys.exit(1)

try:
    ADMIN_PRIVATE_KEY = eval(ADMIN_PRIVATE_KEY_STR)
except Exception as e:
    print(f"❌ Error parsing ADMIN_PRIVATE_KEY: {e}")
    sys.exit(1)

if not isinstance(ADMIN_PRIVATE_KEY, list) or len(ADMIN_PRIVATE_KEY) != 64:
    print(f"❌ Invalid ADMIN_PRIVATE_KEY format")
    print(f"   Expected: list of 64 integers")
    print(f"   Got: {type(ADMIN_PRIVATE_KEY)} with length {len(ADMIN_PRIVATE_KEY) if isinstance(ADMIN_PRIVATE_KEY, list) else 'N/A'}")
    sys.exit(1)

# Derive wallet address from private key
try:
    keypair = Keypair.from_bytes(bytes(ADMIN_PRIVATE_KEY))
    wallet_address = str(keypair.pubkey())
    
    print("✅ Successfully derived wallet address from private key!")
    print()
    print("=" * 70)
    print("📍 YOUR ADMIN WALLET ADDRESS:")
    print("=" * 70)
    print()
    print(f"   {wallet_address}")
    print()
    print("=" * 70)
    print()
    
except Exception as e:
    print(f"❌ Error deriving wallet address: {e}")
    sys.exit(1)

# Instructions to find token mint
print("🔍 HOW TO FIND YOUR BROKE TOKEN MINT ADDRESS:")
print("=" * 70)
print()

print("METHOD 1: Using Solscan (Easiest)")
print("-" * 70)
print(f"1. Go to: https://solscan.io/account/{wallet_address}")
print("2. Click the 'Tokens' tab")
print("3. Find 'Broke' token in the list")
print("4. Click on it")
print("5. The address at the top is your BROKE_TOKEN_MINT")
print()

print("METHOD 2: Using Phantom Wallet")
print("-" * 70)
print("1. Open Phantom wallet")
print("2. Make sure you're viewing the wallet with address:")
print(f"   {wallet_address}")
print("3. Click on 'Broke' token")
print("4. Click the 3 dots (⋯) or info icon")
print("5. Click 'View on Explorer'")
print("6. Copy the token address shown")
print()

print("METHOD 3: Using Solana Explorer")
print("-" * 70)
print(f"1. Go to: https://explorer.solana.com/address/{wallet_address}")
print("2. Click 'Tokens' tab")
print("3. Find 'Broke' token")
print("4. Click on it to see the mint address")
print()

print("=" * 70)
print("💡 TIP: The mint address looks like this:")
print("   BrokeTokenMint1234567890abcdefghijklmnopqrstuv")
print()
print("Once you have it, add to your .env file:")
print("   BROKE_TOKEN_MINT=YourMintAddressHere")
print("=" * 70)

# Check if we can query the blockchain
print()
print("🌐 Attempting to fetch token accounts from blockchain...")
print("=" * 70)

SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL")

if not SOLANA_RPC_URL:
    print("⚠️  SOLANA_RPC_URL not set in .env")
    print("   Cannot fetch token accounts automatically")
    print("   Please use one of the methods above")
else:
    try:
        import requests
        
        # Get token accounts for this wallet
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getTokenAccountsByOwner",
            "params": [
                wallet_address,
                {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
                {"encoding": "jsonParsed"}
            ]
        }
        
        response = requests.post(SOLANA_RPC_URL, json=payload, timeout=10)
        
        if response.status_code == 200:
            data = response.json()
            
            if "result" in data and "value" in data["result"]:
                accounts = data["result"]["value"]
                
                if accounts:
                    print(f"✅ Found {len(accounts)} token account(s):")
                    print()
                    
                    for idx, account in enumerate(accounts, 1):
                        try:
                            parsed = account["account"]["data"]["parsed"]["info"]
                            mint = parsed["mint"]
                            balance = float(parsed["tokenAmount"]["uiAmountString"])
                            decimals = parsed["tokenAmount"]["decimals"]
                            
                            print(f"Token #{idx}:")
                            print(f"  Mint Address: {mint}")
                            print(f"  Balance: {balance:,.2f}")
                            print(f"  Decimals: {decimals}")
                            print()
                            
                            # Check if this could be Broke token
                            if balance >= 100:  # Assuming Broke has significant balance
                                print(f"  💡 This might be your Broke token! (balance: {balance:,.0f})")
                                print(f"     Add to .env: BROKE_TOKEN_MINT={mint}")
                                print()
                        except Exception as e:
                            print(f"  ⚠️  Could not parse account {idx}: {e}")
                            print()
                else:
                    print("⚠️  No token accounts found")
                    print("   Make sure your wallet has Broke tokens")
            else:
                print(f"⚠️  Unexpected response format: {data}")
        else:
            print(f"⚠️  RPC request failed with status {response.status_code}")
            
    except Exception as e:
        print(f"⚠️  Could not fetch token accounts: {e}")
        print("   Please use one of the manual methods above")

print()
print("=" * 70)
print("✅ Done! Use one of the methods above to find your token mint.")
print("=" * 70)


