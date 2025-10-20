import logging
import os
import pickle
import shutil
import time
import subprocess
import tempfile
import random
import secrets
import string
import psutil
import signal
from PIL import Image, ImageDraw, ImageFont
import io
import re

import requests
from pymongo import MongoClient, ReturnDocument
from spl_payouts import BrokePayoutService
from telegram import (
    Update, 
    InlineKeyboardButton, 
    InlineKeyboardMarkup, 
    ReplyKeyboardMarkup,
    KeyboardButton,
    InputFile,
    Bot
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters
)
from telegram.error import TelegramError

import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
from functools import partial

from telegram.request import HTTPXRequest
from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.service import Service as ChromeService

from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime
from flask import Flask, request, jsonify



try:
    from solana.publickey import PublicKey
except ImportError:
    PublicKey = None


try:
    from webdriver_manager.chrome import ChromeDriverManager
except ImportError:
    ChromeDriverManager = None

#-------------------URL helpers-------------------

def extract_status_id(url):
    """Extract clean status ID from X/Twitter URL, handling various formats"""
    if not url:
        return None
    
    # Remove trailing slashes, query parameters, and fragments
    url = url.rstrip('/').split('?')[0].split('#')[0]
    
    # Extract status ID using regex - handles /status/, /analytics, /photo/, etc.
    match = re.search(r'/status/(\d+)', url)
    if match:
        return match.group(1)
    
    return None

def urls_match(url1, url2):
    """Compare two X/Twitter URLs by their status IDs"""
    id1 = extract_status_id(url1)
    id2 = extract_status_id(url2)
    
    if not id1 or not id2:
        return False
    
    match = id1 == id2
    print(f"🔍 [DEBUG] URL comparison: {id1} vs {id2} = {match}")
    return match

# ---------------- SELENIUM CACHE ----------------
_chromedriver_lock = threading.Lock()
_cached_chromedriver_path = None
_cookie_lock = threading.Lock()


# ---------------- CONFIG ----------------
COOKIE_FILE = "twitter_cookies.pkl"
SUPPORT_ID = "@BrokeSupport"  # 🆕 your support contact username (update this)
BASE58_ALPHABET = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")



# ---------------- LOGGING ----------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.FileHandler('bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)
selenium_logger = logging.getLogger('selenium')
selenium_logger.setLevel(logging.WARNING)

# ---------------- LOAD ENV ----------------
load_dotenv()
logger.info("Loading environment variables...")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ADMIN_PRIVATE_KEY = eval(os.getenv("ADMIN_PRIVATE_KEY"))  # loads as list of ints
BOT_WALLET = os.getenv("BOT_WALLET")
ADMINS = [int(x) for x in os.getenv("ADMINS").split(",")]
MONGO_URI = os.getenv("MONGO_URI")
X_LOGIN_USER = os.getenv("X_LOGIN_USER")
X_LOGIN_PASS = os.getenv("X_LOGIN_PASS")
PROXY_URL = os.getenv("PROXY_URL")  # Optional proxy support
CHROME_BINARY = os.getenv("CHROME_BINARY")
CHROME_DRIVER_PATH = os.getenv("CHROME_DRIVER_PATH")
CHROME_MAX_ATTEMPTS = int(os.getenv("CHROME_MAX_ATTEMPTS", "3"))
SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL")
BROKE_TOKEN_MINT = os.getenv("BROKE_TOKEN_MINT")
BROKE_TOKEN_DECIMALS = int(os.getenv("BROKE_TOKEN_DECIMALS", "9"))

# Validate critical environment variables
if not TELEGRAM_TOKEN:
    logger.error("TELEGRAM_TOKEN not found in environment variables")
    raise ValueError("TELEGRAM_TOKEN is required")
if not MONGO_URI:
    logger.error("MONGO_URI not found in environment variables")
    raise ValueError("MONGO_URI is required")
if not X_LOGIN_USER or not X_LOGIN_PASS:
    logger.error("X credentials not found in environment variables")
    raise ValueError("X_LOGIN_USER and X_LOGIN_PASS are required")

logger.info(f"Environment loaded. Admins: {ADMINS}")

# ---------------- CHROME HELPERS ----------------

def cleanup_on_startup():
    """Clean up any leftover Chrome processes and temp directories on bot startup."""
    try:
        print("🧹 [STARTUP] Cleaning up any leftover Chrome resources...")
        
        # Kill all Chrome processes
        _kill_chrome_processes()
        
        # Clean up all Chrome temp directories
        temp_dir = tempfile.gettempdir()
        removed_count = 0
        for item in os.listdir(temp_dir):
            if item.startswith("chrome-") and os.path.isdir(os.path.join(temp_dir, item)):
                try:
                    full_path = os.path.join(temp_dir, item)
                    shutil.rmtree(full_path, ignore_errors=True)
                    removed_count += 1
                    print(f"🗑️ [STARTUP] Removed: {item}")
                except Exception as e:
                    print(f"⚠️ [STARTUP] Failed to remove {item}: {e}")
        
        print(f"✅ [STARTUP] Cleanup complete: {removed_count} temp directories removed")
        logger.info(f"Startup cleanup complete: {removed_count} temp directories removed")
        
    except Exception as e:
        print(f"⚠️ [STARTUP] Error during startup cleanup: {e}")
        logger.warning(f"Error during startup cleanup: {e}")

# ---------------- SPL PAYOUT SERVICE ----------------
broke_payout_service = BrokePayoutService(
    SOLANA_RPC_URL,
    ADMIN_PRIVATE_KEY,
    BROKE_TOKEN_MINT,
    BROKE_TOKEN_DECIMALS
)
if broke_payout_service.enabled():
    logger.info(
        "SPL payouts enabled (RPC=%s, mint=%s, decimals=%s)",
        SOLANA_RPC_URL,
        BROKE_TOKEN_MINT,
        BROKE_TOKEN_DECIMALS,
    )
else:
    logger.warning(
        "SPL payout service disabled. Check SOLANA_RPC_URL, BROKE_TOKEN_MINT, "
        "BROKE_TOKEN_DECIMALS, and ADMIN_PRIVATE_KEY configuration."
    )

# ---------------- MONGO DB ----------------
try:
    logger.info("Connecting to MongoDB...")
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    # Test connection
    client.server_info()
    db = client['broke_bot']
    users_col = db['users']
    tasks_col = db['tasks']
    claims_col = db['claims']
    logger.info("✅ MongoDB connection successful")
except Exception as e:
    logger.error(f"❌ Failed to connect to MongoDB: {e}")
    raise

# ---------------- HELPERS ----------------

def get_min_withdraw():
    """Get minimum withdrawal amount from database configuration"""
    try:
        config = db.config.find_one({"key": "min_withdraw"})
        return config.get("value", 1000) if config else 1000
    except Exception as e:
        logger.error(f"Error getting min_withdraw config: {e}")
        return 1000  # fallback to default

def generate_captcha():
    """Generate a captcha image with random numbers"""
    try:
        # Generate random 4-digit number
        captcha_text = ''.join(random.choices(string.digits, k=4))
        
        # Create image
        width, height = 200, 80
        image = Image.new('RGB', (width, height), color='white')
        draw = ImageDraw.Draw(image)
        
        # Try to use a default font, fallback to basic if not available
        try:
            font = ImageFont.truetype("arial.ttf", 36)
        except:
            try:
                font = ImageFont.truetype("/System/Library/Fonts/Arial.ttf", 36)
            except:
                font = ImageFont.load_default()
        
        # Draw the text with some random positioning and rotation
        text_bbox = draw.textbbox((0, 0), captcha_text, font=font)
        text_width = text_bbox[2] - text_bbox[0]
        text_height = text_bbox[3] - text_bbox[1]
        
        x = (width - text_width) // 2 + random.randint(-10, 10)
        y = (height - text_height) // 2 + random.randint(-5, 5)
        
        # Draw text with random color
        color = (random.randint(0, 100), random.randint(0, 100), random.randint(0, 100))
        draw.text((x, y), captcha_text, fill=color, font=font)
        
        # Add some noise lines
        for _ in range(3):
            x1, y1 = random.randint(0, width), random.randint(0, height)
            x2, y2 = random.randint(0, width), random.randint(0, height)
            draw.line([(x1, y1), (x2, y2)], fill=(random.randint(100, 200), random.randint(100, 200), random.randint(100, 200)), width=2)
        
        # Save to bytes
        img_bytes = io.BytesIO()
        image.save(img_bytes, format='PNG')
        img_bytes.seek(0)
        
        return captcha_text, img_bytes
    except Exception as e:
        logger.error(f"Error generating captcha: {e}")
        # Fallback: return simple text captcha
        captcha_text = ''.join(random.choices(string.digits, k=4))
        return captcha_text, None

SELENIUM_WORKERS = int(os.getenv("SELENIUM_WORKERS", "3"))
EXECUTOR = ThreadPoolExecutor(max_workers=SELENIUM_WORKERS)
logger.info(f"Configured Selenium worker pool size: {SELENIUM_WORKERS}")
admin_pending_add = set()
withdraw_pending = set()
captcha_pending = {}  # {telegram_id: {"username": str, "captcha_code": str}}
BOT_TOKEN = TELEGRAM_TOKEN  # Alias for consistency
# ---------------- HELPERS ----------------

def get_or_create_referral_code(telegram_id: int):
    user = users_col.find_one({"telegram_id": telegram_id})
    if not user:
        return None
    if user.get("referral_code"):
        return user["referral_code"]
    code = secrets.token_urlsafe(8)  # short URL-safe token
    users_col.update_one({"telegram_id": telegram_id}, {"$set": {"referral_code": code}})
    return code


def get_next_task_id():
    """Get the next available task ID"""
    try:
        print("🔍 [DEBUG] Getting next task ID...")
        last_task = tasks_col.find_one(sort=[("task_id", -1)])
        next_id = (last_task["task_id"] + 1) if last_task else 1
        print(f"✅ [DEBUG] Generated next task ID: {next_id}")
        logger.debug(f"Generated next task ID: {next_id}")
        return next_id
    except Exception as e:
        print(f"❌ [DEBUG] Error getting next task ID: {e}")
        logger.error(f"Error getting next task ID: {e}")
        raise


def is_valid_solana_wallet(address: str) -> bool:
    """Validate Solana wallet format using PublicKey when available."""
    if not address:
        return False

    candidate = address.strip()
    if not candidate:
        return False

    if PublicKey:
        try:
            PublicKey(candidate)
            return True
        except Exception:
            return False

    # Fallback to simple Base58 heuristic if solana libs unavailable
    return 32 <= len(candidate) <= 44 and all(ch in BASE58_ALPHABET for ch in candidate)


async def safe_reply(message, text: str, **kwargs):
    """Send a Telegram reply safely, logging network errors."""
    try:
        await message.reply_text(text, **kwargs)
    except TelegramError as te:
        logger.error(f"Failed to send Telegram message: {te}", exc_info=True)


