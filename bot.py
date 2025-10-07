import logging
import requests
import os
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
from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
import pickle
import time
import shutil

# ---------------- CONFIG ----------------
COOKIE_FILE = "twitter_cookies.pkl"
SUPPORT_ID = "@BrokeSupport"  # 🆕 your support contact username (update this)

# ---------------- LOAD ENV ----------------
load_dotenv()
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ADMIN_PRIVATE_KEY = eval(os.getenv("ADMIN_PRIVATE_KEY"))  # loads as list of ints
BOT_WALLET = os.getenv("BOT_WALLET")
ADMINS = [int(x) for x in os.getenv("ADMINS").split(",")]
MONGO_URI = os.getenv("MONGO_URI")
X_LOGIN_USER = os.getenv("X_LOGIN_USER")
X_LOGIN_PASS = os.getenv("X_LOGIN_PASS")

# ---------------- LOGGING ----------------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ---------------- MONGO DB ----------------
client = MongoClient(MONGO_URI)
db = client['broke_bot']
users_col = db['users']
tasks_col = db['tasks']
claims_col = db['claims']

# ---------------- HELPERS ----------------
def get_next_task_id():
    last_task = tasks_col.find_one(sort=[("task_id", -1)])
    return (last_task["task_id"] + 1) if last_task else 1


def get_driver(headless=True):
    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-software-rasterizer")
    options.add_argument("--disable-extensions")
    options.add_argument("--remote-debugging-port=9222")
    options.add_argument("--disable-setuid-sandbox")
    options.add_argument("--headless=new")

    # options.add_argument("--single-process")

    if shutil.which("chromium-browser"):
        options.binary_location = "/snap/bin/chromium"
    elif shutil.which("chromium"):
        options.binary_location = "/usr/bin/chromium"

    return webdriver.Chrome(options=options)


def login_and_save_cookies(driver, username, password):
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
    print("✅ Login succeed, cookies saved!")


def load_cookies(driver):
    if os.path.exists(COOKIE_FILE):
        driver.get("https://x.com")
        cookies = pickle.load(open(COOKIE_FILE, "rb"))
        for cookie in cookies:
            driver.add_cookie(cookie)
        driver.refresh()
        time.sleep(5)
        return True
    return False


def scrape_replies(username, keyword="$Broke", login_user=None, login_pass=None, headless=True):
    driver = get_driver(headless=headless)
    if not load_cookies(driver):
        login_and_save_cookies(driver, login_user, login_pass)

    driver.get(f"https://x.com/{username}/with_replies")
    time.sleep(5)
    tweets = driver.find_elements(By.CSS_SELECTOR, "article")
    parent_link = None

    for t in tweets:
        text = t.text
        if keyword.lower() in text.lower():
            try:
                reply_link = t.find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
            except:
                continue
            driver.get(reply_link)
            time.sleep(5)
            thread = driver.find_elements(By.CSS_SELECTOR, "article")
            if len(thread) >= 2:
                try:
                    parent_link = thread[0].find_element(By.CSS_SELECTOR, "a[href*='/status/']").get_attribute("href")
                except:
                    parent_link = None
            break

    driver.quit()
    return parent_link


def check_retweet(username, task_url, login_user=None, login_pass=None, headless=True):
    driver = get_driver(headless=headless)
    if not load_cookies(driver):
        login_and_save_cookies(driver, login_user, login_pass)

    driver.get(f"https://x.com/{username}")
    time.sleep(5)
    posts = driver.find_elements(By.CSS_SELECTOR, "article a[href*='/status/']")
    retweeted = any(task_url in p.get_attribute("href") for p in posts)
    driver.quit()
    return retweeted


# ---------------- TELEGRAM BOT ----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.message.from_user.id
    user = users_col.find_one({"telegram_id": telegram_id})

    if user and "x_username" in user and user["x_username"]:
        await update.message.reply_text(
            f"✅ You are already registered as @{user['x_username']}.\n"
            f"If you have any issue contact support: {SUPPORT_ID}"
        )
        return

    # 🆕 Send welcome image + message
    welcome_img_path = "welcome.jpg"  # Replace with your actual image path
    if os.path.exists(welcome_img_path):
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
        await update.message.reply_text(
            "👋 Welcome to Broke Task Bot!\nPlease send your X username to register (without @)."
        )


