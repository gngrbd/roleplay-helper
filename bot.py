import asyncio
import html
import os
import sqlite3
import time
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, types, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ================== НАСТРОЙКИ ==================
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("Не задан BOT_TOKEN в переменных окружения!")

# Telegram ID владельца (узнать: @userinfobot)
OWNER_ID = int(os.getenv("OWNER_ID", "8835780872"))

# ================== ПРАВИЛА РОЛЕВОЙ ==================
ANKETA_DAYS = 3            # дней на анкету
POST_NORM = 2              # постов в неделю
POST_MIN_LEN = 200         # сообщение от N символов считается постом
FLOOD_NORM = 100           # сообщений-флуда в неделю (обычно)
REST_FLOOD_NORM = 200      # флуд-норма на ресте
FLOOD_WARN_GAP = 15        # предупреждение каждые N сообщений сверх нормы
INACTIVE_KICK_DAYS = 5     # дней молчания до кика
MAX_REST_DAYS = 7
REST_COOLDOWN_DAYS = 30
# ======================================================

MSK = ZoneInfo("Europe/Moscow")
DAY = 86400

bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

conn = sqlite3.connect("rp_bot.db")
cur = conn.cursor()
cur.execute("""
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER,
    user_id INTEGER,
    tg_name TEXT,
    rp_nick TEXT,
    anketa_deadline REAL,
    anketa_done INTEGER DEFAULT 0,
    rest_until REAL DEFAULT 0,
    last_rest_taken REAL DEFAULT 0,
    flood_count INTEGER DEFAULT 0,
    post_count INTEGER DEFAULT 0,
    last_post_note TEXT DEFAULT 'Нет отметки',
    last_active REAL,
    warns INTEGER DEFAULT 0,
    partner_id INTEGER DEFAULT 0,
    last_ping REAL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
)
""")
cur.execute("CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY)")
conn.commit()


# ---------- Состояния анкет в ЛС ----------
class SorolForm(StatesGroup):
    role = State()
    age_gender = State()
    post_size = State()


class RestForm(StatesGroup):
    role = State()
    days = State()
    reason = State()


# ---------- Вспомогательное ----------
def esc(s):
    return html.escape(str(s or ""))


def get_mention(user_id, tg_name, rp_nick=None):
    display = f"{esc(rp_nick)} ({esc(tg_name)})" if rp_nick else esc(tg_name)
    return f'<a href="tg://user?id={user_id}">{display}</a>'


def days_word(n):
    n = max(0, int(n))
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return f"{n} дня"
    return f"{n} дней"


async def is_admin(chat_id, user_id):
    if user_id == OWNER_ID:
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


def ensure_user(chat_id, user):
    now = time.time()
    cur.execute("INSERT OR IGNORE INTO chats (chat_id) VALUES (?)", (chat_id,))
    cur.execute(
        "INSERT OR IGNORE INTO users (chat_id, user_id, tg_name, anketa_deadline, last_active) "
        "VALUES (?, ?, ?, ?, ?)",
        (chat_id, user.id, user.full_name, now + ANKETA_DAYS * DAY, now),
    )
    cur.execute(
        "UPDATE users SET tg_name = ? WHERE chat_id = ? AND user_id = ?",
        (user.full_name, chat_id, user.id),
    )
    conn.commit()


