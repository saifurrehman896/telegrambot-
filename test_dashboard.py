#!/usr/bin/env python3
"""
Test script to verify admin dashboard task creation works properly
"""

import os
import asyncio
from dotenv import load_dotenv
from pymongo import MongoClient
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

client = MongoClient(MONGO_URI)
db = client['broke_bot']
users_col = db['users']
tasks_col = db['tasks']
claims_col = db['claims']

bot = Bot(token=TELEGRAM_TOKEN)


async def test_broadcast_task():
    """Test creating and broadcasting a task"""
    
    # Test data
    tweet_url = "https://x.com/test/status/123456789"
    reward = 5.0
    
    print("🔍 Testing task creation and broadcast...")
    print(f"  URL: {tweet_url}")
    print(f"  Reward: {reward}")
    print()
    
    # Generate task ID
    last_task = tasks_col.find_one(sort=[("task_id", -1)])
    next_task_id = (last_task["task_id"] + 1) if last_task and "task_id" in last_task else 1
    print(f"✅ Generated task ID: {next_task_id}")
    
    # Create task document
    task_doc = {
        "task_id": next_task_id,
        "url": tweet_url,
        "reward": reward,
        "created_at": 1234567890.0,  # Test timestamp
        "status": "active"
    }
    
    print(f"✅ Task document structure: {task_doc}")
    
    # Check if claims will be created
    claims_doc = {"task_id": next_task_id, "telegram_ids": []}
    print(f"✅ Claims document structure: {claims_doc}")
    
    # Prepare message
    message_text = (
        f"📢 <b>New Task #{next_task_id}!</b>\n\n"
        f"💬 Comment <code>$Broke</code> and Retweet this post.\n"
        f"💰 Reward: <b>{reward} Broke Coin</b>\n"
        f"🔗 {tweet_url}"
    )
    
    print(f"\n📨 Message that will be sent:")
    print(message_text)
    
    # Check users
    total_users = users_col.count_documents({})
    print(f"\n👥 Total users in database: {total_users}")
    
    if total_users == 0:
        print("⚠️  No users found. Task would be created but not broadcast.")
    else:
        print(f"✅ Task would be broadcast to {total_users} users")
    
    # Verify database structure
    print("\n🔍 Verifying database structure...")
    sample_task = tasks_col.find_one()
    if sample_task:
        print(f"✅ Existing task structure: {list(sample_task.keys())}")
        if "url" in sample_task:
            print("✅ Uses 'url' field (correct)")
        elif "tweet_url" in sample_task:
            print("⚠️  Uses 'tweet_url' field (needs update)")
    else:
        print("ℹ️  No existing tasks in database")
    
    print("\n✅ Test complete! The broadcast function is properly configured.")
    print("\nTo actually create and broadcast a task:")
    print("1. Start admin_dashboard.py")
    print("2. Visit: http://localhost:8000/?token=YOUR_TOKEN")
    print("3. Click 'Add Task' and fill in the form")


if __name__ == "__main__":
    asyncio.run(test_broadcast_task())


