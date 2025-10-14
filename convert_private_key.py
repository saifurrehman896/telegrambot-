#!/usr/bin/env python3
"""
Convert Solana private key from various formats to the byte array format needed by the bot.

Supports:
1. Base58 string (from Phantom/Solflare export)
2. JSON file (from Solana CLI)
3. Byte array validation
"""

import sys
import json

def convert_base58_to_array(base58_key: str) -> list:
    """Convert base58 private key to byte array"""
    try:
        import base58
    except ImportError:
        print("❌ Error: base58 package not installed")
        print("Install it with: pip install base58")
        sys.exit(1)
    
    try:
        key_bytes = base58.b58decode(base58_key)
        key_array = list(key_bytes)
        
        if len(key_array) != 64:
            print(f"⚠️  Warning: Key length is {len(key_array)}, expected 64 bytes")
            
        return key_array
    except Exception as e:
        print(f"❌ Error converting base58 key: {e}")
        sys.exit(1)


def load_from_json_file(filepath: str) -> list:
    """Load private key from Solana CLI JSON file"""
    try:
        with open(filepath, 'r') as f:
            data = json.load(f)
            
        if isinstance(data, list):
            if len(data) != 64:
                print(f"⚠️  Warning: Key length is {len(data)}, expected 64 bytes")
            return data
        else:
            print("❌ Error: JSON file does not contain a byte array")
            sys.exit(1)
    except FileNotFoundError:
        print(f"❌ Error: File not found: {filepath}")
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"❌ Error parsing JSON: {e}")
        sys.exit(1)


def validate_key_array(key_array: list) -> bool:
    """Validate the key array format"""
    if not isinstance(key_array, list):
        print("❌ Key must be a list/array")
        return False
    
    if len(key_array) != 64:
        print(f"⚠️  Warning: Key has {len(key_array)} bytes, expected 64")
    
    for i, byte in enumerate(key_array):
        if not isinstance(byte, int):
            print(f"❌ Error: Byte {i} is not an integer: {byte}")
            return False
        if not 0 <= byte <= 255:
            print(f"❌ Error: Byte {i} is out of range (0-255): {byte}")
            return False
    
    return True


def main():
    print("=" * 70)
    print("🔑 Solana Private Key Converter")
    print("=" * 70)
    print()
    print("This tool converts your Solana private key to the format needed")
    print("for the bot's .env file (ADMIN_PRIVATE_KEY)")
    print()
    
    # Detect input type
    print("How do you want to provide your private key?")
    print()
    print("1. Base58 string (from Phantom/Solflare wallet export)")
    print("2. JSON file path (from Solana CLI: ~/.config/solana/id.json)")
    print("3. Paste byte array (to validate)")
    print()
    
    choice = input("Enter choice (1/2/3): ").strip()
    print()
    
    key_array = None
    
    if choice == "1":
        print("Paste your base58 private key:")
        print("(It should be a long string of letters and numbers)")
        base58_key = input("> ").strip()
        
        if not base58_key:
            print("❌ No key provided")
            sys.exit(1)
            
        print()
        print("🔄 Converting base58 to byte array...")
        key_array = convert_base58_to_array(base58_key)
        
    elif choice == "2":
        print("Enter the path to your JSON file:")
        print("(e.g., ~/.config/solana/id.json or ./my-wallet.json)")
        filepath = input("> ").strip()
        
        # Expand ~ to home directory
        if filepath.startswith("~"):
            import os
            filepath = os.path.expanduser(filepath)
        
        print()
        print(f"📂 Loading key from: {filepath}")
        key_array = load_from_json_file(filepath)
        
    elif choice == "3":
        print("Paste your byte array:")
        print("(e.g., [1,2,3,4,...,64])")
        array_str = input("> ").strip()
        
        try:
            key_array = eval(array_str)
        except Exception as e:
            print(f"❌ Error parsing array: {e}")
            sys.exit(1)
    else:
        print("❌ Invalid choice")
        sys.exit(1)
    
    print()
    print("🔍 Validating key...")
    if not validate_key_array(key_array):
        sys.exit(1)
    
    print("✅ Key is valid!")
    print()
    
    # Show results
    print("=" * 70)
    print("✅ SUCCESS! Add this to your .env file:")
    print("=" * 70)
    print()
    print(f"ADMIN_PRIVATE_KEY={key_array}")
    print()
    print("=" * 70)
    print()
    
    # Derive public key if possible
    try:
        from solders.keypair import Keypair
        
        keypair = Keypair.from_bytes(bytes(key_array))
        pubkey = keypair.pubkey()
        
        print("📍 Your wallet public address:")
        print(f"   {pubkey}")
        print()
        print("💡 Verify this matches your wallet address!")
        print()
    except ImportError:
        print("💡 Install 'solders' package to see your public key:")
        print("   pip install solders")
        print()
    except Exception as e:
        print(f"⚠️  Could not derive public key: {e}")
        print()
    
    print("=" * 70)
    print("🎉 Done! Your private key is ready to use.")
    print("=" * 70)


if __name__ == "__main__":
    main()