async def register(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Please send me your X username (without @).")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    telegram_id = update.message.from_user.id
    user = users_col.find_one({"telegram_id": telegram_id})

    # --- Not registered yet ---
    if not user:
        await update.message.reply_text("❌ Please register first using /start.")
        return

    # --- Extract user data ---
    x_username = user.get("x_username")
    balance = user.get("balance", 0)

    # --- Handle menu options ---
    if text == "Check Balance":
        await update.message.reply_text(f"💰 Your current balance: {balance} Broke Coin")
        return

    elif text == "Contact Support":
        await update.message.reply_text("📞 For any issues or help, please contact support: @BrokeCoinSupport")
        return

    elif text == "Register X Username":
        # ✅ Check if already registered
        if x_username:
            await update.message.reply_text(f"✅ You are already registered as @{x_username}.")
            return
        else:
            await update.message.reply_text("Please send your X username (without @):")
            return

    # --- Default fallback ---
    else:
        if x_username:
            await update.message.reply_text(
                f"✅ Registered X username: @{x_username}\nYou can now start doing tasks!"
            )
        else:
            await update.message.reply_text("Please register your X username first.")



# ---------------- CHECK BALANCE ----------------
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):  # 🆕
    telegram_id = update.message.from_user.id
    user = users_col.find_one({"telegram_id": telegram_id})
    if not user:
        await update.message.reply_text("❌ You are not registered. Use /start first.")
        return
    balance = user.get("balance", 0)
    await update.message.reply_text(f"💰 Your current balance: {balance} Broke Coins")


# ---------------- SUPPORT BUTTON ----------------
async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):  # 🆕
    await update.message.reply_text(f"📞 For support, contact: {SUPPORT_ID}")


# ---------------- ADD TASK (Admin) ----------------
async def add_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    telegram_id = update.message.from_user.id
    if telegram_id not in ADMINS:
        await update.message.reply_text("❌ You are not authorized.")
        return

    if len(context.args) < 2:
        await update.message.reply_text("Usage: /add_task <tweet_url> <reward>")
        return

    tweet_url, reward = context.args[0], float(context.args[1])
    task_id = get_next_task_id()
    task = {"task_id": task_id, "url": tweet_url, "reward": reward}
    tasks_col.insert_one(task)
    claims_col.insert_one({"task_id": task_id, "telegram_ids": []})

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
    for user in users:
        try:
            await context.bot.send_message(
                chat_id=user["telegram_id"],
                text=message_text,
                parse_mode="Markdown",
                reply_markup=reply_markup
            )
        except:
            pass

    await update.message.reply_text("✅ Task sent to all users.")


# ---------------- BUTTON HANDLER ----------------
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data.split("|")

    if data[0] == "verify":
        task_id = int(data[1])
        telegram_id = query.from_user.id
        user = users_col.find_one({"telegram_id": telegram_id})

        if not user:
            await query.message.reply_text("❌ You are not registered. Use /register first.")
            return

        await query.message.reply_text("⏳ Please wait, verifying your task... This may take up to 1 minute.")  # 🆕 waiting msg

        task_url = tasks_col.find_one({"task_id": task_id})["url"]
        username = user["x_username"]

        try:
            parent_link = scrape_replies(username, "$Broke", X_LOGIN_USER, X_LOGIN_PASS, False)
            retweeted = check_retweet(username, task_url, X_LOGIN_USER, X_LOGIN_PASS, True)

            if parent_link and task_url in parent_link and retweeted:
                claims_col.update_one({"task_id": task_id}, {"$push": {"telegram_ids": telegram_id}})
                reward = tasks_col.find_one({"task_id": task_id})['reward']

                # 🆕 Add reward to user balance
                users_col.update_one(
                    {"telegram_id": telegram_id},
                    {"$inc": {"balance": reward}}
                )

                await query.message.reply_text(
                    f"🎉 Verified successfully!\n💰 {reward} Broke Coins added to your balance."
                )
            else:
                await query.message.reply_text(
                    "❌ Verification failed.\nMake sure you commented '$Broke' and retweeted the post."
                )
        except Exception as e:
            await query.message.reply_text(f"❌ Verification error: {str(e)[:100]}")


# ---------------- MAIN ----------------
def main():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("register", register))
    app.add_handler(CommandHandler("balance", balance))  # 🆕
    app.add_handler(CommandHandler("support", support))  # 🆕
    app.add_handler(CommandHandler("add_task", add_task))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(button))

    logger.info("🤖 Bot started...")
    app.run_polling()


if __name__ == "__main__":
    main()
