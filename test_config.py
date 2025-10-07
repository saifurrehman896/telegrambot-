#!/usr/bin/env python3
"""
Configuration Test Script
Tests if all required configurations are properly set
"""

import os
import sys
from dotenv import load_dotenv
from pymongo import MongoClient
import logging

# Setup logging
logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

def test_env_variables():
    """Test if all required environment variables are set"""
    logger.info("Testing environment variables...")
    load_dotenv()

    required_vars = [
        "TELEGRAM_TOKEN",
        "MONGO_URI",
        "X_LOGIN_USER",
        "X_LOGIN_PASS",
        "ADMINS"
    ]

    missing = []
    for var in required_vars:
        value = os.getenv(var)
        if value:
            # Mask sensitive values
            if "TOKEN" in var or "PASS" in var or "URI" in var:
                display_value = value[:10] + "..." if len(value) > 10 else "***"
            else:
                display_value = value
            logger.info(f"✅ {var} = {display_value}")
        else:
            logger.error(f"❌ {var} is missing!")
            missing.append(var)

    return len(missing) == 0

def test_mongodb_connection():
    """Test MongoDB connection"""
    logger.info("\nTesting MongoDB connection...")
    try:
        load_dotenv()
        mongo_uri = os.getenv("MONGO_URI")

        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
        client.server_info()

        db = client['broke_bot']

        # Count documents
        users_count = db.users.count_documents({})
        tasks_count = db.tasks.count_documents({})
        claims_count = db.claims.count_documents({})

        logger.info(f"✅ Connected to MongoDB successfully")
        logger.info(f"   Users: {users_count}")
        logger.info(f"   Tasks: {tasks_count}")
        logger.info(f"   Claims: {claims_count}")

        return True
    except Exception as e:
        logger.error(f"❌ MongoDB connection failed: {e}")
        return False

def test_chrome_availability():
    """Test if Chrome/Chromium is available"""
    logger.info("\nTesting Chrome/Chromium availability...")
    import shutil

    browsers = [
        ("chromium-browser", "/snap/bin/chromium"),
        ("chromium", "/usr/bin/chromium"),
        ("google-chrome", "/usr/bin/google-chrome")
    ]

    found = False
    for browser_name, browser_path in browsers:
        if shutil.which(browser_name):
            logger.info(f"✅ Found {browser_name} at {shutil.which(browser_name)}")
            found = True
        elif os.path.exists(browser_path):
            logger.info(f"✅ Found browser at {browser_path}")
            found = True

    if not found:
        logger.warning("⚠️  No Chrome/Chromium browser found - Selenium may not work")
        logger.info("   Install with: sudo apt-get install chromium-browser")
        return False

    return True

def test_cookie_file():
    """Check cookie file status"""
    from datetime import datetime
    logger.info("\nChecking cookie file...")
    if os.path.exists("twitter_cookies.pkl"):
        mtime = os.path.getmtime("twitter_cookies.pkl")
        logger.info(f"✅ Cookie file exists (last modified: {datetime.fromtimestamp(mtime)})")
    else:
        logger.info("ℹ️  No cookie file found (will login on first run)")
    return True

def main():
    """Run all tests"""
    logger.info("=" * 60)
    logger.info("🔍 Bot Configuration Test")
    logger.info("=" * 60)

    results = {
        "Environment Variables": test_env_variables(),
        "MongoDB Connection": test_mongodb_connection(),
        "Chrome Browser": test_chrome_availability(),
        "Cookie File": test_cookie_file()
    }

    logger.info("\n" + "=" * 60)
    logger.info("📊 Test Results Summary")
    logger.info("=" * 60)

    all_passed = True
    for test_name, result in results.items():
        status = "✅ PASS" if result else "❌ FAIL"
        logger.info(f"{status} - {test_name}")
        if not result:
            all_passed = False

    logger.info("=" * 60)

    if all_passed:
        logger.info("✅ All tests passed! Bot should be ready to run.")
        logger.info("   Start the bot with: python3 bot.py")
        return 0
    else:
        logger.error("❌ Some tests failed. Please fix the issues above.")
        return 1

if __name__ == "__main__":
    sys.exit(main())