def get_user(chat_id, user_id):
    cur.execute(
        "SELECT tg_name, rp_nick, anketa_deadline, anketa_done, rest_until, last_rest_taken, "
        "flood_count, post_count, last_post_note, last_active, warns, partner_id "
        "FROM users WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    )
    return cur.fetchone()


# ---------- 0. Старт в ЛС ----------
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    if message.chat.type != "private":
        return
    args = message.text.split()
    if len(args) > 1:
        try:
            chat_id = int(args[1].split("_", 1)[1])
        except (IndexError, ValueError):
            return
        if args[1].startswith("sorol_"):
            await state.clear()
            await state.update_data(chat_id=chat_id)
            await state.set_state(SorolForm.role)
            return await message.answer(
                "🔍 <b>Анкета поиска сорола</b>\n\n<b>1. Укажите вашу роль (или кого ищете):</b>"
            )
        if args[1].startswith("rest_"):
            await state.clear()
            await state.update_data(chat_id=chat_id)
            await state.set_state(RestForm.role)
            return await message.answer(
                f"🛌 <b>Заявка на рест</b> (макс. {MAX_REST_DAYS} дн., раз в {REST_COOLDOWN_DAYS} дн.)\n\n"
                "<b>1. Укажите вашу роль:</b>"
            )
    await message.answer(
        "Привет! Я бот-помощник ролевой. Вызывай /sorol или /get_rest в общем чате, "
        "чтобы заполнить анкету здесь."
    )


# ---------- 1. Кнопки перехода в ЛС ----------
@dp.message(Command("sorol"))
async def cmd_sorol_link(message: types.Message):
    me = await bot.get_me()
    kb = InlineKeyboardBuilder()
    kb.button(text="🔍 Заполнить анкету в ЛС",
              url=f"https://t.me/{me.username}?start=sorol_{message.chat.id}")
    await message.reply("Нажмите кнопку, чтобы заполнить анкету поиска сорола в ЛС бота:",
                        reply_markup=kb.as_markup())


@dp.message(Command("get_rest", "rest_form"))
async def cmd_rest_link(message: types.Message):
    me = await bot.get_me()
    kb = InlineKeyboardBuilder()
    kb.button(text="🛌 Заявка на рест в ЛС",
              url=f"https://t.me/{me.username}?start=rest_{message.chat.id}")
    await message.reply("Нажмите кнопку, чтобы заполнить заявку на рест (она уйдёт создателю):",
                        reply_markup=kb.as_markup())


# ---------- Анкета сорола ----------
@dp.message(SorolForm.role)
async def sorol_s1(message: types.Message, state: FSMContext):
    await state.update_data(role=message.text)
    await state.set_state(SorolForm.age_gender)
    await message.answer("<b>2. Укажите возраст и пол:</b>")


@dp.message(SorolForm.age_gender)
async def sorol_s2(message: types.Message, state: FSMContext):
    await state.update_data(age_gender=message.text)
    await state.set_state(SorolForm.post_size)
    kb = InlineKeyboardBuilder()
    for s in ("Малострочник", "Среднестрочник", "Многострочник"):
        kb.button(text=s, callback_data=f"ps_{s}")
    kb.adjust(1)
    await message.answer("<b>3. Выберите размер постов (или напишите текстом):</b>",
                         reply_markup=kb.as_markup())


async def send_sorol_to_owner(user: types.User, state: FSMContext, size_text: str):
    data = await state.get_data()
    text = (
        f"📩 <b>Новая анкета на поиск сорола!</b>\n"
        f"От: {get_mention(user.id, user.full_name)} (@{esc(user.username) or 'нет юзернейма'})\n\n"
        f"<b>1. Роль:</b> {esc(data.get('role'))}\n"
        f"<b>2. Возраст/пол:</b> {esc(data.get('age_gender'))}\n"
        f"<b>3. Размер постов:</b> {esc(size_text)}"
    )
    await bot.send_message(OWNER_ID, text)
    await state.clear()


@dp.callback_query(SorolForm.post_size, F.data.startswith("ps_"))
async def sorol_s3_btn(callback: types.CallbackQuery, state: FSMContext):
    size_text = callback.data.split("_", 1)[1]
    await send_sorol_to_owner(callback.from_user, state, size_text)
    await callback.message.edit_text("✅ Анкета на поиск сорола отправлена создателю!")
    await callback.answer()


@dp.message(SorolForm.post_size)
async def sorol_s3_txt(message: types.Message, state: FSMContext):
    await send_sorol_to_owner(message.from_user, state, message.text)
    await message.answer("✅ Анкета на поиск сорола отправлена создателю!")


# ---------- Заявка на рест ----------
@dp.message(RestForm.role)
async def rest_s1(message: types.Message, state: FSMContext):
    await state.update_data(role=message.text)
    await state.set_state(RestForm.days)
    await message.answer(f"<b>2. Срок реста (не более {MAX_REST_DAYS} дней):</b>")


@dp.message(RestForm.days)
async def rest_s2(message: types.Message, state: FSMContext):
    await state.update_data(days=message.text)
    await state.set_state(RestForm.reason)
    await message.answer("<b>3. Причина реста:</b>")


@dp.message(RestForm.reason)
async def rest_s3(message: types.Message, state: FSMContext):
    data = await state.get_data()
    user = message.from_user
    text = (
        f"🛌 <b>Новая заявка на рест!</b>\n"
        f"От: {get_mention(user.id, user.full_name)} (@{esc(user.username) or 'нет юзернейма'})\n\n"
        f"<b>1. Роль:</b> {esc(data.get('role'))}\n"
        f"<b>2. Срок:</b> {esc(data.get('days'))}\n"
        f"<b>3. Причина:</b> {esc(message.text)}\n\n"
        f"<i>Чтобы одобрить: в чате ответьте на сообщение игрока командой /rest [число дней]</i>"
    )
    await bot.send_message(OWNER_ID, text)
    await state.clear()
    await message.answer("✅ Заявка на рест отправлена! Ожидайте подтверждения.")


# ---------- 2. Сорольство ----------
@dp.message(F.text.lower().startswith(("предложить сорольство", "/marry")))
async def propose_sorol(message: types.Message):
    if message.chat.type == "private" or not message.reply_to_message:
        return await message.reply("Напишите «предложить сорольство» ответом на сообщение игрока!")

    proposer = message.from_user
    target = message.reply_to_message.from_user
    if proposer.id == target.id or target.is_bot:
        return await message.reply("Нельзя стать соролом самому себе или боту.")

    ensure_user(message.chat.id, proposer)
    ensure_user(message.chat.id, target)

    if get_user(message.chat.id, proposer.id)[11] != 0:
        return await message.reply("У вас уже есть сорол! Сначала «разорвать сорольство».")
    if get_user(message.chat.id, target.id)[11] != 0:
        return await message.reply("У этого игрока уже есть сорол!")

    kb = InlineKeyboardBuilder()
    kb.button(text="💞 Согласиться", callback_data=f"sorol_yes_{proposer.id}_{target.id}")
    kb.button(text="💔 Отказаться", callback_data=f"sorol_no_{proposer.id}_{target.id}")
    await message.answer(
        f"✨ {get_mention(proposer.id, proposer.full_name)} предлагает "
        f"{get_mention(target.id, target.full_name)} стать соролами!\nПримете предложение?",
        reply_markup=kb.as_markup(),
    )


@dp.callback_query(F.data.startswith(("sorol_yes_", "sorol_no_")))
async def sorol_answer(callback: types.CallbackQuery):
    _, answer, p_id, t_id = callback.data.split("_")
    p_id, t_id = int(p_id), int(t_id)
    if callback.from_user.id != t_id:
        return await callback.answer("Это предложение адресовано не вам.", show_alert=True)

    chat_id = callback.message.chat.id
    if answer == "no":
        await callback.message.edit_text("💔 Предложение сорольства отклонено.")
        return await callback.answer()

    pu, tu = get_user(chat_id, p_id), get_user(chat_id, t_id)
    if not pu or not tu or pu[11] != 0 or tu[11] != 0:
        await callback.message.edit_text("⚠️ Кто-то из игроков уже состоит в сорольстве.")
        return await callback.answer()

    cur.execute("UPDATE users SET partner_id=? WHERE chat_id=? AND user_id=?", (t_id, chat_id, p_id))
    cur.execute("UPDATE users SET partner_id=? WHERE chat_id=? AND user_id=?", (p_id, chat_id, t_id))
    conn.commit()
    await callback.message.edit_text(
        f"💞 {get_mention(p_id, pu[0], pu[1])} и {get_mention(t_id, tu[0], tu[1])} теперь сороли! 🎉"
    )
    await callback.answer()


@dp.message(F.text.lower().startswith(("разорвать сорольство", "/divorce")))
async def break_sorol(message: types.Message):
    if message.chat.type == "private":
        return
    u = get_user(message.chat.id, message.from_user.id)
    if not u or u[11] == 0:
        return await message.reply("У вас нет сорола.")
    partner = u[11]
    cur.execute("UPDATE users SET partner_id=0 WHERE chat_id=? AND user_id IN (?, ?)",
                (message.chat.id, message.from_user.id, partner))
    conn.commit()
    await message.reply("💔 Сорольство разорвано.")


# ---------- 3. Админ-команды ----------
@dp.message(Command("rest"))
async def cmd_rest(message: types.Message, command: CommandObject):
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("Ответьте этой командой на сообщение игрока: /rest 5")
    try:
        days = int(command.args)
    except (TypeError, ValueError):
        return await message.reply("Укажите число дней: /rest 5")
    if not 1 <= days <= MAX_REST_DAYS:
        return await message.reply(f"Рест: от 1 до {MAX_REST_DAYS} дней.")

    target = message.reply_to_message.from_user
    ensure_user(message.chat.id, target)
    u = get_user(message.chat.id, target.id)
    now = time.time()
    if u[5] and now - u[5] < REST_COOLDOWN_DAYS * DAY:
        left = int((REST_COOLDOWN_DAYS * DAY - (now - u[5])) // DAY) + 1
        return await message.reply(f"Рест недавно брали. Следующий можно через {days_word(left)}.")

    cur.execute("UPDATE users SET rest_until=?, last_rest_taken=? WHERE chat_id=? AND user_id=?",
                (now + days * DAY, now, message.chat.id, target.id))
    conn.commit()
    await message.reply(f"🛌 {get_mention(target.id, target.full_name, u[1])} уходит на рест на {days_word(days)}.")


@dp.message(Command("unrest"))
async def cmd_unrest(message: types.Message):
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("Ответьте командой на сообщение игрока.")
    t = message.reply_to_message.from_user
    cur.execute("UPDATE users SET rest_until=0 WHERE chat_id=? AND user_id=?", (message.chat.id, t.id))
    conn.commit()
    await message.reply("✅ Рест снят.")


@dp.message(Command("anketa"))
async def cmd_anketa(message: types.Message, command: CommandObject):
    """Ответом на сообщение игрока: /anketa Имя Персонажа"""
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("Ответьте на сообщение игрока: /anketa Ник персонажа")
    t = message.reply_to_message.from_user
    ensure_user(message.chat.id, t)
    nick = command.args
    cur.execute("UPDATE users SET anketa_done=1, rp_nick=COALESCE(?, rp_nick) WHERE chat_id=? AND user_id=?",
                (nick, message.chat.id, t.id))
    conn.commit()
    await message.reply(f"✅ Анкета {get_mention(t.id, t.full_name, nick)} принята!")


@dp.message(Command("note"))
async def cmd_note(message: types.Message, command: CommandObject):
    """Ответом: /note текст — заметка о последнем посте"""
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message or not command.args:
        return await message.reply("Ответьте на сообщение игрока: /note текст")
    t = message.reply_to_message.from_user
    ensure_user(message.chat.id, t)
    cur.execute("UPDATE users SET last_post_note=? WHERE chat_id=? AND user_id=?",
                (command.args, message.chat.id, t.id))
    conn.commit()
    await message.reply("📝 Отметка сохранена.")


@dp.message(Command("warn"))
async def cmd_warn(message: types.Message):
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("Ответьте командой на сообщение игрока.")
    t = message.reply_to_message.from_user
    ensure_user(message.chat.id, t)
    cur.execute("UPDATE users SET warns=warns+1 WHERE chat_id=? AND user_id=?", (message.chat.id, t.id))
    conn.commit()
    w = get_user(message.chat.id, t.id)[10]
    await message.reply(f"⚠️ Предупреждение для {get_mention(t.id, t.full_name)}: {w}")


@dp.message(Command("unwarn"))
async def cmd_unwarn(message: types.Message):
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.reply("Ответьте командой на сообщение игрока.")
    t = message.reply_to_message.from_user
    cur.execute("UPDATE users SET warns=MAX(0, warns-1) WHERE chat_id=? AND user_id=?", (message.chat.id, t.id))
    conn.commit()
    await message.reply("✅ Одно предупреждение снято.")


@dp.message(Command("list"))
async def cmd_list(message: types.Message):
    if message.chat.type == "private" or not await is_admin(message.chat.id, message.from_user.id):
        return
    cur.execute("SELECT user_id, tg_name, rp_nick, anketa_done, post_count, flood_count, rest_until, warns "
                "FROM users WHERE chat_id=?", (message.chat.id,))
    rows = cur.fetchall()
    if not rows:
        return await message.reply("Пока никого в базе.")
    now = time.time()
    lines = []
    for uid, name, nick, done, posts, flood, rest, warns in rows:
        flags = ("🛌" if rest > now else "") + ("" if done else "📋❗")
        lines.append(f"• {get_mention(uid, name, nick)} — посты {posts}/{POST_NORM}, флуд {flood}, "
                     f"warn {warns} {flags}")
    text = "\n".join(lines)
    for i in range(0, len(text), 3800):
        await message.answer(text[i:i + 3800])


@dp.message(Command("stats", "me"))
async def cmd_stats(message: types.Message):
    if message.chat.type == "private":
        return
    ensure_user(message.chat.id, message.from_user)
    u = get_user(message.chat.id, message.from_user.id)
    now = time.time()
    rest = f"до {time.strftime('%d.%m', time.localtime(u[4]))}" if u[4] > now else "нет"
    anketa = "✅ принята" if u[3] else f"❌ ещё {days_word(max(0, (u[2] - now) // DAY))}"
    await message.reply(
        f"📊 <b>{get_mention(message.from_user.id, u[0], u[1])}</b>\n"
        f"Анкета: {anketa}\n"
        f"Посты за неделю: {u[7]}/{POST_NORM}\n"
        f"Флуд за неделю: {u[6]}\n"
        f"Рест: {rest}\n"
        f"Предупреждения: {u[10]}\n"
        f"Последняя отметка: {esc(u[8])}"
    )


@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    await message.reply(
        "<b>Игрокам:</b>\n"
        "/sorol — анкета поиска сорола\n"
        "/get_rest — заявка на рест\n"
        "/stats — моя статистика\n"
        "«предложить сорольство» (ответом) / «разорвать сорольство»\n\n"
        "<b>Админам (ответом на сообщение игрока):</b>\n"
        "/anketa [ник] — принять анкету\n"
        "/rest [дни] · /unrest\n"
        "/warn · /unwarn\n"
        "/note [текст] — отметка о посте\n"
        "/list — все игроки"
    )


# ---------- 4. Подсчёт активности (должен быть последним) ----------
@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def track_activity(message: types.Message):
    user = message.from_user
    if not user or user.is_bot:
        return
    text = message.text or message.caption or ""
    if not text or text.startswith("/"):
        return

    ensure_user(message.chat.id, user)
    now = time.time()
    is_post = len(text) >= POST_MIN_LEN

    if is_post:
        cur.execute("UPDATE users SET post_count=post_count+1, last_active=? WHERE chat_id=? AND user_id=?",
                    (now, message.chat.id, user.id))
    else:
        cur.execute("UPDATE users SET flood_count=flood_count+1, last_active=? WHERE chat_id=? AND user_id=?",
                    (now, message.chat.id, user.id))
    conn.commit()

    if not is_post:
        u = get_user(message.chat.id, user.id)
        norm = REST_FLOOD_NORM if u[4] > now else FLOOD_NORM
        over = u[6] - norm
        if over >= 0 and over % FLOOD_WARN_GAP == 0:
            await message.reply(
                f"⚠️ {get_mention(user.id, u[0], u[1])}, флуд-норма ({norm}) превышена: {u[6]} сообщений. "
                f"Пишите посты от {POST_MIN_LEN} символов!"
            )


# ---------- 5. Плановые проверки ----------
async def hourly_check():
    now = time.time()
    cur.execute("SELECT chat_id FROM chats")
    for (chat_id,) in cur.fetchall():
        cur.execute("SELECT user_id, tg_name, rp_nick, anketa_deadline, anketa_done, rest_until, "
                    "last_active, last_ping FROM users WHERE chat_id=?", (chat_id,))
        for uid, name, nick, deadline, done, rest, last_active, last_ping in cur.fetchall():
            if uid == OWNER_ID or await is_admin(chat_id, uid):
                continue
            mention = get_mention(uid, name, nick)
            try:
                # анкета не сдана
                if not done:
                    if now > deadline:
                        await bot.ban_chat_member(chat_id, uid)
                        await bot.unban_chat_member(chat_id, uid)
                        cur.execute("DELETE FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid))
                        conn.commit()
                        await bot.send_message(chat_id, f"🚪 {mention} исключён: анкета не сдана вовремя.")
                        continue
                    if deadline - now < DAY and now - last_ping > DAY:
                        cur.execute("UPDATE users SET last_ping=? WHERE chat_id=? AND user_id=?",
                                    (now, chat_id, uid))
                        conn.commit()
                        await bot.send_message(chat_id, f"⏰ {mention}, осталось меньше суток на анкету!")
                # неактив (на ресте не трогаем)
                if rest < now and now - last_active > INACTIVE_KICK_DAYS * DAY:
                    await bot.ban_chat_member(chat_id, uid)
                    await bot.unban_chat_member(chat_id, uid)
                    cur.execute("DELETE FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid))
                    conn.commit()
                    await bot.send_message(
                        chat_id, f"🚪 {mention} исключён за неактив ({days_word(INACTIVE_KICK_DAYS)}).")
            except Exception as e:
                print(f"Ошибка проверки {uid} в {chat_id}: {e}")


async def weekly_report():
    now = time.time()
    cur.execute("SELECT chat_id FROM chats")
    for (chat_id,) in cur.fetchall():
        cur.execute("SELECT user_id, tg_name, rp_nick, post_count, rest_until FROM users WHERE chat_id=?",
                    (chat_id,))
        lazy = []
        for uid, name, nick, posts, rest in cur.fetchall():
            if rest < now and posts < POST_NORM:
                lazy.append(get_mention(uid, name, nick) + f" ({posts}/{POST_NORM})")
                cur.execute("UPDATE users SET warns=warns+1 WHERE chat_id=? AND user_id=?", (chat_id, uid))
        cur.execute("UPDATE users SET post_count=0, flood_count=0 WHERE chat_id=?", (chat_id,))
        conn.commit()
        try:
            if lazy:
                await bot.send_message(
                    chat_id,
                    "📋 <b>Итоги недели.</b> Не выполнили норму постов (выдано предупреждение):\n"
                    + "\n".join(lazy))
            else:
                await bot.send_message(chat_id, "📋 <b>Итоги недели.</b> Все выполнили норму! 🎉")
        except Exception as e:
            print(f"Ошибка отчёта в {chat_id}: {e}")


# ---------- Запуск ----------
async def main():
    scheduler = AsyncIOScheduler(timezone=MSK)
    scheduler.add_job(hourly_check, "interval", hours=1)
    scheduler.add_job(weekly_report, "cron", day_of_week="mon", hour=0, minute=0)
    scheduler.start()
    print("Бот запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())