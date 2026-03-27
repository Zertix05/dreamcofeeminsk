"""
Telegram-бот: ежедневные пожелания «доброе утро» в выбранное время (часовой пояс — Москва).
"""
from __future__ import annotations

import logging
import os
import random
import sqlite3
from datetime import datetime
from datetime import time as dt_time
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise SystemExit("Укажите BOT_TOKEN в файле .env")
BOT_LOCATION_TEXT = "Мы находимся внутри ПВЗ по адресу: г.Минск, ул.Держинского 19."
BOT_LOCATION_MAP_URL = "https://yandex.by/maps/?text=%D0%B3.%20%D0%9C%D0%B8%D0%BD%D1%81%D0%BA%20%D1%83%D0%BB.%20%D0%94%D0%B5%D1%80%D0%B6%D0%B8%D0%BD%D1%81%D0%BA%D0%BE%D0%B3%D0%BE%2019"
ADMIN_IDS = {
    int(raw.strip())
    for raw in os.environ.get("ADMIN_IDS", "").split(",")
    if raw.strip().isdigit()
}

DB_PATH = Path(__file__).resolve().parent / "bot_data.sqlite3"
TZ = ZoneInfo("Europe/Moscow")

WELCOME_TEXT = (

    "Доброе утро каждый день ☀️\n\n"
    "Этот бот будет присылать тебе милые и тёплые пожелания с добрым утром в выбранное тобой время.\n\n"
    "Просто запусти бота, выбери удобное время — и получай приятные утренние сообщения каждый день 💛\n\n"
    "Выбери, во сколько присылать послание:\n\n"
)
COFFEE_REMINDER_TEXT = "Напоминание: продли подписку и купи кофе :)"
BTN_CHANGE_TIME = "Сменить время"
BTN_PAUSE = "Пауза"
BTN_UNSUB = "Отписаться"
BTN_WHERE = "Где мы находимся"

MORNING_WISHES = [
    "Доброе утро! Пусть сегодня всё складывается легко и по-доброму.",
    "С добрым утром! Ты справишься с чем угодно — главное начать с улыбки.",
    "Утро доброе! Пусть день подарит тепло, спокойствие и маленькие радости.",
    "Доброе утро! Напоминаю: ты уже достаточно хорош(а), как есть.",
    "С добрым утром! Сделай сегодня для себя хотя бы одну приятную мелочь.",
    "Утро прекрасное! Пусть свет за окном будет проекцией твоего настроения.",
    "Доброе утро! Дыши глубже — новый день — это чистый лист.",
    "С добрым утром! Пусть рядом будут люди и моменты, которые согревают.",
    "Утро доброе! Ты важен(важна). Не забывай об этом с самого начала дня.",
    "Доброе утро! Пусть сегодня найдётся время и на дела, и на отдых.",
    "С добрым утром! Маленький шаг утром — уже победа.",
    "Утро чудесное! Пусть удача подмигнет тебе хотя бы раз сегодня.",
    "Доброе утро! Береги себя — ты один такой в этом мире.",
    "С добрым утром! Пусть день будет мягким к тебе, как любимый плед.",
    "Утро светлое! Желаю тебе спокойной силы на весь день.",
]

# (hour, minute, подпись на кнопке)
TIME_PRESETS = [
    (6, 0, "06:00"),
    (7, 0, "07:00"),
    (7, 30, "07:30"),
    (8, 0, "08:00"),
    (8, 30, "08:30"),
    (9, 0, "09:00"),
    (9, 30, "09:30"),
    (21, 15, "21:15"),
]


def is_admin(chat_id: int | None) -> bool:
    return bool(chat_id) and chat_id in ADMIN_IDS


def all_subscriber_chat_ids() -> list[int]:
    return [chat_id for chat_id, _, _ in db_list_subscribers()]


