import logging
import os
import pickle
import shutil
import time
import subprocess
import tempfile

import requests
from pymongo import MongoClient, ReturnDocument
from spl_payouts import BrokePayoutService
from telegram import (
    Update, 
    InlineKeyboardButton, 
    InlineKeyboardMarkup, 
    ReplyKeyboardMarkup,
    InputFile
)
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

try:
    from solana.publickey import PublicKey
except ImportError:
    PublicKey = None


try:
    from webdriver_manager.chrome import ChromeDriverManager
except ImportError:
    ChromeDriverManager = None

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

SELENIUM_WORKERS = int(os.getenv("SELENIUM_WORKERS", "3"))
EXECUTOR = ThreadPoolExecutor(max_workers=SELENIUM_WORKERS)
logger.info(f"Configured Selenium worker pool size: {SELENIUM_WORKERS}")


# ---------------- HELPERS ----------------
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

def _get_chrome_driver(headless=True):
    """Initialize Chrome/Chromium WebDriver with appropriate options."""
    print(f"🚀 [DEBUG] Initializing Chrome driver (headless={headless})...")
    logger.info(f"Initializing Chrome driver (headless={headless})...")
    
    print("🔧 [DEBUG] Setting up Chrome options...")
    options = webdriver.ChromeOptions()

    # Headless mode
    if headless:
        print("🔧 [DEBUG] Adding headless mode...")
        options.add_argument("--headless=new")

    # Critical flags
    print("🔧 [DEBUG] Adding critical Chrome flags...")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-software-rasterizer")
    options.add_argument("--disable-features=VizDisplayCompositor")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")

    # Unique user-data-dir (avoids "profile already in use")
    print("🔧 [DEBUG] Creating temporary Chrome profile...")
    temp_profile = tempfile.mkdtemp(prefix="chrome-profile-")
    print(f"📁 [DEBUG] Temp profile created at: {temp_profile}")
    options.add_argument(f"--user-data-dir={temp_profile}")

    # User agent spoof
    print("🔧 [DEBUG] Setting user agent...")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0.0.0 Safari/537.36"
    )

    # Binary path (Google Chrome stable first, fallback to env)
    print("🔧 [DEBUG] Setting Chrome binary path...")
    binary_path = _resolve_chrome_binary()
    if binary_path:
        options.binary_location = binary_path
        print(f"✅ [DEBUG] Binary location set to: {binary_path}")

    # Service
    print("🔧 [DEBUG] Setting up ChromeDriver service...")
    service = _resolve_chromedriver_service()

    _log_browser_versions()
    
    print("🚀 [DEBUG] Starting Chrome WebDriver...")
    try:
        driver = webdriver.Chrome(service=service, options=options)
        print("✅ [DEBUG] Chrome driver initialized successfully")
        logger.info("✅ Chrome driver initialized successfully")
        return driver
    except Exception as e:
        print(f"❌ [DEBUG] Failed to start Chrome driver: {e}")
        logger.error(f"Failed to start Chrome driver: {e}")
        raise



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


def scrape_replies(username, keyword="$Broke", login_user=None, login_pass=None, headless=True, existing_driver=None):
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
        print(f"🔍 [DEBUG] Headless: {headless}")
        print("=" * 80)
        
        logger.info(f"Scraping replies for @{username} looking for '{keyword}'...")

        url = f"https://x.com/{username}/with_replies"
        print(f"🌐 [DEBUG] Navigating to: {url}")
        logger.debug(f"Navigating to {url}")
        driver.get(url)
        print("⏳ [DEBUG] Waiting 5 seconds for page to load...")
        time.sleep(5)
        print("✅ [DEBUG] Page loaded")

        print("🔍 [DEBUG] Searching for tweets (CSS selector: 'article')...")
        tweets = driver.find_elements(By.CSS_SELECTOR, "article")
        print(f"✅ [DEBUG] Found {len(tweets)} tweets")
        logger.debug(f"Found {len(tweets)} tweets")
        parent_link = None

        for idx, t in enumerate(tweets):
            print(f"\n🔍 [DEBUG] Processing tweet #{idx+1}/{len(tweets)}...")
            text = t.text
            print(f"📝 [DEBUG] Tweet text preview: {text[:100]}...")
            
            if keyword.lower() in text.lower():
                print(f"✅ [DEBUG] Found keyword '{keyword}' in tweet #{idx+1}")
                logger.info(f"Found keyword '{keyword}' in tweet #{idx}")
                try:
                    print("🔍 [DEBUG] Extracting reply link...")
                    reply_link = t.find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                    print(f"✅ [DEBUG] Reply link found: {reply_link}")
                    logger.debug(f"Reply link: {reply_link}")
                except Exception as e:
                    print(f"❌ [DEBUG] Could not extract reply link: {e}")
                    logger.warning(f"Could not extract reply link: {e}")
                    continue

                print(f"🌐 [DEBUG] Navigating to reply: {reply_link}")
                driver.get(reply_link)
                print("⏳ [DEBUG] Waiting 5 seconds for thread to load...")
                time.sleep(5)
                print("✅ [DEBUG] Thread page loaded")
                
                print("🔍 [DEBUG] Searching for thread articles...")
                thread = driver.find_elements(By.CSS_SELECTOR, "article")
                print(f"✅ [DEBUG] Thread has {len(thread)} articles")
                logger.debug(f"Thread has {len(thread)} articles")

                if len(thread) >= 2:
                    try:
                        print("🔍 [DEBUG] Extracting parent tweet link from first article...")
                        parent_link = thread[0].find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                        print(f"✅ [DEBUG] Found parent link: {parent_link}")
                        logger.info(f"✅ Found parent link: {parent_link}")
                    except Exception as e:
                        print(f"❌ [DEBUG] Could not extract parent link: {e}")
                        logger.warning(f"Could not extract parent link: {e}")
                        parent_link = None
                else:
                    print(f"⚠️ [DEBUG] Thread has only {len(thread)} article(s), need at least 2")
                break
            else:
                print(f"⏭️ [DEBUG] Keyword not found in tweet #{idx+1}, continuing...")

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
        print("⏳ [DEBUG] Waiting 5 seconds for page to load...")
        time.sleep(5)
        print("✅ [DEBUG] Page loaded")

        print("🔍 [DEBUG] Searching for posts (CSS selector: article a[href*='/status/'])...")
        posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
        print(f"✅ [DEBUG] Found {len(posts)} posts")
        logger.debug(f"Found {len(posts)} posts")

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
            except Exception as e:
                print(f"⚠️ [DEBUG] Error during cleanup: {e}")
                logger.warning(f"Error during cleanup: {e}")


