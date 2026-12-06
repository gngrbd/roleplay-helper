import asyncio
import random
import re

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from core.db import conn, cur
from core.utils import MEDALS, add_logs, bot, ensure_user, esc, is_admin, mention

router = Router()

_MINI_TASKS: set[asyncio.Task] = set()


def gstat(uid: int, game: str, win: bool):
    cur.execute("INSERT INTO game_stats(user_id,game) VALUES(%s,%s) ON CONFLICT DO NOTHING", (uid, game))
    cur.execute(
        "UPDATE game_stats SET games=games+1, wins=wins+%s WHERE user_id=%s AND game=%s",
        (1 if win else 0, uid, game),
    )
    conn.commit()


def gnorm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").lower().replace("ё", "е")).strip(" .,!?:;…«»\"'")


def gpay(cid: int, uid: int, name: str, amt: int):
    ensure_user(cid, types.User(id=uid, is_bot=False, first_name=name))
    add_logs(cid, uid, amt)


def _bg(coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    _MINI_TASKS.add(t)
    t.add_done_callback(_MINI_TASKS.discard)
    return t


# ---------- Крокодил ----------
CROC_WORDS = [
    "арбуз", "велосипед", "космонавт", "дракон", "пингвин", "вампир", "холодильник", "зонтик", "гитара", "кактус",
    "робот", "самолёт", "принцесса", "динозавр", "пылесос", "шашлык", "маяк", "водопад", "ниндзя", "фокусник",
    "парашют", "утюг", "сосулька", "поезд", "жираф", "компьютер", "телескоп", "русалка", "снеговик", "пират",
    "зеркало", "будильник", "бумеранг", "фонарь", "мороженое", "карусель", "вертолёт", "бегемот", "микроволновка",
    "рыцарь", "паутина", "ёжик", "лыжник", "космос", "фейерверк", "стиральная машина", "акула", "скелет", "ведьма",
    "барабан", "танцор", "верблюд", "лягушка", "кенгуру", "ледокол", "светофор", "качели", "сковорода", "палатка",
    "дирижёр", "боксёр", "водолаз", "лунатик", "щенок", "орёл", "тыква", "зомби", "призрак", "пончик", "ковбой",
    "балерина", "чемпион", "кальмар", "скейтборд", "пылесборник", "хомяк",
]
CROC: dict[int, dict] = {}
CROC_SEC = 180
CROC_WIN, CROC_HOST = 60, 30


def croc_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="👀 Слово", callback_data="crc_show")
    kb.button(text="🔄 Другое", callback_data="crc_new")
    kb.button(text="🛑 Сдаюсь", callback_data="crc_stop")
    kb.adjust(2, 1)
    return kb.as_markup()


async def croc_timeout(cid: int, g: dict):
    await asyncio.sleep(CROC_SEC)
    if CROC.get(cid) is g:
        CROC.pop(cid, None)
        await bot.send_message(cid, f"🐊 Время вышло. Слово было: <b>{esc(g['word'])}</b>")


