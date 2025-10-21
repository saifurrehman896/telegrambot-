# 🤖 Broke Bot - Complete Startup Guide

## 📋 Overview
This Telegram bot project includes a main bot service and an admin dashboard for managing tasks and users. **v7.py** is the latest, updated, and fully working version of the bot.

## 🚀 Quick Start

### Prerequisites
1. **Python 3.8+** installed on your system
2. **MongoDB** database (connection string required)
3. **Telegram Bot Token** (from @BotFather)
4. **Chrome/Chromium browser** (for Twitter automation)

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Environment Configuration
1. Copy the example environment file:
   ```bash
   cp env.example .env
   ```
2. Edit `.env` file with your configuration:
   - `TELEGRAM_TOKEN`: Your bot token from BotFather
   - `MONGO_URI`: Your MongoDB connection string  
   - `ADMINS`: Comma-separated admin user IDs
   - `X_BEARER_TOKEN`: Twitter/X API bearer token
   - `BOT_WALLET`: Solana wallet address for payments
   - Other settings as needed

### 3. Start Both Services

#### Option A: Simple Startup (Recommended)
```bash
python start_both.py
```
This will start both the bot and admin dashboard simultaneously.

#### Option B: Advanced Service Manager
```bash
python start_services.py
```
This includes process monitoring and auto-restart capabilities.

#### Option C: Manual Startup
Start each service separately in different terminal windows:

**Terminal 1 - Admin Dashboard:**
```bash
python admin_dashboard.py
```

**Terminal 2 - Telegram Bot:**
```bash
python v7.py
```

## 🌐 Access Information

### Admin Dashboard
- **URL**: `http://localhost:8000`
- **External Access**: `http://YOUR_SERVER_IP:8000`
- **Default Port**: 8000 (configurable via `DASH_PORT` environment variable)

### Telegram Bot
- Find your bot on Telegram using the username you set with @BotFather
- Start conversation with `/start` command
- Admins have access to additional commands and features

## 📁 File Structure & Descriptions

### Main Files
- **`v7.py`** ⭐ - **Latest updated and working bot version** (main bot service)
- **`admin_dashboard.py`** - Web-based admin panel for managing bot
- **`start_both.py`** - Simple launcher for both services
- **`start_services.py`** - Advanced service manager with monitoring

### Configuration Files
- **`.env`** - Environment variables (create from `env.example`)
- **`requirements.txt`** - Python dependencies
- **`env.example`** - Environment variables template

### Legacy Files (Not Used)
- `bot.py`, `v2_bot.py`, `v3_bot.py`, `v4_bot.py`, `v5.py`, `v6.py` - Previous versions
- `unified_app.py` - Alternative implementation

### Utility Files
- **`spl_payouts.py`** - Solana SPL token payout service
- **`check_admin_wallet.py`** - Wallet verification utility
- **`check_network.py`** - Network connectivity checker
- **`test_*.py`** - Testing utilities

## 🔧 Admin Dashboard Features

### Access the Admin Panel
1. Start the services using one of the startup methods above
2. Open your browser and go to `http://localhost:8000`
3. The dashboard provides:
   - 👥 **User Management**: View all bot users and their stats
   - 📝 **Task Management**: Create, edit, and manage Twitter engagement tasks
   - 💰 **Claims Monitoring**: Track and manage reward claims
   - 📊 **Analytics**: View engagement statistics
   - 🚀 **Broadcast**: Send messages to all users
   - ⚙️ **Settings**: Configure bot parameters

### Creating New Tasks
1. Go to the "Create Task" section
2. Enter the Twitter/X post URL
3. Set the reward amount (in $BROKE tokens)
4. The task will be automatically broadcast to all bot users

## 🤖 Bot Commands & Usage

### For Regular Users
- `/start` - Initialize bot and register
- `/balance` - Check current $BROKE token balance
- `/tasks` - View available engagement tasks
- `/claim` - Claim rewards for completed tasks

### For Admins
- All user commands plus:
- `/admin` - Access admin panel
- `/stats` - View bot statistics
- `/broadcast <message>` - Send message to all users

## ⚙️ Configuration Details

### Required Environment Variables
```env
TELEGRAM_TOKEN=your_bot_token_here
MONGO_URI=your_mongodb_connection_string
ADMINS=123456789,987654321
X_BEARER_TOKEN=your_twitter_bearer_token
BOT_WALLET=your_solana_wallet_address
GROUP_ID=your_telegram_group_id
```

### Optional Variables
```env
DASH_PORT=8000                    # Admin dashboard port
SOLANA_RPC_URL=https://api.mainnet-beta.solana.com
BROKE_TOKEN_MINT=Ga4oZoNRLkZkruJpS8NLwa8DJCwKP9hbTBSNDQZ9V43v
BROKE_TOKEN_DECIMALS=9
X_LOGIN_USER=your_twitter_username
X_LOGIN_PASS=your_twitter_password
```

## 🔍 Troubleshooting

### Common Issues

#### Services Won't Start
1. Check if all dependencies are installed: `pip install -r requirements.txt`
2. Verify `.env` file exists and has correct values
3. Ensure MongoDB is accessible
4. Check if ports are already in use

#### Bot Not Responding
1. Verify `TELEGRAM_TOKEN` is correct
2. Check bot permissions with @BotFather
3. Ensure `/start` command is sent first
4. Check console logs for errors

#### Admin Dashboard Not Accessible
1. Confirm dashboard is running (check console output)
2. Try `http://127.0.0.1:8000` instead of localhost
3. Check firewall settings
4. Verify `DASH_PORT` environment variable

#### Chrome/Twitter Issues
1. Install Chrome/Chromium browser
2. Check internet connectivity
3. Verify Twitter credentials in `.env`
4. Update Chrome to latest version

## 🚦 Service Status Indicators

When services start successfully, you'll see:
```
🚀 Starting Broke Bot Services...
==================================================
🌐 Starting Admin Dashboard...
✅ Admin Dashboard started successfully
🤖 Starting Telegram Bot...
✅ Telegram Bot started successfully
✅ Both services started!
📊 Admin Dashboard: http://0.0.0.0:8000
🤖 Telegram Bot: Running...

Press Ctrl+C to stop both services
```

## 🛑 Stopping Services

To stop all services:
- Press `Ctrl+C` in the terminal where services are running
- Services will shut down gracefully

## 📝 Important Notes

1. **v7.py is the current working version** - Use this for the bot service
2. Always start with `start_both.py` for simplest setup
3. Admin dashboard is accessible from any IP on port 8000
4. Keep your `.env` file secure and never commit it to version control
5. MongoDB connection is required for the bot to function
6. Chrome browser is needed for Twitter automation features

## 🆘 Support

If you encounter issues:
1. Check the console logs for error messages
2. Verify all environment variables are set correctly
3. Ensure all dependencies are installed
4. Check network connectivity to MongoDB and Telegram servers

---

**Version**: v7 (Latest Updated Working Version)  
**Last Updated**: October 2024