def update_wallet_record(telegram_id: int, wallet_address: str):
    """Persist wallet address for the given user and return updated document."""
    now_ts = time.time()
    updated_user = users_col.find_one_and_update(
        {"telegram_id": telegram_id},
        {
            "$set": {
                "wallet_address": wallet_address,
                "wallet_updated_at": now_ts
            }
        },
        return_document=ReturnDocument.AFTER
    )
    if updated_user:
        logger.info(
            "Updated wallet address for user %s: %s",
            telegram_id,
            wallet_address
        )
    else:
        logger.warning("Failed to update wallet address for user %s", telegram_id)
    return updated_user


def _resolve_chrome_binary():
    """Locate Chrome/Chromium binary."""
    print("🔍 [DEBUG] Resolving Chrome binary...")
    if CHROME_BINARY:
        if os.path.exists(CHROME_BINARY) and os.access(CHROME_BINARY, os.X_OK):
            print(f"✅ [DEBUG] Using Chrome binary from CHROME_BINARY env: {CHROME_BINARY}")
            logger.info(f"Using Chrome binary from CHROME_BINARY env: {CHROME_BINARY}")
            return CHROME_BINARY
        print(f"⚠️ [DEBUG] CHROME_BINARY is set to '{CHROME_BINARY}' but it is not executable; ignoring.")
        logger.warning(
            f"CHROME_BINARY is set to '{CHROME_BINARY}' but it is not an executable file; ignoring."
        )

    for candidate in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
        print(f"🔍 [DEBUG] Checking for {candidate}...")
        path = shutil.which(candidate)
        if path:
            print(f"✅ [DEBUG] Using Chrome binary: {path}")
            logger.info(f"Using Chrome binary: {path}")
            return path

    print("⚠️ [DEBUG] No explicit Chrome binary path set; relying on Selenium defaults")
    logger.info("No explicit Chrome binary path set; relying on Selenium defaults")
    return None


def _resolve_chromedriver_service():
    """Use manual ChromeDriver if provided, else fallback to webdriver-manager default."""
    print("🔍 [DEBUG] Resolving ChromeDriver service...")
    if CHROME_DRIVER_PATH and os.path.exists(CHROME_DRIVER_PATH):
        print(f"✅ [DEBUG] Using ChromeDriver from CHROME_DRIVER_PATH env: {CHROME_DRIVER_PATH}")
        logger.info(f"Using ChromeDriver from CHROME_DRIVER_PATH env: {CHROME_DRIVER_PATH}")
        return ChromeService(executable_path=CHROME_DRIVER_PATH)

    # fallback (generic webdriver-manager, no ChromeType needed)
    if ChromeDriverManager:
        print("🔍 [DEBUG] Using webdriver-manager to download ChromeDriver...")
        with _chromedriver_lock:
            global _cached_chromedriver_path
            if not _cached_chromedriver_path:
                _cached_chromedriver_path = ChromeDriverManager().install()
                print(f"✅ [DEBUG] Downloaded ChromeDriver to {_cached_chromedriver_path}")
                logger.info(f"Downloaded ChromeDriver to {_cached_chromedriver_path}")
            else:
                print(f"♻️ [DEBUG] Reusing cached ChromeDriver at {_cached_chromedriver_path}")
                logger.debug(f"Reusing cached ChromeDriver at {_cached_chromedriver_path}")
            return ChromeService(executable_path=_cached_chromedriver_path)

    print("❌ [DEBUG] No ChromeDriver available")
    raise RuntimeError("No ChromeDriver available")

def _kill_chrome_processes():
    """Kill any existing Chrome/Chromium processes to prevent conflicts."""
    try:
        print("🧹 [DEBUG] Checking for existing Chrome processes...")
        killed_count = 0
        pids_to_kill = []
        
        # First pass: collect PIDs
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                if proc.info['name'] and any(chrome_name in proc.info['name'].lower() for chrome_name in ['chrome', 'chromium', 'chromedriver']):
                    pids_to_kill.append((proc.info['pid'], proc.info['name']))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        
        # Second pass: kill collected PIDs
        for pid, name in pids_to_kill:
            try:
                proc = psutil.Process(pid)
                print(f"🔫 [DEBUG] Killing process: {name} (PID: {pid})")
                proc.terminate()  # Try graceful termination first
                killed_count += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        
        # Wait for graceful termination
        if killed_count > 0:
            time.sleep(1)
            
            # Force kill any remaining processes
            for pid, name in pids_to_kill:
                try:
                    proc = psutil.Process(pid)
                    if proc.is_running():
                        print(f"💥 [DEBUG] Force killing: {name} (PID: {pid})")
                        proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            
            print(f"🧹 [DEBUG] Killed {killed_count} Chrome-related processes")
            time.sleep(2)  # Give processes time to fully terminate
        else:
            print("✅ [DEBUG] No Chrome processes found")
            
    except Exception as e:
        print(f"⚠️ [DEBUG] Error killing Chrome processes: {e}")
        logger.warning(f"Error killing Chrome processes: {e}")
def _log_browser_versions():
    try:
        print("🔍 [DEBUG] Fetching browser version info...")
        chrome_version = subprocess.check_output([CHROME_BINARY, "--version"]).decode().strip()
        driver_version = subprocess.check_output([CHROME_DRIVER_PATH, "--version"]).decode().strip()
        print(f"🟢 [DEBUG] Chromium binary: {chrome_version}")
        print(f"🟢 [DEBUG] ChromeDriver: {driver_version}")
        logger.info(f"🟢 Chromium binary: {chrome_version}")
        logger.info(f"🟢 ChromeDriver: {driver_version}")
    except Exception as e:
        print(f"⚠️ [DEBUG] Could not fetch version info: {e}")
        logger.warning(f"Could not fetch version info: {e}")

def _get_chrome_driver(headless=True, max_retries=5):
    """Initialize Chrome/Chromium WebDriver with appropriate options and retry logic."""
    print(f"🚀 [DEBUG] Initializing Chrome driver (headless={headless})...")
    logger.info(f"Initializing Chrome driver (headless={headless})...")
    
    # Clean up old temp directories first
    try:
        print("🧹 [DEBUG] Cleaning up old Chrome temp directories...")
        temp_dir = tempfile.gettempdir()
        for item in os.listdir(temp_dir):
            if item.startswith("chrome-") and os.path.isdir(os.path.join(temp_dir, item)):
                try:
                    shutil.rmtree(os.path.join(temp_dir, item), ignore_errors=True)
                    print(f"🗑️ [DEBUG] Removed old temp dir: {item}")
                except Exception as e:
                    print(f"⚠️ [DEBUG] Failed to remove {item}: {e}")
    except Exception as e:
        print(f"⚠️ [DEBUG] Error cleaning temp directories: {e}")
    
    for attempt in range(max_retries):
        temp_profile = None
        try:
            print(f"🔄 [DEBUG] Attempt {attempt + 1}/{max_retries}")
            
            # Always kill Chrome processes before attempting
            _kill_chrome_processes()
            
            print("🔧 [DEBUG] Setting up Chrome options...")
            options = webdriver.ChromeOptions()

            if headless:
                print("🔧 [DEBUG] Adding headless mode...")
                options.add_argument("--headless=new")

            print("🔧 [DEBUG] Adding critical Chrome flags...")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument("--disable-gpu")
            options.add_argument("--disable-software-rasterizer")
            options.add_argument("--disable-features=VizDisplayCompositor")
            options.add_argument("--window-size=1920,1080")
            options.add_argument("--disable-blink-features=AutomationControlled")
            options.add_argument("--disable-background-timer-throttling")
            options.add_argument("--disable-backgrounding-occluded-windows")
            options.add_argument("--disable-renderer-backgrounding")
            options.add_argument("--disable-field-trial-config")
            options.add_argument("--disable-ipc-flooding-protection")

            # Unique user-data-dir with timestamp, random suffix, PID, and attempt number
            print("🔧 [DEBUG] Creating unique Chrome profile...")
            timestamp = int(time.time() * 1000)
            pid = os.getpid()
            random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
            temp_profile = tempfile.mkdtemp(prefix=f"chrome-{timestamp}-{pid}-{random_suffix}-attempt{attempt}-")
            print(f"📁 [DEBUG] Temp profile created at: {temp_profile}")
            options.add_argument(f"--user-data-dir={temp_profile}")

            # Use random debugging port to avoid conflicts with wider range
            debug_port = random.randint(9222, 9999)
            options.add_argument(f"--remote-debugging-port={debug_port}")
            print(f"🔌 [DEBUG] Using debugging port: {debug_port}")

            print("🔧 [DEBUG] Setting user agent...")
            options.add_argument(
                "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/119.0.0.0 Safari/537.36"
            )
            
            options.add_argument("--disable-web-security")
            options.add_argument("--disable-extensions")
            options.add_argument("--no-first-run")
            options.add_argument("--disable-default-apps")
            options.add_argument("--disable-infobars")
            options.add_experimental_option("excludeSwitches", ["enable-automation"])
            options.add_experimental_option('useAutomationExtension', False)

            print("🔧 [DEBUG] Setting Chrome binary path...")
            binary_path = _resolve_chrome_binary()
            if binary_path:
                options.binary_location = binary_path
                print(f"✅ [DEBUG] Binary location set to: {binary_path}")

            print("🔧 [DEBUG] Setting up ChromeDriver service...")
            service = _resolve_chromedriver_service()

            _log_browser_versions()
            
            print("🚀 [DEBUG] Starting Chrome WebDriver...")
            driver = webdriver.Chrome(service=service, options=options)
            
            driver._temp_profile = temp_profile
            print("✅ [DEBUG] Chrome driver initialized successfully")
            logger.info("✅ Chrome driver initialized successfully")
            return driver
            
        except Exception as e:
            print(f"❌ [DEBUG] Attempt {attempt + 1} failed: {e}")
            logger.error(f"Chrome driver attempt {attempt + 1} failed: {e}")
            
            # Clean up temp profile if driver creation failed
            if temp_profile and os.path.exists(temp_profile):
                try:
                    _kill_chrome_processes()
                    time.sleep(1)
                    shutil.rmtree(temp_profile, ignore_errors=True)
                    print(f"🧹 [DEBUG] Cleaned up failed profile: {temp_profile}")
                except Exception as cleanup_err:
                    print(f"⚠️ [DEBUG] Failed to cleanup temp profile: {cleanup_err}")
            
            if attempt == max_retries - 1:
                print(f"💥 [DEBUG] All {max_retries} attempts failed")
                _kill_chrome_processes()
                raise
            
            wait_time = (2 ** attempt) + random.uniform(0, 1)
            print(f"⏳ [DEBUG] Waiting {wait_time:.1f}s before retry...")
            time.sleep(wait_time)
    
    raise RuntimeError("Failed to create Chrome driver after all retries")

def get_driver(headless=True):
    """Initialize Selenium WebDriver (Chrome only)."""
    print(f"🔍 [DEBUG] get_driver() called with headless={headless}")
    return _get_chrome_driver(headless=headless)