# ---------------- TELEGRAM BOT ----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command - register new users"""
    try:
        telegram_id = update.message.from_user.id
        username = update.message.from_user.username or "Unknown"
        print(f"📱 [DEBUG] /start command from user {telegram_id} (@{username})")
        logger.info(f"/start command from user {telegram_id} (@{username})")

        user = users_col.find_one({"telegram_id": telegram_id})

        if user and "x_username" in user and user["x_username"]:
            print(f"✅ [DEBUG] User {telegram_id} already registered as @{user['x_username']}")
            logger.info(f"User {telegram_id} already registered as @{user['x_username']}")
            await update.message.reply_text(
                f"✅ You are already registered as @{user['x_username']}.\n"
                f"If you have any issue contact support: {SUPPORT_ID}"
            )
            return

        # 🆕 Send welcome image + message
        welcome_img_path = "welcome.jpg"
        if os.path.exists(welcome_img_path):
            print(f"📸 [DEBUG] Sending welcome image from {welcome_img_path}")
            logger.debug("Sending welcome image")
            await context.bot.send_photo(
                chat_id=update.message.chat_id,
                photo=InputFile(welcome_img_path),
                caption=(
                    "👋 **Welcome to Broke Task Bot!**\n\n"
                    "Please send your X (Twitter) username to register.\n"
                    "Example: `elonmusk` or `@elonmusk`"
                ),
                parse_mode="Markdown"
            )
            print("✅ [DEBUG] Welcome image sent")
        else:
            print(f"⚠️ [DEBUG] Welcome image not found at {welcome_img_path}, sending text only")
            logger.debug("Welcome image not found, sending text only")
            await update.message.reply_text(
                "👋 Welcome to Broke Task Bot!\nPlease send your X username to register (without @)."
            )
    except Exception as e:
        print(f"❌ [DEBUG] Error in start command: {e}")
        logger.error(f"Error in start command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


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

        # If registered user pressed one of the reply-keyboard buttons, handle it
        if user:
            cleaned_text = text.strip()
            lowered = cleaned_text.lower()

            if lowered == "check balance":
                # call existing balance handler
                await balance(update, context)
                return
            if lowered == "set wallet":
                await safe_reply(
                    update.message,
                    "Send your Solana wallet using /wallet <address> or paste the address directly."
                )
                return
            if lowered == "contact support":
                # call existing support handler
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

            # Ensure registered users see the quick-reply keyboard
            # (don't show for commands like /start or /register)
            if not text.startswith("/"):
                keyboard = ReplyKeyboardMarkup(
                    [["Check balance", "Set wallet", "Contact support"]],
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
            print(f"🔍 [DEBUG] User {telegram_id} not found in database, attempting registration...")
            # Assume this is a username registration attempt
            username = text.strip().replace("@", "")
            if username and len(username) > 0:
                print(f"✅ [DEBUG] Registering user {telegram_id} with X username: @{username}")
                logger.info(f"Registering user {telegram_id} with X username: @{username}")
                users_col.insert_one({
                    "telegram_id": telegram_id,
                    "x_username": username,
                    "balance": 0,
                    "registered_at": time.time()
                })

                # New: reply keyboard with quick actions
                keyboard = ReplyKeyboardMarkup(
                    [["Check balance", "Set wallet", "Contact support"]],
                    resize_keyboard=True,
                    one_time_keyboard=False
                )
                
                await update.message.reply_text(
                    f"✅ X username registered as @{username}\nYou can now start doing tasks!",
                    reply_markup=keyboard
                )
                await update.message.reply_text(
                    "💼 To receive Broke token rewards, share your Solana wallet with /wallet <address>."
                )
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
                    "💼 Your current payout wallet address:",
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

        task_id = get_next_task_id()
        task = {"task_id": task_id, "url": tweet_url, "reward": reward, "created_at": time.time()}
        print(f"💾 [DEBUG] Inserting task into database: {task}")
        tasks_col.insert_one(task)
        claims_col.insert_one({"task_id": task_id, "telegram_ids": []})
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
                "⏳ Please wait, verifying your task... This may take up to 1 minute."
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
                print(f"📊 [DEBUG] task_url in parent_link: {task_url in parent_link if parent_link else False}")
                print("=" * 80)
                logger.info(f"Verification results: parent_link={parent_link}, retweeted={retweeted}")

                if parent_link and task_url in parent_link and retweeted:
                    print(f"✅ [DEBUG] Verification SUCCESSFUL for user {telegram_id} on task #{task_id}")
                    logger.info(f"✅ Verification successful for user {telegram_id} on task #{task_id}")

                    # Record claim
                    print(f"💾 [DEBUG] Recording claim for user {telegram_id}...")
                    claims_col.update_one(
                        {"task_id": task_id},
                        {"$push": {"telegram_ids": telegram_id}}
                    )
                    print(f"✅ [DEBUG] Claim recorded")

                    # Attempt SPL payout if wallet is available
                    wallet_address = user.get("wallet_address")
                    payout_success = False
                    payout_error = None
                    payout_signature = None

                    if wallet_address:
                        print(f"💸 [DEBUG] Attempting SPL payout to {wallet_address} for user {telegram_id}...")
                        if broke_payout_service.enabled():
                            payout_func = partial(
                                broke_payout_service.payout,
                                wallet_address,
                                reward
                            )
                            payout_success, payout_error, payout_signature = await loop.run_in_executor(
                                None,
                                payout_func
                            )
                        else:
                            payout_error = "Payout service is not enabled."
                            print(f"⚠️ [DEBUG] Payout service disabled for user {telegram_id}")
                    else:
                        payout_error = "Wallet address not set."
                        print(f"⚠️ [DEBUG] No wallet on file for user {telegram_id}")

                    if wallet_address and not payout_success and not payout_error:
                        payout_error = "Unknown payout error."

                    now_ts = time.time()
                    payout_entry = {
                        "task_id": task_id,
                        "amount": reward,
                        "timestamp": now_ts,
                        "status": "sent" if payout_success else "pending",
                    }
                    if wallet_address:
                        payout_entry["wallet"] = wallet_address
                    if payout_signature:
                        payout_entry["tx_signature"] = payout_signature
                    if payout_error:
                        payout_entry["error"] = payout_error

                    # Add reward to balance and record payout attempt
                    print(f"💰 [DEBUG] Adding {reward} coins to user {telegram_id} balance...")
                    users_col.update_one(
                        {"telegram_id": telegram_id},
                        {
                            "$inc": {"balance": reward},
                            "$set": {"updated_at": now_ts},
                            "$push": {"payouts": payout_entry}
                        }
                    )
                    print(f"✅ [DEBUG] Balance updated: +{reward} coins")
                    logger.info(f"Added {reward} coins to user {telegram_id}")

                    if wallet_address:
                        if payout_success:
                            logger.info(
                                "✅ SPL payout sent for user %s (wallet=%s, task=%s, amount=%s, signature=%s)",
                                telegram_id,
                                wallet_address,
                                task_id,
                                reward,
                                payout_signature,
                            )
                        else:
                            logger.warning(
                                "⚠️ SPL payout pending for user %s (task=%s): %s",
                                telegram_id,
                                task_id,
                                payout_error,
                            )

                    message_lines = [
                        "🎉 Verified successfully!",
                        f"💰 {reward} Broke Coins added to your balance."
                    ]

                    if wallet_address:
                        if payout_success and payout_signature:
                            message_lines.append("🚀 SPL payout sent!")
                            message_lines.append(f"🔗 Transaction signature: {payout_signature}")
                        elif payout_success:
                            message_lines.append("🚀 SPL payout sent! (Awaiting signature confirmation)")
                        else:
                            message_lines.append(f"⚠️ Reward payout pending: {payout_error}")
                    else:
                        message_lines.append("⚠️ Set your Solana wallet with /wallet <address> to receive payouts.")

                    await safe_reply(query.message, "\n".join(message_lines))
                else:
                    print(f"❌ [DEBUG] Verification FAILED for user {telegram_id} on task #{task_id}")
                    print(f"❌ [DEBUG] Reason: parent_link={bool(parent_link)}, task_url_match={task_url in parent_link if parent_link else False}, retweeted={retweeted}")
                    logger.warning(f"❌ Verification failed for user {telegram_id} on task #{task_id}")
                    await safe_reply(
                        query.message,
                        "❌ Verification failed.\nMake sure you:\n"
                        "1. Commented '$Broke' on the post\n"
                        "2. Retweeted the post\n\n"
                        f"Task URL: {task_url}"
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


if __name__ == "__main__":
    main()
