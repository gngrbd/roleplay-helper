import asyncio
import random
import re
import secrets
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    BANKRUPT_DAYS,
    BOND_MAX,
    CREDIT_DAYS,
    CREDIT_MAX,
    CREDIT_MIN,
    CREDIT_PENALTY,
    CREDIT_RATE,
    CREDIT_START,
    DAY,
    WORK_COOLDOWN_MIN,
)
from core.db import conn, cur
import core.utils as utils
from core.utils import (
    NO_RIGHTS,
    UNKNOWN_AT,
    add_logs,
    bot,
    days_word,
    ensure_user,
    esc,
    fmt_dur,
    fmt_n,
    fmt_ts,
    full_perms,
    get_user,
    mention,
    name_of,
    resolve,
    set_field,
    target_or_self,
)
from handlers.moderation import count_warns
from handlers.relations import BOND_LEVELS, bond_add, bond_bar, bond_label, bond_level

router = Router()

RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}

JOBS = {
    "кофейня": (30, 50, 0), "такси": (35, 60, 0), "кулинария": (35, 60, 0), "образование": (40, 65, 0),
    "фотография": (40, 70, 0), "стриминг": (35, 90, 0.1), "музыка": (40, 80, 0.05), "спорт": (45, 75, 0),
    "дизайн": (50, 85, 0), "журналистика": (50, 85, 0), "программирование": (60, 100, 0), "медицина": (60, 100, 0),
    "право": (65, 110, 0), "наука": (65, 110, 0), "бизнес": (70, 125, 0.1), "хакерство": (80, 140, 0.15),
    "космос": (90, 150, 0.05), "логос-культ": (50, 200, 0.2), "криминал": (100, 200, 0.3), "мафия": (90, 180, 0.25),
}
JOB_LIST = list(JOBS)

WORK_MG: dict[str, dict] = {}
_WORK_TASKS: set[asyncio.Task] = set()
WORK_WIN_X, WORK_LOSE_X, WORK_TIMEOUT_X, WORK_MG_SEC = 1.3, 0.6, 0.3, 45
WORK_WORDS = [
    "кофе", "такси", "сервер", "камера", "музыка", "сцена", "бизнес", "доктор", "мотор",
    "проект", "принтер", "монитор", "клиент", "заказ", "смена", "касса", "график", "ресурс",
]

SHOP = {
    "разбан": {"price": 1_000_000, "kind": "unban", "who": "other", "emoji": "🔓", "desc": "снять бан с другого игрока"},
    "снятие варна": {"price": 10_000, "kind": "unwarn", "who": "any", "emoji": "⚠️", "desc": "снять один варн (себе или другому)"},
    "снятие мута": {"price": 100_000, "kind": "unmute", "who": "any", "emoji": "🔊", "desc": "снять мут (себе или другому)"},
    "шоколадка": {"price": 100, "kind": "gift", "who": "other", "emoji": "🍫", "pts": 5, "desc": "шоколадка"},
    "роза": {"price": 300, "kind": "gift", "who": "other", "emoji": "🌹", "pts": 15, "desc": "роза"},
    "мишка": {"price": 1000, "kind": "gift", "who": "other", "emoji": "🧸", "pts": 45, "desc": "плюшевый мишка"},
    "букет": {"price": 2500, "kind": "gift", "who": "other", "emoji": "💐", "pts": 105, "desc": "большой букет"},
    "ужин": {"price": 6000, "kind": "gift", "who": "other", "emoji": "🕯", "pts": 240, "desc": "ужин при свечах"},
    "путешествие": {"price": 20000, "kind": "gift", "who": "other", "emoji": "✈️", "pts": 700, "desc": "путешествие вдвоём"},
}
SHOP_ALIASES = {
    "варн": "снятие варна", "снять варн": "снятие варна",
    "мут": "снятие мута", "снять мут": "снятие мута",
    "плюшевый мишка": "мишка", "ужин при свечах": "ужин",
    "цветы": "букет", "шоколад": "шоколадка",
}
for _k in SHOP:
    SHOP_ALIASES[_k] = _k