def verify_task_worker(username, task_url, login_user, login_pass, headless=True):
    """Run verification for a single user/task pair inside an isolated Selenium session."""
    driver = None
    try:
        print(f"🌐 [DEBUG] Creating dedicated driver for @{username} verification...")
        driver = get_driver(headless=headless)
        print("✅ [DEBUG] Dedicated driver ready, ensuring session authentication...")
        ensure_driver_session(driver, login_user, login_pass)

        print(f"🔍 [DEBUG] Starting verification pipeline for @{username}")
        parent_link = scrape_replies(
            username,
            "$Broke",
            task_url,
            login_user,
            login_pass,
            headless=headless,
            existing_driver=driver
        )

        retweeted = check_retweet(
            username,
            task_url,
            login_user,
            login_pass,
            headless=headless,
            existing_driver=driver
        )

        print("✅ [DEBUG] Verification pipeline finished")
        return parent_link, retweeted

    except Exception as e:
        logger.error(f"verify_task_worker error: {e}", exc_info=True)
        return None, False
    finally:
        if driver:
            try:
                print("🧹 [DEBUG] Disposing dedicated driver...")
                driver.quit()
                print("✅ [DEBUG] Dedicated driver disposed")
                
                # Clean up temporary profile directory
                if hasattr(driver, '_temp_profile') and driver._temp_profile:
                    try:
                        shutil.rmtree(driver._temp_profile, ignore_errors=True)
                        print(f"🧹 [DEBUG] Cleaned up temp profile: {driver._temp_profile}")
                    except Exception as profile_cleanup_err:
                        print(f"⚠️ [DEBUG] Failed to cleanup temp profile: {profile_cleanup_err}")
                        logger.warning(f"Failed to cleanup temp profile: {profile_cleanup_err}")
                        
            except Exception as clean_err:
                print(f"⚠️ [DEBUG] Error during driver cleanup: {clean_err}")
                logger.warning(f"Error during driver cleanup: {clean_err}")

def login_and_save_cookies(driver, username, password):
    """Login to X (Twitter) and save cookies for future sessions"""
    try:
        print(f"🔐 [DEBUG] Starting login process for username: {username}")
        logger.info(f"Attempting to login to X as {username}...")
        
        print("🌐 [DEBUG] Navigating to https://x.com/login...")
        driver.get("https://x.com/login")
        print("⏳ [DEBUG] Waiting 5 seconds for page to load...")
        time.sleep(5)
        print("✅ [DEBUG] Login page loaded")

        print("🔍 [DEBUG] Looking for username input field...")
        logger.debug("Entering username...")
        user_input = driver.find_element(By.NAME, "text")
        print(f"✅ [DEBUG] Username field found, entering: {username}")
        user_input.send_keys(username)
        user_input.send_keys(Keys.RETURN)
        print("⏳ [DEBUG] Waiting 3 seconds after username submission...")
        time.sleep(3)
        print("✅ [DEBUG] Username submitted")

        print("🔍 [DEBUG] Looking for password input field...")
        logger.debug("Entering password...")
        pass_input = driver.find_element(By.NAME, "password")
        print("✅ [DEBUG] Password field found, entering password...")
        pass_input.send_keys(password)
        pass_input.send_keys(Keys.RETURN)
        print("⏳ [DEBUG] Waiting 5 seconds after password submission...")
        time.sleep(5)
        print("✅ [DEBUG] Password submitted")

        print(f"💾 [DEBUG] Saving cookies to {COOKIE_FILE}...")
        logger.debug("Saving cookies...")
        pickle.dump(driver.get_cookies(), open(COOKIE_FILE, "wb"))
        print("✅ [DEBUG] Cookies saved successfully")
        logger.info("✅ Login successful, cookies saved!")
    except Exception as e:
        print(f"❌ [DEBUG] Login failed with error: {e}")
        logger.error(f"❌ Login failed: {e}")
        raise


def load_cookies(driver):
    """Load saved cookies to avoid re-login"""
    try:
        print(f"🔍 [DEBUG] Checking if cookie file exists: {COOKIE_FILE}")
        if os.path.exists(COOKIE_FILE):
            print(f"✅ [DEBUG] Cookie file found: {COOKIE_FILE}")
            logger.info("Loading saved cookies...")
            
            print("🌐 [DEBUG] Navigating to https://x.com...")
            driver.get("https://x.com")
            print("✅ [DEBUG] Navigated to X.com")
            
            print(f"📖 [DEBUG] Reading cookies from {COOKIE_FILE}...")
            cookies = pickle.load(open(COOKIE_FILE, "rb"))
            print(f"✅ [DEBUG] Found {len(cookies)} cookies")
            
            print("🍪 [DEBUG] Adding cookies to driver...")
            for idx, cookie in enumerate(cookies):
                driver.add_cookie(cookie)
                print(f"🍪 [DEBUG] Added cookie {idx+1}/{len(cookies)}")
            
            print("🔄 [DEBUG] Refreshing page...")
            driver.refresh()
            print("⏳ [DEBUG] Waiting 5 seconds after refresh...")
            time.sleep(5)
            print("✅ [DEBUG] Cookies loaded and page refreshed successfully")
            logger.info("✅ Cookies loaded successfully")
            return True
        else:
            print(f"⚠️ [DEBUG] Cookie file not found: {COOKIE_FILE}")
            logger.warning(f"Cookie file {COOKIE_FILE} not found")
            return False
    except Exception as e:
        print(f"❌ [DEBUG] Failed to load cookies: {e}")
        logger.error(f"❌ Failed to load cookies: {e}")
        return False


def ensure_driver_session(driver, login_user, login_pass):
    """Ensure Selenium driver has an authenticated X session available."""
    print("🍪 [DEBUG] Ensuring driver session has cookies...")
    if load_cookies(driver):
        print("✅ [DEBUG] Driver session already authenticated via cookies")
        return

    print("⚠️ [DEBUG] Cookies not found; attempting authenticated login...")
    with _cookie_lock:
        # Another thread may have created cookies while we waited.
        if load_cookies(driver):
            print("✅ [DEBUG] Cookies became available during wait")
            return

        print("🔐 [DEBUG] Performing login to obtain fresh cookies...")
        logger.info("Cookies not found; logging in to persist session")
        login_and_save_cookies(driver, login_user, login_pass)

