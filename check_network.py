#!/usr/bin/env python3
"""
Network Connectivity Diagnostic Tool
Tests connection to required services
"""

import sys
import socket
import ssl
import urllib.request
import urllib.error
from datetime import datetime

def print_header(text):
    """Print a formatted header"""
    print("\n" + "=" * 60)
    print(f"  {text}")
    print("=" * 60)

def test_dns(hostname):
    """Test DNS resolution"""
    try:
        ip = socket.gethostbyname(hostname)
        print(f"✅ DNS resolution successful: {hostname} -> {ip}")
        return True, ip
    except socket.gaierror as e:
        print(f"❌ DNS resolution failed: {e}")
        return False, None

def test_tcp_connection(host, port, timeout=10):
    """Test TCP connection"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()

        if result == 0:
            print(f"✅ TCP connection successful: {host}:{port}")
            return True
        else:
            print(f"❌ TCP connection failed: {host}:{port} (error {result})")
            return False
    except Exception as e:
        print(f"❌ TCP connection error: {e}")
        return False

def test_https(url, timeout=10):
    """Test HTTPS connection"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            status = response.status
            if status == 200:
                print(f"✅ HTTPS connection successful: {url} (HTTP {status})")
                return True
            else:
                print(f"⚠️  HTTPS responded with HTTP {status}: {url}")
                return False
    except urllib.error.URLError as e:
        print(f"❌ HTTPS connection failed: {e}")
        return False
    except Exception as e:
        print(f"❌ HTTPS error: {e}")
        return False

def test_ssl_version():
    """Test SSL/TLS version"""
    try:
        print(f"✅ SSL Version: {ssl.OPENSSL_VERSION}")
        print(f"   Protocol Support: {', '.join(ssl.get_protocol_name(p) for p in [ssl.PROTOCOL_TLS, ssl.PROTOCOL_TLS_CLIENT])}")
        return True
    except Exception as e:
        print(f"❌ SSL check failed: {e}")
        return False

def main():
    """Run all network diagnostics"""
    print_header("🔍 Network Connectivity Diagnostic")
    print(f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    results = {}

    # Test 1: SSL/TLS
    print_header("Test 1: SSL/TLS Configuration")
    results['ssl'] = test_ssl_version()

    # Test 2: Basic Internet
    print_header("Test 2: Basic Internet Connectivity")
    print("Testing Google DNS...")
    results['internet'] = test_dns("google.com")

    # Test 3: Telegram API DNS
    print_header("Test 3: Telegram API DNS Resolution")
    telegram_ok, telegram_ip = test_dns("api.telegram.org")
    results['telegram_dns'] = telegram_ok

    # Test 4: Telegram API TCP
    if telegram_ok and telegram_ip:
        print_header("Test 4: Telegram API TCP Connection")
        results['telegram_tcp'] = test_tcp_connection(telegram_ip, 443, timeout=10)
    else:
        print_header("Test 4: Telegram API TCP Connection")
        print("⚠️  Skipped (DNS resolution failed)")
        results['telegram_tcp'] = False

    # Test 5: Telegram API HTTPS
    print_header("Test 5: Telegram API HTTPS Connection")
    results['telegram_https'] = test_https("https://api.telegram.org", timeout=10)

    # Test 6: Alternative endpoint
    print_header("Test 6: Alternative Check (api.ipify.org)")
    results['ipify'] = test_https("https://api.ipify.org?format=json", timeout=10)

    # Summary
    print_header("📊 Results Summary")

    total = len(results)
    passed = sum(1 for v in results.values() if v)

    for test, result in results.items():
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status} - {test}")

    print(f"\nScore: {passed}/{total} tests passed")

    # Diagnosis
    print_header("🔍 Diagnosis")

    if all(results.values()):
        print("✅ All tests passed! Network connectivity is good.")
        print("   Bot should work fine.")
    elif not results.get('internet'):
        print("❌ No internet connection detected.")
        print("   Please check your network connection.")
    elif not results.get('telegram_dns'):
        print("❌ Cannot resolve Telegram API hostname.")
        print("   Possible causes:")
        print("   - DNS server issues")
        print("   - Telegram is blocked at DNS level")
        print("   Solutions:")
        print("   - Try using Google DNS (8.8.8.8)")
        print("   - Use a VPN")
    elif not results.get('telegram_tcp'):
        print("❌ Cannot connect to Telegram API (TCP).")
        print("   Possible causes:")
        print("   - Firewall blocking port 443")
        print("   - ISP blocking Telegram")
        print("   - Network routing issues")
        print("   Solutions:")
        print("   - Check firewall settings")
        print("   - Use a VPN")
        print("   - Contact your ISP")
    elif not results.get('telegram_https'):
        print("❌ Cannot connect to Telegram API (HTTPS).")
        print("   Possible causes:")
        print("   - SSL/TLS handshake issues")
        print("   - Proxy/Firewall blocking HTTPS")
        print("   - Telegram API temporarily down")
        print("   Solutions:")
        print("   - Wait and retry")
        print("   - Use a VPN")
        print("   - Check SSL certificates")
    else:
        print("⚠️  Some tests failed but basic connectivity works.")
        print("   The bot might work with reduced functionality.")

    # Recommendations
    print_header("💡 Recommendations")

    if not results.get('telegram_https'):
        print("For macOS users:")
        print("1. Check if you're behind a corporate firewall")
        print("2. Try disabling firewall temporarily:")
        print("   System Preferences → Security → Firewall")
        print("3. Try using a VPN (ProtonVPN, Mullvad, etc.)")
        print("4. Check if Telegram Desktop app works")
        print("\nFor proxy configuration, add to .env:")
        print("   HTTPS_PROXY=http://your-proxy:port")
        print("   HTTP_PROXY=http://your-proxy:port")

    print("=" * 60)

    return 0 if passed == total else 1

if __name__ == "__main__":
    sys.exit(main())
