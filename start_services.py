#!/usr/bin/env python3
"""
Service manager that starts both admin dashboard and telegram bot
using subprocess for better isolation and control
"""
import subprocess
import sys
import time
import signal
import os
from typing import List, Optional

class ServiceManager:
    def __init__(self):
        self.processes: List[subprocess.Popen] = []
        self.running = False
        
    def start_dashboard(self) -> subprocess.Popen:
        """Start the admin dashboard as a subprocess"""
        try:
            print("🌐 Starting Admin Dashboard...")
            process = subprocess.Popen(
                [sys.executable, "admin_dashboard.py"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1
            )
            
            # Give it a moment to start
            time.sleep(2)
            
            if process.poll() is None:
                print("✅ Admin Dashboard started successfully")
                return process
            else:
                print("❌ Admin Dashboard failed to start")
                return None
                
        except Exception as e:
            print(f"❌ Error starting dashboard: {e}")
            return None
    
    def start_bot(self) -> subprocess.Popen:
        """Start the telegram bot as a subprocess"""
        try:
            print("🤖 Starting Telegram Bot...")
            process = subprocess.Popen(
                [sys.executable, "v4_bot.py"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1
            )
            
            # Give it a moment to start
            time.sleep(3)
            
            if process.poll() is None:
                print("✅ Telegram Bot started successfully")
                return process
            else:
                print("❌ Telegram Bot failed to start")
                return None
                
        except Exception as e:
            print(f"❌ Error starting bot: {e}")
            return None
    
    def start_all(self):
        """Start both services"""
        print("🚀 Starting Broke Bot Services...")
        print("=" * 50)
        
        # Start dashboard
        dashboard_process = self.start_dashboard()
        if dashboard_process:
            self.processes.append(dashboard_process)
        
        # Start bot
        bot_process = self.start_bot()
        if bot_process:
            self.processes.append(bot_process)
        
        if not self.processes:
            print("❌ No services started successfully")
            return False
        
        self.running = True
        print("✅ All services started!")
        print("📊 Admin Dashboard: http://localhost:8000")
        print("🤖 Telegram Bot: Running...")
        print("\nPress Ctrl+C to stop all services")
        print("-" * 50)
        
        return True
    
    def monitor_processes(self):
        """Monitor running processes and restart if needed"""
        while self.running:
            try:
                time.sleep(5)  # Check every 5 seconds
                
                # Check if any process has died
                for i, process in enumerate(self.processes[:]):
                    if process.poll() is not None:
                        print(f"⚠️ Process {i+1} died, attempting restart...")
                        self.processes.remove(process)
                        
                        # Restart based on which process died
                        if i == 0:  # Dashboard died
                            new_process = self.start_dashboard()
                        else:  # Bot died
                            new_process = self.start_bot()
                        
                        if new_process:
                            self.processes.append(new_process)
                        else:
                            print(f"❌ Failed to restart process {i+1}")
                            
            except KeyboardInterrupt:
                break
            except Exception as e:
                print(f"⚠️ Error monitoring processes: {e}")
    
    def stop_all(self):
        """Stop all running processes"""
        print("\n🛑 Stopping all services...")
        self.running = False
        
        for i, process in enumerate(self.processes):
            try:
                print(f"🛑 Stopping process {i+1}...")
                process.terminate()
                
                # Wait for graceful shutdown
                try:
                    process.wait(timeout=10)
                    print(f"✅ Process {i+1} stopped gracefully")
                except subprocess.TimeoutExpired:
                    print(f"⚠️ Process {i+1} didn't stop gracefully, forcing...")
                    process.kill()
                    process.wait()
                    print(f"✅ Process {i+1} force stopped")
                    
            except Exception as e:
                print(f"❌ Error stopping process {i+1}: {e}")
        
        self.processes.clear()
        print("✅ All services stopped")

def signal_handler(signum, frame):
    """Handle shutdown signals"""
    print(f"\n🛑 Received signal {signum}")
    manager.stop_all()
    sys.exit(0)

# Global manager instance
manager = ServiceManager()

def main():
    """Main function"""
    # Set up signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Start all services
        if manager.start_all():
            # Monitor processes
            manager.monitor_processes()
        else:
            print("❌ Failed to start services")
            sys.exit(1)
            
    except Exception as e:
        print(f"❌ Fatal error: {e}")
        manager.stop_all()
        sys.exit(1)

if __name__ == "__main__":
    main()