# ---------- Баланс / дейли / переводы ----------
@router.message(Command("balance", "баланс", "логсы"))
async def cmd_balance(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    await m.reply(f"🦇 Баланс: {get_user(m.chat.id, m.from_user.id)[18]} логсов.")


@router.message(Command("daily", "дейли"))
async def cmd_daily(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    cur.execute("SELECT last_daily FROM users WHERE chat_id=%s AND user_id=%s", (m.chat.id, m.from_user.id))
    last = cur.fetchone()[0] or 0
    left = DAY - (time.time() - last)
    if left > 0:
        return await m.reply(f"Уже брал. Жди {fmt_dur(left)}.")
    amt = random.randint(50, 100)
    add_logs(m.chat.id, m.from_user.id, amt)
    set_field(m.chat.id, m.from_user.id, "last_daily", time.time())
    await m.reply(f"🦇 +{amt} логсов. Держи. Мне не жалко.")


@router.message(Command("transfer", "перевод", "передать"))
async def cmd_transfer(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    r = await resolve(m, cmd.args or "")
    if not r:
        return
    tid, tname, rest = r
    if tid == m.from_user.id:
        return await m.reply("Себе — смысла нет.")
    try:
        amt = int((rest or "0").split()[0])
    except ValueError:
        return await m.reply("Сумма — числом.")
    if amt < 1:
        return await m.reply("Сумма больше нуля.")
    ensure_user(m.chat.id, m.from_user)
    if not get_user(m.chat.id, tid):
        return await m.reply(UNKNOWN_AT)
    if get_user(m.chat.id, m.from_user.id)[18] < amt:
        return await m.reply("Недостаточно.")
    fee = amt // 20
    add_logs(m.chat.id, m.from_user.id, -amt)
    add_logs(m.chat.id, tid, amt - fee)
    await m.reply(
        f"🪽 {mention(m.from_user.id, m.from_user.full_name)} перевёл {amt} логсов "
        f"{mention(tid, tname)} (комиссия {fee})."
    )


# ---------- Казино ----------
@router.message(Command("casino", "казино"))
async def cmd_casino(m: types.Message):
    await m.reply(
        "🦇 <b>Казино Логоса:</b>\n"
        "слоты 500 · рулетка 500 красное · монетка 500 орёл · кости 500 7\n"
        "Рулетка: красное/чёрное/чёт/нечет/число 0–36.\nМин. 100, макс. 10000."
    )


def parse_bet(cmd: CommandObject, need_extra: int):
    parts = (cmd.args or "").split()
    if len(parts) < 1 + need_extra or not parts[0].isdigit():
        return None
    return int(parts[0]), parts[1:]


def take_bet(m: types.Message, bet: int):
    ensure_user(m.chat.id, m.from_user)
    if not 100 <= bet <= 10000:
        return "100–10000."
    if get_user(m.chat.id, m.from_user.id)[18] < bet:
        return "Нет денег."
    add_logs(m.chat.id, m.from_user.id, -bet)
    return None


@router.message(Command("slots", "слоты"))
async def cmd_slots(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    p = parse_bet(cmd, 0)
    if not p:
        return await m.reply("Ставка числом: слоты 500")
    bet = p[0]
    err = take_bet(m, bet)
    if err:
        return await m.reply(err)
    syms = ["🍒", "🍋", "🍊", "🔔", "⭐", "7️⃣"]
    r = [random.choice(syms) for _ in range(3)]
    mult = {"🍒": 3, "🍋": 4, "🍊": 5, "🔔": 8, "⭐": 15, "7️⃣": 30}
    win = 0
    if r[0] == r[1] == r[2]:
        win = bet * mult[r[0]]
    elif len(set(r)) == 2:
        win = int(bet * 1.2)
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🦇 {' | '.join(r)}\n{'Выигрыш: ' + str(win) if win else 'Проигрыш. Мне похуй.'}")


@router.message(Command("coin", "монетка"))
async def cmd_coin(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    p = parse_bet(cmd, 1)
    if not p:
        return await m.reply("Сумма и сторона: монетка 500 орёл")
    bet, side = p[0], p[1][0].lower().replace("ё", "е")
    if side not in ("орел", "решка"):
        return await m.reply("Сторона: орёл или решка.")
    err = take_bet(m, bet)
    if err:
        return await m.reply(err)
    res = random.choice(["орел", "решка"])
    win = bet * 2 if res == side else 0
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Монетка: {'орёл' if res == 'орел' else res}. {'Выиграл ' + str(win) if win else 'Проиграл.'}")


@router.message(Command("roulette", "рулетка"))
async def cmd_roulette(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    p = parse_bet(cmd, 1)
    if not p:
        return await m.reply("Сумма и ставка: рулетка 500 красное")
    bet, choice = p[0], p[1][0].lower().replace("ё", "е")
    valid = choice in ("красное", "черное", "чет", "нечет") or (choice.isdigit() and 0 <= int(choice) <= 36)
    if not valid:
        return await m.reply("Ставка: красное/чёрное/чёт/нечет/число 0–36.")
    err = take_bet(m, bet)
    if err:
        return await m.reply(err)
    num = random.randint(0, 36)
    color = "зеро" if num == 0 else ("красное" if num in RED else "чёрное")
    win = 0
    if choice in ("красное", "черное") and choice == color.replace("ё", "е"):
        win = bet * 2
    elif choice == "чет" and num != 0 and num % 2 == 0:
        win = bet * 2
    elif choice == "нечет" and num % 2 == 1:
        win = bet * 2
    elif choice.isdigit() and int(choice) == num:
        win = bet * 36
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Выпало {num} ({color}). {'Выигрыш ' + str(win) if win else 'Проиграл.'}")


@router.message(Command("dice", "кости"))
async def cmd_dice(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    p = parse_bet(cmd, 1)
    if not p or not p[1][0].isdigit():
        return await m.reply("Ставка и сумма очков: кости 500 7")
    bet, guess = p[0], int(p[1][0])
    if not 2 <= guess <= 12:
        return await m.reply("Сумма очков: 2–12.")
    err = take_bet(m, bet)
    if err:
        return await m.reply(err)
    total = random.randint(1, 6) + random.randint(1, 6)
    pay = {7: 5, 6: 6, 8: 6, 5: 8, 9: 8, 4: 11, 10: 11, 3: 16, 11: 16, 2: 32, 12: 32}
    win = bet * pay[total] if total == guess else 0
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Кости: {total}. {'Выигрыш ' + str(win) if win else 'Проиграл.'}")


# ---------- Работа и мини-игры на смене ----------
def job_card(name: str) -> str:
    lo, hi, risk = JOBS[name]
    return f"{name}: {lo}–{hi}" + (f", риск {int(risk * 100)}%" if risk else "")


def _pay_work(cid: int, uid: int, name: str, amt: int):
    ensure_user(cid, types.User(id=uid, is_bot=False, first_name=name))
    add_logs(cid, uid, amt)


def _wk_math():
    a, b = random.randint(6, 19), random.randint(3, 12)
    op = random.choice("+-×")
    ans = a + b if op == "+" else a - b if op == "-" else a * b
    opts = {ans}
    while len(opts) < 4:
        opts.add(ans + random.choice([-10, -5, -3, -2, -1, 1, 2, 3, 5, 10]))
    opts_l = list(opts)
    random.shuffle(opts_l)
    return f"🧮 Посчитай быстро: <b>{a} {op} {b}</b>", [str(o) for o in opts_l], opts_l.index(ans)


def _wk_anagram():
    w = random.choice(WORK_WORDS)
    letters = list(w)
    while "".join(letters) == w:
        random.shuffle(letters)
    opts = [w] + random.sample([x for x in WORK_WORDS if x != w], 3)
    random.shuffle(opts)
    return f"🔤 Расшифруй слово: <b>{''.join(letters).upper()}</b>", opts, opts.index(w)


def _wk_odd():
    base, odd = random.sample(["🍎", "🍋", "🍇", "🍒", "🍉", "🥝", "🍑"], 2)
    pos = random.randrange(5)
    return "👀 Найди лишний:\n" + " ".join(odd if i == pos else base for i in range(5)), ["1", "2", "3", "4", "5"], pos


async def wk_expire(token: str):
    await asyncio.sleep(WORK_MG_SEC)
    g = WORK_MG.pop(token, None)
    if not g:
        return
    pay = int(g["base"] * WORK_TIMEOUT_X)
    _pay_work(g["cid"], g["uid"], g["name"], pay)
    try:
        await g["msg"].edit_text(
            f"💼 <b>Смена: {esc(g['job'])}</b>\n⏱ Не успел. Выплата {pay} логсов (×{WORK_TIMEOUT_X})."
        )
    except Exception:
        pass


async def work_minigame(m: types.Message, job: str, base: int):
    kind = random.choice(["math", "anagram", "odd", "memory"])
    msg = None
    if kind == "memory":
        seq = random.sample(["🍎", "🍋", "🍇", "🍒", "🍉", "🥝", "🍑", "🍓"], 4)
        k = random.randrange(4)
        msg = await m.reply(f"💼 <b>Смена: {esc(job)}</b>\n🧠 Запомни порядок:\n{' '.join(seq)}")
        if msg is None:
            return _pay_work(m.chat.id, m.from_user.id, m.from_user.full_name, base)
        await asyncio.sleep(3)
        opts = seq[:]
        random.shuffle(opts)
        text, ans = f"🧠 Какой эмодзи был на <b>{k + 1}-м</b> месте?", opts.index(seq[k])
    else:
        text, opts, ans = {"math": _wk_math, "anagram": _wk_anagram, "odd": _wk_odd}[kind]()
    token = secrets.token_hex(3)
    kb = InlineKeyboardBuilder()
    for i, o in enumerate(opts):
        kb.button(text=o, callback_data=f"wkm_{token}_{i}")
    kb.adjust(2 if kind in ("math", "anagram", "memory") else 5)
    body = (
        f"💼 <b>Смена: {esc(job)}</b>\n{text}\n"
        f"<i>Ставка: {base} логсов. Верно — ×{WORK_WIN_X}, ошибка — ×{WORK_LOSE_X}. {WORK_MG_SEC} с.</i>"
    )
    if msg is None:
        msg = await m.reply(body, reply_markup=kb.as_markup())
    else:
        await msg.edit_text(body, reply_markup=kb.as_markup())
    if msg is None:
        return _pay_work(m.chat.id, m.from_user.id, m.from_user.full_name, base)
    WORK_MG[token] = {
        "uid": m.from_user.id, "cid": m.chat.id, "name": m.from_user.full_name,
        "job": job, "base": base, "ans": ans, "msg": msg,
    }
    t = asyncio.create_task(wk_expire(token))
    _WORK_TASKS.add(t)
    t.add_done_callback(_WORK_TASKS.discard)


@router.callback_query(F.data.regexp(r"^wkm_[0-9a-f]+_\d+$"))
async def wk_cb(c: types.CallbackQuery):
    _, token, idx = c.data.split("_")
    g = WORK_MG.get(token)
    if not g:
        return await c.answer("Смена уже закрыта.", show_alert=True)
    if c.from_user.id != g["uid"]:
        return await c.answer("Это не твоя смена.", show_alert=True)
    WORK_MG.pop(token, None)
    ok = int(idx) == g["ans"]
    pay = int(g["base"] * (WORK_WIN_X if ok else WORK_LOSE_X))
    _pay_work(g["cid"], g["uid"], g["name"], pay)
    await c.message.edit_text(
        f"💼 <b>Смена: {esc(g['job'])}</b>\n"
        f"{'✅ Отлично! Премия.' if ok else '❌ Ошибка. Часть зарплаты удержана.'}\n"
        f"💰 Заработано: <b>{pay}</b> логсов."
    )
    await c.answer()


@router.message(Command("job", "устроиться", "профессии"))
async def cmd_job(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid, uid = m.chat.id, m.from_user.id
    ensure_user(cid, m.from_user)
    arg = re.sub(
        r"^(?:на\s+работу\s*)?(?:в\s+|на\s+)?", "", ((cmd.args if cmd else "") or "").strip().lower()
    ).strip()
    if arg in JOBS:
        set_field(cid, uid, "job", arg)
        return await m.reply(
            f"💼 Ты устроился: <b>{esc(arg)}</b>.\n"
            f"Зарплата за смену: {JOBS[arg][0]}–{JOBS[arg][1]} логсов. Работать: «работать» (раз в {WORK_COOLDOWN_MIN} мин)."
        )
    kb = InlineKeyboardBuilder()
    for i, j in enumerate(JOB_LIST):
        kb.button(text=j, callback_data=f"jb_{uid}_{i}")
    kb.adjust(2)
    await m.reply(
        "💼 <b>Выбери работу</b> (можно сменить в любой момент):\n" + "\n".join(job_card(j) for j in JOB_LIST),
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.regexp(r"^jb_\d+_\d+$"))
async def job_cb(c: types.CallbackQuery):
    _, uid, idx = c.data.split("_")
    uid, idx = int(uid), int(idx)
    if c.from_user.id != uid:
        return await c.answer("Это не твой выбор.", show_alert=True)
    if idx >= len(JOB_LIST):
        return await c.answer()
    name = JOB_LIST[idx]
    ensure_user(c.message.chat.id, c.from_user)
    set_field(c.message.chat.id, uid, "job", name)
    await c.message.edit_text(
        f"💼 {mention(uid, c.from_user.full_name)} устроился: <b>{esc(name)}</b> "
        f"({JOBS[name][0]}–{JOBS[name][1]} за смену). Работать: «работать»."
    )
    await c.answer()


@router.message(Command("quit_job", "уволиться"))
async def cmd_quit_job(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, "job", "")
    await m.reply("💼 Уволился. Свобода. Нищета. Выбирай.")


@router.message(Command("work", "работать", "работа", "смена"))
async def cmd_work(m: types.Message):
    if m.chat.type == "private":
        return
    cid, uid = m.chat.id, m.from_user.id
    ensure_user(cid, m.from_user)
    cur.execute("SELECT job,last_work FROM users WHERE chat_id=%s AND user_id=%s", (cid, uid))
    job, last = cur.fetchone()
    if job not in JOBS:
        return await m.reply("💼 Ты безработный. Сначала: «устроиться на работу».")
    left = WORK_COOLDOWN_MIN * 60 - (time.time() - (last or 0))
    if left > 0:
        return await m.reply(f"💼 Смена закончилась. Отдохни ещё {fmt_dur(left)}.")
    lo, hi, risk = JOBS[job]
    set_field(cid, uid, "last_work", time.time())
    if risk and random.random() < risk:
        fine = min(get_user(cid, uid)[18], lo // 2)
        add_logs(cid, uid, -fine)
        return await m.reply(f"🦇 Смена в «{esc(job)}» провалилась. Штраф {fine} логсов. Не благодари.")
    earned = random.randint(lo, hi)
    try:
        return await work_minigame(m, job, earned)
    except Exception as e:
        print(f"work_minigame: {e}")
        add_logs(cid, uid, earned)
    await m.reply(f"🦇 Ты поработал в «{esc(job)}». Заработал {earned} логсов. Не благодари.")


@router.message(Command("achieve", "достижения"))
async def cmd_achieve(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    u = get_user(m.chat.id, m.from_user.id)
    ach = []
    if u[7] >= 1:
        ach.append("🪽 Первый пост")
    if u[7] >= 10:
        ach.append("🪽 Десятка")
    if u[7] >= 100:
        ach.append("🪽 Сотка")
    await m.reply("🦇 <b>Достижения:</b>\n" + ("\n".join(ach) or "Пока нихуя."))


# ---------- Магазин ----------
def shop_find(text: str):
    low = (text or "").lower().strip()
    for al in sorted(SHOP_ALIASES, key=len, reverse=True):
        if low == al or low.startswith(al + " "):
            return SHOP_ALIASES[al], (text or "").strip()[len(al) :].strip()
    return None


@router.message(Command("shop", "магазин"))
async def cmd_shop(m: types.Message):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    ensure_user(cid, m.from_user)
    bal = get_user(cid, m.from_user.id)[18]
    lines = [f"🛒 <b>Магазин Логоса</b> · у тебя {fmt_n(bal)} 🦇", "", "<b>Услуги:</b>"]
    lines += [f"{v['emoji']} {k} — {fmt_n(v['price'])} ({v['desc']})" for k, v in SHOP.items() if v["kind"] != "gift"]
    lines += ["", "<b>Плюшки для шкалы отношений</b> (дарятся другому игроку):"]
    lines += [f"{v['emoji']} {k} — {fmt_n(v['price'])} → +{v['pts']} очков" for k, v in SHOP.items() if v["kind"] == "gift"]
    lines += [
        "",
        "Купить: «купить мишка @ник», «купить снятие варна» (себе) или «купить снятие мута @ник», «купить разбан @ник/ID».",
        "Шкала: «отношения @ник». Уровни: " + " → ".join(n for _, n, _ in BOND_LEVELS) + ".",
    ]
    kb = InlineKeyboardBuilder()
    me = utils.BOT_USERNAME or (await bot.get_me()).username
    kb.button(text="🔇 Снять мут/варн себе (в ЛС)", url=f"https://t.me/{me}?start=shop_{cid}")
    await m.reply("\n".join(lines), reply_markup=kb.as_markup())


async def shop_apply(cid: int, buyer: int, tid: int, key: str) -> tuple[bool, str]:
    item = SHOP[key]
    kind, price = item["kind"], item["price"]
    bu = get_user(cid, buyer)
    if not bu:
        return False, "🪽 Тебя нет в базе чата."
    if bu[18] < price:
        return False, f"🪽 Нужно {fmt_n(price)} логсов, у тебя {fmt_n(bu[18])}."
    if item["who"] == "other" and tid == buyer:
        return False, "🪽 Это покупается только для другого игрока."
    if not get_user(cid, tid) and kind != "unban":
        return False, UNKNOWN_AT
    bn, tn = name_of(cid, buyer), name_of(cid, tid)
    if kind == "unwarn":
        if count_warns(cid, tid) == 0:
            return False, f"🪽 У {tn} нет активных варнов. Деньги целы."
        add_logs(cid, buyer, -price)
        cur.execute(
            "UPDATE punishments SET active=0 WHERE id=("
            "SELECT id FROM punishments WHERE chat_id=%s AND user_id=%s AND kind='warn' "
            "AND active=1 AND (until=0 OR until>%s) ORDER BY id DESC LIMIT 1)",
            (cid, tid, time.time()),
        )
        conn.commit()
        return True, f"🛒 {bn} купил(а) снятие варна для {tn} за {fmt_n(price)}. Варнов осталось: {count_warns(cid, tid)}."
    if kind in ("unmute", "unban"):
        try:
            mem = await bot.get_chat_member(cid, tid)
        except Exception:
            return False, "🪽 Не нашёл такого игрока. Деньги целы."
        if kind == "unmute" and (mem.status != "restricted" or getattr(mem, "can_send_messages", True)):
            return False, f"🪽 {tn} не в муте. Деньги целы."
        if kind == "unban" and mem.status != "kicked":
            return False, f"🪽 {tn} не в бане. Деньги целы."
        add_logs(cid, buyer, -price)
        try:
            if kind == "unmute":
                await bot.restrict_chat_member(cid, tid, permissions=full_perms())
            else:
                await bot.unban_chat_member(cid, tid, only_if_banned=True)
        except Exception as e:
            add_logs(cid, buyer, price)
            return False, f"🪽 Не вышло: {esc(e)}{NO_RIGHTS}\nДеньги вернул."
        cur.execute(
            "UPDATE punishments SET active=0 WHERE chat_id=%s AND user_id=%s AND kind=%s",
            (cid, tid, "mute" if kind == "unmute" else "ban"),
        )
        conn.commit()
        return (
            True,
            f"🛒 {bn} купил(а) {key} для {tn} за {fmt_n(price)}. "
            + ("Говори тише." if kind == "unmute" else "С возвращением. Не подведи."),
        )
    add_logs(cid, buyer, -price)
    old, new = bond_add(cid, buyer, tid, item["pts"])
    txt = (
        f"{item['emoji']} {bn} дарит {tn}: {item['desc']} (−{fmt_n(price)}).\n"
        f"{bond_label(new)} {bond_bar(new)} {new}/{BOND_MAX} (+{new - old})"
    )
    if bond_level(new) > bond_level(old):
        txt += f"\n🎉 Новый уровень отношений: {bond_label(new)}!"
    return True, txt


@router.message(Command("buy", "купить"))
async def cmd_buy(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    found = shop_find((cmd.args if cmd else "") or "")
    if not found:
        return await m.reply("🛒 Нет такого товара. «магазин» — список.")
    key, rest = found
    cid = m.chat.id
    ensure_user(cid, m.from_user)
    r = await (resolve(m, rest) if SHOP[key]["who"] == "other" else target_or_self(m, rest))
    if not r:
        return
    tid = r[0]
    if tid == bot.id:
        return await m.reply("Ботам не покупаю.")
    _, text = await shop_apply(cid, m.from_user.id, tid, key)
    await m.reply(text)


async def shop_dm(m: types.Message, cid: int):
    u = get_user(cid, m.from_user.id)
    if not u:
        return await m.answer("🪽 Тебя нет в базе этого чата. Напиши там хоть раз.")
    kb = InlineKeyboardBuilder()
    kb.button(text=f"🔊 Снять мут себе — {fmt_n(SHOP['снятие мута']['price'])}", callback_data=f"sd_mute_{cid}")
    kb.button(text=f"⚠️ Снять варн себе — {fmt_n(SHOP['снятие варна']['price'])}", callback_data=f"sd_warn_{cid}")
    kb.adjust(1)
    await m.answer(
        f"🛒 <b>Магазин (личка)</b>\nБаланс в чате: {fmt_n(u[18])} 🦇\n"
        "Здесь можно купить услуги себе, даже если ты в муте.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.regexp(r"^sd_(mute|warn)_-?\d+$"))
async def shop_dm_cb(c: types.CallbackQuery):
    _, what, cid = c.data.split("_")
    cid = int(cid)
    ok, text = await shop_apply(cid, c.from_user.id, c.from_user.id, "снятие мута" if what == "mute" else "снятие варна")
    await c.message.answer(text)
    if ok:
        try:
            await bot.send_message(cid, text)
        except Exception:
            pass
    await c.answer()


# ---------- Кредиты и банкротство ----------
def credit_score(cid: int, uid: int) -> int:
    cur.execute("SELECT credit_score FROM users WHERE chat_id=%s AND user_id=%s", (cid, uid))
    r = cur.fetchone()
    return r[0] if r and r[0] is not None else CREDIT_START


def set_score(cid: int, uid: int, val: int):
    cur.execute(
        "UPDATE users SET credit_score=%s WHERE chat_id=%s AND user_id=%s",
        (max(CREDIT_MIN, min(CREDIT_MAX, int(val))), cid, uid),
    )
    conn.commit()


def credit_limit(score: int) -> int:
    return 500 + (score - CREDIT_MIN) * 10


def score_label(s: int) -> str:
    return (
        "💀 ужасный" if s < 400
        else "😬 плохой" if s < 500
        else "🙂 нормальный" if s < 650
        else "😎 хороший" if s < 750
        else "👑 отличный"
    )


def active_loan(cid: int, uid: int):
    cur.execute(
        "SELECT id,principal,debt,taken,due,last_penalty FROM loans "
        "WHERE chat_id=%s AND user_id=%s AND status='active'",
        (cid, uid),
    )
    return cur.fetchone()


@router.message(Command("credit", "кредит"))
async def cmd_credit(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid, uid = m.chat.id, m.from_user.id
    ensure_user(cid, m.from_user)
    sub, _, tail = ((cmd.args if cmd else "") or "").strip().lower().partition(" ")
    if sub in ("вернуть", "погасить", "repay"):
        return await credit_repay(m, tail.strip())
    if sub in ("банкротство", "bankrupt"):
        return await cmd_bankruptcy(m)
    now = time.time()
    score = credit_score(cid, uid)
    loan = active_loan(cid, uid)
    cur.execute("SELECT bankrupt_until FROM users WHERE chat_id=%s AND user_id=%s", (cid, uid))
    bk = cur.fetchone()[0] or 0
    if not sub.isdigit():
        txt = (
            f"🏦 <b>Кредит Логоса</b>\nРейтинг: {score} ({score_label(score)}). Лимит: {fmt_n(credit_limit(score))}.\n"
            f"Условия: возврат через {days_word(CREDIT_DAYS)}, процент {int(CREDIT_RATE * 100)}%. "
            f"Просрочка — штраф {int(CREDIT_PENALTY * 100)}% долга за каждые сутки и минус к рейтингу. "
            f"Не вытягиваешь — «банкротство».\n"
            f"Взять: «кредит 2000». Вернуть: «вернуть кредит» или «вернуть кредит 500»."
        )
        if loan:
            txt += f"\n\n<b>Твой долг:</b> {fmt_n(loan[2])} до {fmt_ts(loan[4])}" + (" ⚠️ ПРОСРОЧЕН" if loan[4] < now else "")
        if bk > now:
            txt += f"\n🏴 Ты банкрот до {fmt_ts(bk)} — кредиты закрыты."
        return await m.reply(txt)
    amount = int(sub)
    if bk > now:
        return await m.reply(f"🏴 Ты банкрот до {fmt_ts(bk)}. Кредитов не будет.")
    if loan:
        return await m.reply(f"🏦 Ты уже должен {fmt_n(loan[2])}. Сначала верни.")
    if score < 350:
        return await m.reply(f"🏦 Рейтинг {score}. Кредитная история испорчена — отказ.")
    lim = credit_limit(score)
    if amount < 100:
        return await m.reply("🏦 Минимум 100.")
    if amount > lim:
        return await m.reply(f"🏦 С рейтингом {score} максимум {fmt_n(lim)}.")
    debt = -(-amount * (100 + int(CREDIT_RATE * 100)) // 100)
    due = now + CREDIT_DAYS * DAY
    cur.execute(
        "INSERT INTO loans(chat_id,user_id,principal,debt,taken,due) VALUES(%s,%s,%s,%s,%s,%s)",
        (cid, uid, amount, debt, now, due),
    )
    conn.commit()
    add_logs(cid, uid, amount)
    await m.reply(f"🏦 Выдал {fmt_n(amount)} логсов. Вернуть {fmt_n(debt)} до {fmt_ts(due)}. Просрочишь — штраф и минус к рейтингу.")


async def credit_repay(m: types.Message, tail: str):
    cid, uid = m.chat.id, m.from_user.id
    loan = active_loan(cid, uid)
    if not loan:
        return await m.reply("🏦 Ты ничего не должен. Редкость.")
    lid, _, debt, _, due, _ = loan
    bal = get_user(cid, uid)[18]
    if tail.isdigit():
        pay = int(tail)
    else:
        pay = debt
        if bal < debt:
            return await m.reply(
                f"🏦 Долг {fmt_n(debt)}, у тебя {fmt_n(bal)}. Можно частично: «вернуть кредит {max(1, bal)}»."
            )
    pay = min(pay, debt)
    if pay < 1:
        return await m.reply("🏦 Сумма больше нуля.")
    if bal < pay:
        return await m.reply(f"🏦 Не хватает: нужно {fmt_n(pay)}, у тебя {fmt_n(bal)}.")
    add_logs(cid, uid, -pay)
    if pay >= debt:
        cur.execute("UPDATE loans SET debt=0,status='paid' WHERE id=%s", (lid,))
        conn.commit()
        on_time = time.time() <= due
        set_score(cid, uid, credit_score(cid, uid) + (25 if on_time else 5))
        return await m.reply(
            f"🏦 Кредит погашен. {'Вовремя: рейтинг растёт.' if on_time else 'С опозданием, но рейтинг чуть поправлю.'} "
            f"Рейтинг: {credit_score(cid, uid)}."
        )
    cur.execute("UPDATE loans SET debt=debt-%s WHERE id=%s", (pay, lid))
    conn.commit()
    await m.reply(f"🏦 Принял {fmt_n(pay)}. Остаток долга: {fmt_n(debt - pay)}.")


@router.message(Command("bankruptcy", "банкротство"))
async def cmd_bankruptcy(m: types.Message):
    if m.chat.type == "private":
        return
    cid, uid = m.chat.id, m.from_user.id
    ensure_user(cid, m.from_user)
    loan = active_loan(cid, uid)
    if not loan:
        return await m.reply("🏦 Долгов нет — банкротиться нечем.")
    bal = get_user(cid, uid)[18]
    if loan[4] > time.time() and bal >= loan[2]:
        return await m.reply("🏦 Ты платёжеспособен и не просрочен. Просто верни кредит.")
    kb = InlineKeyboardBuilder()
    kb.button(text="🏴 Объявить банкротство", callback_data=f"bk_y_{uid}")
    kb.button(text="Отмена", callback_data=f"bk_n_{uid}")
    kb.adjust(1)
    await m.reply(
        f"🏴 <b>Банкротство</b>\nДолг {fmt_n(loan[2])} будет списан, но: весь баланс ({fmt_n(bal)}) уйдёт кредиторам, "
        f"рейтинг станет {CREDIT_MIN}, кредиты закроются на {days_word(BANKRUPT_DAYS)}. Уверен?",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.regexp(r"^bk_[yn]_\d+$"))
async def bankrupt_cb(c: types.CallbackQuery):
    _, ans, uid = c.data.split("_")
    uid = int(uid)
    cid = c.message.chat.id
    if c.from_user.id != uid:
        return await c.answer("Это не твоё банкротство.", show_alert=True)
    if ans == "n":
        await c.message.edit_text("🏦 Передумал. Бывает.")
        return await c.answer()
    loan = active_loan(cid, uid)
    if not loan:
        await c.message.edit_text("🏦 Долга уже нет.")
        return await c.answer()
    now = time.time()
    cur.execute("UPDATE loans SET status='bankrupt' WHERE id=%s", (loan[0],))
    cur.execute(
        "UPDATE users SET balance=0,credit_score=%s,bankrupt_until=%s WHERE chat_id=%s AND user_id=%s",
        (CREDIT_MIN, now + BANKRUPT_DAYS * DAY, cid, uid),
    )
    conn.commit()
    await c.message.edit_text(
        f"🏴 {mention(uid, c.from_user.full_name)} объявлен банкротом. Долг списан, баланс обнулён, рейтинг {CREDIT_MIN}. "
        f"Кредиты закрыты до {fmt_ts(now + BANKRUPT_DAYS * DAY)}."
    )
    await c.answer()


async def loans_check():
    """Раз в час проверяет просроченные кредиты и начисляет штраф."""
    now = time.time()
    cur.execute("SELECT id,chat_id,user_id,debt,last_penalty FROM loans WHERE status='active' AND due<%s", (now,))
    for lid, cid, uid, debt, lastp in cur.fetchall():
        if lastp and now - lastp < DAY:
            continue
        pen = max(1, int(debt * CREDIT_PENALTY))
        cur.execute("UPDATE loans SET debt=debt+%s,last_penalty=%s WHERE id=%s", (pen, now, lid))
        conn.commit()
        set_score(cid, uid, credit_score(cid, uid) - (50 if not lastp else 25))
        try:
            await bot.send_message(
                cid,
                f"🏦 {name_of(cid, uid)} просрочил кредит. Штраф {fmt_n(pen)}, долг {fmt_n(debt + pen)}. "
                f"Рейтинг: {credit_score(cid, uid)}. Верни долг («вернуть кредит») или подай на «банкротство».",
            )
        except Exception:
            pass