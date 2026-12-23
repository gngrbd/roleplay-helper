import asyncio
import datetime
import random
import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject

from config import ANKETA_DAYS, CALL_COOLDOWN_MIN, MSK
from core.db import conn, cur
from core.texts import (
    ARTICLE_CODES,
    ARTICLE_QUIPS,
    ARTICLES,
    DINO_FACTS,
    HELP_PARTS,
    HOROSCOPE,
    JOKES_DEFAULT,
    PICKUP_CUTE,
    PICKUP_FUNNY,
    PICKUP_NSFW,
    QUOTES,
)
from core.utils import (
    bot,
    clip,
    days_word,
    ensure_user,
    esc,
    fmt_dur,
    get_user,
    is_admin,
    last_call,
    link_button,
    mention,
    ping_admins,
    set_field,
    summon,
)
from services.weather import WMO, fetch_weather

router = Router()

GAME_WIP = (
    "🎮 <b>Игры</b>\n"
    "🎭 мафия создать · 🏚 бункер создать · 🐊 крокодил · 🔤 виселица · ❓ викторина [число вопросов]\n"
    "💼 Мини-игры есть и на работе: «работать».\n"
    "Топ: «игротоп»."
)

SIGNS = {
    "овен": "♈", "телец": "♉", "близнецы": "♊", "рак": "♋",
    "лев": "♌", "дева": "♍", "весы": "♎", "скорпион": "♏",
    "стрелец": "♐", "козерог": "♑", "водолей": "♒", "рыбы": "♓",
}

CHOOSE_RE = re.compile(r"(?i)^логос\s+выбери\s+(.+?)\s+или\s+(.+)$", re.S)
CALL_RE = re.compile(r"^\s*калл(?![а-яёa-z0-9_])[\s,:;]*(.*)$", re.I | re.S)
NAME_RE = re.compile(r"^\s*(?:логос|лог)(?![а-яёa-z0-9_])[\s,.:;!?…\-—]*$", re.I)