# ---------------- WITHDRAW HANDLER -------------------------
async def withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /withdraw <amount> or start interactive withdraw flow"""
    try:
        telegram_id = update.message.from_user.id
        user = users_col.find_one({"telegram_id": telegram_id})
        if not user:
            await safe_reply(update.message, "❌ You are not registered. Use /start first.")
            return

        args = context.args or []
        MIN_WITHDRAW = get_min_withdraw()

        if args:
            # user provided amount directly with command
            amount_str = args[0].replace(",", "").strip()
            try:
                amount = float(amount_str)
            except Exception:
                await safe_reply(update.message, "❌ Invalid amount. Usage: /withdraw <amount>")
                return

            # Check minimum and respond accordingly
            if amount >= MIN_WITHDRAW:
                # Congratulate and proceed with processing
                await safe_reply(update.message, f"🎉 Processing on withdrawal of {int(amount):,} Broke Coins......\n")
                await _process_withdraw_request(update.message, telegram_id, amount, MIN_WITHDRAW)
                return
            else:
                balance = user.get("balance", 0)
                await safe_reply(
                    update.message,
                    f"❌ Minimum withdrawal is {MIN_WITHDRAW:,} Broke Coins.\nYour balance: {int(balance):,}"
                )
                return

        # start interactive flow
        withdraw_pending.add(telegram_id)
        await safe_reply(
            update.message,
            f"💸 Enter amount to withdraw (minimum {MIN_WITHDRAW:,} Broke Coins). Send /cancel to abort."
        )
    except Exception as e:
        logger.error("Error in /withdraw command: %s", e, exc_info=True)
        await safe_reply(update.message, "❌ Could not start withdraw flow. Please try again later.")
        

async def _process_withdraw_request(message_or_query, telegram_id: int, amount: float, min_withdraw: int):
    """
    Validate amount, check balance, create payout entry and attempt SPL payout (if configured).
    message_or_query should support reply_text (Message) or use safe_reply wrapper.
    """
    try:
        # basic validation
        if amount < min_withdraw:
            await safe_reply(message_or_query, f"❌ Minimum withdrawal is {min_withdraw:,} Broke Coins.")
            return

        user = users_col.find_one({"telegram_id": telegram_id})
        if not user:
            await safe_reply(message_or_query, "❌ User record not found. Please /start first.")
            return

        balance = user.get("balance", 0)
        if amount > balance:
            await safe_reply(message_or_query, f"❌ Insufficient balance. Your balance: {balance} Broke Coins.")
            return

        wallet = user.get("wallet_address")
        now_ts = time.time()

        payout_entry = {
            "requested_at": now_ts,
            "amount": amount,
            "status": "pending",
            "wallet": wallet or "not_set"
        }

        # decrement balance immediately (atomic)
        users_col.update_one(
            {"telegram_id": telegram_id},
            {
                "$inc": {"balance": -amount},
                "$push": {"payouts": payout_entry},
                "$set": {"updated_at": now_ts}
            }
        )

        await safe_reply(message_or_query, f"✅ Withdraw request for {amount:,} Broke Coins received. Processing...")

        # Attempt SPL payout if wallet exists and service enabled
        payout_success = False
        payout_error = None
        payout_signature = None

        if wallet:
            if broke_payout_service.enabled():
                loop = asyncio.get_running_loop()
                payout_func = partial(broke_payout_service.payout, wallet, amount)
                payout_success, payout_error, payout_signature = await loop.run_in_executor(None, payout_func)
            else:
                payout_error = "Payout service is not enabled."
        else:
            payout_error = "No wallet set. Please set your Solana wallet with /wallet <address> and contact support."

        # update latest payout entry (the most recent pending we just pushed)
        update_fields = {}
        if payout_success:
            update_fields["payouts.$.status"] = "sent"
            if payout_signature:
                update_fields["payouts.$.tx_signature"] = payout_signature
        else:
            update_fields["payouts.$.status"] = "failed"
            update_fields["payouts.$.error"] = payout_error

        # find the user's payout list entry we just pushed by matching timestamp
        users_col.update_one(
            {"telegram_id": telegram_id, "payouts.requested_at": now_ts},
            {"$set": update_fields}
        )

        if payout_success:
            msg = f"✅ Withdrawal completed. {amount:,} Broke Coins sent to your wallet."
            if payout_signature:
                msg += f"\n🔗 Tx: {payout_signature}"
            await safe_reply(message_or_query, msg)
        else:
            # revert balance decrement on failure
            users_col.update_one(
                {"telegram_id": telegram_id},
                {"$inc": {"balance": amount}, "$set": {"updated_at": time.time()}}
            )
            await safe_reply(
                message_or_query,
                f"⚠️ Withdrawal failed: {payout_error}\nYour balance has been restored. Contact support if needed."
            )

    except Exception as e:
        logger.error("Error processing withdraw request for %s: %s", telegram_id, e, exc_info=True)
        # restore balance on unexpected error
        try:
            users_col.update_one({"telegram_id": telegram_id}, {"$inc": {"balance": amount}})
        except Exception:
            pass
        await safe_reply(message_or_query, "❌ An error occurred processing your withdraw. Please try again later.")


# ---------------- SELENIUM TASK VERIFICATION ----------------

def process_thread_for_parent(driver, keyword, reply_link, task_url):
    """Process a thread to find the parent tweet link"""
    try:
        print("🔍 [DEBUG] Searching for thread articles...")
        thread = driver.find_elements(By.CSS_SELECTOR, "article")
        print(f"✅ [DEBUG] Thread has {len(thread)} articles")
        
        # First: quick, robust check — if the exact task URL exists anywhere in thread, accept immediately
        try:
            all_links = driver.find_elements(By.CSS_SELECTOR, "a[href*='/status/']")
            for a in all_links:
                href = a.get_attribute("href")
                if href and task_url and urls_match(href, task_url):
                    print(f"✅ [DEBUG] Found task URL directly in thread: {href}")
                    logger.info(f"✅ Task URL found in thread anchors: {href}")
                    return href
        except Exception as e:
            print(f"⚠️ [DEBUG] Direct task-url-in-thread check failed: {e}")

        # Debug: Show what each article contains
        for i, article in enumerate(thread):
            try:
                article_text = article.text[:100] if article.text else "No text"
                print(f"🔍 [DEBUG] Article {i}: {article_text}...")
            except Exception as e:
                print(f"🔍 [DEBUG] Article {i}: Could not extract text - {e}")

        if len(thread) < 2:
            print(f"⚠️ [DEBUG] Thread has only {len(thread)} article(s), need at least 2")
            return None

        print("🔍 [DEBUG] Looking for the parent tweet (the one being replied to)...")
        
        # IMPORTANT: In Twitter's thread structure, Article 0 is ALWAYS the parent tweet
        # when viewing a reply. We just need to verify it's not an ad and matches our task URL.
        try:
            parent_article = thread[0]
            article_text = parent_article.text.lower()
            
            # Check if it's an ad
            if 'ad\n' in article_text or '\nad\n' in article_text or article_text.startswith('ad\n'):
                print(f"🔍 [DEBUG] Article 0 appears to be an ad - skipping")
                return None
            
            # Get the parent tweet link from Article 0
            links = parent_article.find_elements(By.CSS_SELECTOR, "a[href*='/status/']")
            parent_link = None
            
            for link in links:
                href = link.get_attribute("href")
                # Skip if it's the same as reply_link (shouldn't happen for Article 0, but just in case)
                if href and href != reply_link and '/status/' in href:
                    parent_link = href
                    break
            
            if parent_link:
                print(f"✅ [DEBUG] Found parent link from Article 0: {parent_link}")
                
                # Check if this matches the task URL
                if urls_match(parent_link, task_url):
                    print(f"✅ [DEBUG] Parent link MATCHES task URL!")
                    logger.info(f"✅ Parent link matches task URL: {parent_link}")
                    return parent_link
                else:
                    print(f"⚠️ [DEBUG] Parent link doesn't match task URL")
                    print(f"🔍 [DEBUG] Expected: {task_url}")
                    print(f"🔍 [DEBUG] Got: {parent_link}")
            else:
                print(f"⚠️ [DEBUG] Could not extract link from Article 0")
                
        except Exception as e:
            print(f"⚠️ [DEBUG] Error processing Article 0: {e}")
        
        # If Article 0 didn't work, perform one more fallback: scan visible status links for closest match
        try:
            links = [a.get_attribute("href") for a in driver.find_elements(By.CSS_SELECTOR, "a[href*='/status/']")]
            if task_url and links:
                # Return None unless an exact match is present (robustness only)
                for href in links:
                    if href and urls_match(href, task_url):
                        print(f"✅ [DEBUG] Fallback found matching task URL: {href}")
                        logger.info(f"✅ Fallback matched task URL: {href}")
                        return href
        except Exception as e:
            print(f"⚠️ [DEBUG] Fallback link scan failed: {e}")

        print(f"❌ [DEBUG] Could not find matching parent link")
        return None
            
    except Exception as e:
        print(f"❌ [DEBUG] Error processing thread: {e}")
        logger.error(f"❌ Error processing thread: {e}")
        return None


def scrape_replies(username, keyword="$Broke", task_url=None, login_user=None, login_pass=None, headless=True, existing_driver=None):
    """Scrape user's replies to find keyword and return parent tweet link"""
    driver = existing_driver
    owns_driver = False
    try:
        if not driver:
            driver = get_driver(headless=headless)
            ensure_driver_session(driver, login_user, login_pass)
            owns_driver = True

        print("=" * 80)
        print(f"🔍 [DEBUG] STARTING SCRAPE_REPLIES")
        print(f"🔍 [DEBUG] Username: @{username}")
        print(f"🔍 [DEBUG] Keyword: {keyword}")
        print(f"🔍 [DEBUG] Task URL: {task_url}")
        print(f"🔍 [DEBUG] Headless: {headless}")
        print("=" * 80)
        
        logger.info(f"Scraping replies for @{username} looking for '{keyword}'...")

        url = f"https://x.com/{username}/with_replies"
        print(f"🌐 [DEBUG] Navigating to: {url}")
        logger.debug(f"Navigating to {url}")
        driver.get(url)
        
        # Try to load cookies if available
        try:
            import pickle
            import os
            cookie_file = "twitter_cookies.pkl"
            if os.path.exists(cookie_file):
                print("🍪 [DEBUG] Loading Twitter cookies...")
                with open(cookie_file, 'rb') as f:
                    cookies = pickle.load(f)
                    for cookie in cookies:
                        try:
                            driver.add_cookie(cookie)
                        except Exception as e:
                            print(f"⚠️ [DEBUG] Failed to add cookie: {e}")
                print("✅ [DEBUG] Cookies loaded, refreshing page...")
                driver.refresh()
        except Exception as e:
            print(f"⚠️ [DEBUG] Cookie loading failed: {e}")
        
        print("⏳ [DEBUG] Waiting 20 seconds for page to load...")
        import random
        time.sleep(30)
        print("✅ [DEBUG] Page loaded")

        print("🔍 [DEBUG] Searching for tweets (CSS selector: 'article')...")
        tweets = driver.find_elements(By.CSS_SELECTOR, "article")
        print(f"✅ [DEBUG] Found {len(tweets)} tweets")
        logger.debug(f"Found {len(tweets)} tweets")
        
        # If no tweets found, try refreshing once
        if len(tweets) == 0:
            print("⚠️ [DEBUG] No tweets found, refreshing page...")
            driver.refresh()
            time.sleep(15)
            tweets = driver.find_elements(By.CSS_SELECTOR, "article")
            print(f"🔄 [DEBUG] After refresh: Found {len(tweets)} tweets")
        parent_link = None
        current_url = driver.current_url  # Store original URL
        processed_count = 0  # Track how many tweets we've processed

        while processed_count < len(tweets):
            # Get current tweets (re-find them in case we navigated away)
            tweets = driver.find_elements(By.CSS_SELECTOR, "article")
            
            if processed_count >= len(tweets):
                print(f"⚠️ [DEBUG] No more tweets to process")
                break
                
            t = tweets[processed_count]
            print(f"\n🔍 [DEBUG] Processing tweet #{processed_count+1}/{len(tweets)}...")
            text = t.text
            print(f"📝 [DEBUG] Tweet text preview: {text[:100]}...")
            
            if keyword.lower() in text.lower():
                print(f"✅ [DEBUG] Found keyword '{keyword}' in tweet #{processed_count+1}")
                logger.info(f"Found keyword '{keyword}' in tweet #{processed_count}")
                
                # Extract reply link before navigating
                try:
                    print("🔍 [DEBUG] Extracting reply link...")
                    reply_link = t.find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                    print(f"✅ [DEBUG] Reply link found: {reply_link}")
                    logger.debug(f"Reply link: {reply_link}")
                except Exception as e:
                    print(f"❌ [DEBUG] Could not extract reply link: {e}")
                    logger.warning(f"Could not extract reply link: {e}")
                    processed_count += 1
                    continue

                # If the reply link itself matches the task URL, we already have a positive match
                try:
                    if task_url and urls_match(reply_link, task_url):
                        print("✅ [DEBUG] Reply link matches task URL directly — treating as success")
                        parent_link = task_url
                        break
                except Exception as e:
                    print(f"⚠️ [DEBUG] urls_match check failed: {e}")

                # Navigate to the reply thread with a light retry for transient load issues
                attempts = 0
                while attempts < 2:
                    print(f"🌐 [DEBUG] Navigating to reply: {reply_link} (attempt {attempts+1}/2)")
                    driver.get(reply_link)
                    print("⏳ [DEBUG] Waiting 5 seconds for thread to load...")
                    time.sleep(5)
                    # Check basic readiness: presence of any article
                    try:
                        if driver.find_elements(By.CSS_SELECTOR, "article"):
                            print("✅ [DEBUG] Thread page loaded")
                            break
                    except Exception:
                        pass
                    attempts += 1
                
                # Process the thread to find parent link
                parent_link = process_thread_for_parent(driver, keyword, reply_link, task_url)
                
                # Navigate back to original page to continue searching
                print(f"🔄 [DEBUG] Navigating back to original page...")
                driver.get(current_url)
                time.sleep(3)  # Wait for page to reload
                
                # If we found a matching parent link, break out of the loop
                if parent_link:
                    print(f"✅ [DEBUG] Found matching parent link, stopping search")
                    break
                else:
                    print(f"🔄 [DEBUG] Parent link didn't match, continuing search...")
                    processed_count += 1
            else:
                print(f"⏭️ [DEBUG] Keyword not found in tweet #{processed_count+1}, continuing...")
                processed_count += 1

        if not parent_link:
            print(f"⚠️ [DEBUG] No tweet with keyword '{keyword}' found for @{username}")
            logger.warning(f"No tweet with keyword '{keyword}' found for @{username}")
        else:
            print(f"✅ [DEBUG] SCRAPE_REPLIES COMPLETED - Parent link: {parent_link}")

        print("=" * 80)
        return parent_link
    except Exception as e:
        print(f"❌ [DEBUG] Error in scrape_replies: {e}")
        logger.error(f"❌ Error scraping replies: {e}")
        return None
    finally:
        if owns_driver and driver:
            try:
                print("🧹 [DEBUG] Closing driver...")
                driver.quit()
                print("✅ [DEBUG] Driver closed successfully")
                logger.debug("Driver closed")
                
                # Clean up temporary profile directory
                if hasattr(driver, '_temp_profile') and driver._temp_profile:
                    try:
                        shutil.rmtree(driver._temp_profile, ignore_errors=True)
                        print(f"🧹 [DEBUG] Cleaned up temp profile: {driver._temp_profile}")
                    except Exception as profile_cleanup_err:
                        print(f"⚠️ [DEBUG] Failed to cleanup temp profile: {profile_cleanup_err}")
                        logger.warning(f"Failed to cleanup temp profile: {profile_cleanup_err}")
                        
            except Exception as e:
                print(f"⚠️ [DEBUG] Error during cleanup: {e}")
                logger.warning(f"Error during cleanup: {e}")


