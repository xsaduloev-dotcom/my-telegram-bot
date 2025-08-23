import logging
import os
import sqlite3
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

# --- Настройка логирования (оставляем как есть) ---
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# --- Получение данных из секретов (оставляем как есть) ---
try:
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    ADMIN_ID = int(os.environ["ADMIN_ID"])
    CHANNEL_ID = os.environ["CHANNEL_ID"]
    WEBHOOK_URL = os.environ["WEBHOOK_URL"]
except KeyError as e:
    logger.critical(f"ОШИБКА: Секретная переменная {e} не установлена! Бот не может запуститься.")
    raise RuntimeError(f"Секретная переменная {e} не установлена!") from e

# --- Константы (оставляем как есть) ---
SUBSCRIPTION_DAYS = 30
PAYMENT_INSTRUCTIONS = """Ассалому алейкум! Хуш омадед!

Барои дастрас кардани канал бо курсҳои омӯзишӣ, арзиши обуна 100 сомони дар як моҳ аст.

Шумо метавонед тавассути Душанбе Сити пардохт кунед:

1) **Тавассути рақами телефон:**
   `+992 93 340 4455`

2) **Ба рақами корт:**
   `9762 0001 2842 4487`

Пас аз пардохт, лутфан скриншоти чекро ба ҳамин чат фиристед.
"""

# --- Настройка базы данных (оставляем как есть) ---
conn = sqlite3.connect('subscribers.db', check_same_thread=False, isolation_level=None)
cursor = conn.cursor()
cursor.execute('''
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    expiry_date TEXT,
    username TEXT
)
''')

# --- Функции бота ---

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет приветственное сообщение при команде /start."""
    await update.message.reply_text(PAYMENT_INSTRUCTIONS, parse_mode='Markdown')

async def forward_to_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Пересылает чек админу и добавляет кнопки."""
    user = update.message.from_user
    username = user.username or user.first_name
    
    keyboard = [
        [
            InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{user.id}_{username}"),
            InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{user.id}"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await context.bot.forward_message(
        chat_id=ADMIN_ID,
        from_chat_id=update.message.chat_id,
        message_id=update.message.message_id
    )
    await context.bot.send_message(
        chat_id=ADMIN_ID,
        text=f"Получен чек от пользователя @{username} (ID: {user.id}).\nПодтвердить подписку на {SUBSCRIPTION_DAYS} дней?",
        reply_markup=reply_markup
    )
    await update.message.reply_text("Спасибо! Ваш чек отправлен на проверку. Пожалуйста, ожидайте.")

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обрабатывает нажатия на кнопки 'Одобрить' и 'Отклонить'."""
    query = update.callback_query
    await query.answer()

    action, user_id_str, *rest = query.data.split("_", 2)
    user_id = int(user_id_str)
    username = rest[0] if rest else "N/A"

    if action == "approve":
        expiry_date = datetime.now() + timedelta(days=SUBSCRIPTION_DAYS)
        expiry_date_str = expiry_date.strftime('%Y-%m-%d %H:%M:%S')

        cursor.execute("INSERT OR REPLACE INTO users (user_id, expiry_date, username) VALUES (?, ?, ?)", (user_id, expiry_date_str, username))
        
        try:
            invite_link = await context.bot.create_chat_invite_link(chat_id=CHANNEL_ID, member_limit=1)
            await context.bot.send_message(
                chat_id=user_id,
                text=f"✅ Ваша оплата подтверждена! Доступ открыт до {expiry_date.strftime('%d.%m.%Y')}.\n\nВот ваша персональная ссылка для входа:\n{invite_link.invite_link}"
            )
            await query.edit_message_text(text=f"✅ Доступ для @{username} ({user_id}) одобрен.")
        except Exception as e:
            logger.error(f"Не удалось отправить ссылку пользователю {user_id}: {e}")
            await query.edit_message_text(text=f"⚠️ Доступ для @{username} ({user_id}) одобрен, но не удалось отправить ему сообщение (возможно, он заблокировал бота).")
    
    elif action == "reject":
        try:
            await context.bot.send_message(chat_id=user_id, text="❌ Ваша заявка на подписку была отклонена.")
            await query.edit_message_text(text=f"❌ Заявка от @{username} ({user_id}) отклонена.")
        except Exception as e:
            logger.error(f"Не удалось уведомить об отклонении пользователя {user_id}: {e}")
            await query.edit_message_text(text=f"❌ Заявка от @{username} ({user_id}) отклонена, но не удалось отправить ему уведомление.")

# +++ НОВАЯ ФУНКЦИЯ ДЛЯ АДМИНА +++
async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет админу список активных подписчиков."""
    # Проверяем, что команду отправил админ
    if update.message.from_user.id != ADMIN_ID:
        await update.message.reply_text("Эта команда доступна только администратору.")
        return

    cursor.execute("SELECT username, expiry_date FROM users ORDER BY expiry_date ASC")
    all_users = cursor.fetchall()

    if not all_users:
        await update.message.reply_text("На данный момент активных подписчиков нет.")
        return

    message = "<b>Список активных подписчиков:</b>\n\n"
    for username, expiry_date_str in all_users:
        expiry_date = datetime.strptime(expiry_date_str, '%Y-%m-%d %H:%M:%S')
        days_left = (expiry_date - datetime.now()).days
        message += f"👤 @{username} - до {expiry_date.strftime('%d.%m.%Y')} (осталось ~{days_left} дн.)\n"

    await update.message.reply_text(message, parse_mode='HTML')


async def check_subscriptions(context: ContextTypes.DEFAULT_TYPE):
    """Проверяет и удаляет пользователей с истекшей подпиской."""
    logger.info("Выполняется плановая проверка подписок...")
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute("SELECT user_id, username FROM users WHERE expiry_date < ?", (now_str,))
    expired_users = cursor.fetchall()

    for user_id, username in expired_users:
        try:
            await context.bot.ban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            await context.bot.unban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            logger.info(f"Пользователь @{username} ({user_id}) удален из канала.")
            await context.bot.send_message(chat_id=user_id, text="⏳ Ваша подписка на канал истекла. Чтобы возобновить доступ, оплатите и пришлите чек снова.")
        except Exception as e:
            logger.error(f"Не удалось удалить пользователя @{username} ({user_id}): {e}")
        finally:
            cursor.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            
    logger.info("Проверка подписок завершена.")


def main():
    """Основная функция запуска бота."""
    application = Application.builder().token(BOT_TOKEN).build()

    # Добавляем обработчики команд и сообщений
    application.add_handler(CommandHandler("start", start))
    # +++ ДОБАВЛЯЕМ НОВУЮ КОМАНДУ +++
    application.add_handler(CommandHandler("list_users", list_users))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, forward_to_admin))
    application.add_handler(CallbackQueryHandler(button_callback))
    
    application.job_queue.run_repeating(check_subscriptions, interval=3600, first=10)

    port = int(os.environ.get('PORT', 8443))
    webhook_path = f"/{BOT_TOKEN}"
    full_webhook_url = f"{WEBHOOK_URL}{webhook_path}"

    application.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path=webhook_path,
        webhook_url=full_webhook_url
    )

if __name__ == "__main__":
    main()