@router.message(Command("game", "игра"))
async def cmd_game(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    await m.reply(GAME_WIP)


# ---------- Статьи / факты / цитаты / гороскоп / погода / анекдоты ----------
def fmt_article(code: str, num: str, title: str) -> str:
    return f"Ст. {num} {ARTICLE_CODES[code]} — {esc(title)}"
    

@router.message(Command("article", "статья", "моя_статья"))
@router.message(F.text.regexp(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?моя\s+статья(?![а-яёa-z0-9_])"))
async def cmd_article(m: types.Message, cmd: CommandObject = None):
    if cmd is not None:
        q = (cmd.args or "").strip().lower()
    else:
        q = re.sub(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?моя\s+статья\s*", "", m.text or "").strip().lower()
    if not q:
        code, num, title = random.choice(ARTICLES)
        return await m.reply(f"🦇 Приговор: {fmt_article(code, num, title)}. {random.choice(ARTICLE_QUIPS)}")
    toks = q.replace(".рф", "").split()
    code_f = next((t for t in toks if t in ARTICLE_CODES), None)
    words = [t for t in toks if t not in ARTICLE_CODES and t != "рф"]
    key = " ".join(words)
    if re.fullmatch(r"\d+(\.\d+)*", key):
        found = [a for a in ARTICLES if a[1] == key and (not code_f or a[0] == code_f)]
    else:
        found = [a for a in ARTICLES if key and key in a[2].lower() and (not code_f or a[0] == code_f)]
    if not found:
        return await m.reply("🦇 Такой статьи у меня нет. Мне лень искать дальше.")
    lines = [fmt_article(*a) for a in found[:8]]
    extra = f"\n…и ещё {len(found) - 8}. Уточни запрос." if len(found) > 8 else ""
    await m.reply("🦇 " + "\n".join(lines) + extra)


@router.message(Command("fact", "факт"))
async def cmd_fact(m: types.Message):
    await m.reply("🦇 " + random.choice(DINO_FACTS))


@router.message(Command("quote", "цитата"))
async def cmd_quote(m: types.Message):
    cur.execute("SELECT text FROM quotes_lib ORDER BY RANDOM() LIMIT 1")
    r = cur.fetchone()
    await m.reply(f"🦇 <i>{esc(r[0] if r else random.choice(QUOTES))}</i>")


@router.message(Command("quote_add", "цитируй"))
async def cmd_quote_add(m: types.Message, cmd: CommandObject):
    if not cmd.args or not await is_admin(m.chat.id, m.from_user.id):
        return
    cur.execute("INSERT INTO quotes_lib(text) VALUES(%s)", (clip(cmd.args, 500),))
    conn.commit()
    await m.reply("🦇 Записал. Может, пригодится.")


@router.message(Command("horoscope", "гороскоп"))
async def cmd_horoscope(m: types.Message, cmd: CommandObject):
    sign = (cmd.args or "").strip().lower()
    if sign in SIGNS:
        rnd = random.Random(f"{datetime.datetime.now(MSK).date()}-{sign}")
        return await m.reply(
            f"{SIGNS[sign]} <b>{sign.capitalize()}</b>\n{rnd.choice(HOROSCOPE)}\nСчастливое число: {rnd.randint(1, 99)}"
        )
    await m.reply("🪽 " + random.choice(HOROSCOPE) + ("\n<i>Знак: гороскоп овен / телец / …</i>" if not sign else ""))


@router.message(Command("weather", "погода"))
async def cmd_weather(m: types.Message, cmd: CommandObject):
    city = (cmd.args or "").strip()
    if not city and m.chat.type != "private":
        ensure_user(m.chat.id, m.from_user)
        city = (get_user(m.chat.id, m.from_user.id)[14] or "").strip()
    if not city:
        return await m.reply("🪽 Город не указан. Напиши «!погода Москва» или поставь город в профиле: «!город Москва».")
    try:
        res = await fetch_weather(city)
    except Exception:
        return await m.reply("🪽 Погодный сервис не отвечает. Попробуй позже.")
    if not res:
        return await m.reply(f"🪽 Не нашёл город «{esc(city)}». Попробуй написать полностью.")
    place, w = res
    mm = round(w["pressure_msl"] * 0.75006) if w.get("pressure_msl") is not None else None
    await m.reply(
        f"🌍 <b>{esc(place)}</b> — сейчас\n{WMO.get(w['weather_code'], '🌡')}\n"
        f"Температура: <b>{w['temperature_2m']:+.0f}°C</b> (ощущается как {w['apparent_temperature']:+.0f}°C)\n"
        f"Ветер: {w['wind_speed_10m']:.0f} м/с · Влажность: {w['relative_humidity_2m']}%"
        + (f" · Давление: {mm} мм рт. ст." if mm else "")
        + (f"\nОсадки: {w['precipitation']} мм" if w.get("precipitation") else "")
    )


@router.message(Command("joke", "анекдот"))
async def cmd_joke(m: types.Message):
    cur.execute("SELECT text FROM jokes")
    pool = [r[0] for r in cur.fetchall()] + JOKES_DEFAULT
    await m.reply("🦇 " + esc(random.choice(pool)))


# ---------- Вопросы / кто / напомни / хелп ----------
@router.message(F.text.regexp(r"(?i)^логос\s+(да/нет\??|да или нет)\s+(.+)"))
async def logos_yesno(m: types.Message):
    await m.reply("🦇 " + random.choice(["Да.", "Нет.", "Наверное.", "Мб.", "Хз.", "Мне похуй."]))


@router.message(F.text.regexp(CHOOSE_RE))
async def logos_choose(m: types.Message):
    mm = CHOOSE_RE.match(m.text)
    pref = random.choice(["Давай: ", "О, знаю: ", "Хочу: ", "Конечно, блять: ", "Не тупи: "])
    await m.reply(f"🦇 {pref}{esc(random.choice([mm.group(1).strip(), mm.group(2).strip()]))}")


@router.message(Command("who", "кто"))
async def cmd_who(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    if cmd and (cmd.args or "").strip().lower().startswith("неактив"):
        from handlers.profile import cmd_inactive
        return await cmd_inactive(m)
    cur.execute("SELECT user_id,tg_name FROM users WHERE chat_id=%s AND left_chat=0 ORDER BY RANDOM() LIMIT 1", (m.chat.id,))
    r = cur.fetchone()
    if not r:
        return await m.reply("Никого.")
    await m.reply(f"🦇 {mention(r[0], r[1])}. Наверное.")


@router.message(Command("remind", "напомни"))
async def cmd_remind(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    if not cmd.args:
        return await m.reply("Что и когда?")
    parts = cmd.args.rsplit(" через ", 1)
    if len(parts) < 2:
        return await m.reply("Формат: напомни [что] через [время]")
    text, when = parts
    m2 = re.match(r"(\d+)\s*([мчд])", when.strip())
    if not m2:
        return await m.reply("Время: 10м/2ч/1д")
    due = time.time() + int(m2.group(1)) * {"м": 60, "ч": 3600, "д": 86400}[m2.group(2)]
    cur.execute(
        "INSERT INTO reminders(chat_id,user_id,text,due) VALUES(%s,%s,%s,%s)",
        (m.chat.id, m.from_user.id, clip(text, 300), due),
    )
    conn.commit()
    await m.reply("🦇 Запомнил. Напомню. Может быть.")


@router.message(Command("help", "помощь", "хелп", "команды", "список_команд", "commands"))
async def cmd_help(m: types.Message):
    uid = m.from_user.id
    try:
        for part in HELP_PARTS:
            await bot.send_message(uid, part)
            await asyncio.sleep(0.4)
    except Exception:
        if m.chat.type == "private":
            return
        return await link_button(
            m,
            "",
            "📬 Открыть ЛС с ботом",
            "start",
            "Я не могу писать первым. Нажми кнопку, запусти бота и повтори «хелп».",
        )
    if m.chat.type != "private":
        await m.reply(f"📬 Список команд отправил тебе в личные сообщения ({len(HELP_PARTS)} сообщений).")


# ---------- Вход/выход, созыв, отклик на имя, подкаты ----------
@router.message(F.new_chat_members)
async def on_new(m: types.Message):
    if m.chat.type not in ("group", "supergroup"):
        return
    newbies = [u for u in m.new_chat_members if not u.is_bot]
    if not newbies:
        return
    for u in newbies:
        ensure_user(m.chat.id, u)
        set_field(m.chat.id, u.id, "joined", time.time())
    names = ", ".join(mention(u.id, u.full_name) for u in newbies)
    await summon(
        m.chat.id,
        f"🦇 <b>Поприветствуйте.</b>\n{names}\nАнкету сдайте за {days_word(ANKETA_DAYS)}. Или не сдавайте. Мне лень вас кикать.",
        exclude={u.id for u in newbies},
    )


@router.message(F.left_chat_member)
async def on_left(m: types.Message):
    lu = m.left_chat_member
    set_field(m.chat.id, lu.id, "left_chat", 1)
    if lu.is_bot or (m.from_user and m.from_user.id != lu.id):
        return
    try:
        await ping_admins(m.chat.id, f"🪽 {mention(lu.id, lu.full_name)} покинул(а) беседу. Модераторы, в курсе.", exclude={lu.id})
    except Exception as e:
        print(f"on_left: {e}")


@router.message(Command("call", "калл"))
async def cmd_call(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not m.from_user:
        return
    chat_id, uid = m.chat.id, m.from_user.id
    ensure_user(chat_id, m.from_user)
    if not await is_admin(chat_id, uid):
        wait = CALL_COOLDOWN_MIN * 60 - (time.time() - last_call.get(chat_id, 0))
        if wait > 0:
            return await m.reply(f"🪽 Созыв недавно был. Жди {fmt_dur(wait)}.")
    last_call[chat_id] = time.time()
    body = (cmd.args or "").strip()
    if not body and m.reply_to_message:
        body = m.reply_to_message.text or m.reply_to_message.caption or ""
    await summon(
        chat_id,
        f"🦇 <b>Созыв!</b> {mention(uid, m.from_user.full_name)}" + (f":\n{esc(body)}" if body else ""),
        exclude={uid},
    )


@router.message(F.chat.type.in_({"group", "supergroup"}), lambda m: bool(m.text and CALL_RE.match(m.text)))
async def call_plain(m: types.Message):
    a = CALL_RE.match(m.text).group(1).strip()
    await cmd_call(m, CommandObject(prefix="/", command="калл", args=a or None))


@router.message(lambda m: bool(m.text and NAME_RE.match(m.text)))
async def logos_name(m: types.Message):
    await m.reply(random.choice(["Ау?", "М?", "Что?"]))


def _pickup_name(m: types.Message, reply_to=None):
    if reply_to and getattr(reply_to, "from_user", None) and not reply_to.from_user.is_bot:
        return reply_to.from_user.full_name
    if m.from_user and not m.from_user.is_bot:
        return m.from_user.full_name
    return None


async def logos_pickup(chat_id: int, pool: list[str], reply_to=None, name: str | None = None):
    line = random.choice(pool)
    if name:
        n = esc(name)
        prefix = random.choice([f"{n}, ", f"Эй, {n}. ", f"Слышишь, {n}. ", f"{n}, слушай сюда. ", f"Так, {n}. "])
        text = f"🦇 {prefix}{esc(line)}"
    else:
        text = f"🦇 {esc(line)}"
    if reply_to:
        try:
            return await reply_to.reply(text)
        except Exception:
            pass
    await bot.send_message(chat_id, text)


@router.message(Command("няшка", "кьют", "секси"))
async def cmd_pickup(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return await m.reply("🦇 Даже в ЛС. Ты настойчив. Уважаю.")
    kind = (cmd.command or "").lower()
    pool = {"секси": PICKUP_NSFW, "кьют": PICKUP_FUNNY}.get(kind, PICKUP_CUTE)
    await logos_pickup(m.chat.id, pool, reply_to=m, name=_pickup_name(m, m.reply_to_message))
