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

# --- Настройка логирования ---
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# --- Получение данных из секретов (Environment Variables) ---
try:
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    ADMIN_ID = int(os.environ["ADMIN_ID"])
    CHANNEL_ID = os.environ["CHANNEL_ID"] # Должен быть вида -100...
    WEBHOOK_URL = os.environ["WEBHOOK_URL"]
except KeyError as e:
    raise RuntimeError(f"Ошибка: Секретная переменная {e} не установлена!") from e

# --- Константы ---
SUBSCRIPTION_DAYS = 30
PAYMENT_INSTRUCTIONS = "Здравствуйте! \n\nДля подписки на канал переведите 100 сомони на карту (Alif, Humo и т.д.): \n`XXXX XXXX XXXX XXXX`\n\nПосле оплаты, пожалуйста, отправьте скриншот чека в этот чат."

# --- Настройка базы данных ---
conn = sqlite3.connect('subscribers.db', check_same_thread=False)
cursor = conn.cursor()
cursor.execute('''
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    expiry_date TEXT,
    username TEXT
)
''')
conn.commit()

# --- Функции бота ---

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(PAYMENT_INSTRUCTIONS, parse_mode='Markdown')

async def forward_to_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    # Создаем кнопки
    keyboard = [
        [
            InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{user.id}_{user.username}"),
            InlineKeyboardButton("❌ Отклонить", callback_data=f"reject_{user.id}"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    # Пересылаем сообщение админу
    await context.bot.forward_message(
        chat_id=ADMIN_ID,
        from_chat_id=update.message.chat_id,
        message_id=update.message.message_id
    )
    # Отправляем сообщение с кнопками
    await context.bot.send_message(
        chat_id=ADMIN_ID,
        text=f"Получен чек от пользователя {user.first_name} (@{user.username}, ID: {user.id}).\nПодтвердить подписку на {SUBSCRIPTION_DAYS} дней?",
        reply_markup=reply_markup
    )
    await update.message.reply_text("Спасибо! Ваш чек отправлен на проверку. Пожалуйста, ожидайте.")

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer() # Обязательно, чтобы убрать "часики" с кнопки

    action, user_id_str, *rest = query.data.split("_")
    user_id = int(user_id_str)
    username = rest[0] if rest else "N/A"

    # Удаляем кнопки после нажатия
    await query.edit_message_reply_markup(reply_markup=None)

    if action == "approve":
        expiry_date = datetime.now() + timedelta(days=SUBSCRIPTION_DAYS)
        expiry_date_str = expiry_date.strftime('%Y-%m-%d %H:%M:%S')

        cursor.execute("INSERT OR REPLACE INTO users (user_id, expiry_date, username) VALUES (?, ?, ?)", (user_id, expiry_date_str, username))
        conn.commit()

        invite_link = await context.bot.create_chat_invite_link(chat_id=CHANNEL_ID, member_limit=1)
        
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=f"✅ Ваша оплата подтверждена! Доступ открыт до {expiry_date.strftime('%d.%m.%Y')}.\n\nВот ваша персональная ссылка для входа:\n{invite_link.invite_link}"
            )
            await query.edit_message_text(text=f"✅ Доступ для пользователя {username} ({user_id}) одобрен.")
        except Exception as e:
            await query.edit_message_text(text=f"⚠️ Доступ для {username} ({user_id}) одобрен, но не удалось отправить ему сообщение (возможно, он заблокировал бота).\nОшибка: {e}")
    
    elif action == "reject":
        try:
            await context.bot.send_message(chat_id=user_id, text="❌ Ваша заявка на подписку была отклонена. Пожалуйста, свяжитесь с администратором для уточнения деталей.")
            await query.edit_message_text(text=f"❌ Заявка от пользователя {user_id} отклонена.")
        except Exception as e:
            await query.edit_message_text(text=f"❌ Заявка от {user_id} отклонена, но не удалось отправить ему уведомление.\nОшибка: {e}")

async def check_subscriptions(context: ContextTypes.DEFAULT_TYPE):
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute("SELECT user_id, username FROM users WHERE expiry_date < ?", (now_str,))
    expired_users = cursor.fetchall()

    for user_id, username in expired_users:
        try:
            await context.bot.ban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            # Сразу разбаниваем, чтобы он мог вернуться, если оплатит снова
            await context.bot.unban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
            logger.info(f"Пользователь {username} ({user_id}) удален из канала по истечении подписки.")
            await context.bot.send_message(chat_id=user_id, text="⏳ Ваша подписка на канал истекла. Чтобы возобновить доступ, просто оплатите и пришлите чек снова.")
        except Exception as e:
            logger.error(f"Не удалось удалить пользователя {user_id}: {e}")
        finally:
            cursor.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            conn.commit()

def main():
    application = Application.builder().token(BOT_TOKEN).build()

    # Добавляем обработчики
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, forward_to_admin))
    application.add_handler(CallbackQueryHandler(button_callback))
    
    # Ставим фоновую задачу на проверку подписок (каждые 6 часов)
    application.job_queue.run_repeating(check_subscriptions, interval=21600, first=10)

    # Запускаем бота через вебхук
    # Важно: ПОРТ 8080 или 8443 или 443 или 80 - стандартные для большинства хостингов
    # Render обычно сам подставляет нужный порт через переменную PORT
    port = int(os.environ.get('PORT', 8443))
    application.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path=BOT_TOKEN, # Эта часть URL должна быть секретной
        webhook_url=f"{WEBHOOK_URL}/{BOT_TOKEN}"
    )

if __name__ == "__main__":
    main()