# Network Issues & Solutions

## Problem
The bot cannot connect to Telegram API due to SSL/TLS handshake timeout.

## Diagnosis Results
```
✅ SSL Configuration - OK
✅ Internet Connection - OK
✅ DNS Resolution - OK
✅ TCP Connection - OK
❌ HTTPS/TLS Handshake - FAILED
```

This means your network can reach Telegram's servers, but the SSL/TLS connection is failing or timing out.

## Common Causes

### 1. Firewall Blocking
- macOS Firewall or third-party firewall blocking Python
- Corporate firewall blocking Telegram
- ISP blocking or throttling Telegram

### 2. SSL/TLS Issues
- SSL certificate verification problems
- TLS protocol mismatch
- Man-in-the-middle proxy interfering

### 3. Network Congestion
- Slow network causing handshake timeout
- Unstable connection

## Solutions

### Solution 1: Use a VPN (Recommended)

If Telegram is blocked or throttled in your region:

1. **Install a VPN**:
   - ProtonVPN (free tier available)
   - Mullvad VPN
   - NordVPN
   - Any trusted VPN service

2. **Connect to VPN** and run bot again

### Solution 2: Configure Proxy

If you have a SOCKS5 or HTTP proxy:

1. **Add to `.env` file**:
   ```env
   PROXY_URL=socks5://127.0.0.1:1080
   # or for HTTP proxy:
   # PROXY_URL=http://proxy-server:port
   ```

2. **For authenticated proxy**:
   ```env
   PROXY_URL=socks5://username:password@proxy-server:1080
   ```

3. **Run bot again**

### Solution 3: Check Firewall Settings

#### On macOS:
1. Open **System Preferences** → **Security & Privacy** → **Firewall**
2. Click **Firewall Options**
3. Add Python to allowed apps
4. Or temporarily disable firewall to test

#### Allow Python through firewall:
```bash
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --add /usr/local/bin/python3
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --unblock /usr/local/bin/python3
```

### Solution 4: Use HTTP Polling (Less Secure)

If all else fails, you can disable SSL verification (NOT RECOMMENDED for production):

Create a custom bot launcher `bot_insecure.py`:
```python
import ssl
import certifi

# Disable SSL verification (USE AT YOUR OWN RISK)
ssl._create_default_https_context = ssl._create_unverified_context

# Import and run main bot
from bot import main
main()
```

### Solution 5: Wait and Retry

Sometimes Telegram API has temporary issues:
```bash
# Try running the bot a few times
python3 bot.py
# Wait 30 seconds
python3 bot.py
```

### Solution 6: Check if Telegram is Down

Visit: https://downdetector.com/status/telegram/

### Solution 7: Use Different Network

- Try mobile hotspot
- Try different WiFi network
- Use cellular data via tethering

## Testing Your Connection

### 1. Run Network Diagnostic:
```bash
python3 check_network.py
```

### 2. Test Telegram API manually:
```bash
curl -v https://api.telegram.org
```

### 3. Test with Python:
```python
import urllib.request
url = "https://api.telegram.org"
try:
    response = urllib.request.urlopen(url, timeout=10)
    print(f"Success: {response.status}")
except Exception as e:
    print(f"Failed: {e}")
```

## For Your Specific Case

Based on the diagnostic:
- ✅ Your internet works
- ✅ You can reach Telegram servers (TCP port 443)
- ❌ SSL handshake is failing

**Most Likely Causes**:
1. ISP or firewall interfering with SSL
2. Telegram being blocked/throttled
3. Network instability

**Best Solutions for You**:
1. **Use a VPN** (easiest and most reliable)
2. Configure a proxy if you have one
3. Try a different network (mobile hotspot)

## Quick VPN Setup (Free)

### ProtonVPN (Free Option):
```bash
# Install ProtonVPN
brew install --cask protonvpn

# Or download from: https://protonvpn.com/download
```

Then:
1. Create free account
2. Connect to any free server
3. Run bot again

### Alternative: ssh tunnel as SOCKS proxy

If you have access to a remote server:
```bash
# Create SOCKS proxy on port 1080
ssh -D 1080 -N user@your-server.com

# In .env add:
PROXY_URL=socks5://127.0.0.1:1080
```

## Still Not Working?

### Last Resort Options:

1. **Use Webhook Instead of Polling**:
   - Requires public server with HTTPS
   - More complex setup
   - See: https://github.com/python-telegram-bot/python-telegram-bot/wiki/Webhooks

2. **Deploy to Cloud**:
   - Deploy bot to cloud provider (AWS, DigitalOcean, Heroku)
   - Cloud providers usually don't have Telegram blocked

3. **Use Telegram Bot API Server**:
   - Run your own Telegram Bot API server
   - More complex but bypasses some restrictions
   - See: https://github.com/tdlib/telegram-bot-api

## Environment Variable Reference

Add these to your `.env` file as needed:

```env
# Proxy configuration (choose one)
PROXY_URL=socks5://127.0.0.1:1080
# or
PROXY_URL=http://proxy-server:8080
# or authenticated
PROXY_URL=socks5://user:pass@proxy:1080

# HTTP/HTTPS proxy (alternative method)
HTTP_PROXY=http://proxy:8080
HTTPS_PROXY=http://proxy:8080
```

## Need Help?

1. Run diagnostic: `python3 check_network.py`
2. Check bot logs: `tail -f bot.log`
3. Try with VPN first
4. Check [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## macOS Specific Issues

### If using corporate Mac:
- Check if MDM (Mobile Device Management) is blocking
- Ask IT department about Telegram/bot access

### If using personal Mac:
- Check "Little Snitch" or other network monitors
- Disable any antivirus network protection temporarily
- Check `/var/log/system.log` for firewall blocks

## Production Deployment

For production, consider:
1. Deploying to a VPS (DigitalOcean, Linode, AWS)
2. Using a reliable proxy service
3. Setting up webhook instead of polling
4. Using a cloud provider with good Telegram connectivity

## Summary

| Solution | Difficulty | Effectiveness | Cost |
|----------|-----------|---------------|------|
| VPN | Easy | High | Free/Paid |
| Proxy | Medium | High | Varies |
| Different Network | Easy | High | Free |
| Firewall Config | Easy | Medium | Free |
| Cloud Deployment | Hard | Very High | Paid |

**Recommended**: Start with VPN or trying a different network.
