#!/usr/bin/env python3
"""
Simple startup script to run both admin dashboard and telegram bot
"""
import subprocess
import sys
import time
import os
from threading import Thread

def run_dashboard():
    """Run the admin dashboard"""
    try:
        print("🌐 Starting Admin Dashboard...")
        subprocess.run([sys.executable, "admin_dashboard.py"], check=True)
    except KeyboardInterrupt:
        print("📊 Admin Dashboard stopped")
    except Exception as e:
        print(f"❌ Error running dashboard: {e}")

def run_bot():
    """Run the telegram bot"""
    try:
        print("🤖 Starting Telegram Bot...")
        subprocess.run([sys.executable, "v4_bot.py"], check=True)
    except KeyboardInterrupt:
        print("🤖 Telegram Bot stopped")
    except Exception as e:
        print(f"❌ Error running bot: {e}")

if __name__ == "__main__":
    print("🚀 Starting Broke Bot Services...")
    print("=" * 50)
    
    # Start both services in separate threads
    dashboard_thread = Thread(target=run_dashboard, daemon=True)
    bot_thread = Thread(target=run_bot, daemon=True)
    
    try:
        # Start both threads
        dashboard_thread.start()
        time.sleep(2)  # Give dashboard time to start
        bot_thread.start()
        
        print("✅ Both services started!")
        print("📊 Admin Dashboard: http://0.0.0.0:8000 (accessible from any IP)")
        print("🤖 Telegram Bot: Running...")
        print("\nPress Ctrl+C to stop both services")
        
        # Wait for both threads
        dashboard_thread.join()
        bot_thread.join()
        
    except KeyboardInterrupt:
        print("\n🛑 Stopping all services...")
        print("✅ Services stopped successfully!")
