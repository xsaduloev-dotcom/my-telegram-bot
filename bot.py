import logging
import os
import psycopg2
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    CallbackQueryHandler,
)

# --- Настройка логирования ---
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# --- Получение данных из секретов ---
try:
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    ADMIN_ID = int(os.environ["ADMIN_ID"])
    CHANNEL_ID = os.environ["CHANNEL_ID"]
    WEBHOOK_URL = os.environ["WEBHOOK_URL"]
    DATABASE_URL = os.environ["DATABASE_URL"]
except KeyError as e:
    logger.critical(f"ОШИБКА: Секретная переменная {e} не установлена!")
    raise RuntimeError(f"Секретная переменная {e} не установлена!") from e

# --- Константы ---
SUBSCRIPTION_DAYS = 30

### ИЗМЕНЕНИЕ: Разделили текст на две части ###
WELCOME_TEXT = """
Здравствуйте и добро пожаловать! 👋

Это официальный бот для доступа к моим обучающим курсам. С его помощью вы можете легко оформить подписку.

Ниже вы найдете инструкцию для оплаты.
"""

PAYMENT_INSTRUCTIONS = """Ассалому алейкум! Хуш омадед!

Барои дастрас кардани канал бо курсҳои омӯзишӣ, арзиши обуна 50 сомони дар як моҳ аст.

Шумо метавонед тавассути Душанбе Сити пардохт кунед:

1) **Тавассути рақами телефон:**
   `+992 93 340 4455`

2) **Ба рақами корт:**
   `9762 0001 2842 4487`

Пас аз пардохт, лутфан скриншоти чекро ба ҳамин чат фиристед.
"""

# --- Подключение к базе данных ---
try:
    conn = psycopg2.connect(DATABASE_URL)
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        user_id BIGINT PRIMARY KEY,
        expiry_date TIMESTAMP,
        username VARCHAR(255)
    )
    ''')
    conn.commit()
    logger.info("Успешное подключение к базе данных Supabase.")
except Exception as e:
    logger.critical(f"Не удалось подключиться к базе данных: {e}")
    raise e

# --- Функции бота ---

### ИЗМЕНЕНИЕ: Обновили функцию start ###
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет приветствие и затем инструкцию по оплате."""
    # Сначала отправляем общее приветствие на русском
    await update.message.reply_text(WELCOME_TEXT)
    # Затем отправляем инструкцию по оплате на таджикском
    await update.message.reply_text(PAYMENT_INSTRUCTIONS, parse_mode='Markdown')

async def forward_to_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    username = user.username or user.first_name
    
    keyboard = [[
        InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{user.id}_{username}"),
        InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{user.id}"),
    ]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await context.bot.forward_message(chat_id=ADMIN_ID, from_chat_id=update.message.chat_id, message_id=update.message.message_id)
    await context.bot.send_message(chat_id=ADMIN_ID, text=f"Получен чек от @{username} (ID: {user.id}). Подтвердить?", reply_markup=reply_markup)
    await update.message.reply_text("Спасибо! Ваш чек отправлен на проверку.")

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    action, user_id_str, *rest = query.data.split("_", 2)
    user_id = int(user_id_str)
    username = rest[0] if rest else "N/A"

    if action == "approve":
        expiry_date = datetime.now() + timedelta(days=SUBSCRIPTION_DAYS)
        
        cursor.execute("INSERT INTO users (user_id, expiry_date, username) VALUES (%s, %s, %s) ON CONFLICT (user_id) DO UPDATE SET expiry_date = EXCLUDED.expiry_date, username = EXCLUDED.username", (user_id, expiry_date, username))
        conn.commit()
        
        try:
            invite_link = await context.bot.create_chat_invite_link(chat_id=CHANNEL_ID, member_limit=1)
            await context.bot.send_message(chat_id=user_id, text=f"✅ Оплата подтверждена! Доступ до {expiry_date.strftime('%d.%m.%Y')}.\n\nСсылка для входа:\n{invite_link.invite_link}")
            await query.edit_message_text(text=f"✅ Доступ для @{username} ({user_id}) одобрен.")
        except Exception as e:
            logger.error(f"Не удалось отправить ссылку пользователю {user_id}: {e}")
            await query.edit_message_text(text=f"⚠️ Доступ для @{username} ({user_id}) одобрен, но не удалось отправить сообщение.")
    
    elif action == "reject":
        try:
            await context.bot.send_message(chat_id=user_id, text="❌ Ваша заявка отклонена.")
            await query.edit_message_text(text=f"❌ Заявка от @{username} ({user_id}) отклонена.")
        except Exception as e:
            await query.edit_message_text(text=f"❌ Заявка от @{username} ({user_id}) отклонена, но не удалось уведомить.")

async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.from_user.id != ADMIN_ID:
        return

    cursor.execute("SELECT username, expiry_date FROM users ORDER BY expiry_date ASC")
    all_users = cursor.fetchall()

    if not all_users:
        await update.message.reply_text("Активных подписчиков нет.")
        return

    message = "<b>Список подписчиков:</b>\n\n"
    for username, expiry_date in all_users:
        days_left = (expiry_date - datetime.now()).days
        message += f"👤 @{username} - до {expiry_date.strftime('%d.%m.%Y')} (~{days_left} дн.)\n"
    await update.message.reply_text(message, parse_mode='HTML')

async def check_subscriptions(context: ContextTypes.DEFAULT_TYPE):
    logger.info("Проверка подписок...")
    cursor.execute("SELECT user_id, username FROM users WHERE expiry_date < NOW()")
    expired_users = cursor.fetchall()

    for user_id, username in expired_users:
        try:
            await context.bot.ban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            await context.bot.unban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            logger.info(f"Пользователь @{username} ({user_id}) удален.")
            await context.bot.send_message(chat_id=user_id, text="⏳ Ваша подписка истекла.")
        except Exception as e:
            logger.error(f"Не удалось удалить @{username} ({user_id}): {e}")
        finally:
            cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            conn.commit()
    logger.info("Проверка завершена.")

def main():
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("list_users", list_users))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, forward_to_admin))
    application.add_handler(CallbackQueryHandler(button_callback))
    
    application.job_queue.run_repeating(check_subscriptions, interval=3600, first=10)

    port = int(os.environ.get('PORT', 8443))
    webhook_path = f"/{BOT_TOKEN}"
    full_webhook_url = f"{WEBHOOK_URL}{webhook_path}"

    application.run_webhook(listen="0.0.0.0", port=port, url_path=webhook_path, webhook_url=full_webhook_url)

if __name__ == "__main__":
    main()

