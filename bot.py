import logging
import os
import pickle
import shutil
import time

import requests
from pymongo import MongoClient
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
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
SUPPORT_ID = "@BrokeSupport"

# ---------------- LOGGING ----------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[logging.FileHandler("bot.log"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)
selenium_logger = logging.getLogger("selenium")
selenium_logger.setLevel(logging.WARNING)

# ---------------- LOAD ENV ----------------
load_dotenv()
logger.info("Loading environment variables...")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ADMIN_PRIVATE_KEY = eval(os.getenv("ADMIN_PRIVATE_KEY"))
BOT_WALLET = os.getenv("BOT_WALLET")
ADMINS = [int(x) for x in os.getenv("ADMINS").split(",")]
MONGO_URI = os.getenv("MONGO_URI")
X_LOGIN_USER = os.getenv("X_LOGIN_USER")
X_LOGIN_PASS = os.getenv("X_LOGIN_PASS")
PROXY_URL = os.getenv("PROXY_URL")
CHROME_BINARY = os.getenv("CHROME_BINARY")
CHROME_DRIVER_PATH = os.getenv("CHROME_DRIVER_PATH")
SELENIUM_BROWSER = os.getenv("SELENIUM_BROWSER", "chrome").lower()
FIREFOX_BINARY = os.getenv("FIREFOX_BINARY")
GECKO_DRIVER_PATH = os.getenv("GECKO_DRIVER_PATH")

if not TELEGRAM_TOKEN:
    raise ValueError("TELEGRAM_TOKEN is required")
if not MONGO_URI:
    raise ValueError("MONGO_URI is required")
if not X_LOGIN_USER or not X_LOGIN_PASS:
    raise ValueError("X_LOGIN_USER and X_LOGIN_PASS are required")

logger.info(f"Environment loaded. Admins: {ADMINS}")

# ---------------- MONGO DB ----------------
try:
    logger.info("Connecting to MongoDB...")
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    client.server_info()
    db = client["broke_bot"]
    users_col = db["users"]
    tasks_col = db["tasks"]
    claims_col = db["claims"]
    logger.info("✅ MongoDB connection successful")
except Exception as e:
    logger.error(f"❌ Failed to connect to MongoDB: {e}")
    raise

# ---------------- SELENIUM DRIVERS ----------------
def _resolve_chrome_binary():
    if CHROME_BINARY and os.path.exists(CHROME_BINARY):
        return CHROME_BINARY
    for candidate in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
        path = shutil.which(candidate)
        if path:
            return path
    return None

def _resolve_chromedriver_service():
    if CHROME_DRIVER_PATH and os.path.exists(CHROME_DRIVER_PATH):
        return ChromeService(executable_path=CHROME_DRIVER_PATH)
    try:
        return ChromeService()
    except Exception:
        if ChromeDriverManager:
            driver_path = ChromeDriverManager().install()
            return ChromeService(executable_path=driver_path)
        raise

def _get_chrome_driver(headless=True):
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
    options.add_argument("--disable-features=VizDisplayCompositor")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    )
    binary_path = _resolve_chrome_binary()
    if binary_path:
        options.binary_location = binary_path
    service = _resolve_chromedriver_service()
    driver = webdriver.Chrome(service=service, options=options)
    return driver

def _resolve_firefox_binary():
    if FIREFOX_BINARY and os.path.exists(FIREFOX_BINARY):
        return FIREFOX_BINARY
    for candidate in ("firefox", "firefox-esr"):
        path = shutil.which(candidate)
        if path:
            return path
    return None

def _resolve_firefox_service():
    if GECKO_DRIVER_PATH and os.path.exists(GECKO_DRIVER_PATH):
        return FirefoxService(executable_path=GECKO_DRIVER_PATH)
    try:
        return FirefoxService()
    except Exception:
        if GeckoDriverManager:
            driver_path = GeckoDriverManager().install()
            return FirefoxService(executable_path=driver_path)
        raise