def _db() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def db_init() -> None:
    with _db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS subscribers (
                chat_id INTEGER PRIMARY KEY,
                hour INTEGER NOT NULL,
                minute INTEGER NOT NULL,
                reminder_anchor_date TEXT,
                paused INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        # Миграция для уже существующей таблицы.
        cols = {row[1] for row in conn.execute("PRAGMA table_info(subscribers)").fetchall()}
        if "reminder_anchor_date" not in cols:
            conn.execute("ALTER TABLE subscribers ADD COLUMN reminder_anchor_date TEXT")
        if "paused" not in cols:
            conn.execute("ALTER TABLE subscribers ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "UPDATE subscribers SET reminder_anchor_date = DATE('now') "
            "WHERE reminder_anchor_date IS NULL"
        )


def db_save_time(chat_id: int, hour: int, minute: int) -> None:
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO subscribers (chat_id, hour, minute, reminder_anchor_date)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                hour = excluded.hour,
                minute = excluded.minute,
                paused = 0
            """,
            (chat_id, hour, minute, datetime.now(TZ).date().isoformat()),
        )


def db_list_subscribers() -> list[tuple[int, int, int]]:
    with _db() as conn:
        rows = conn.execute("SELECT chat_id, hour, minute FROM subscribers").fetchall()
    return [(int(r[0]), int(r[1]), int(r[2])) for r in rows]


def db_list_reminder_subscribers() -> list[tuple[int, str]]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT chat_id, reminder_anchor_date FROM subscribers "
            "WHERE reminder_anchor_date IS NOT NULL"
        ).fetchall()
    return [(int(r[0]), str(r[1])) for r in rows]


def db_subscribers_stats() -> tuple[int, int]:
    with _db() as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM subscribers").fetchone()[0])
        active = int(conn.execute("SELECT COUNT(*) FROM subscribers WHERE paused = 0").fetchone()[0])
    return total, active


def db_get_subscriber(chat_id: int) -> tuple[int, int, int] | None:
    with _db() as conn:
        row = conn.execute(
            "SELECT hour, minute, paused FROM subscribers WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
    if row is None:
        return None
    return int(row[0]), int(row[1]), int(row[2])


def db_set_paused(chat_id: int, paused: bool) -> None:
    with _db() as conn:
        conn.execute(
            "UPDATE subscribers SET paused = ? WHERE chat_id = ?",
            (1 if paused else 0, chat_id),
        )


def db_delete_subscriber(chat_id: int) -> None:
    with _db() as conn:
        conn.execute("DELETE FROM subscribers WHERE chat_id = ?", (chat_id,))


def build_time_keyboard() -> InlineKeyboardMarkup:
    row: list[InlineKeyboardButton] = []
    rows: list[list[InlineKeyboardButton]] = []
    for h, m, label in TIME_PRESETS:
        row.append(InlineKeyboardButton(label, callback_data=f"t:{h}:{m}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def build_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Тест сейчас", callback_data="adm:test:0"),
                InlineKeyboardButton("Через 1 мин", callback_data="adm:test:1"),
            ],
            [
                InlineKeyboardButton("Через 2 мин", callback_data="adm:test:2"),
                InlineKeyboardButton("Через 5 мин", callback_data="adm:test:5"),
            ],
            [InlineKeyboardButton("Подписки", callback_data="adm:list")],
        ]
    )


def build_user_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(BTN_CHANGE_TIME, callback_data="menu:change")],
            [InlineKeyboardButton(BTN_PAUSE, callback_data="menu:pause")],
            [InlineKeyboardButton(BTN_UNSUB, callback_data="menu:unsub")],
            [InlineKeyboardButton(BTN_WHERE, callback_data="menu:where")],
        ]
    )


def build_user_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton(BTN_CHANGE_TIME), KeyboardButton(BTN_PAUSE)],
            [KeyboardButton(BTN_UNSUB), KeyboardButton(BTN_WHERE)],
        ],
        resize_keyboard=True,
    )


def remove_morning_job(application: Application, chat_id: int) -> None:
    jq = application.job_queue
    if jq is None:
        return
    name = f"morning_{chat_id}"
    for job in jq.get_jobs_by_name(name):
        job.schedule_removal()


def reschedule_morning_job(application: Application, chat_id: int, hour: int, minute: int) -> None:
    jq = application.job_queue
    if jq is None:
        raise RuntimeError(
            'Нет планировщика задач. Установите: pip install "python-telegram-bot[job-queue]"'
        )
    name = f"morning_{chat_id}"
    remove_morning_job(application, chat_id)
    when = dt_time(hour, minute, tzinfo=TZ)
    jq.run_daily(
        send_morning_wish,
        time=when,
        chat_id=chat_id,
        name=name,
        data={"chat_id": chat_id},
    )


async def send_morning_wish(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.job or not context.job.data:
        return
    chat_id = int(context.job.data["chat_id"])
    subscriber = db_get_subscriber(chat_id)
    if subscriber is None or subscriber[2] == 1:
        return
    text = random.choice(MORNING_WISHES)
    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except Exception as err:
        logging.warning("Не удалось отправить утро пользователю %s: %s", chat_id, err)


async def send_coffee_reminders(context: ContextTypes.DEFAULT_TYPE) -> None:
    today = datetime.now(TZ).date()
    for chat_id, anchor_str in db_list_reminder_subscribers():
        try:
            anchor = datetime.strptime(anchor_str, "%Y-%m-%d").date()
        except ValueError:
            logging.warning("Некорректная reminder_anchor_date у chat_id=%s: %s", chat_id, anchor_str)
            continue
        if (today - anchor).days % 3 != 0:
            continue
        try:
            await context.bot.send_message(chat_id=chat_id, text=COFFEE_REMINDER_TEXT)
        except Exception as err:
            logging.warning("Не удалось отправить кофе-напоминание chat_id=%s: %s", chat_id, err)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg:
        logging.warning("Команда /start без effective_message: %s", update.update_id)
        return
    logging.info("/start от chat_id=%s", update.effective_chat.id if update.effective_chat else None)
    await msg.reply_text(WELCOME_TEXT, reply_markup=build_time_keyboard())


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg:
        return
    await msg.reply_text("Меню управления подпиской:", reply_markup=build_user_reply_keyboard())


async def handle_menu_action(chat_id: int, action: str, context: ContextTypes.DEFAULT_TYPE) -> str:
    if action == "change":
        await context.bot.send_message(
            chat_id=chat_id,
            text="Выбери новое время:",
            reply_markup=build_time_keyboard(),
        )
        return ""

    subscriber = db_get_subscriber(chat_id)
    if action == "pause":
        if subscriber is None:
            return "Ты еще не подписан(а). Нажми /start и выбери время."
        is_paused = subscriber[2] == 1
        if is_paused:
            db_set_paused(chat_id, paused=False)
            reschedule_morning_job(context.application, chat_id, subscriber[0], subscriber[1])
            return "Подписка снова активна. Сообщения будут приходить по расписанию."
        db_set_paused(chat_id, paused=True)
        remove_morning_job(context.application, chat_id)
        return "Поставил на паузу. Чтобы вернуть сообщения, снова нажми «Пауза»."

    if action == "unsub":
        db_delete_subscriber(chat_id)
        remove_morning_job(context.application, chat_id)
        return "Готово, ты отписан(а). Если захочешь вернуться — нажми /start."

    if action == "where":
        await context.bot.send_message(chat_id=chat_id, text=BOT_LOCATION_TEXT)
        await context.bot.send_message(chat_id=chat_id, text=BOT_LOCATION_MAP_URL)
        return ""

    return ""


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    if not is_admin(chat.id):
        await msg.reply_text("Доступ запрещен.")
        return
    await msg.reply_text(
        "Админ-панель для тестов.\n"
        "Можно отправить тестовое пожелание сразу или с задержкой в несколько минут.",
        reply_markup=build_admin_keyboard(),
    )


async def cmd_myid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    await msg.reply_text(f"Твой chat_id: {chat.id}")


async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    if not is_admin(chat.id):
        await msg.reply_text("Доступ запрещен.")
        return
    context.user_data["awaiting_broadcast_photo"] = True
    await msg.reply_text(
        "Режим рассылки включен.\n"
        "Отправь ОДНО фото с подписью (текстом рекламы), и я разошлю это всем подписчикам.\n"
        "Если передумал, отправь /broadcast_cancel."
    )


async def cmd_broadcast_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    if not is_admin(chat.id):
        await msg.reply_text("Доступ запрещен.")
        return
    context.user_data.pop("awaiting_broadcast_photo", None)
    await msg.reply_text("Режим рассылки выключен.")


async def on_broadcast_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    if not is_admin(chat.id):
        return
    if not context.user_data.get("awaiting_broadcast_photo"):
        return
    if not msg.photo:
        await msg.reply_text("Нужно отправить именно фото.")
        return
    if not msg.caption:
        await msg.reply_text("Добавь подпись к фото: это и будет текст рекламы.")
        return

    context.user_data.pop("awaiting_broadcast_photo", None)
    subscribers = all_subscriber_chat_ids()
    if not subscribers:
        await msg.reply_text("Подписчиков пока нет, рассылать некому.")
        return

    photo_file_id = msg.photo[-1].file_id
    sent_ok = 0
    sent_fail = 0
    for target_chat_id in subscribers:
        try:
            await context.bot.send_photo(
                chat_id=target_chat_id,
                photo=photo_file_id,
                caption=msg.caption,
            )
            sent_ok += 1
        except Exception as err:
            sent_fail += 1
            logging.warning("Ошибка рекламной рассылки в chat_id=%s: %s", target_chat_id, err)

    await msg.reply_text(
        f"Рассылка завершена.\nУспешно: {sent_ok}\nОшибок: {sent_fail}"
    )


async def on_time_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return
    await query.answer()
    parts = query.data.split(":")
    if len(parts) != 3 or parts[0] != "t":
        return
    hour, minute = int(parts[1]), int(parts[2])
    chat_id = query.message.chat_id
    db_save_time(chat_id, hour, minute)
    reschedule_morning_job(context.application, chat_id, hour, minute)
    label = f"{hour:02d}:{minute:02d}"
    await query.edit_message_text(
        f"Отлично! Каждый день в {label} я буду присылать тебе доброе утро.\n\n"
        "Покупая кофе раз в 3 дня, ты автоматически подписываешься на этот бот",
    )


async def on_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return
    chat_id = query.message.chat_id
    await query.answer()

    if query.data == "menu:change":
        await query.edit_message_text("Выбери новое время:", reply_markup=build_time_keyboard())
        return

    action = query.data.split(":", 1)[1]
    text = await handle_menu_action(chat_id, action, context)
    if text:
        await query.edit_message_text(text, reply_markup=build_user_menu_keyboard())


async def on_user_menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or not msg.text:
        return
    mapping = {
        BTN_CHANGE_TIME: "change",
        BTN_PAUSE: "pause",
        BTN_UNSUB: "unsub",
        BTN_WHERE: "where",
    }
    action = mapping.get(msg.text.strip())
    if not action:
        return
    text = await handle_menu_action(chat.id, action, context)
    if text:
        await msg.reply_text(text, reply_markup=build_user_reply_keyboard())


async def on_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return
    chat_id = query.message.chat_id
    if not is_admin(chat_id):
        await query.answer("Нет доступа", show_alert=True)
        return
    await query.answer()

    if query.data == "adm:list":
        rows = db_list_subscribers()
        total, active = db_subscribers_stats()
        header = f"Подписчики: {total}\nАктивные: {active}\n\n"
        if not rows:
            await query.edit_message_text(
                header + "Подписок пока нет.",
                reply_markup=build_admin_keyboard(),
            )
            return
        lines = []
        for sub_chat_id, h, m in rows:
            lines.append(f"- {sub_chat_id}: {h:02d}:{m:02d} (МСК)")
        await query.edit_message_text(
            header + "Текущие подписки:\n" + "\n".join(lines),
            reply_markup=build_admin_keyboard(),
        )
        return

    parts = query.data.split(":")
    if len(parts) != 3 or parts[0] != "adm" or parts[1] != "test":
        return
    delay_min = int(parts[2])
    if delay_min == 0:
        text = "Тест админки:\n" + random.choice(MORNING_WISHES)
        await context.bot.send_message(chat_id=chat_id, text=text)
        await query.edit_message_text("Тестовое сообщение отправлено сразу.", reply_markup=build_admin_keyboard())
        return

    jq = context.application.job_queue
    if jq is None:
        await query.edit_message_text("JobQueue недоступен.", reply_markup=build_admin_keyboard())
        return

    run_at = datetime.now(TZ) + timedelta(minutes=delay_min)
    jq.run_once(
        send_morning_wish,
        when=timedelta(minutes=delay_min),
        chat_id=chat_id,
        name=f"admin_test_{chat_id}_{int(run_at.timestamp())}",
        data={"chat_id": chat_id},
    )
    await query.edit_message_text(
        f"Запланирован тест через {delay_min} мин (примерно в {run_at:%H:%M} МСК).",
        reply_markup=build_admin_keyboard(),
    )


async def post_init(application: Application) -> None:
    for chat_id, h, m in db_list_subscribers():
        try:
            reschedule_morning_job(application, chat_id, h, m)
        except Exception:
            logging.exception("Не удалось восстановить расписание для chat_id=%s", chat_id)
    jq = application.job_queue
    if jq is not None:
        for job in jq.get_jobs_by_name("coffee_reminders"):
            job.schedule_removal()
        jq.run_daily(
            send_coffee_reminders,
            time=dt_time(12, 0, tzinfo=TZ),
            name="coffee_reminders",
        )


async def on_app_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logging.error("Ошибка в обработчике: update=%s", update, exc_info=context.error)


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db_init()
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )
    if application.job_queue is None:
        raise SystemExit(
            'Установите планировщик: pip install "python-telegram-bot[job-queue]" '
            "и перезапустите бота."
        )
    application.add_error_handler(on_app_error)
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("menu", cmd_menu))
    application.add_handler(CommandHandler("admin", cmd_admin))
    application.add_handler(CommandHandler("myid", cmd_myid))
    application.add_handler(CommandHandler("broadcast", cmd_broadcast))
    application.add_handler(CommandHandler("broadcast_cancel", cmd_broadcast_cancel))
    application.add_handler(CallbackQueryHandler(on_time_callback, pattern=r"^t:\d+:\d+$"))
    application.add_handler(CallbackQueryHandler(on_menu_callback, pattern=r"^menu:(change|pause|unsub|where)$"))
    application.add_handler(CallbackQueryHandler(on_admin_callback, pattern=r"^adm:(test:\d+|list)$"))
    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.Regex(r"^(Сменить время|Пауза|Отписаться|Где мы находимся)$"),
            on_user_menu_text,
        )
    )
    application.add_handler(MessageHandler(filters.PHOTO & ~filters.COMMAND, on_broadcast_photo))
    logging.info(
        "Бот онлайн. Оставьте это окно открытым. В Telegram откройте своего бота и отправьте /start."
    )
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