def check_retweet(username, task_url, login_user=None, login_pass=None, headless=True, existing_driver=None):
    """Check if user has retweeted the specified tweet"""
    driver = existing_driver
    owns_driver = False
    try:
        if not driver:
            driver = get_driver(headless=headless)
            ensure_driver_session(driver, login_user, login_pass)
            owns_driver = True
            
        print("=" * 80)
        print(f"🔍 [DEBUG] STARTING CHECK_RETWEET")
        print(f"🔍 [DEBUG] Username: @{username}")
        print(f"🔍 [DEBUG] Task URL: {task_url}")
        print(f"🔍 [DEBUG] Headless: {headless}")
        print("=" * 80)
        
        logger.info(f"Checking if @{username} retweeted: {task_url}")

        url = f"https://x.com/{username}"
        print(f"🌐 [DEBUG] Navigating to: {url}")
        logger.debug(f"Navigating to {url}")
        driver.get(url)
        
        # Try to load cookies if available
        try:
            import pickle
            import os
            cookie_file = "twitter_cookies.pkl"
            if os.path.exists(cookie_file):
                print("🍪 [DEBUG] Loading Twitter cookies...")
                with open(cookie_file, 'rb') as f:
                    cookies = pickle.load(f)
                    for cookie in cookies:
                        try:
                            driver.add_cookie(cookie)
                        except Exception as e:
                            print(f"⚠️ [DEBUG] Failed to add cookie: {e}")
                print("✅ [DEBUG] Cookies loaded, refreshing page...")
                driver.refresh()
        except Exception as e:
            print(f"⚠️ [DEBUG] Cookie loading failed: {e}")
        
        print("⏳ [DEBUG] Waiting 5-8 seconds for page to load...")
        import random
        time.sleep(random.uniform(5, 8))
        print("✅ [DEBUG] Page loaded")

        print("🔍 [DEBUG] Searching for posts (CSS selector: article a[href*='/status/'])...")
        posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
        print(f"✅ [DEBUG] Found {len(posts)} posts")
        logger.debug(f"Found {len(posts)} posts")
        
        # If no posts found, try refreshing once
        if len(posts) == 0:
            print("⚠️ [DEBUG] No posts found, refreshing page...")
            driver.refresh()
            time.sleep(random.uniform(3, 5))
            posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
            print(f"🔄 [DEBUG] After refresh: Found {len(posts)} posts")

        print(f"🔍 [DEBUG] Checking if task_url is in any post...")
        retweeted = False
        for idx, p in enumerate(posts):
            post_href = p.get_attribute("href")
            print(f"🔍 [DEBUG] Post {idx+1}/{len(posts)}: {post_href}")
            if task_url in post_href:
                retweeted = True
                print(f"✅ [DEBUG] MATCH FOUND! Task URL found in post {idx+1}")
                break

        if retweeted:
            print(f"✅ [DEBUG] Retweet confirmed for @{username}")
            logger.info(f"✅ Retweet confirmed for @{username}")
        else:
            print(f"❌ [DEBUG] No retweet found for @{username}")
            logger.warning(f"❌ No retweet found for @{username}")

        print("=" * 80)
        return retweeted
    except Exception as e:
        print(f"❌ [DEBUG] Error in check_retweet: {e}")
        logger.error(f"❌ Error checking retweet: {e}")
        return False
    finally:
        if owns_driver and driver:
            try:
                print("🧹 [DEBUG] Closing driver...")
                driver.quit()
                print("✅ [DEBUG] Driver closed successfully")
                logger.debug("Driver closed")
                
                # Clean up temporary profile directory
                if hasattr(driver, '_temp_profile') and driver._temp_profile:
                    try:
                        shutil.rmtree(driver._temp_profile, ignore_errors=True)
                        print(f"🧹 [DEBUG] Cleaned up temp profile: {driver._temp_profile}")
                    except Exception as profile_cleanup_err:
                        print(f"⚠️ [DEBUG] Failed to cleanup temp profile: {profile_cleanup_err}")
                        logger.warning(f"Failed to cleanup temp profile: {profile_cleanup_err}")
                        
            except Exception as e:
                print(f"⚠️ [DEBUG] Error during cleanup: {e}")
                logger.warning(f"Error during cleanup: {e}")





# ---------------- TELEGRAM BOT ----------------