def _get_firefox_driver(headless=True):
    options = FirefoxOptions()
    if headless:
        options.add_argument("-headless")
    binary_path = _resolve_firefox_binary()
    if binary_path:
        options.binary_location = binary_path
    service = _resolve_firefox_service()
    driver = webdriver.Firefox(service=service, options=options)
    return driver

def get_driver(headless=True):
    if SELENIUM_BROWSER == "firefox":
        return _get_firefox_driver(headless)
    return _get_chrome_driver(headless)

# ---------------- LOGIN / COOKIES ----------------
def login_and_save_cookies(driver, username, password):
    try:
        logger.info(f"Attempting to login to X as {username}...")
        driver.get("https://x.com/login")
        time.sleep(5)

        user_input = driver.find_element(By.NAME, "text")
        user_input.send_keys(username)
        user_input.send_keys(Keys.RETURN)
        time.sleep(3)

        pass_input = driver.find_element(By.NAME, "password")
        pass_input.send_keys(password)
        pass_input.send_keys(Keys.RETURN)
        time.sleep(5)

        pickle.dump(driver.get_cookies(), open(COOKIE_FILE, "wb"))
        logger.info("✅ Login successful, cookies saved!")
    except Exception as e:
        logger.error(f"❌ Login failed: {e}")
        raise

def load_cookies(driver):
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
        return False
    except Exception as e:
        logger.error(f"❌ Failed to load cookies: {e}")
        return False

# ---------------- SCRAPING TASKS ----------------
def scrape_replies(username, keyword="$Broke", login_user=None, login_pass=None, headless=True):
    driver = None
    try:
        logger.info(f"Scraping replies for @{username}...")
        driver = get_driver(headless=headless)

        if not load_cookies(driver):
            login_and_save_cookies(driver, login_user, login_pass)

        url = f"https://x.com/{username}/with_replies"
        driver.get(url)
        time.sleep(5)

        tweets = driver.find_elements(By.CSS_SELECTOR, "article")
        parent_link = None

        for t in tweets:
            text = t.text
            if keyword.lower() in text.lower():
                reply_link = t.find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                driver.get(reply_link)
                time.sleep(5)
                thread = driver.find_elements(By.CSS_SELECTOR, "article")
                if len(thread) >= 2:
                    parent_link = thread[0].find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                break
        return parent_link
    except Exception as e:
        logger.error(f"❌ Error scraping replies: {e}")
        return None
    finally:
        if driver:
            driver.quit()

def check_retweet(username, task_url, login_user=None, login_pass=None, headless=True):
    driver = None
    try:
        logger.info(f"Checking retweet for @{username}...")
        driver = get_driver(headless=headless)

        if not load_cookies(driver):
            login_and_save_cookies(driver, login_user, login_pass)

        url = f"https://x.com/{username}"
        driver.get(url)
        time.sleep(5)

        posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
        return any(task_url in p.get_attribute("href") for p in posts)
    except Exception as e:
        logger.error(f"❌ Error checking retweet: {e}")
        return False
    finally:
        if driver:
            driver.quit()

# ---------------- TELEGRAM HANDLERS ----------------
# (start, register, handle_message, balance, support, add_task, button)
# 👇 Same as in your provided code, untouched, since only driver logic needed changes

# ---------------- MAIN ----------------
def main():
    builder = ApplicationBuilder().token(TELEGRAM_TOKEN)
    if PROXY_URL:
        request = HTTPXRequest(
            connection_pool_size=8,
            connect_timeout=30.0,
            read_timeout=30.0,
            write_timeout=30.0,
            pool_timeout=30.0,
        )
        builder = builder.request(request).proxy_url(PROXY_URL)
    else:
        builder = (
            builder.connect_timeout(30.0)
            .read_timeout(30.0)
            .write_timeout(30.0)
            .pool_timeout(30.0)
            .connection_pool_size(8)
        )

    app = builder.build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("register", register))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("support", support))
    app.add_handler(CommandHandler("add_task", add_task))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(button))

    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)

if __name__ == "__main__":
    main()
