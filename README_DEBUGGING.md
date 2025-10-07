# Bot Debugging & Logging Documentation

## Quick Start

### 1. Test Configuration
Before running the bot, test your configuration:
```bash
source venv/bin/activate
python3 test_config.py
```

### 2. Run the Bot
```bash
source venv/bin/activate
python3 bot.py
```

### 3. Monitor Logs
In a separate terminal:
```bash
tail -f bot.log
```

## What's New

### Enhanced Logging
The bot now logs everything to both console and `bot.log` file:

- **User actions**: Registration, balance checks, task verifications
- **Admin actions**: Task creation, broadcasts
- **Database operations**: Queries, updates, connection status
- **Selenium operations**: Browser init, navigation, element finding
- **Errors**: Full stack traces with context

### Better Error Handling
Every function now has:
- Try-except blocks with specific error logging
- User-friendly error messages
- Proper cleanup (e.g., closing browser drivers)
- Input validation

### Environment Validation
The bot validates all required settings on startup:
- Telegram token
- MongoDB connection
- X (Twitter) credentials
- Admin user IDs

### Improved Verification
Task verification now includes:
- Step-by-step logging
- Duplicate claim prevention
- Better error messages
- Detailed verification results

## Log Files

### bot.log
Main log file containing all bot activities. Includes:
- Timestamps
- Log levels (INFO, WARNING, ERROR, DEBUG)
- Context (user IDs, task IDs, etc.)
- Full error stack traces

**Example log entries:**
```
2025-10-07 10:30:15,123 - INFO - /start command from user 12345 (@username)
2025-10-07 10:30:16,456 - INFO - Registering user 12345 with X username: @testuser
2025-10-07 10:30:20,789 - INFO - Verification request for task #1 from user 12345
2025-10-07 10:30:45,321 - INFO - ✅ Verification successful for user 12345 on task #1
```

## Useful Commands

### View recent activity
```bash
tail -n 100 bot.log
```

### Follow logs in real-time
```bash
tail -f bot.log
```

### Search for errors
```bash
grep "ERROR" bot.log
```

### Search for specific user
```bash
grep "user 12345" bot.log
```

### Search for verifications
```bash
grep "Verification" bot.log
```

### Count today's verifications
```bash
grep "$(date +%Y-%m-%d)" bot.log | grep "Verification successful" | wc -l
```

### View only warnings and errors
```bash
grep -E "WARNING|ERROR" bot.log
```

## Debugging Common Issues

### Bot Won't Start
1. Check environment variables:
   ```bash
   python3 test_config.py
   ```
2. View startup logs:
   ```bash
   head -n 50 bot.log
   ```

### Verification Failures
1. Check X credentials:
   ```bash
   grep "X_LOGIN" bot.log
   ```
2. View verification process:
   ```bash
   grep "Step 1\|Step 2\|Verification results" bot.log
   ```
3. Delete cookies to force re-login:
   ```bash
   rm twitter_cookies.pkl
   ```

### Database Issues
1. Test connection:
   ```bash
   python3 test_config.py
   ```
2. View database logs:
   ```bash
   grep "MongoDB" bot.log
   ```

## Files Reference

### Configuration Files
- `.env` - Environment variables (NEVER commit this!)
- `requirements.txt` - Python dependencies
- `twitter_cookies.pkl` - Saved X/Twitter session cookies

### Code Files
- `bot.py` - Main bot code (now with comprehensive logging)
- `test_config.py` - Configuration testing script

### Documentation
- `README_DEBUGGING.md` - This file
- `DEBUG_IMPROVEMENTS.md` - Summary of improvements
- `TROUBLESHOOTING.md` - Troubleshooting guide

### Log Files
- `bot.log` - Main application log (auto-created)

## Log Levels

### INFO
Normal operations - user commands, successful actions
```
INFO - /start command from user 12345
INFO - ✅ Task #1 created successfully
```

### DEBUG
Detailed technical information
```
DEBUG - Navigating to https://x.com/username
DEBUG - Found 5 tweets
```

### WARNING
Non-critical issues that should be reviewed
```
WARNING - Unregistered user tried to verify task
WARNING - No retweet found for @username
```

### ERROR
Critical errors requiring attention
```
ERROR - ❌ Failed to connect to MongoDB
ERROR - Verification error for user 12345: Connection timeout
```

## Best Practices

### 1. Monitor Logs Regularly
Check `bot.log` at least once daily for errors or warnings.

### 2. Rotate Logs
If `bot.log` gets too large (>100MB), archive and start fresh:
```bash
mv bot.log bot.log.$(date +%Y%m%d)
```

### 3. Test Before Deploying
Always run `test_config.py` after making changes:
```bash
python3 test_config.py
```

### 4. Keep Backups
Backup your `.env` file and database regularly.

### 5. Review Verification Logs
Periodically check verification success rates:
```bash
grep "Verification" bot.log | grep -c "successful"
grep "Verification" bot.log | grep -c "failed"
```

## Production Deployment

For production, consider:

1. **Log Rotation**: Use `logrotate` to manage log files
2. **Monitoring**: Set up alerts for ERROR level logs
3. **Metrics**: Track verification success rates, user growth
4. **Backups**: Regular MongoDB backups
5. **Process Management**: Use `systemd` or `supervisor` to keep bot running

### Example systemd service
```ini
[Unit]
Description=Broke Task Bot
After=network.target

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/TGBotForX
Environment=PATH=/path/to/TGBotForX/venv/bin
ExecStart=/path/to/TGBotForX/venv/bin/python3 bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

## Support

If you encounter issues:
1. Check `bot.log` for errors
2. Review [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
3. Run configuration test: `python3 test_config.py`
4. Check environment variables in `.env`

## Version History

### v2.0 - Debug Enhanced (Current)
- ✅ Comprehensive logging system
- ✅ Better error handling
- ✅ Environment validation
- ✅ Configuration test script
- ✅ Fixed duplicate headless Chrome argument
- ✅ Improved user registration flow
- ✅ Enhanced verification logging
- ✅ Added duplicate claim prevention

### v1.0 - Initial Version
- Basic bot functionality
- Task creation and verification
- User registration
