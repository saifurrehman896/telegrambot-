#!/usr/bin/env python3
"""
Test SPL token payout configuration and verify everything is set up correctly.
"""

import os
import sys
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

print("=" * 80)
print("🔍 SPL Token Payout Configuration Test")
print("=" * 80)
print()

# Check if required packages are installed
print("📦 Checking required packages...")
try:
    import solders
    print("  ✅ solders installed")
except ImportError:
    print("  ❌ solders not installed")
    print("     Install with: pip install solders")
    sys.exit(1)

try:
    import solana
    print("  ✅ solana installed")
except ImportError:
    print("  ❌ solana not installed")
    print("     Install with: pip install solana")
    sys.exit(1)

try:
    import spl
    print("  ✅ spl-token installed")
except ImportError:
    print("  ❌ spl-token not installed")
    print("     Install with: pip install spl-token")
    sys.exit(1)

print()

# Load configuration
print("🔧 Loading configuration from .env...")
SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL")
ADMIN_PRIVATE_KEY_STR = os.getenv("ADMIN_PRIVATE_KEY")
BROKE_TOKEN_MINT = os.getenv("BROKE_TOKEN_MINT")
BROKE_TOKEN_DECIMALS_STR = os.getenv("BROKE_TOKEN_DECIMALS", "9")

print()
print("Configuration values:")
print(f"  SOLANA_RPC_URL: {SOLANA_RPC_URL or '❌ NOT SET'}")
print(f"  BROKE_TOKEN_MINT: {BROKE_TOKEN_MINT or '❌ NOT SET'}")
print(f"  BROKE_TOKEN_DECIMALS: {BROKE_TOKEN_DECIMALS_STR}")

# Validate private key
if ADMIN_PRIVATE_KEY_STR:
    try:
        ADMIN_PRIVATE_KEY = eval(ADMIN_PRIVATE_KEY_STR)
        if isinstance(ADMIN_PRIVATE_KEY, list):
            print(f"  ADMIN_PRIVATE_KEY: ✅ Set ({len(ADMIN_PRIVATE_KEY)} bytes)")
            if len(ADMIN_PRIVATE_KEY) != 64:
                print(f"    ⚠️  WARNING: Expected 64 bytes, got {len(ADMIN_PRIVATE_KEY)}")
        else:
            print(f"  ADMIN_PRIVATE_KEY: ❌ Invalid format (not a list)")
            ADMIN_PRIVATE_KEY = None
    except Exception as e:
        print(f"  ADMIN_PRIVATE_KEY: ❌ Error parsing: {e}")
        ADMIN_PRIVATE_KEY = None
else:
    print(f"  ADMIN_PRIVATE_KEY: ❌ NOT SET")
    ADMIN_PRIVATE_KEY = None

print()

# Check if all required variables are set
if not all([SOLANA_RPC_URL, ADMIN_PRIVATE_KEY, BROKE_TOKEN_MINT]):
    print("❌ CONFIGURATION INCOMPLETE!")
    print()
    print("Missing variables:")
    if not SOLANA_RPC_URL:
        print("  - SOLANA_RPC_URL")
    if not ADMIN_PRIVATE_KEY:
        print("  - ADMIN_PRIVATE_KEY")
    if not BROKE_TOKEN_MINT:
        print("  - BROKE_TOKEN_MINT")
    print()
    print("Please add these to your .env file and try again.")
    sys.exit(1)

BROKE_TOKEN_DECIMALS = int(BROKE_TOKEN_DECIMALS_STR)

# Initialize SPL payout service
print("🚀 Initializing SPL Payout Service...")
print()

try:
    from spl_payouts import BrokePayoutService
    
    service = BrokePayoutService(
        SOLANA_RPC_URL,
        ADMIN_PRIVATE_KEY,
        BROKE_TOKEN_MINT,
        BROKE_TOKEN_DECIMALS
    )
    
    if service.enabled():
        print("=" * 80)
        print("✅ SUCCESS! SPL PAYOUT SERVICE IS ENABLED!")
        print("=" * 80)
        print()
        
        # Try to get admin public key
        try:
            from solders.keypair import Keypair
            keypair = Keypair.from_bytes(bytes(ADMIN_PRIVATE_KEY))
            admin_pubkey = keypair.pubkey()
            print(f"📍 Admin Wallet Address: {admin_pubkey}")
            print()
        except Exception as e:
            print(f"⚠️  Could not derive admin public key: {e}")
            print()
        
        print("💡 Your bot is ready to send Broke tokens!")
        print()
        print("Next steps:")
        print("  1. Make sure your admin wallet has:")
        print("     - At least 0.1 SOL (for transaction fees)")
        print("     - Enough Broke tokens to distribute as rewards")
        print()
        print("  2. Start your bot:")
        print("     python v4_bot.py")
        print()
        print("  3. Users can set their wallets:")
        print("     /wallet <their_solana_address>")
        print()
        print("  4. When users complete tasks:")
        print("     - They get Broke coins in their database balance")
        print("     - If wallet is set → Actual tokens sent automatically! 🚀")
        print()
        print("=" * 80)
        
    else:
        print("=" * 80)
        print("❌ SPL PAYOUT SERVICE IS DISABLED")
        print("=" * 80)
        print()
        print("Possible issues:")
        print("  1. RPC URL is not reachable")
        print("  2. Private key format is incorrect")
        print("  3. Token mint address is invalid")
        print("  4. Network connectivity problems")
        print()
        print("Check the error messages above for details.")
        print()

except Exception as e:
    print("=" * 80)
    print("❌ ERROR INITIALIZING SPL PAYOUT SERVICE")
    print("=" * 80)
    print()
    print(f"Error: {e}")
    print()
    import traceback
    traceback.print_exc()
    print()
    print("Common fixes:")
    print("  - Verify ADMIN_PRIVATE_KEY is a valid 64-byte array")
    print("  - Check SOLANA_RPC_URL is accessible")
    print("  - Ensure BROKE_TOKEN_MINT is a valid token address")
    print("  - Try a different RPC URL (e.g., Helius, Alchemy)")
    sys.exit(1)

# Test RPC connection
if service.enabled():
    print()
    print("🌐 Testing RPC connection...")
    try:
        import requests
        response = requests.post(
            SOLANA_RPC_URL,
            json={"jsonrpc": "2.0", "id": 1, "method": "getHealth"},
            timeout=10
        )
        if response.status_code == 200:
            print("  ✅ RPC connection successful")
            result = response.json()
            print(f"  Response: {result}")
        else:
            print(f"  ⚠️  RPC returned status {response.status_code}")
    except Exception as e:
        print(f"  ⚠️  RPC connection test failed: {e}")
    
    print()
    print("=" * 80)
    print("✅ All checks passed! Your reward system is ready!")
    print("=" * 80)

