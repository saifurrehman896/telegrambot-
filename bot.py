import logging
import os
import pickle
import shutil
import tempfile
import time

import requests
from pymongo import MongoClient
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
from telegram.request import HTTPXRequest
from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.firefox.service import Service as FirefoxService
from selenium.webdriver.firefox.options import Options as FirefoxOptions

try:
    from webdriver_manager.chrome import ChromeDriverManager
except ImportError:
    ChromeDriverManager = None

try:
    from webdriver_manager.firefox import GeckoDriverManager
except ImportError:
    GeckoDriverManager = None

# ---------------- CONFIG ----------------
COOKIE_FILE = "twitter_cookies.pkl"
SUPPORT_ID = "@BrokeSupport"  # 🆕 your support contact username (update this)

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
CHROME_PROFILE_STRATEGY = os.getenv("CHROME_PROFILE_STRATEGY", "none").lower()
CHROME_PROFILE_BASE = os.getenv("CHROME_PROFILE_BASE")
CHROME_MAX_ATTEMPTS = int(os.getenv("CHROME_MAX_ATTEMPTS", "3"))
SELENIUM_BROWSER = os.getenv("SELENIUM_BROWSER", "chrome").lower()
FIREFOX_BINARY = os.getenv("FIREFOX_BINARY")
GECKO_DRIVER_PATH = os.getenv("GECKO_DRIVER_PATH")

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
def get_next_task_id():
    """Get the next available task ID"""
    try:
        last_task = tasks_col.find_one(sort=[("task_id", -1)])
        next_id = (last_task["task_id"] + 1) if last_task else 1
        logger.debug(f"Generated next task ID: {next_id}")
        return next_id
    except Exception as e:
        logger.error(f"Error getting next task ID: {e}")
        raise


def _resolve_user_data_dir(strategy: str):
    """Determine which Chrome profile directory strategy to use.

    Returns a tuple of (path or None, should_cleanup_on_exit).
    """
    strategy = strategy or "none"

    if strategy == "none":
        return None, False

    if strategy == "persistent":
        if not CHROME_PROFILE_BASE:
            logger.warning(
                "CHROME_PROFILE_STRATEGY set to 'persistent' but CHROME_PROFILE_BASE missing; falling back to temp."
            )
            return _resolve_user_data_dir("temp")
        os.makedirs(CHROME_PROFILE_BASE, exist_ok=True)
        return CHROME_PROFILE_BASE, False

    # Default to temporary profiles
    base_dir = CHROME_PROFILE_BASE or tempfile.gettempdir()
    os.makedirs(base_dir, exist_ok=True)
    return tempfile.mkdtemp(prefix="chrome_profile_", dir=base_dir), True


def _resolve_chrome_binary():
    """Locate Chrome/Chromium binary."""
    if CHROME_BINARY:
        if os.path.exists(CHROME_BINARY) and os.access(CHROME_BINARY, os.X_OK):
            logger.info(f"Using Chrome binary from CHROME_BINARY env: {CHROME_BINARY}")
            return CHROME_BINARY
        logger.warning(
            f"CHROME_BINARY is set to '{CHROME_BINARY}' but it is not an executable file; ignoring."
        )

    for candidate in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
        path = shutil.which(candidate)
        if path:
            logger.info(f"Using Chrome binary: {path}")
            return path

    logger.info("No explicit Chrome binary path set; relying on Selenium defaults")
    return None


def _resolve_chromedriver_service():
    """Build a ChromeService with optional custom chromedriver path."""
    if CHROME_DRIVER_PATH and os.path.exists(CHROME_DRIVER_PATH):
        logger.info(f"Using ChromeDriver from CHROME_DRIVER_PATH env: {CHROME_DRIVER_PATH}")
        return ChromeService(executable_path=CHROME_DRIVER_PATH)

    try:
        return ChromeService()
    except Exception as service_error:
        if ChromeDriverManager:
            logger.warning(f"Selenium Manager failed ({service_error}); trying webdriver-manager.")
            driver_path = ChromeDriverManager().install()
            logger.info(f"Downloaded ChromeDriver to {driver_path}")
            return ChromeService(executable_path=driver_path)
        raise


