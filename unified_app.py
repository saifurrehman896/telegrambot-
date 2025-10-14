#!/usr/bin/env python3
"""
Unified application that runs both admin dashboard and telegram bot
in a single process with proper threading
"""
import logging
import os
import sys
import time
import threading
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('unified_app.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

def start_admin_dashboard():
    """Start the admin dashboard in a separate thread"""
    try:
        logger.info("🌐 Starting Admin Dashboard...")
        
        # Import and configure Flask app
        from admin_dashboard import app as dashboard_app
        
        # Get port from environment or use default
        port = int(os.getenv("DASH_PORT", "8000"))
        
        logger.info(f"📊 Admin Dashboard starting on port {port}")
        dashboard_app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
        
    except Exception as e:
        logger.error(f"❌ Error starting admin dashboard: {e}")
        raise

def start_telegram_bot():
    """Start the telegram bot in a separate thread"""
    try:
        logger.info("🤖 Starting Telegram Bot...")
        
        # Import the main function from v4_bot
        from v4_bot import main as bot_main
        
        # Run the bot
        bot_main()
        
    except Exception as e:
        logger.error(f"❌ Error starting telegram bot: {e}")
        raise

def main():
    """Main function to orchestrate both services"""
    try:
        print("🚀 Starting Broke Bot Unified Application...")
        print("=" * 60)
        
        # Validate environment variables
        required_vars = ["TELEGRAM_TOKEN", "MONGO_URI"]
        missing_vars = [var for var in required_vars if not os.getenv(var)]
        
        if missing_vars:
            logger.error(f"❌ Missing required environment variables: {missing_vars}")
            sys.exit(1)
        
        # Start admin dashboard in a separate thread
        dashboard_thread = threading.Thread(
            target=start_admin_dashboard, 
            daemon=True,
            name="AdminDashboard"
        )
        
        # Start telegram bot in a separate thread
        bot_thread = threading.Thread(
            target=start_telegram_bot,
            daemon=True, 
            name="TelegramBot"
        )
        
        # Start both threads
        dashboard_thread.start()
        logger.info("📊 Admin Dashboard thread started")
        
        # Wait a moment for dashboard to initialize
        time.sleep(3)
        
        bot_thread.start()
        logger.info("🤖 Telegram Bot thread started")
        
        print("✅ Both services started successfully!")
        print(f"📊 Admin Dashboard: http://localhost:{os.getenv('DASH_PORT', '8000')}")
        print("🤖 Telegram Bot: Running and polling...")
        print("\nPress Ctrl+C to stop all services")
        print("-" * 60)
        
        # Keep the main thread alive
        try:
            while True:
                time.sleep(1)
                
                # Check if threads are still alive
                if not dashboard_thread.is_alive():
                    logger.error("❌ Admin Dashboard thread died!")
                    break
                    
                if not bot_thread.is_alive():
                    logger.error("❌ Telegram Bot thread died!")
                    break
                    
        except KeyboardInterrupt:
            logger.info("🛑 Received shutdown signal...")
            
    except Exception as e:
        logger.error(f"❌ Fatal error in unified application: {e}")
        sys.exit(1)
        
    finally:
        logger.info("✅ Unified application stopped")

if __name__ == "__main__":
    main()
