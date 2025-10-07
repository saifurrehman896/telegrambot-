# Troubleshooting Guide

## Quick Diagnostics

### Check if bot is running properly
```bash
tail -n 50 bot.log
```
Look for: `🤖 Bot is now running and polling for updates...`

### Check for recent errors
```bash
grep "ERROR" bot.log | tail -n 20
```

### Check for specific user issues
```bash
grep "user TELEGRAM_ID" bot.log
```

## Common Issues & Solutions

### 1. Bot Won't Start

**Symptoms**: Bot exits immediately or shows connection errors

**Check**:
```bash
grep "TELEGRAM_TOKEN\|MONGO_URI\|X_LOGIN" bot.log
```

**Solutions**:
- Verify `.env` file exists and has all required variables
- Check MongoDB URI is correct and database is accessible
- Ensure X (Twitter) credentials are valid

### 2. MongoDB Connection Failed

**Symptoms**: `Failed to connect to MongoDB` in logs

**Check**:
```bash
grep "MongoDB" bot.log
```

**Solutions**:
- Verify MONGO_URI in `.env`
- Check network connectivity
- Verify MongoDB cluster is running
- Check IP whitelist in MongoDB Atlas

### 3. Chrome Driver Issues

**Symptoms**: `Failed to initialize Chrome driver` in logs

**Check**:
```bash
grep "Chrome driver" bot.log
```

**Solutions**:
```bash
# Check if Chrome/Chromium is installed
which chromium
which chromium-browser
which google-chrome

# Install if missing (Ubuntu)
sudo apt-get install chromium-browser

# Check ChromeDriver
which chromedriver
```

### 4. Verification Always Failing

**Symptoms**: Users can't verify tasks, logs show verification failures

**Check**:
```bash
grep "Verification request\|Verification results" bot.log | tail -n 50
```

**Debug Steps**:
1. Check if Twitter cookies are valid:
   ```bash
   ls -la twitter_cookies.pkl
   ```
2. Check Selenium logs for navigation issues
3. Test X (Twitter) credentials manually
4. Check if user's X username is correct

**Solutions**:
- Delete `twitter_cookies.pkl` to force re-login
- Update X_LOGIN_USER and X_LOGIN_PASS in `.env`
- Verify the task URL is a valid X/Twitter URL

### 5. Tasks Not Broadcasting to Users

**Symptoms**: Admin creates task but users don't receive it

**Check**:
```bash
grep "add_task\|Task broadcast" bot.log | tail -n 20
```

**Solutions**:
- Check if users are registered in database
- Verify bot has permission to message users
- Check `failed_count` in broadcast logs

### 6. User Registration Not Working

**Symptoms**: Users can't register or get error messages

**Check**:
```bash
grep "register\|Registering user" bot.log | tail -n 30
```

**Solutions**:
- Check MongoDB connection
- Verify users collection exists
- Check for duplicate telegram_id in database

## Log Patterns to Watch For

### Normal Operations
```
INFO - /start command from user 12345
INFO - Registering user 12345 with X username: @testuser
INFO - ✅ MongoDB connection successful
INFO - ✅ Chrome driver initialized successfully
```

### Warning Signs
```
WARNING - Unregistered user 12345 tried to verify task
WARNING - No tweet with keyword '$Broke' found for @username
ERROR - Failed to initialize Chrome driver
ERROR - ❌ Failed to connect to MongoDB
```

## Performance Monitoring

### Check verification times
```bash
grep "Step 1\|Step 2\|Verification results" bot.log | tail -n 30
```

### Count daily verifications
```bash
grep "$(date +%Y-%m-%d)" bot.log | grep "Verification successful" | wc -l
```

### Check task broadcast performance
```bash
grep "Task broadcast complete" bot.log | tail -n 10
```

## Database Checks

### Connect to MongoDB and check data
```python
from pymongo import MongoClient
import os
from dotenv import load_dotenv

load_dotenv()
client = MongoClient(os.getenv("MONGO_URI"))
db = client['broke_bot']

# Check users
print(f"Total users: {db.users.count_documents({})}")
print(f"Users with X username: {db.users.count_documents({'x_username': {'$exists': True}})}")

# Check tasks
print(f"Total tasks: {db.tasks.count_documents({})}")

# Check claims
for task in db.tasks.find():
    claims = db.claims.find_one({"task_id": task["task_id"]})
    print(f"Task {task['task_id']}: {len(claims.get('telegram_ids', []))} claims")
```

## Testing the Bot

### 1. Test Basic Commands
```
/start
/balance
/support
/register
```

### 2. Test Admin Functions (as admin user)
```
/add_task https://x.com/username/status/123456789 10
```

### 3. Test Verification
1. Create a task as admin
2. Go to the tweet and comment "$Broke"
3. Retweet the tweet
4. Click "Verify" button in Telegram

## Environment Variables Checklist

- [ ] TELEGRAM_TOKEN - Valid bot token from @BotFather
- [ ] MONGO_URI - MongoDB connection string with credentials
- [ ] X_LOGIN_USER - Valid X/Twitter username
- [ ] X_LOGIN_PASS - Valid X/Twitter password
- [ ] ADMINS - Comma-separated list of admin Telegram IDs
- [ ] BOT_WALLET - Wallet address (if using payments)
- [ ] ADMIN_PRIVATE_KEY - Private key array (if using blockchain)

## Getting Help

If issues persist:
1. Collect relevant logs: `grep "ERROR" bot.log > errors.txt`
2. Note the exact error message and timestamp
3. Check if issue is reproducible
4. Review recent code changes
5. Check Telegram Bot API status
6. Verify X/Twitter API availability

## Maintenance Tasks

### Daily
- Check error logs: `grep "ERROR" bot.log`
- Monitor verification success rate

### Weekly
- Rotate logs if file gets too large
- Clean up old cookies if login issues persist
- Check MongoDB storage usage

### Monthly
- Review and archive old logs
- Update dependencies if needed
- Test all features end-to-end