# ...existing code...
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command - register new users and process referral codes."""
    try:
        telegram_id = update.message.from_user.id
        tg_username = update.message.from_user.username or "Unknown"
        logger.info(f"/start from {telegram_id} (@{tg_username})")

        # Process start args (referral code) if present
        args = context.args or []
        ref_code = args[0].strip() if args else None

        user = users_col.find_one({"telegram_id": telegram_id})

        # --- REFERRAL HANDLING (accepts token OR numeric telegram_id) ---
        if ref_code:
            # Resolve referrer by token first, then by numeric id fallback
            referrer = users_col.find_one({"referral_code": ref_code})
            if not referrer and ref_code.isdigit():
                try:
                    ref_tid = int(ref_code)
                    referrer = users_col.find_one({"telegram_id": ref_tid})
                except Exception:
                    referrer = None

            if referrer and referrer.get("telegram_id") != telegram_id:
                award_amount = 5  # Broke coins to reward the referrer

                try:
                    if user:
                        # existing user: only apply if not already referred
                        if not user.get("referred_by"):
                            users_col.update_one(
                                {"telegram_id": telegram_id},
                                {"$set": {"referred_by": referrer.get("referral_code") or str(referrer["telegram_id"])}}
                            )
                            users_col.update_one(
                                {"telegram_id": referrer["telegram_id"]},
                                {"$inc": {"referrals_count": 1, "balance": award_amount}}
                            )
                            logger.info("Referral recorded: %s referred %s — awarded %s coins",
                                        referrer["telegram_id"], telegram_id, award_amount)
                            try:
                                await context.bot.send_message(
                                    chat_id=referrer["telegram_id"],
                                    text=(
                                        f"🎉 You received +{award_amount} Broke Coins!\n\n"
                                        f"A new user registered using your referral link.\n"
                                        f"Thank you for inviting users to Broke!"
                                    )
                                )
                            except Exception as e:
                                logger.warning("Failed to notify referrer %s: %s", referrer["telegram_id"], e, exc_info=True)
                    else:
                        # new user: insert minimal record and award referrer
                        now_ts = time.time()
                        new_user = {
                            "telegram_id": telegram_id,
                            "x_username": None,
                            "balance": 0,
                            "registered_at": now_ts,
                            "referred_by": referrer.get("referral_code") or str(referrer["telegram_id"]),
                            "referrals_count": 0
                        }
                        users_col.insert_one(new_user)
                        users_col.update_one(
                            {"telegram_id": referrer["telegram_id"]},
                            {"$inc": {"referrals_count": 1, "balance": award_amount}}
                        )
                        user = new_user
                        logger.info("Created minimal user record for %s with referral %s — awarded %s coins to %s",
                                    telegram_id, ref_code, award_amount, referrer["telegram_id"])
                        try:
                            await context.bot.send_message(
                                chat_id=referrer["telegram_id"],
                                text=(
                                    f"🎉 You received +{award_amount} Broke Coins!\n\n"
                                    f"A new user registered using your referral link ({ref_code}).\n"
                                    f"Thank you for inviting users to Broke!"
                                )
                            )
                        except Exception as e:
                            logger.warning("Failed to notify referrer %s: %s", referrer["telegram_id"], e, exc_info=True)
                except Exception as e:
                    logger.error("Error processing referral for %s referred by %s: %s", telegram_id, ref_code, e, exc_info=True)
        # Ensure referral code exists for this user (create lazily)
        if user:
            if not user.get("referral_code"):
                get_or_create_referral_code(telegram_id)

        # If user already registered (has X username), show keyboard and exit
        if user and user.get("x_username"):
            # Prepare keyboard depending on admin status
            if telegram_id in ADMINS:
                keyboard = ReplyKeyboardMarkup(
                    [["Add task", "View users"]],
                    resize_keyboard=True,
                    one_time_keyboard=False
                )
            else:
                keyboard = ReplyKeyboardMarkup(
                    [
                        ["Check balance", "Referral link"],
                        ["Set wallet", "Withdraw payment"],
                        ["Contact support"]
                    ],
                    resize_keyboard=True,
                    one_time_keyboard=False
                )
            
            await safe_reply(
                update.message,
                f"✅ You are already registered as @{user['x_username']}.\n"
                f"If you have any issue contact support: {SUPPORT_ID}",
                reply_markup=keyboard
            )
            return

        # Send welcome image + message for new / partially-registered users
        welcome_img_path = "welcome.jpg"
        referral_link = ""
        try:
            me = await context.bot.get_me()
            bot_username = me.username or os.getenv("BOT_USERNAME", "")
            if user and user.get("referral_code"):
                referral_link = f"\n\n🔗 Your referral link:\nhttps://t.me/{bot_username}?start={user['referral_code']}"
        except Exception:
            # ignore get_me errors; referral_link may remain empty
            pass

        caption = (
            "👋 Welcome to Broke Task Bot!\n\n"
            "Please send your X (Twitter) username to register.\n"
            "Example: `elonmusk` or `@elonmusk`"
        )
        text_msg = (
            "👋 Welcome to Broke Task Bot!\n\n"
            "Send your X (Twitter) username (without @) to register and start earning Broke Coins."
            f"{referral_link}"
        )

        if os.path.exists(welcome_img_path):
            await context.bot.send_photo(
                chat_id=update.message.chat_id,
                photo=InputFile(welcome_img_path),
                caption=caption,
                parse_mode="Markdown"
            )
            await safe_reply(update.message, "Please send your X username to continue:")
        else:
            await safe_reply(update.message, text_msg)

    except Exception as e:
        logger.error("Error in start command: %s", e, exc_info=True)
        await safe_reply(update.message, "❌ An error occurred. Please try again later.")
# ...existing code...


async def register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /register command"""
    try:
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] /register command from user {telegram_id}")
        logger.info(f"/register command from user {telegram_id}")
        await update.message.reply_text("Please send me your X username (without @).")
    except Exception as e:
        print(f"❌ [DEBUG] Error in register command: {e}")
        logger.error(f"Error in register command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle text messages - registration and menu options"""
    try:
        text = update.message.text
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] Message from user {telegram_id}: {text[:50]}")
        logger.info(f"Message from user {telegram_id}: {text[:50]}")

        user = users_col.find_one({"telegram_id": telegram_id})

         # If user is in withdraw interactive flow, treat this message as amount
        if telegram_id in withdraw_pending and not text.startswith("/"):
            withdraw_pending.discard(telegram_id)
            cleaned = text.replace(",", "").strip()
            try:
                amount = float(cleaned)
            except Exception:
                await safe_reply(update.message, "❌ Invalid amount. Please send a numeric value like: 50000")
                return
            MIN_WITHDRAW = get_min_withdraw()
            await _process_withdraw_request(update.message, telegram_id, amount, MIN_WITHDRAW)
            return

        # If admin is in "awaiting add task" mode, treat next non-command message as the task
        if telegram_id in admin_pending_add and not text.startswith("/"):
            # Expect format: <task_url> <reward>
            parts = text.strip().split()
            if len(parts) >= 2:
                tweet_url = parts[0]
                try:
                    reward = float(parts[1])
                except Exception:
                    await safe_reply(update.message, "❌ Invalid reward. Use a number like: https://x.com/... 10")
                    admin_pending_add.discard(telegram_id)
                    return

                # Reuse add_task handler by setting context.args and calling it
                context.args = [tweet_url, str(reward)]
                admin_pending_add.discard(telegram_id)
                await add_task(update, context)
                return
            else:
                await safe_reply(update.message, "❌ Invalid format. Send: <task_url> <reward>")
                return

        # If registered user pressed one of the reply-keyboard buttons, handle it
        if user:
            cleaned_text = text.strip()
            lowered = cleaned_text.lower()

            # Admin-specific quick actions
            if telegram_id in ADMINS:
                if lowered == "add task":
                    admin_pending_add.add(telegram_id)
                    await safe_reply(
                        update.message,
                        "📥 Send the new task in this format on the next message:\n\n<task_url> <reward>\n\nExample:\nhttps://x.com/author/status/12345 10"
                    )
                    return
                if lowered == "view users":
                    # call existing admin users report
                    await list_users(update, context)
                    return

                # Show admin keyboard (ensure they see it when they send non-command text)
                if not text.startswith("/"):
                    keyboard = ReplyKeyboardMarkup(
                        [["Add task", "View users"]],
                        resize_keyboard=True,
                        one_time_keyboard=False
                    )
                    await safe_reply(
                        update.message,
                        "Admin actions:",
                        reply_markup=keyboard
                    )
                    return

            # Regular user quick-actions: initial keyboard has Check balance + Menu
            if lowered == "check balance":
                await balance(update, context)
                return


            if lowered in ("referral link", "referral"):
                try:
                    me = await context.bot.get_me()
                    bot_username = me.username or (os.getenv("BOT_USERNAME") or "")
                    ref = f"https://t.me/{bot_username}?start={telegram_id}" if bot_username else f"Use this id as referral: {telegram_id}"
                    await safe_reply(update.message, f"🔗 Your referral link:\n{ref}")
                except Exception as e:
                    logger.error(f"Error generating referral link for {telegram_id}: {e}", exc_info=True)
                    await safe_reply(update.message, "❌ Could not generate referral link right now.")
                return

            if lowered == "withdraw payment":
                user_balance = user.get("balance", 0)
                min_withdraw = get_min_withdraw()
                
                if user_balance < min_withdraw:
                    await safe_reply(
                        update.message,
                        f"❌ You do not have the minimum withdrawal amount.\n\n"
                        f"💰 Your balance: {int(user_balance):,} Broke Coins\n"
                        f"💸 Minimum withdrawal: {min_withdraw:,} Broke Coins\n\n"
                        f"Complete more tasks to earn {min_withdraw - int(user_balance):,} more Broke Coins!"
                    )
                    return
                
                # Check if wallet is set
                wallet_address = user.get("wallet_address")
                if not wallet_address:
                    await safe_reply(
                        update.message,
                        f"❌ No Solana wallet set!\n\n"
                        f"💰 Your balance: {int(user_balance):,} Broke Coins\n"
                        f"💸 Minimum withdrawal: {min_withdraw:,} Broke Coins\n\n"
                        f"Please set your Solana wallet first using /wallet <address>"
                    )
                    return
                
                # Start withdrawal flow
                await safe_reply(
                    update.message,
                    f"💸 Withdrawal Request\n\n"
                    f"💰 Your balance: {int(user_balance):,} Broke Coins\n"
                    f"💳 Wallet: {wallet_address[:8]}...{wallet_address[-8:]}\n"
                    f"💸 Minimum: {min_withdraw:,} Broke Coins\n\n"
                    f"Enter the amount you want to withdraw:"
                )
                
                # Add user to withdrawal pending
                withdraw_pending.add(telegram_id)
                return


            if lowered == "set wallet":
                await safe_reply(
                    update.message,
                    "Send your Solana wallet using /wallet <address> or paste the address directly."
                )
                return

            if lowered == "contact support":
                await support(update, context)
                return

            if is_valid_solana_wallet(cleaned_text):
                updated_user = update_wallet_record(telegram_id, cleaned_text)
                if updated_user:
                    await safe_reply(
                        update.message,
                        "✅ Wallet saved!\nFuture Broke payouts will be sent to:\n"
                        f"{cleaned_text}"
                    )
                else:
                    await safe_reply(
                        update.message,
                        "❌ Could not save your wallet right now. Please try again or use /wallet <address>."
                    )
                return

            # If none of the above and not a command, show the main keyboard for regular users
            # But only if user is not in any pending flow AND has completed registration (has X username)
            if (not text.startswith("/") and 
                telegram_id not in withdraw_pending and 
                telegram_id not in admin_pending_add and
                user.get("x_username")):
                keyboard = ReplyKeyboardMarkup(
                    [
                        ["Check balance", "Referral link"],
                        ["Set wallet", "Withdraw payment"],
                        ["Contact support"]
                    ],
                    resize_keyboard=True,
                    one_time_keyboard=False
                )
                await safe_reply(
                    update.message,
                    "Select an action below, or send /wallet <address> to update your payout wallet.",
                    reply_markup=keyboard
                )
                return

        # --- Not registered yet ---
        if not user:
            # Check if user is in captcha verification process
            if telegram_id in captcha_pending:
                # User is verifying captcha
                captcha_data = captcha_pending[telegram_id]
                if text.strip() == captcha_data["captcha_code"]:
                    # Captcha correct, complete registration
                    username = captcha_data["username"]
                    print(f"✅ [DEBUG] Captcha verified, registering user {telegram_id} with X username: @{username}")
                    logger.info(f"Captcha verified, registering user {telegram_id} with X username: @{username}")
                    
                    users_col.insert_one({
                        "telegram_id": telegram_id,
                        "x_username": username,
                        "balance": 0,
                        "registered_at": time.time()
                    })
                    
                    # Remove from captcha pending
                    del captcha_pending[telegram_id]
                    
                    # Choose keyboard based on admin status
                    if telegram_id in ADMINS:
                        keyboard = ReplyKeyboardMarkup(
                            [["Add task", "View users"]],
                            resize_keyboard=True,
                            one_time_keyboard=False
                        )
                    else:
                        keyboard = ReplyKeyboardMarkup(
                            [
                                ["Check balance", "Referral link"],
                                ["Set wallet", "Withdraw payment"],
                                ["Contact support"]
                            ],
                            resize_keyboard=True,
                            one_time_keyboard=False
                        )
                    
                    await update.message.reply_text(
                        f"✅ X username registered as @{username}\nYou can now start doing tasks!",
                        reply_markup=keyboard
                    )
                else:
                    # Captcha incorrect, generate new one
                    await safe_reply(
                        update.message,
                        "❌ Incorrect captcha. Please try again.\n\n"
                        "Enter the numbers you see in the image:"
                    )
                    # Generate new captcha
                    captcha_code, captcha_img = generate_captcha()
                    captcha_pending[telegram_id]["captcha_code"] = captcha_code
                    
                    if captcha_img:
                        await context.bot.send_photo(
                            chat_id=update.message.chat_id,
                            photo=InputFile(captcha_img, filename="captcha.png"),
                            caption="🔢 Please enter the numbers you see in this image:"
                        )
                    else:
                        await safe_reply(update.message, f"🔢 Please enter these numbers: {captcha_code}")
                return
            
            # User is not in captcha process, assume this is username entry
            print(f"🔍 [DEBUG] User {telegram_id} not found in database, starting registration...")
            username = text.strip().replace("@", "")
            if username and len(username) > 0:
                print(f"🔍 [DEBUG] Username received: @{username}, generating captcha...")
                logger.info(f"Username received from {telegram_id}: @{username}, generating captcha")
                
                # Generate captcha
                captcha_code, captcha_img = generate_captcha()
                captcha_pending[telegram_id] = {
                    "username": username,
                    "captcha_code": captcha_code
                }
                
                await safe_reply(
                    update.message,
                    f"✅ Username @{username} received!\n\n"
                    "🔒 Please complete the captcha verification to continue:"
                )
                
                if captcha_img:
                    await context.bot.send_photo(
                        chat_id=update.message.chat_id,
                        photo=InputFile(captcha_img, filename="captcha.png"),
                        caption="🔢 Please enter the numbers you see in this image:"
                    )
                else:
                    await safe_reply(update.message, f"🔢 Please enter these numbers: {captcha_code}")
                return
            else:
                await update.message.reply_text(
                    "❌ That does not look like a valid X username. Please send it without the @ symbol."
                )
    except Exception as e:
        print(f"❌ [DEBUG] Error handling message: {e}")
        logger.error(f"Error handling message: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- CHECK BALANCE ----------------
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /balance command"""
    try:
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] /balance command from user {telegram_id}")
        logger.info(f"/balance command from user {telegram_id}")

        user = users_col.find_one({"telegram_id": telegram_id})
        if not user:
            print(f"⚠️ [DEBUG] Unregistered user {telegram_id} tried to check balance")
            logger.warning(f"Unregistered user {telegram_id} tried to check balance")
            await update.message.reply_text("❌ You are not registered. Use /start first.")
            return

        balance = user.get("balance", 0)
        print(f"💰 [DEBUG] User {telegram_id} balance: {balance}")
        logger.debug(f"User {telegram_id} balance: {balance}")
        await update.message.reply_text(f"💰 Your current balance: {balance} Broke Coins")
    except Exception as e:
        print(f"❌ [DEBUG] Error in balance command: {e}")
        logger.error(f"Error in balance command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


async def wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /wallet command for managing payout addresses."""
    try:
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] /wallet command from user {telegram_id}")
        logger.info(f"/wallet command from user {telegram_id}")

        user = users_col.find_one({"telegram_id": telegram_id})
        if not user:
            print(f"⚠️ [DEBUG] Unregistered user {telegram_id} attempted to set wallet")
            logger.warning(f"Unregistered user {telegram_id} attempted to set wallet")
            await update.message.reply_text("❌ You are not registered. Use /start first.")
            return

        args = context.args if context.args else []
        if not args:
            wallet_address = user.get("wallet_address")
            if wallet_address:
                status_lines = [
                    "💼 Your current payout Solana wallet address:",
                    wallet_address,
                    "",
                    "Use /wallet <address> to update it."
                ]
                if broke_payout_service.enabled():
                    status_lines.append("✅ SPL payouts are enabled for this bot.")
                else:
                    status_lines.append("⚠️ SPL payouts are currently disabled. Contact support if this persists.")
                message = "\n".join(status_lines)
            else:
                message = (
                    "💼 You have not set a payout wallet yet.\n"
                    "Send /wallet <your_solana_address> to receive token rewards."
                )
            await safe_reply(update.message, message)
            return

        new_wallet = args[0].strip()
        if not is_valid_solana_wallet(new_wallet):
            print(f"⚠️ [DEBUG] Invalid wallet address provided by user {telegram_id}: {new_wallet}")
            logger.warning(f"Invalid wallet address provided by user {telegram_id}")
            await safe_reply(
                update.message,
                "❌ That does not look like a valid Solana wallet address.\n"
                "Please double-check and send /wallet <address> again."
            )
            return

        updated_user = update_wallet_record(telegram_id, new_wallet)
        if updated_user:
            print(f"✅ [DEBUG] Wallet address updated for user {telegram_id}: {new_wallet}")
            await safe_reply(
                update.message,
                "✅ Wallet saved!\n"
                "Future Broke payouts will be sent to:\n"
                f"{new_wallet}"
            )
        else:
            print(f"❌ [DEBUG] Failed to update wallet for user {telegram_id}")
            await safe_reply(
                update.message,
                "❌ Could not save your wallet right now. Please try again shortly."
            )
    except Exception as e:
        print(f"❌ [DEBUG] Error in wallet command: {e}")
        logger.error(f"Error in wallet command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- SUPPORT BUTTON ----------------
async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /support command"""
    try:
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] /support command from user {telegram_id}")
        logger.info(f"/support command from user {telegram_id}")
        await update.message.reply_text(f"📞 For support, contact: {SUPPORT_ID}")
    except Exception as e:
        print(f"❌ [DEBUG] Error in support command: {e}")
        logger.error(f"Error in support command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")

#-----------------verify-task---------------------------------------
# def verify_task_worker(username, task_url, login_user, login_pass, headless=True):
#     """
#     Run both checks (scrape_replies + check_retweet) inside a single thread-pool worker.
#     This ensures one verification consumes one executor slot so multiple users can be
#     verified concurrently up to SELENIUM_WORKERS.
#     """
#     try:
#         parent_link = scrape_replies(username, "$Broke", login_user, login_pass, headless=headless)
#         retweeted = check_retweet(username, task_url, login_user, login_pass, headless=headless)
#         return parent_link, retweeted
#     except Exception as e:
#         logger.error(f"verify_task_worker error: {e}", exc_info=True)
#         return None, False



async def broadcast_new_task(tweet_url, reward):
    """Create and broadcast a new task to all users."""
    bot = Bot(token=BOT_TOKEN)  # ✅ Create bot instance directly

    # Generate auto-incrementing task_id
    last_task = tasks_col.find_one(sort=[("task_id", -1)])
    next_task_id = (last_task["task_id"] + 1) if last_task and "task_id" in last_task else 1

    # Create the new task document
    task_doc = {
        "task_id": next_task_id,
        "url": tweet_url,  # Changed from "tweet_url" to "url" for consistency with v3
        "reward": reward,
        "created_at": time.time(),  # Changed to time.time() for consistency
        "status": "active"
    }
    tasks_col.insert_one(task_doc)
    
    # Initialize claims record
    claims_col.insert_one({"task_id": next_task_id, "telegram_ids": []})

    # Prepare broadcast message
    message_text = (
        f"📢 <b>New Task #{next_task_id}!</b>\n\n"
        f"💬 Comment <code>$Broke</code> and Retweet this post.\n"
        f"💰 Reward: <b>{reward} Broke Coin</b>\n"
        f"🔗 {tweet_url}"
    )

    keyboard = [
        [
            InlineKeyboardButton("Go to Post", url=tweet_url),
            InlineKeyboardButton("Verify", callback_data=f"verify|{next_task_id}|0")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    users = list(users_col.find({}))
    sent_count, failed_count = 0, 0

    for user in users:
        try:
            await bot.send_message(
                chat_id=user["telegram_id"],
                text=message_text,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML
            )
            sent_count += 1
            print(f"✅ [DEBUG] Task #{next_task_id} sent to user {user['telegram_id']}")
        except Exception as e:
            failed_count += 1
            print(f"❌ Could not send to {user.get('telegram_id')}: {e}")
            logger.warning(f"Failed to send task to user {user['telegram_id']}: {e}")

    print(f"✅ Broadcast complete: {sent_count} sent, {failed_count} failed.")
    logger.info(f"Task #{next_task_id} broadcast complete: {sent_count} sent, {failed_count} failed")
    return next_task_id, sent_count, failed_count

# ---------------- ADD TASK (Admin) ----------------
async def add_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /add_task command (Admin only)"""
    try:
        telegram_id = update.message.from_user.id
        print(f"📱 [DEBUG] /add_task command from user {telegram_id}")
        logger.info(f"/add_task command from user {telegram_id}")

        if telegram_id not in ADMINS:
            print(f"⚠️ [DEBUG] Unauthorized add_task attempt by user {telegram_id}")
            logger.warning(f"Unauthorized add_task attempt by user {telegram_id}")
            await update.message.reply_text("❌ You are not authorized.")
            return

        if len(context.args) < 2:
            print(f"⚠️ [DEBUG] Invalid add_task args from admin {telegram_id}")
            logger.warning(f"Invalid add_task args from admin {telegram_id}")
            await update.message.reply_text("Usage: /add_task <tweet_url> <reward>")
            return

        tweet_url, reward = context.args[0], float(context.args[1])
        print(f"✅ [DEBUG] Creating new task: URL={tweet_url}, Reward={reward}")
        logger.info(f"Creating new task: URL={tweet_url}, Reward={reward}")

        task_id, sent_count, failed_count = await broadcast_new_task(context, tweet_url, reward)

        print(f"✅ [DEBUG] Task #{task_id} created successfully")
        logger.info(f"✅ Task #{task_id} created successfully")

        keyboard = [
            [InlineKeyboardButton("Go to Post", url=tweet_url),
             InlineKeyboardButton("Verify", callback_data=f"verify|{task_id}|0")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        message_text = (
            f"📢 **New Task #{task_id}!**\n\n"
            f"💬 Comment `$Broke` and Retweet this post.\n"
            f"💰 Reward: {reward} Broke Coin\n"
            f"🔗 {tweet_url}"
        )

        keyboard = [
        [InlineKeyboardButton("Go to Post", url=tweet_url),
         InlineKeyboardButton("Verify", callback_data=f"verify|{task_id}|0")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)


        print(f"🔍 [DEBUG] Fetching all users from database...")
        users = users_col.find({})
        sent_count = 0
        failed_count = 0

        for user in users:
            try:
                print(f"📤 [DEBUG] Sending task to user {user['telegram_id']}...")
                await context.bot.send_message(
                    chat_id=user["telegram_id"],
                    text=message_text,
                    reply_markup=reply_markup
                )
                sent_count += 1
                print(f"✅ [DEBUG] Task sent to user {user['telegram_id']}")
            except Exception as e:
                failed_count += 1
                print(f"❌ [DEBUG] Failed to send task to user {user['telegram_id']}: {e}")
                logger.warning(f"Failed to send task to user {user['telegram_id']}: {e}")

        print(f"📊 [DEBUG] Task broadcast complete: {sent_count} sent, {failed_count} failed")
        logger.info(f"Task broadcast complete: {sent_count} sent, {failed_count} failed")
        await update.message.reply_text(
            f"✅ Task #{task_id} sent to {sent_count} users ({failed_count} failed)."
        )
    except Exception as e:
        print(f"❌ [DEBUG] Error in add_task command: {e}")
        logger.error(f"Error in add_task command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")

# ---------------- List Users (Admin) ----------------

async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin command to list all registered users with balances and stats"""
    try:
        telegram_id = update.message.from_user.id
        print(f"📊 [DEBUG] /users command from user {telegram_id}")
        logger.info(f"/users command from user {telegram_id}")

        # Only allow admins
        if telegram_id not in ADMINS:
            print(f"⚠️ [DEBUG] Unauthorized /users attempt by {telegram_id}")
            await update.message.reply_text("❌ You are not authorized to use this command.")
            return

        users = list(users_col.find({}))
        total_users = len(users)

        if total_users == 0:
            await update.message.reply_text("ℹ️ No registered users found.")
            return

        report_lines = [f"📊 **Registered Users Report**", f"👥 Total Users: {total_users}", ""]

        for user in users:
            uid = user.get("telegram_id")
            uname = user.get("x_username", "—")
            wallet = user.get("wallet_address", "Not set")
            balance = user.get("balance", 0)

            # Count tasks completed (based on claims)
            tasks_done = claims_col.count_documents({"telegram_ids": uid})

            report_lines.append(
                f"🧍 @{uname}\n"
                f"🆔 {uid}\n"
                f"💰 Balance: {balance}\n"
                f"✅ Tasks Done: {tasks_done}\n"
                f"💼 Wallet: {wallet}\n"
                f"{'-'*25}"
            )

        # If message too long for Telegram (limit ~4096 chars)
        report_text = "\n".join(report_lines)
        if len(report_text) > 4000:
            file_name = f"user_report_{int(time.time())}.txt"
            with open(file_name, "w", encoding="utf-8") as f:
                f.write(report_text)
            await update.message.reply_document(document=open(file_name, "rb"))
            os.remove(file_name)
        else:
            await update.message.reply_text(report_text, parse_mode="Markdown")

    except Exception as e:
        print(f"❌ [DEBUG] Error in /users command: {e}")
        logger.error(f"Error in /users command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred while fetching users.")

# ---------------- BUTTON HANDLER ----------------
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline button callbacks - task verification"""
    query = update.callback_query
    await query.answer()

    try:
        data = query.data.split("|")
        telegram_id = query.from_user.id
        print(f"🔘 [DEBUG] Button pressed by user {telegram_id}, data: {query.data}")

        if data[0] == "verify":
            task_id = int(data[1])
            print(f"✅ [DEBUG] Verification request for task #{task_id} from user {telegram_id}")
            logger.info(f"Verification request for task #{task_id} from user {telegram_id}")

            print(f"🔍 [DEBUG] Looking up user {telegram_id} in database...")
            user = users_col.find_one({"telegram_id": telegram_id})

            if not user:
                print(f"⚠️ [DEBUG] Unregistered user {telegram_id} tried to verify task")
                logger.warning(f"Unregistered user {telegram_id} tried to verify task")
                await safe_reply(query.message, "❌ You are not registered. Use /start first.")
                return

            username = user.get("x_username")
            print(f"✅ [DEBUG] User found: @{username}")
            
            if not username:
                print(f"⚠️ [DEBUG] User {telegram_id} has no X username")
                logger.warning(f"User {telegram_id} has no X username")
                await safe_reply(query.message, "❌ Please register your X username first using /start.")
                return

            # Check if already claimed
            print(f"🔍 [DEBUG] Checking if user {telegram_id} already claimed task #{task_id}...")
            claim = claims_col.find_one({"task_id": task_id})
            if claim and telegram_id in claim.get("telegram_ids", []):
                print(f"⚠️ [DEBUG] User {telegram_id} already claimed task #{task_id}")
                logger.info(f"User {telegram_id} already claimed task #{task_id}")
                await safe_reply(query.message, "❌ You have already claimed this task.")
                return

            # Send immediate "please wait" message to user
            await safe_reply(
                query.message,
                f"⏳ Please wait, verifying your task for @{username}... This may take up to 1 minute."
            )
            print(f"⏳ [DEBUG] Starting verification process...")

            print(f"🔍 [DEBUG] Looking up task #{task_id} in database...")
            task = tasks_col.find_one({"task_id": task_id})
            if not task:
                print(f"❌ [DEBUG] Task #{task_id} not found in database")
                logger.error(f"Task #{task_id} not found in database")
                await safe_reply(query.message, "❌ Task not found.")
                return

            task_url = task["url"]
            reward = task["reward"]
            print(f"✅ [DEBUG] Task found: URL={task_url}, Reward={reward}")
            print(f"🔍 [DEBUG] Verifying: user=@{username}, task_url={task_url}")
            logger.info(f"Verifying: user=@{username}, task_url={task_url}")

            try:
                # Schedule combined verification worker in executor. Each verification uses one slot.
                print("=" * 80)
                print("🔍 [DEBUG] Scheduling combined verification worker (scrape + retweet) ...")
                print("=" * 80)
                loop = asyncio.get_running_loop()
                verify_func = partial(verify_task_worker, username, task_url, X_LOGIN_USER, X_LOGIN_PASS, True)

                print("⏳ [DEBUG] Scheduling verification in thread pool...")
                f_verify = loop.run_in_executor(EXECUTOR, verify_func)

                # Await combined result (this will run concurrently for multiple users up to executor limit)
                parent_link, retweeted = await f_verify

                print(f"📊 [DEBUG] Combined verify result - parent_link: {parent_link}, retweeted: {retweeted}")

                print("=" * 80)
                print(f"📊 [DEBUG] VERIFICATION RESULTS:")
                print(f"📊 [DEBUG] parent_link: {parent_link}")
                print(f"📊 [DEBUG] retweeted: {retweeted}")
                print(f"📊 [DEBUG] parent_link matches task_url: {parent_link is not None}")
                print("=" * 80)
                logger.info(f"Verification results: parent_link={parent_link}, retweeted={retweeted}")

                # Use the new URL matching function
                parent_matches = urls_match(parent_link, task_url) if parent_link else False

                if parent_matches and retweeted:
                    print(f"✅ [DEBUG] Verification SUCCESSFUL for user {telegram_id} on task #{task_id}")
                    logger.info(f"✅ Verification successful for user {telegram_id} on task #{task_id}")

                    # Record claim
                    print(f"💾 [DEBUG] Recording claim for user {telegram_id}...")
                    claims_col.update_one(
                        {"task_id": task_id},
                        {"$push": {"telegram_ids": telegram_id}}
                    )
                    print(f"✅ [DEBUG] Claim recorded")

                    # Add reward to balance only (no immediate payout)
                    now_ts = time.time()
                    print(f"💰 [DEBUG] Adding {reward} coins to user {telegram_id} balance...")
                    users_col.update_one(
                        {"telegram_id": telegram_id},
                        {
                            "$inc": {"balance": reward},
                            "$set": {"updated_at": now_ts}
                        }
                    )
                    print(f"✅ [DEBUG] Balance updated: +{reward} coins")
                    logger.info(f"Added {reward} coins to user {telegram_id}")

                    # Show congratulations message
                    await safe_reply(
                        query.message, 
                        f"🎉 Congratulations! Verification is successful and {reward} Broke Coins are added to your balance.\n\n"
                        f"💳 Your current balance: {int(user.get('balance', 0) + reward):,} Broke Coins\n\n"
                        f"💸 Use /withdraw to withdraw your coins when you reach the minimum amount."
                    )
                else:
                    print(f"❌ [DEBUG] Verification FAILED for user {telegram_id} on task #{task_id}")
                    print(f"❌ [DEBUG] Reason: parent_link={bool(parent_link)}, retweeted={retweeted}")
                    logger.warning(f"❌ Verification failed for user {telegram_id} on task #{task_id}")

                    # Build granular failure message
                    fail_parts = []
                    if not parent_matches:
                        fail_parts.append("Could not find your '$Broke' reply on the required thread")
                    if not retweeted:
                        fail_parts.append("Retweet not detected")

                    status_lines = [
                        f"- Reply check: {'PASSED' if parent_matches else 'FAILED'}",
                        f"- Retweet check: {'PASSED' if retweeted else 'FAILED'}",
                    ]

                    detail_line = " and ".join(fail_parts) if fail_parts else "Unknown reason"

                    await safe_reply(
                        query.message,
                        (
                            "❌ Verification failed.\n" +
                            "\n".join(status_lines) +
                            "\n\n" +
                            f"Details: {detail_line}.\n\n" +
                            "Make sure you:\n" +
                            "1. Commented '$Broke' on the post\n" +
                            "2. Retweeted the post\n\n" +
                            f"Task URL: {task_url}"
                        )
                    )
            except Exception as e:
                print(f"❌ [DEBUG] Verification error for user {telegram_id}: {e}")
                logger.error(f"Verification error for user {telegram_id}: {e}", exc_info=True)
                err_text = str(e)[:100] if str(e) else "Unexpected error."
                await safe_reply(
                    query.message,
                    "❌ Verification error.\n"
                    "This usually happens due to a network issue. Please try again in a moment."
                )
                logger.debug(f"Verification error details: {err_text}")

    except Exception as e:
        print(f"❌ [DEBUG] Error in button handler: {e}")
        logger.error(f"Error in button handler: {e}", exc_info=True)
        await safe_reply(query.message, "❌ An error occurred. Please try again later.")


# ---------------- MAIN ----------------
def main():
    """Main function to start the bot"""
    try:
        print("=" * 80)
        print("🤖 [DEBUG] BROKE TASK BOT STARTING...")
        print("=" * 80)
        logger.info("=" * 60)
        logger.info("🤖 Broke Task Bot Starting...")
        logger.info("=" * 60)

        cleanup_on_startup()

        print("🔧 [DEBUG] Building application...")
        logger.info("Building application...")

        # Build app with increased timeouts and optional proxy
        builder = ApplicationBuilder().token(TELEGRAM_TOKEN).concurrent_updates(True)

        # Add proxy if configured
        if PROXY_URL:
            print(f"🌐 [DEBUG] Using proxy: {PROXY_URL}")
            logger.info(f"Using proxy: {PROXY_URL}")
            # Create custom request with proxy
            request = HTTPXRequest(
                connection_pool_size=8,
                connect_timeout=30.0,
                read_timeout=30.0,
                write_timeout=30.0,
                pool_timeout=30.0,
            )
            builder = builder.request(request).proxy_url(PROXY_URL)
        else:
            # No proxy - use timeout parameters directly
            print("🔧 [DEBUG] No proxy configured, using direct connection")
            logger.debug("No proxy configured, using direct connection")
            builder = (
                builder
                .connect_timeout(30.0)
                .read_timeout(30.0)
                .write_timeout(30.0)
                .pool_timeout(30.0)
                .connection_pool_size(8)
            )

        print("🔨 [DEBUG] Building app instance...")
        app = builder.build()
        print("✅ [DEBUG] App instance created")

        print("🔧 [DEBUG] Registering command handlers...")
        logger.info("Registering command handlers...")
        
        print("  📝 [DEBUG] Registering /start handler...")
        app.add_handler(CommandHandler("start", start))
        print("  📝 [DEBUG] Registering /register handler...")
        app.add_handler(CommandHandler("register", register))
        print("  📝 [DEBUG] Registering /balance handler...")
        app.add_handler(CommandHandler("balance", balance))
        print("  📝 [DEBUG] Registering /wallet handler...")
        app.add_handler(CommandHandler("wallet", wallet))
        print("  📝 [DEBUG] Registering /support handler...")
        app.add_handler(CommandHandler("support", support))
        print("  📝 [DEBUG] Registering /add_task handler...")
        app.add_handler(CommandHandler("add_task", add_task))
        print("  📝 [DEBUG] Registering /users handler...")
        app.add_handler(CommandHandler("users", list_users))
        print("  📝 [DEBUG] Registering /withdraw handler...")
        app.add_handler(CommandHandler("withdraw", withdraw))

        print("  📝 [DEBUG] Registering text message handler...")
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
        print("  📝 [DEBUG] Registering callback query handler...")
        app.add_handler(CallbackQueryHandler(button))

        print("✅ [DEBUG] All handlers registered successfully")
        logger.info("✅ All handlers registered successfully")
        
        print("=" * 80)
        print("🤖 [DEBUG] BOT IS NOW RUNNING AND POLLING FOR UPDATES...")
        print("=" * 80)
        logger.info("=" * 60)
        logger.info("🤖 Bot is now running and polling for updates...")
        logger.info("Testing connection to Telegram API...")
        logger.info("=" * 60)

        # Run polling (timeout settings are already configured in builder)
        print("🔄 [DEBUG] Starting polling loop...")
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True
        )

    except KeyboardInterrupt:
        print("\n⚠️ [DEBUG] Bot stopped by user (Ctrl+C)")
        logger.info("Bot stopped by user (Ctrl+C)")
    except Exception as e:
        print(f"❌ [DEBUG] Fatal error in main: {e}")
        logger.error(f"Fatal error in main: {e}", exc_info=True)

        # Check if it's a network/timeout error
        error_msg = str(e).lower()
        if any(x in error_msg for x in ['timeout', 'timed out', 'connection', 'network']):
            print("\n" + "=" * 80)
            print("🔴 [DEBUG] NETWORK ERROR DETECTED")
            print("=" * 80)
            logger.error("\n" + "=" * 60)
            logger.error("🔴 NETWORK ERROR DETECTED")
            logger.error("=" * 60)
            logger.error("Possible causes:")
            logger.error("1. No internet connection")
            logger.error("2. Telegram API is blocked by firewall/ISP")
            logger.error("3. VPN/Proxy issues")
            logger.error("4. Network timeout - try again")
            logger.error("\nTroubleshooting steps:")
            logger.error("1. Check internet: ping google.com")
            logger.error("2. Test Telegram API: curl https://api.telegram.org")
            logger.error("3. Try using a VPN if Telegram is blocked")
            logger.error("4. Check firewall settings")
            logger.error("=" * 60)
            print("=" * 80)
        raise
     # ... (all existing setup above remains same)
    print("✅ [DEBUG] All handlers registered successfully")

    # Run Flask server in background thread
    def run_flask():
        print("🌐 [DEBUG] Starting Flask API on port 5001...")
        flask_app.run(host="0.0.0.0", port=5001)

    threading.Thread(target=run_flask, daemon=True).start()

    # Now start Telegram polling
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


# Create Flask app for admin-dashboard communication
flask_app = Flask(__name__)

@flask_app.route("/api/add_task", methods=["POST"])
def api_add_task():
    try:
        data = request.get_json()
        tweet_url = data.get("tweet_url")
        reward = data.get("reward")

        if not tweet_url or not reward:
            return jsonify({"error": "Missing tweet_url or reward"}), 400

        # Run the broadcast asynchronously
        loop = asyncio.new_event_loop()
        threading.Thread(target=lambda: loop.run_until_complete(
            broadcast_new_task(tweet_url, float(reward))
        )).start()

        return jsonify({"status": "success", "message": "Task broadcast started"}), 200

    except Exception as e:
        logger.error(f"Error in /api/add_task: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500
if __name__ == "__main__":
    main()