def _get_chrome_driver(headless=True):
    """Initialize Chrome/Chromium WebDriver with appropriate options."""
    logger.info(f"Initializing Chrome driver (headless={headless})...")
    attempts = max(1, CHROME_MAX_ATTEMPTS)
    last_exception = None

    for attempt in range(1, attempts + 1):
        user_data_dir, cleanup_profile = _resolve_user_data_dir(
            CHROME_PROFILE_STRATEGY if attempt == 1 else "none"
        )
        if user_data_dir:
            logger.debug(f"Using user data directory: {user_data_dir}")

        try:
            options = webdriver.ChromeOptions()

            if headless:
                options.add_argument("--headless=new")

            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument("--window-size=1920,1080")
            options.add_argument("--disable-blink-features=AutomationControlled")
            options.add_argument("--disable-software-rasterizer")
            options.add_argument("--disable-extensions")
            options.add_argument("--disable-setuid-sandbox")
            options.add_argument("--disable-gpu")
            options.add_argument("--single-process")
            options.add_argument("--disable-features=VizDisplayCompositor")
            options.add_argument(
                "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )

            if user_data_dir:
                options.add_argument(f"--user-data-dir={user_data_dir}")
            else:
                logger.debug("Launching Chrome without custom user data dir")

            binary_path = _resolve_chrome_binary()
            if binary_path:
                options.binary_location = binary_path

            service = _resolve_chromedriver_service()

            driver = webdriver.Chrome(service=service, options=options)
            driver.user_data_dir = user_data_dir if cleanup_profile else None
            logger.info("✅ Chrome driver initialized successfully")
            return driver
        except Exception as e:
            last_exception = e
            message = str(e).lower()

            if user_data_dir and cleanup_profile:
                shutil.rmtree(user_data_dir, ignore_errors=True)

            if (
                "user data directory is already in use" in message
                and attempt < attempts
                and CHROME_PROFILE_STRATEGY != "none"
            ):
                logger.warning(
                    f"Chrome reported profile directory in use (attempt {attempt}/{attempts}). "
                    "Retrying without custom profile..."
                )
                time.sleep(1)
                continue

            logger.error(f"❌ Failed to initialize Chrome driver: {e}")
            break

    if last_exception:
        raise last_exception


def _resolve_firefox_binary():
    """Locate Firefox binary."""
    if FIREFOX_BINARY:
        if os.path.exists(FIREFOX_BINARY) and os.access(FIREFOX_BINARY, os.X_OK):
            logger.info(f"Using Firefox binary from FIREFOX_BINARY env: {FIREFOX_BINARY}")
            return FIREFOX_BINARY
        logger.warning(
            f"FIREFOX_BINARY is set to '{FIREFOX_BINARY}' but it is not an executable file; ignoring."
        )

    for candidate in ("firefox", "firefox-esr"):
        path = shutil.which(candidate)
        if path:
            logger.info(f"Using Firefox binary: {path}")
            return path

    logger.info("No explicit Firefox binary set; relying on Selenium defaults")
    return None


def _resolve_firefox_service():
    """Build a FirefoxService with optional custom geckodriver path."""
    if GECKO_DRIVER_PATH and os.path.exists(GECKO_DRIVER_PATH):
        logger.info(f"Using geckodriver from GECKO_DRIVER_PATH env: {GECKO_DRIVER_PATH}")
        return FirefoxService(executable_path=GECKO_DRIVER_PATH)

    try:
        return FirefoxService()
    except Exception as service_error:
        if GeckoDriverManager:
            logger.warning(f"Selenium Manager failed ({service_error}); trying webdriver-manager.")
            driver_path = GeckoDriverManager().install()
            logger.info(f"Downloaded geckodriver to {driver_path}")
            return FirefoxService(executable_path=driver_path)
        raise


def _get_firefox_driver(headless=True):
    """Initialize Firefox WebDriver."""
    options = FirefoxOptions()
    if headless:
        options.add_argument("-headless")

    binary_path = _resolve_firefox_binary()
    if binary_path:
        options.binary_location = binary_path

    service = _resolve_firefox_service()
    driver = webdriver.Firefox(service=service, options=options)
    driver.user_data_dir = None
    logger.info("✅ Firefox driver initialized successfully")
    return driver


def get_driver(headless=True):
    """Initialize Selenium WebDriver based on configured browser."""
    browser = SELENIUM_BROWSER

    if browser == "firefox":
        logger.info("Launching Firefox WebDriver")
        return _get_firefox_driver(headless=headless)

    if browser != "chrome":
        logger.warning(f"Unsupported browser '{browser}' requested; defaulting to Chrome.")

    return _get_chrome_driver(headless=headless)


def login_and_save_cookies(driver, username, password):
    """Login to X (Twitter) and save cookies for future sessions"""
    try:
        logger.info(f"Attempting to login to X as {username}...")
        driver.get("https://x.com/login")
        time.sleep(5)

        logger.debug("Entering username...")
        user_input = driver.find_element(By.NAME, "text")
        user_input.send_keys(username)
        user_input.send_keys(Keys.RETURN)
        time.sleep(3)

        logger.debug("Entering password...")
        pass_input = driver.find_element(By.NAME, "password")
        pass_input.send_keys(password)
        pass_input.send_keys(Keys.RETURN)
        time.sleep(5)

        logger.debug("Saving cookies...")
        pickle.dump(driver.get_cookies(), open(COOKIE_FILE, "wb"))
        logger.info("✅ Login successful, cookies saved!")
    except Exception as e:
        logger.error(f"❌ Login failed: {e}")
        raise


def load_cookies(driver):
    """Load saved cookies to avoid re-login"""
    try:
        if os.path.exists(COOKIE_FILE):
            logger.info("Loading saved cookies...")
            driver.get("https://x.com")
            cookies = pickle.load(open(COOKIE_FILE, "rb"))
            for cookie in cookies:
                driver.add_cookie(cookie)
            driver.refresh()
            time.sleep(5)
            logger.info("✅ Cookies loaded successfully")
            return True
        else:
            logger.warning(f"Cookie file {COOKIE_FILE} not found")
            return False
    except Exception as e:
        logger.error(f"❌ Failed to load cookies: {e}")
        return False


def scrape_replies(username, keyword="$Broke", login_user=None, login_pass=None, headless=True):
    """Scrape user's replies to find keyword and return parent tweet link"""
    driver = None
    user_data_dir = None
    try:
        logger.info(f"Scraping replies for @{username} looking for '{keyword}'...")
        driver = get_driver(headless=headless)

        if not load_cookies(driver):
            logger.info("No cookies found, performing login...")
            login_and_save_cookies(driver, login_user, login_pass)

        url = f"https://x.com/{username}/with_replies"
        logger.debug(f"Navigating to {url}")
        driver.get(url)
        time.sleep(5)

        tweets = driver.find_elements(By.CSS_SELECTOR, "article")
        logger.debug(f"Found {len(tweets)} tweets")
        parent_link = None

        for idx, t in enumerate(tweets):
            text = t.text
            if keyword.lower() in text.lower():
                logger.info(f"Found keyword '{keyword}' in tweet #{idx}")
                try:
                    reply_link = t.find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                    logger.debug(f"Reply link: {reply_link}")
                except Exception as e:
                    logger.warning(f"Could not extract reply link: {e}")
                    continue

                driver.get(reply_link)
                time.sleep(5)
                thread = driver.find_elements(By.CSS_SELECTOR, "article")
                logger.debug(f"Thread has {len(thread)} articles")

                if len(thread) >= 2:
                    try:
                        parent_link = thread[0].find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                        logger.info(f"✅ Found parent link: {parent_link}")
                    except Exception as e:
                        logger.warning(f"Could not extract parent link: {e}")
                        parent_link = None
                break

        if not parent_link:
            logger.warning(f"No tweet with keyword '{keyword}' found for @{username}")

        return parent_link
    except Exception as e:
        logger.error(f"❌ Error scraping replies: {e}")
        return None
    finally:
        if driver:
            try:
                # Get user data dir from our custom attribute
                user_data_dir = getattr(driver, 'user_data_dir', None)
                driver.quit()
                logger.debug("Driver closed")

                # Clean up temp directory
                if user_data_dir and os.path.exists(user_data_dir):
                    shutil.rmtree(user_data_dir, ignore_errors=True)
                    logger.debug(f"Cleaned up temp directory: {user_data_dir}")
            except Exception as e:
                logger.warning(f"Error during cleanup: {e}")


def check_retweet(username, task_url, login_user=None, login_pass=None, headless=True):
    """Check if user has retweeted the specified tweet"""
    driver = None
    user_data_dir = None
    try:
        logger.info(f"Checking if @{username} retweeted: {task_url}")
        driver = get_driver(headless=headless)

        if not load_cookies(driver):
            logger.info("No cookies found, performing login...")
            login_and_save_cookies(driver, login_user, login_pass)

        url = f"https://x.com/{username}"
        logger.debug(f"Navigating to {url}")
        driver.get(url)
        time.sleep(5)

        posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
        logger.debug(f"Found {len(posts)} posts")

        retweeted = any(task_url in p.get_attribute("href") for p in posts)

        if retweeted:
            logger.info(f"✅ Retweet confirmed for @{username}")
        else:
            logger.warning(f"❌ No retweet found for @{username}")

        return retweeted
    except Exception as e:
        logger.error(f"❌ Error checking retweet: {e}")
        return False
    finally:
        if driver:
            try:
                # Get user data dir from our custom attribute
                user_data_dir = getattr(driver, 'user_data_dir', None)
                driver.quit()
                logger.debug("Driver closed")

                # Clean up temp directory
                if user_data_dir and os.path.exists(user_data_dir):
                    shutil.rmtree(user_data_dir, ignore_errors=True)
                    logger.debug(f"Cleaned up temp directory: {user_data_dir}")
            except Exception as e:
                logger.warning(f"Error during cleanup: {e}")


# ---------------- TELEGRAM BOT ----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command - register new users"""
    try:
        telegram_id = update.message.from_user.id
        username = update.message.from_user.username or "Unknown"
        logger.info(f"/start command from user {telegram_id} (@{username})")

        user = users_col.find_one({"telegram_id": telegram_id})

        if user and "x_username" in user and user["x_username"]:
            logger.info(f"User {telegram_id} already registered as @{user['x_username']}")
            await update.message.reply_text(
                f"✅ You are already registered as @{user['x_username']}.\n"
                f"If you have any issue contact support: {SUPPORT_ID}"
            )
            return

        # 🆕 Send welcome image + message
        welcome_img_path = "welcome.jpg"
        if os.path.exists(welcome_img_path):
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
        else:
            logger.debug("Welcome image not found, sending text only")
            await update.message.reply_text(
                "👋 Welcome to Broke Task Bot!\nPlease send your X username to register (without @)."
            )
    except Exception as e:
        logger.error(f"Error in start command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


async def register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /register command"""
    try:
        telegram_id = update.message.from_user.id
        logger.info(f"/register command from user {telegram_id}")
        await update.message.reply_text("Please send me your X username (without @).")
    except Exception as e:
        logger.error(f"Error in register command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle text messages - registration and menu options"""
    try:
        text = update.message.text
        telegram_id = update.message.from_user.id
        logger.info(f"Message from user {telegram_id}: {text[:50]}")

        user = users_col.find_one({"telegram_id": telegram_id})

        # --- Not registered yet ---
        if not user:
            # Assume this is a username registration attempt
            username = text.strip().replace("@", "")
            if username and len(username) > 0:
                logger.info(f"Registering user {telegram_id} with X username: @{username}")
                users_col.insert_one({
                    "telegram_id": telegram_id,
                    "x_username": username,
                    "balance": 0,
                    "registered_at": time.time()
                })
                await update.message.reply_text(
                    f"✅ Successfully registered with X username: @{username}\n"
                    f"You can now start doing tasks!"
                )
                return
            else:
                await update.message.reply_text("❌ Please register first using /start.")
                return

        # --- Extract user data ---
        x_username = user.get("x_username")
        balance = user.get("balance", 0)

        # --- Handle menu options ---
        if text == "Check Balance":
            logger.debug(f"User {telegram_id} checking balance: {balance}")
            await update.message.reply_text(f"💰 Your current balance: {balance} Broke Coin")
            return

        elif text == "Contact Support":
            logger.debug(f"User {telegram_id} requesting support")
            await update.message.reply_text(f"📞 For any issues or help, please contact support: {SUPPORT_ID}")
            return

        elif text == "Register X Username":
            # ✅ Check if already registered
            if x_username:
                logger.debug(f"User {telegram_id} already has X username: @{x_username}")
                await update.message.reply_text(f"✅ You are already registered as @{x_username}.")
                return
            else:
                await update.message.reply_text("Please send your X username (without @):")
                return

        # --- Default: assume it's a username update ---
        else:
            if not x_username:
                username = text.strip().replace("@", "")
                logger.info(f"Updating X username for user {telegram_id}: @{username}")
                users_col.update_one(
                    {"telegram_id": telegram_id},
                    {"$set": {"x_username": username}}
                )
                await update.message.reply_text(
                    f"✅ X username registered as @{username}\nYou can now start doing tasks!"
                )
            else:
                await update.message.reply_text(
                    f"✅ Registered X username: @{x_username}\nYou can now start doing tasks!"
                )
    except Exception as e:
        logger.error(f"Error handling message: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")



# ---------------- CHECK BALANCE ----------------
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /balance command"""
    try:
        telegram_id = update.message.from_user.id
        logger.info(f"/balance command from user {telegram_id}")

        user = users_col.find_one({"telegram_id": telegram_id})
        if not user:
            logger.warning(f"Unregistered user {telegram_id} tried to check balance")
            await update.message.reply_text("❌ You are not registered. Use /start first.")
            return

        balance = user.get("balance", 0)
        logger.debug(f"User {telegram_id} balance: {balance}")
        await update.message.reply_text(f"💰 Your current balance: {balance} Broke Coins")
    except Exception as e:
        logger.error(f"Error in balance command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- SUPPORT BUTTON ----------------
async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /support command"""
    try:
        telegram_id = update.message.from_user.id
        logger.info(f"/support command from user {telegram_id}")
        await update.message.reply_text(f"📞 For support, contact: {SUPPORT_ID}")
    except Exception as e:
        logger.error(f"Error in support command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- ADD TASK (Admin) ----------------
async def add_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /add_task command (Admin only)"""
    try:
        telegram_id = update.message.from_user.id
        logger.info(f"/add_task command from user {telegram_id}")

        if telegram_id not in ADMINS:
            logger.warning(f"Unauthorized add_task attempt by user {telegram_id}")
            await update.message.reply_text("❌ You are not authorized.")
            return

        if len(context.args) < 2:
            logger.warning(f"Invalid add_task args from admin {telegram_id}")
            await update.message.reply_text("Usage: /add_task <tweet_url> <reward>")
            return

        tweet_url, reward = context.args[0], float(context.args[1])
        logger.info(f"Creating new task: URL={tweet_url}, Reward={reward}")

        task_id = get_next_task_id()
        task = {"task_id": task_id, "url": tweet_url, "reward": reward, "created_at": time.time()}
        tasks_col.insert_one(task)
        claims_col.insert_one({"task_id": task_id, "telegram_ids": []})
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

        users = users_col.find({})
        sent_count = 0
        failed_count = 0

        for user in users:
            try:
                await context.bot.send_message(
                    chat_id=user["telegram_id"],
                    text=message_text,
                    parse_mode="Markdown",
                    reply_markup=reply_markup
                )
                sent_count += 1
            except Exception as e:
                failed_count += 1
                logger.warning(f"Failed to send task to user {user['telegram_id']}: {e}")

        logger.info(f"Task broadcast complete: {sent_count} sent, {failed_count} failed")
        await update.message.reply_text(
            f"✅ Task #{task_id} sent to {sent_count} users ({failed_count} failed)."
        )
    except Exception as e:
        logger.error(f"Error in add_task command: {e}", exc_info=True)
        await update.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- BUTTON HANDLER ----------------
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline button callbacks - task verification"""
    query = update.callback_query
    await query.answer()

    try:
        data = query.data.split("|")
        telegram_id = query.from_user.id

        if data[0] == "verify":
            task_id = int(data[1])
            logger.info(f"Verification request for task #{task_id} from user {telegram_id}")

            user = users_col.find_one({"telegram_id": telegram_id})

            if not user:
                logger.warning(f"Unregistered user {telegram_id} tried to verify task")
                await query.message.reply_text("❌ You are not registered. Use /start first.")
                return

            username = user.get("x_username")
            if not username:
                logger.warning(f"User {telegram_id} has no X username")
                await query.message.reply_text("❌ Please register your X username first using /start.")
                return

            # Check if already claimed
            claim = claims_col.find_one({"task_id": task_id})
            if claim and telegram_id in claim.get("telegram_ids", []):
                logger.info(f"User {telegram_id} already claimed task #{task_id}")
                await query.message.reply_text("❌ You have already claimed this task.")
                return

            await query.message.reply_text("⏳ Please wait, verifying your task... This may take up to 1 minute.")

            task = tasks_col.find_one({"task_id": task_id})
            if not task:
                logger.error(f"Task #{task_id} not found in database")
                await query.message.reply_text("❌ Task not found.")
                return

            task_url = task["url"]
            reward = task["reward"]
            logger.info(f"Verifying: user=@{username}, task_url={task_url}")

            try:
                # Verify comment with $Broke
                logger.info("Step 1: Checking for $Broke comment...")
                parent_link = scrape_replies(username, "$Broke", X_LOGIN_USER, X_LOGIN_PASS, headless=True)

                # Verify retweet
                logger.info("Step 2: Checking for retweet...")
                retweeted = check_retweet(username, task_url, X_LOGIN_USER, X_LOGIN_PASS, headless=True)

                logger.info(f"Verification results: parent_link={parent_link}, retweeted={retweeted}")

                if parent_link and task_url in parent_link and retweeted:
                    logger.info(f"✅ Verification successful for user {telegram_id} on task #{task_id}")

                    # Record claim
                    claims_col.update_one(
                        {"task_id": task_id},
                        {"$push": {"telegram_ids": telegram_id}}
                    )

                    # Add reward to balance
                    users_col.update_one(
                        {"telegram_id": telegram_id},
                        {"$inc": {"balance": reward}}
                    )

                    logger.info(f"Added {reward} coins to user {telegram_id}")

                    await query.message.reply_text(
                        f"🎉 Verified successfully!\n💰 {reward} Broke Coins added to your balance."
                    )
                else:
                    logger.warning(f"❌ Verification failed for user {telegram_id} on task #{task_id}")
                    await query.message.reply_text(
                        "❌ Verification failed.\nMake sure you:\n"
                        "1. Commented '$Broke' on the post\n"
                        "2. Retweeted the post\n\n"
                        f"Task URL: {task_url}"
                    )
            except Exception as e:
                logger.error(f"Verification error for user {telegram_id}: {e}", exc_info=True)
                await query.message.reply_text(f"❌ Verification error: {str(e)[:100]}")

    except Exception as e:
        logger.error(f"Error in button handler: {e}", exc_info=True)
        await query.message.reply_text("❌ An error occurred. Please try again later.")


# ---------------- MAIN ----------------
def main():
    """Main function to start the bot"""
    try:
        logger.info("=" * 60)
        logger.info("🤖 Broke Task Bot Starting...")
        logger.info("=" * 60)

        logger.info("Building application...")

        # Build app with increased timeouts and optional proxy
        builder = ApplicationBuilder().token(TELEGRAM_TOKEN)

        # Add proxy if configured
        if PROXY_URL:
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
            logger.debug("No proxy configured, using direct connection")
            builder = (
                builder
                .connect_timeout(30.0)
                .read_timeout(30.0)
                .write_timeout(30.0)
                .pool_timeout(30.0)
                .connection_pool_size(8)
            )

        app = builder.build()

        logger.info("Registering command handlers...")
        app.add_handler(CommandHandler("start", start))
        app.add_handler(CommandHandler("register", register))
        app.add_handler(CommandHandler("balance", balance))
        app.add_handler(CommandHandler("support", support))
        app.add_handler(CommandHandler("add_task", add_task))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
        app.add_handler(CallbackQueryHandler(button))

        logger.info("✅ All handlers registered successfully")
        logger.info("=" * 60)
        logger.info("🤖 Bot is now running and polling for updates...")
        logger.info("Testing connection to Telegram API...")
        logger.info("=" * 60)

        # Run polling (timeout settings are already configured in builder)
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True
        )

    except KeyboardInterrupt:
        logger.info("Bot stopped by user (Ctrl+C)")
    except Exception as e:
        logger.error(f"Fatal error in main: {e}", exc_info=True)

        # Check if it's a network/timeout error
        error_msg = str(e).lower()
        if any(x in error_msg for x in ['timeout', 'timed out', 'connection', 'network']):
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
        raise


if __name__ == "__main__":
    main()