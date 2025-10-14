"""
Simple script to get your admin wallet address
"""
import os

# Read .env file manually
env_vars = {}
try:
    with open('.env', 'r') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                env_vars[key.strip()] = value.strip()
except Exception as e:
    print(f"Error reading .env: {e}")
    exit(1)

admin_key_str = env_vars.get('ADMIN_PRIVATE_KEY', '')

if not admin_key_str:
    print("❌ ADMIN_PRIVATE_KEY not found in .env")
    exit(1)

print("=" * 80)
print("ADMIN WALLET INFO")
print("=" * 80)

try:
    # Parse the private key
    admin_key_str = admin_key_str.strip()
    if admin_key_str.startswith('[') and admin_key_str.endswith(']'):
        admin_key_str = admin_key_str[1:-1]
    
    key_bytes = bytes([int(x.strip()) for x in admin_key_str.split(',')])
    
    # Derive the public key
    from solders.keypair import Keypair
    keypair = Keypair.from_bytes(key_bytes)
    admin_address = str(keypair.pubkey())
    
    print(f"\n✅ Admin Wallet Address:")
    print(f"   {admin_address}")
    print(f"\n📋 Instructions:")
    print(f"   1. Copy the address above")
    print(f"   2. Open your wallet that has 1000 Broke tokens")
    print(f"   3. Send Broke tokens to this address")
    print(f"   4. Recommended amount: Send at least 100-500 Broke tokens")
    print(f"\n🔗 Check balance on Solscan:")
    print(f"   https://solscan.io/account/{admin_address}")
    print("\n" + "=" * 80)
    
except Exception as e:
    print(f"❌ Error: {e}")
    print("Make sure solders is installed: pip install solders")