@router.message(Command("crocodile", "крокодил"))
async def cmd_crocodile(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    u = m.from_user
    a = ((cmd.args if cmd else "") or "").strip().lower()
    g = CROC.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g:
            return await m.reply("🐊 Игры нет.")
        if u.id != g["host"] and not await is_admin(cid, u.id):
            return await m.reply("Только ведущий или админ.")
        g["task"].cancel()
        CROC.pop(cid, None)
        return await m.reply(f"🐊 Игра остановлена. Слово было: <b>{esc(g['word'])}</b>")
    if g:
        return await m.reply(f"🐊 Уже идёт: ведущий {mention(g['host'], g['hname'])}. Угадывай словом в чате.")
    ensure_user(cid, u)
    g = CROC[cid] = {"host": u.id, "hname": u.full_name, "word": random.choice(CROC_WORDS)}
    g["task"] = _bg(croc_timeout(cid, g))
    await m.reply(
        f"🐊 <b>Крокодил!</b>\nВедущий: {mention(u.id, u.full_name)}. "
        f"Жми «Слово» и объясняй жестами и словами, но <b>не называя слово</b>.\n"
        f"Остальные: пишите догадки в чат. {CROC_SEC // 60} мин.",
        reply_markup=croc_kb(),
    )


@router.callback_query(F.data.startswith("crc_"))
async def croc_cb(c: types.CallbackQuery):
    cid = c.message.chat.id
    g = CROC.get(cid)
    if not g:
        return await c.answer("Игра закончилась.", show_alert=True)
    if c.from_user.id != g["host"]:
        return await c.answer("Это кнопки ведущего.", show_alert=True)
    if c.data == "crc_show":
        return await c.answer(g["word"], show_alert=True)
    if c.data == "crc_new":
        g["word"] = random.choice([w for w in CROC_WORDS if w != g["word"]])
        return await c.answer(f"Новое слово: {g['word']}", show_alert=True)
    g["task"].cancel()
    CROC.pop(cid, None)
    await c.message.answer(f"🐊 Ведущий сдался. Слово было: <b>{esc(g['word'])}</b>")
    await c.answer()


# ---------- Виселица ----------
HANG_WORDS = [
    "библиотека", "чемодан", "молния", "космос", "радуга", "планета", "шоколад", "кроссворд", "телефон", "подушка",
    "корабль", "лопата", "водолаз", "художник", "светофор", "бабочка", "календарь", "микрофон", "велосипед", "огурец",
    "пожарник", "дельфин", "мельница", "компас", "сковорода", "аквариум", "батарея", "мандарин", "парусник",
    "подсолнух", "самолёт", "холодильник", "карандаш", "экскаватор", "фонарик", "ракета", "лабиринт", "вулкан",
    "кенгуру", "театр", "оркестр", "паровоз", "скрипка", "самовар", "обезьяна", "крокодил", "спаситель", "тетрадь",
    "гироскутер", "магнитофон", "бумеранг", "клавиатура", "ромашка", "метеорит", "светлячок", "пирожное", "звездопад",
    "снегирь", "колокольчик",
]
HANG_ART = [
    "⬜ Виселица пуста", "😶 голова", "😶\n👕 тело", "🫲😶\n👕 левая рука",
    "🫲😶🫱\n👕 правая рука", "🫲😶🫱\n👕\n🦵 левая нога", "🫲😶🫱\n👕\n🦵🦵 всё… проигрыш",
]
HANG: dict[int, dict] = {}
HANG_SEC = 300
HANG_WIN, HANG_PART = 60, 15


def hang_board(g: dict) -> str:
    shown = " ".join(ch.upper() if ch in g["good"] else "＿" for ch in g["word"])
    bad = ", ".join(sorted(x.upper() for x in g["bad"])) or "—"
    return f"🔤 <b>Виселица</b>\n\n<b>{shown}</b>\n\nОшибок: {len(g['wrong'])}/6 · неверные буквы: {bad}\n{HANG_ART[len(g['wrong'])]}"


async def hang_timeout(cid: int, g: dict):
    await asyncio.sleep(HANG_SEC)
    if HANG.get(cid) is g:
        HANG.pop(cid, None)
        await bot.send_message(cid, f"🔤 Время вышло. Слово было: <b>{esc(g['word'])}</b>")


@router.message(Command("hangman", "виселица"))
async def cmd_hangman(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    a = ((cmd.args if cmd else "") or "").strip().lower()
    g = HANG.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g:
            return await m.reply("🔤 Игры нет.")
        if not await is_admin(cid, m.from_user.id) and m.from_user.id != g["host"]:
            return await m.reply("Только запустивший или админ.")
        g["task"].cancel()
        HANG.pop(cid, None)
        return await m.reply(f"🔤 Остановлено. Слово было: <b>{esc(g['word'])}</b>")
    if g:
        return await m.reply(hang_board(g))
    ensure_user(cid, m.from_user)
    g = HANG[cid] = {
        "host": m.from_user.id, "word": random.choice(HANG_WORDS).replace("ё", "е"),
        "good": set(), "bad": set(), "wrong": [], "players": {},
    }
    g["task"] = _bg(hang_timeout(cid, g))
    await m.reply(hang_board(g) + "\n\nПишите в чат <b>одну букву</b> или слово целиком. Шесть ошибок — и всё.")


async def hang_text(m: types.Message, g: dict, t: str):
    cid = m.chat.id
    u = m.from_user
    w = g["word"]
    if len(t) == 1 and "а" <= t <= "я":
        if t in g["good"] or t in g["bad"]:
            return
        if t in w:
            g["good"].add(t)
            g["players"][u.id] = (u.full_name, g["players"].get(u.id, (u.full_name, 0))[1] + 1)
            if all(ch in g["good"] for ch in w):
                return await hang_end(cid, g, True, u)
        else:
            g["bad"].add(t)
            g["wrong"].append(t)
    elif len(t) == len(w) and t.isalpha():
        if t == w:
            g["good"].update(w)
            return await hang_end(cid, g, True, u)
        g["wrong"].append(t)
    else:
        return
    if len(g["wrong"]) >= 6:
        return await hang_end(cid, g, False, u)
    await bot.send_message(cid, hang_board(g))


async def hang_end(cid: int, g: dict, win: bool, finisher: types.User):
    g["task"].cancel()
    HANG.pop(cid, None)
    if not win:
        return await bot.send_message(cid, hang_board(g) + f"\n\n💀 Проиграли. Слово: <b>{esc(g['word'])}</b>")
    lines = [f"🎉 Слово <b>{esc(g['word'])}</b> разгадано!"]
    gpay(cid, finisher.id, finisher.full_name, HANG_WIN)
    gstat(finisher.id, "hang", True)
    lines.append(f"🏆 {mention(finisher.id, finisher.full_name)} добил слово: +{HANG_WIN} логсов")
    for uid, (name, n) in g["players"].items():
        if uid != finisher.id:
            gpay(cid, uid, name, HANG_PART)
            gstat(uid, "hang", False)
            lines.append(f"• {mention(uid, name)} (букв: {n}): +{HANG_PART}")
    await bot.send_message(cid, "\n".join(lines))


# ---------- Викторина ----------
QUIZ_BANK = [
    ("Столица Австралии?", ["канберра"]), ("Самая большая планета Солнечной системы?", ["юпитер"]),
    ("Сколько ног у паука?", ["8", "восемь"]), ("Кто автор романа «Война и мир»?", ["толстой", "лев толстой"]),
    ("Химический символ золота?", ["au"]), ("Сколько континентов на Земле?", ["7", "семь"]),
    ("Сколько цветов в радуге?", ["7", "семь"]), ("Столица Японии?", ["токио"]),
    ("Каким газом мы дышим для жизни?", ["кислород"]), ("Кто написал «Гамлета»?", ["шекспир", "уильям шекспир"]),
    ("Самое большое млекопитающее на Земле?", ["синий кит", "кит"]), ("Столица Италии?", ["рим"]),
    ("Сколько игроков одной команды на футбольном поле?", ["11", "одиннадцать"]),
    ("Как называется наша галактика?", ["млечный путь"]), ("Какая планета известна кольцами?", ["сатурн"]),
    ("Кто автор «Мастера и Маргариты»?", ["булгаков", "михаил булгаков"]),
    ("Сколько струн у классической гитары?", ["6", "шесть"]), ("Столица Франции?", ["париж"]),
    ("Самый твёрдый природный минерал?", ["алмаз"]), ("Химическая формула воды?", ["h2o", "н2о"]),
    ("Кто изобрёл телефон?", ["белл", "александр белл", "александр грейам белл"]), ("Столица Канады?", ["оттава"]),
    ("Какая нелетающая птица живёт в Антарктиде?", ["пингвин"]),
    ("Сколько клеток на шахматной доске?", ["64", "шестьдесят четыре"]),
    ("В каком городе находится Колизей?", ["рим"]), ("Какой океан самый большой?", ["тихий", "тихий океан"]),
    ("Кто автор «Преступления и наказания»?", ["достоевский", "федор достоевский"]),
    ("Главный ингредиент гуакамоле?", ["авокадо"]), ("Сколько сторон у шестиугольника?", ["6", "шесть"]),
    ("Самая высокая гора мира?", ["эверест", "джомолунгма"]), ("Столица Германии?", ["берлин"]),
    ("Какой металл жидкий при комнатной температуре?", ["ртуть"]),
    ("Сколько букв в русском алфавите?", ["33", "тридцать три"]),
    ("Кто первым полетел в космос?", ["гагарин", "юрий гагарин"]), ("Столица Испании?", ["мадрид"]),
    ("Кто нарисовал «Мону Лизу»?", ["леонардо да винчи", "да винчи", "леонардо", "винчи"]),
    ("Какой город называют «Северной столицей» России?", ["санкт-петербург", "петербург", "питер", "санкт петербург"]),
    ("Сколько секунд в минуте?", ["60", "шестьдесят"]), ("Самый большой по площади материк?", ["евразия"]),
    ("Кто написал «Евгения Онегина»?", ["пушкин", "александр пушкин"]),
    ("Как называется процесс, которым растения создают кислород?", ["фотосинтез"]),
    ("Сколько лет в веке?", ["100", "сто"]), ("Сколько планет в Солнечной системе?", ["8", "восемь"]),
    ("Столица Турции?", ["анкара"]), ("В какой стране находятся пирамиды Гизы?", ["египет"]),
    ("Кто был первым президентом США?", ["вашингтон", "джордж вашингтон"]),
    ("Какая планета ближе всего к Солнцу?", ["меркурий"]), ("На каком языке говорят в Бразилии?", ["португальский"]),
    ("Сколько зубов у взрослого человека, считая зубы мудрости?", ["32", "тридцать два"]),
    ("Какой орган перекачивает кровь?", ["сердце"]),
    ("Кто автор «Маленького принца»?", ["экзюпери", "антуан де сент-экзюпери", "сент-экзюпери"]),
    ("Столица Египта?", ["каир"]), ("Какое животное изображено на логотипе WWF?", ["панда", "большая панда"]),
    ("Сколько нот в музыкальной гамме?", ["7", "семь"]),
    ("Какой цвет получится при смешении синего и жёлтого?", ["зеленый"]),
    ("Сколько градусов в прямом угле?", ["90", "девяносто"]),
    ("Язык программирования с логотипом в виде змеи?", ["python", "питон"]),
    ("Самое глубокое озеро мира?", ["байкал"]), ("Кто открыл Америку в 1492 году?", ["колумб", "христофор колумб"]),
    ("Как называется детёныш лошади?", ["жеребенок"]), ("Как называется детёныш коровы?", ["теленок"]),
    ("Сколько дней в високосном году?", ["366"]),
    ("Кто написал «Три мушкетёра»?", ["дюма", "александр дюма"]),
    ("Столица Португалии?", ["лиссабон"]), ("В какой стране появилась пицца?", ["италия"]),
]
QUIZ: dict[int, dict] = {}
QUIZ_SEC = 25
QUIZ_PT = 20


async def quiz_loop(cid: int, g: dict):
    try:
        for i, (q, ans) in enumerate(g["qs"], 1):
            g["ans"] = {gnorm(a) for a in ans}
            g["ev"] = asyncio.Event()
            g["shown"] = ans[0]
            await bot.send_message(cid, f"❓ <b>Вопрос {i}/{len(g['qs'])}</b> ({QUIZ_SEC} с)\n{esc(q)}")
            try:
                await asyncio.wait_for(g["ev"].wait(), QUIZ_SEC)
            except asyncio.TimeoutError:
                g["ans"] = None
                await bot.send_message(cid, f"⌛ Время. Ответ: <b>{esc(ans[0])}</b>")
            await asyncio.sleep(2)
        sc = sorted(g["scores"].items(), key=lambda kv: -kv[1][1])
        if not sc:
            await bot.send_message(cid, "❓ Викторина окончена. Никто не ответил, позор.")
            return
        top = sc[0][1][1]
        lines = ["🏁 <b>Викторина окончена!</b>"]
        for k, (uid, (name, pts)) in enumerate(sc, 1):
            gpay(cid, uid, name, pts * QUIZ_PT)
            gstat(uid, "quiz", pts == top)
            lines.append(f"{MEDALS[k - 1] if k <= 3 else str(k) + '.'} {mention(uid, name)}: {pts} очк. (+{pts * QUIZ_PT} логсов)")
        await bot.send_message(cid, "\n".join(lines))
    except asyncio.CancelledError:
        raise
    except Exception as e:
        await bot.send_message(cid, f"🪽 Викторина сломалась: {esc(e)}")
    finally:
        if QUIZ.get(cid) is g:
            QUIZ.pop(cid, None)


@router.message(Command("quiz", "викторина"))
async def cmd_quiz(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    a = ((cmd.args if cmd else "") or "").strip().lower()
    g = QUIZ.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g:
            return await m.reply("❓ Викторины нет.")
        if not await is_admin(cid, m.from_user.id) and m.from_user.id != g["host"]:
            return await m.reply("Только запустивший или админ.")
        g["task"].cancel()
        QUIZ.pop(cid, None)
        return await m.reply("❓ Викторина остановлена.")
    if g:
        return await m.reply("❓ Викторина уже идёт.")
    n = int(a) if a.isdigit() else 5
    n = max(3, min(n, 15))
    ensure_user(cid, m.from_user)
    g = QUIZ[cid] = {"host": m.from_user.id, "qs": random.sample(QUIZ_BANK, n), "scores": {}, "ans": None, "ev": None}
    await m.reply(
        f"❓ <b>Викторина!</b> {n} вопросов, на каждый {QUIZ_SEC} секунд. "
        f"Отвечайте текстом в чат: засчитывается первый верный ответ. Очко = {QUIZ_PT} логсов.\n"
        "«викторина стоп» — прервать."
    )
    g["task"] = _bg(quiz_loop(cid, g))


async def quiz_text(m: types.Message, g: dict, t: str):
    if not g.get("ans") or t not in g["ans"]:
        return
    u = m.from_user
    g["ans"] = None
    _, pts = g["scores"].get(u.id, (u.full_name, 0))
    g["scores"][u.id] = (u.full_name, pts + 1)
    await m.reply(f"✅ {mention(u.id, u.full_name)} отвечает верно: <b>{esc(g['shown'])}</b>. +1 очко ({pts + 1}).")
    g["ev"].set()


# ---------- Перехват обычных сообщений для мини-игр ----------
async def games_text(m: types.Message):
    if not m.from_user or m.from_user.is_bot or not m.text:
        return
    cid = m.chat.id
    t = gnorm(m.text)
    if not t:
        return
    g = CROC.get(cid)
    if g and t.replace("-", " ").split() and gnorm(g["word"]) in t.split(" ") + [t]:
        if m.from_user.id == g["host"]:
            g["task"].cancel()
            CROC.pop(cid, None)
            return await m.reply(f"🐊 Ведущий проболтался! Слово было: <b>{esc(g['word'])}</b>. Игра окончена.")
        g["task"].cancel()
        CROC.pop(cid, None)
        u = m.from_user
        gpay(cid, u.id, u.full_name, CROC_WIN)
        gpay(cid, g["host"], g["hname"], CROC_HOST)
        gstat(u.id, "croc", True)
        gstat(g["host"], "croc", False)
        return await m.reply(
            f"🐊 {mention(u.id, u.full_name)} угадал(а): <b>{esc(g['word'])}</b>! "
            f"+{CROC_WIN} логсов, ведущему +{CROC_HOST}.\nЕщё раз: «крокодил»."
        )
    g = HANG.get(cid)
    if g:
        await hang_text(m, g, t)
    g = QUIZ.get(cid)
    if g:
        await quiz_text(m, g, t)