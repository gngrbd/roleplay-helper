import asyncio
import random

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    BUNKER_DISC_SEC,
    BUNKER_MAX,
    BUNKER_MIN,
    BUNKER_REWARD_LOSE,
    BUNKER_REWARD_WIN,
    BUNKER_VOTE_SEC,
)
from core.db import conn, cur
from core.utils import add_logs, bot, ensure_user, esc, is_admin, mention

router = Router()

BN_CATASTROPHES = [
    "☢️ Ядерная война: на поверхности радиация", "🧟 Вирус: заражённые заполонили города",
    "🌊 Мегацунами смыло побережья", "☄️ Падение астероида: пыль закрыла солнце на годы",
    "🌋 Извержение супервулкана: ядерная зима", "🤖 Восстание машин: техника против людей",
    "🧪 Утечка химического оружия: воздух отравлен", "🥶 Новый ледниковый период: -60° на улице",
    "🔥 Солнечная вспышка: всё сгорело, нет электричества", "👽 Вторжение пришельцев: города под колпаками",
    "🦠 Грибковая эпидемия: заражённые спят и нападают", "🌍 Сдвиг полюсов: землетрясения по всему миру",
    "🌫 Ядовитый туман накрыл континенты", "💥 Взрыв на коллайдере: аномалии повсюду",
    "🐀 Мутировавшие грызуны съели посевы и склады",
]

BN_BUNKERS = [
    "Запас еды на 2 года, есть оранжерея", "Есть мед. блок, но мало еды",
    "Большая мастерская и генератор, воды в обрез", "Библиотека и лаборатория, нет оружия",
    "Тесный, зато с мощной защитой и запасом топлива", "Свой источник воды, но нет медикаментов",
    "Оружейная и тир, еды на полгода", "Огромный, но генератор барахлит",
    "Связь с внешним миром, зато мало места", "Есть спортзал, кухня и бассейн, нет лекарств",
    "Старый военный бункер: прочный, без удобств", "Под землёй ферма грибов, воздух затхлый",
]

BN_TRAITS = [
    ("👔", "Профессия", [
        "Врач", "Инженер", "Повар", "Учитель", "Военный", "Фермер", "Программист", "Психолог", "Электрик", "Юрист",
        "Художник", "Блогер", "Строитель", "Биолог", "Хирург", "Сантехник", "Пилот", "Журналист", "Священник",
        "Полицейский", "Химик", "Бухгалтер", "Слесарь", "Актёр", "Пекарь", "Ветеринар", "Охотник", "Водитель",
        "Физик", "Дизайнер", "Музыкант", "Эколог", "Стоматолог", "Менеджер", "Библиотекарь", "Фитнес-тренер",
        "Спасатель", "Космонавт", "Бармен", "Политик",
    ]),
    ("🩺", "Здоровье", [
        "Абсолютно здоров", "Астма", "Диабет", "Отличная иммунная система", "Слабое сердце", "Хромает",
        "Аллергия на пыль", "Бессонница", "Плохое зрение", "Железное здоровье", "Больная спина",
        "Хронический кашель", "Слабый слух", "Гипертония", "Нервный тик", "Аллергия на еду",
        "Перенёс вирус, иммунитет", "Анемия", "Эпилепсия", "Здоров, но быстро устаёт", "Одна рука",
        "Больные колени", "Депрессия", "Отличная выносливость",
    ]),
    ("🎂", "Пол и возраст", None),
    ("🎯", "Хобби", [
        "Шахматы", "Рыбалка", "Садоводство", "Гитара", "Выживание в лесу", "Боевые искусства", "Кулинария",
        "Радиолюбитель", "Стендап", "Шитьё", "Скалолазание", "Фокусы", "Стрельба", "Йога", "Столярка", "Покер",
        "Рисование", "Пение", "Охота", "Бег", "Чтение", "Туризм", "Карты и гадание", "Вязание", "Пчеловодство",
        "Дроны", "Настолки", "Танцы", "Игры на приставке", "Коллекционирует монеты",
    ]),
    ("🎒", "Багаж", [
        "Аптечка", "Набор инструментов", "Семена растений", "Рация", "Ружьё", "Запас консервов", "Книга рецептов",
        "Гитара", "Фильтр для воды", "Нож и компас", "Генератор", "Спальный мешок", "Бинокль", "Игральные карты",
        "Солнечная батарея", "Радиоприёмник", "Канистра бензина", "Топор", "Набор лекарств",
        "Ноутбук с оффлайн-знаниями", "Курица в клетке", "Верёвка и карабины", "Спички и огниво", "Противогаз",
        "Мешок муки", "Набор для рыбалки", "Библия", "Книга по медицине", "Переводчик-разговорник", "Аккумулятор",
    ]),
    ("😱", "Фобия", [
        "Пауки", "Высота", "Темнота", "Замкнутость", "Вода", "Крысы", "Кровь", "Огонь", "Толпа", "Одиночество",
        "Змеи", "Грозы", "Микробы", "Шприцы", "Нет фобий", "Собаки", "Тишина", "Открытое поле",
    ]),
    ("📌", "Факт", [
        "Боится темноты", "Бывший заключённый", "Умеет договариваться", "Скрывает болезнь", "Лидер по натуре",
        "Паникёр", "Знает азбуку Морзе", "Ворует по мелочи", "Любит командовать", "Тайный агент", "Умеет шить раны",
        "Храпит", "Верит в приметы", "Был в секте", "Знает три языка", "Бывший чемпион по боксу", "Слишком много ест",
        "Говорит во сне", "Ненавидит животных", "Спокоен в панике", "Должен всем денег", "Знает расположение запасов",
        "Врёт без причины", "Лунатик", "Первая помощь на отлично", "Склонен к насилию", "Добрый, делится всем",
        "Боится замкнутых пространств",
    ]),
]


def _bn_more(i: int, items: list[str]):
    mx = max(len(x) for x in BN_TRAITS[i][2])
    BN_TRAITS[i][2].extend(x for x in items if len(x) <= mx and x not in BN_TRAITS[i][2])


_bn_more(0, [
    "Водитель трамвая", "Кузнец", "Пасечник", "Лесник", "Архитектор", "Пекарь", "Тренер", "Радист", "Сварщик",
    "Медсестра", "Следователь", "Математик", "Монтажник", "Логист", "Фотограф", "Гид", "Оператор", "Механик",
    "Швея", "Переводчик", "Банкир", "Диджей", "Геолог", "Агроном", "Кинолог", "Парикмахер", "Шахтёр", "Моряк",
    "Астроном", "Инспектор",
])
_bn_more(1, [
    "Здоров как бык", "Плохой слух", "Слабая память", "Лишний вес", "Худой, истощён", "Мигрени", "Язва желудка",
    "Тремор рук", "Бронхит", "Больной зуб", "Куриная слепота", "Идеальный слух", "Крепкий сон",
    "Аллергия на шерсть", "Дальтонизм", "Больная шея", "Сильная иммунность", "Сильный стресс", "Заикание",
    "Больные лёгкие",
])
_bn_more(3, [
    "Паркур", "Татуировки", "Каллиграфия", "Йо-йо", "Танго", "Бокс", "Ныряние", "Коллекции марок", "Шашки",
    "Квесты", "Лепка", "Альпинизм", "Волонтёрство", "Блогинг", "Стрельба из лука", "Верховая езда", "Мотоциклы",
    "Астрономия", "Садовые гномы", "Походы", "Выпечка", "Йога", "Фехтование", "Игра на скрипке",
])
_bn_more(4, [
    "Рюкзак с едой", "Пила", "Два фонарика", "Походная печка", "Планшет с книгами", "Батарейки", "Тёплые одеяла",
    "Мыло и шампунь", "Мини-огород", "Дрель", "Ящик с гвоздями", "Картофель", "Таблетки йода", "Карта местности",
    "Бутылки с водой", "Ящик с консервами", "Зеркало", "Свечи", "Шахматы", "Рация и антенна", "Аптечка и бинты",
    "Консервный нож",
])
_bn_more(6, [
    "Хранит секрет", "Помнит всё", "Изобретатель", "Дружит со всеми", "Мастер на все руки", "Бывший военный",
    "Страшно ленив", "Тайно записывает всех", "Спорит со всеми", "Играет на нервах", "Бесстрашен",
    "Обещает и не делает", "Знает, где вода", "Умеет лечить травами", "Любимец группы", "Прирождённый повар",
    "Лжёт ради добра", "Скупой", "Знаменитость",
])
_bn_more(5, [
    "Клоуны", "Лифты", "Пустота", "Глубина", "Пожар", "Мосты", "Насекомые", "Тишина ночью", "Врачи", "Зеркала",
    "Куклы", "Туман", "Скрип", "Мыши", "Самолёты",
])

BUNKER_STATE: dict[int, dict] = {}
_BUNKER_TASKS: set[asyncio.Task] = set()


def bn_get(cid: int):
    return BUNKER_STATE.get(cid)


def bn_player(g: dict, uid: int):
    return next((p for p in g["players"] if p["user_id"] == uid), None)


def bn_alive(g: dict) -> list[dict]:
    return [p for p in g["players"] if p["alive"]]


def bn_save_stats(uid: int, win: bool):
    cur.execute("INSERT INTO bunker_stats(user_id) VALUES(%s) ON CONFLICT DO NOTHING", (uid,))
    cur.execute("UPDATE bunker_stats SET games=games+1, wins=wins+%s WHERE user_id=%s", (1 if win else 0, uid))
    conn.commit()


def bn_lobby_text(g: dict) -> str:
    names = "\n".join(f"• {mention(p['user_id'], p['username'])}" for p in g["players"]) or "—"
    return f"🏚 <b>Лобби бункера</b>\nИгроков: {len(g['players'])}/{BUNKER_MAX} (мин. {BUNKER_MIN})\n\n{names}"


def bn_kb_lobby():
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Войти", callback_data="bn_join")
    kb.button(text="🚪 Выйти", callback_data="bn_leave")
    kb.button(text="▶️ Старт", callback_data="bn_start")
    kb.adjust(2, 1)
    return kb.as_markup()


def bn_kb_card():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎴 Моя карта", callback_data="bn_card")
    return kb.as_markup()


def bn_cleanup(g: dict):
    if BUNKER_STATE.get(g["chat_id"]) is g:
        BUNKER_STATE.pop(g["chat_id"], None)


def bn_cards_text(g: dict, upto: int) -> str:
    out = []
    for p in bn_alive(g):
        shown = " · ".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(min(upto, len(BN_TRAITS))))
        out.append(f"• {mention(p['user_id'], p['username'])}\n   {shown or '—'}")
    return "\n".join(out)


async def bn_start_game(chat_id: int):
    g = bn_get(chat_id)
    if not g or g["phase"] != "lobby":
        return
    n = len(g["players"])
    g["phase"] = "play"
    g["places"] = max(1, n // 2)
    for p in g["players"]:
        p["alive"] = True
        p["traits"] = [
            random.choice(t[2]) if t[2] else f"{random.choice(['М', 'Ж'])}, {random.randint(18, 70)}"
            for t in BN_TRAITS
        ]
    cat, bun = random.choice(BN_CATASTROPHES), random.choice(BN_BUNKERS)
    g["info"] = (cat, bun)
    await bot.send_message(
        chat_id,
        f"🏚 <b>Бункер. Игра началась!</b>\n\n{cat}\n🏠 Бункер: {bun}\n🪑 Мест: <b>{g['places']}</b> из {n} игроков.\n\n"
        f"Каждый раунд открывается одна характеристика у всех, потом обсуждение ({BUNKER_DISC_SEC} с) и голосование ({BUNKER_VOTE_SEC} с): кого выгнать.\n"
        f"Свою карту смотри кнопкой ниже.",
        reply_markup=bn_kb_card(),
    )
    t = asyncio.create_task(bn_loop(g))
    g["task"] = t
    _BUNKER_TASKS.add(t)
    t.add_done_callback(_BUNKER_TASKS.discard)


async def bn_loop(g: dict):
    cid = g["chat_id"]
    try:
        rnd = 0
        while len(bn_alive(g)) > g["places"]:
            rnd += 1
            upto = min(rnd, len(BN_TRAITS))
            alive = bn_alive(g)
            trait = BN_TRAITS[upto - 1]
            await bot.send_message(
                cid,
                f"🔎 <b>Раунд {rnd}</b>. Открыто: {trait[0]} <b>{trait[1]}</b>\n"
                f"В бункер попадут {g['places']} из {len(alive)}.\n\n"
                f"{bn_cards_text(g, upto)}\n\n💬 Обсуждение {BUNKER_DISC_SEC} с.",
                reply_markup=bn_kb_card(),
            )
            await asyncio.sleep(BUNKER_DISC_SEC)
            g["votes"] = {}
            g["ev"] = asyncio.Event()
            kb = InlineKeyboardBuilder()
            for p in alive:
                kb.button(text=p["username"][:30], callback_data=f"bn_v_{p['user_id']}")
            kb.adjust(2)
            await bot.send_message(
                cid, f"🗳 <b>Голосование.</b> Кого выгнать из бункера? ({BUNKER_VOTE_SEC} с)", reply_markup=kb.as_markup()
            )
            try:
                await asyncio.wait_for(g["ev"].wait(), BUNKER_VOTE_SEC)
            except asyncio.TimeoutError:
                pass
            tally: dict[int, int] = {}
            for t in g["votes"].values():
                tally[t] = tally.get(t, 0) + 1
            if tally:
                top = max(tally.values())
                out_id = random.choice([u for u, c in tally.items() if c == top])
                how = f"{top} голос(ов)"
            else:
                out_id = random.choice(alive)["user_id"]
                how = "никто не проголосовал, решил жребий"
            out_p = bn_player(g, out_id)
            out_p["alive"] = False
            await bot.send_message(
                cid,
                f"🚪 Из бункера изгнан {mention(out_p['user_id'], out_p['username'])} ({how}).\nКарта: "
                + " · ".join(f"{BN_TRAITS[i][0]} {out_p['traits'][i]}" for i in range(len(BN_TRAITS))),
            )
        win = bn_alive(g)
        g["phase"] = "finished"
        text = "🏆 <b>Бункер закрыт!</b>\nВыжили:\n" + "\n".join(
            f"• {mention(p['user_id'], p['username'])}\n   "
            + " · ".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(len(BN_TRAITS)))
            for p in win
        )
        for p in g["players"]:
            w = p["alive"]
            bn_save_stats(p["user_id"], w)
            ensure_user(cid, types.User(id=p["user_id"], is_bot=False, first_name=p["username"]))
            add_logs(cid, p["user_id"], BUNKER_REWARD_WIN if w else BUNKER_REWARD_LOSE)
        text += f"\n\n💰 Выжившим +{BUNKER_REWARD_WIN} логсов, остальным +{BUNKER_REWARD_LOSE}."
        await bot.send_message(cid, text)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        await bot.send_message(cid, f"🪽 Бункер сломался: {esc(e)}")
    finally:
        bn_cleanup(g)


@router.message(Command("bunker", "бункер"))
async def cmd_bunker(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return await m.reply("Бункер только в групповых чатах.")
    args = ((cmd.args if cmd else "") or "").strip().lower()
    g = bn_get(m.chat.id)
    u = m.from_user
    if args in ("создать", "create", "new"):
        if g:
            return await m.reply("🏚 Игра уже есть. «бункер отмена» — сбросить.")
        g = BUNKER_STATE[m.chat.id] = {
            "chat_id": m.chat.id, "host_id": u.id, "phase": "lobby", "players": [],
            "votes": {}, "ev": None, "task": None,
        }
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
        return await m.reply(bn_lobby_text(g) + "\n\nЖмите кнопки или «бункер войти».", reply_markup=bn_kb_lobby())
    if args in ("войти", "join"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет. «бункер создать»")
        if bn_player(g, u.id):
            return await m.reply("Ты уже в игре.")
        if len(g["players"]) >= BUNKER_MAX:
            return await m.reply("Полно.")
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
        return await m.reply(bn_lobby_text(g), reply_markup=bn_kb_lobby())
    if args in ("выйти", "leave"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет.")
        g["players"] = [p for p in g["players"] if p["user_id"] != u.id]
        return await m.reply("Ты вышел из лобби.")
    if args in ("старт", "start", "начать"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет.")
        if u.id != g["host_id"]:
            return await m.reply("Только создатель.")
        if len(g["players"]) < BUNKER_MIN:
            return await m.reply(f"Нужно минимум {BUNKER_MIN}.")
        return await bn_start_game(m.chat.id)
    if args in ("отмена", "cancel", "стоп"):
        if not g:
            return await m.reply("Игры нет.")
        if u.id != g["host_id"] and not await is_admin(m.chat.id, u.id):
            return await m.reply("Только создатель или админ.")
        if g.get("task"):
            g["task"].cancel()
        bn_cleanup(g)
        return await m.reply("🏚 Игра отменена.")
    if args in ("статы", "stats"):
        cur.execute("SELECT games,wins FROM bunker_stats WHERE user_id=%s", (u.id,))
        r = cur.fetchone() or (0, 0)
        return await m.reply(f"🏚 Бункер: игр — <b>{r[0]}</b>, побед — <b>{r[1]}</b>")
    if g:
        return await m.reply(f"🏚 <b>Бункер</b> — фаза: {g['phase']}\nИгроков: {len(g['players'])}")
    await m.reply(
        f"🏚 <b>Бункер</b> ({BUNKER_MIN}–{BUNKER_MAX} игроков)\n"
        "Катастрофа, мест в бункере вдвое меньше, чем людей. Раунд за раундом открываются карты, и вы голосуете, кого выгнать.\n\n"
        "«бункер создать» · войти · выйти · старт · отмена · статы"
    )


@router.callback_query(F.data.startswith("bn_"))
async def bn_cb(c: types.CallbackQuery):
    g = bn_get(c.message.chat.id)
    u = c.from_user
    d = c.data
    if not g:
        return await c.answer("Игра уже закончилась.", show_alert=True)
    if d == "bn_card":
        p = bn_player(g, u.id)
        if not p or not p["traits"]:
            return await c.answer("Ты не в игре.", show_alert=True)
        return await c.answer(
            "\n".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(len(BN_TRAITS)))[:200]
            + ("" if p["alive"] else "\n(изгнан)"),
            show_alert=True,
        )
    if d.startswith("bn_v_"):
        if g["phase"] != "play" or not g.get("ev"):
            return await c.answer("Сейчас не голосование.", show_alert=True)
        p = bn_player(g, u.id)
        if not p or not p["alive"]:
            return await c.answer("Голосуют только игроки в бункере.", show_alert=True)
        t = int(d[5:])
        tp = bn_player(g, t)
        if not tp or not tp["alive"]:
            return await c.answer("Он уже изгнан.", show_alert=True)
        if t == u.id:
            return await c.answer("За себя нельзя.", show_alert=True)
        g["votes"][u.id] = t
        if len(g["votes"]) >= len(bn_alive(g)):
            g["ev"].set()
        return await c.answer("Голос принят.")
    if g["phase"] != "lobby":
        return await c.answer("Игра уже идёт.", show_alert=True)
    if d == "bn_join":
        if bn_player(g, u.id):
            return await c.answer("Ты уже в игре.", show_alert=True)
        if len(g["players"]) >= BUNKER_MAX:
            return await c.answer("Полно.", show_alert=True)
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
    elif d == "bn_leave":
        g["players"] = [p for p in g["players"] if p["user_id"] != u.id]
    elif d == "bn_start":
        if u.id != g["host_id"]:
            return await c.answer("Только создатель.", show_alert=True)
        if len(g["players"]) < BUNKER_MIN:
            return await c.answer(f"Нужно минимум {BUNKER_MIN}.", show_alert=True)
        await c.answer()
        return await bn_start_game(c.message.chat.id)
    try:
        await c.message.edit_text(bn_lobby_text(g), reply_markup=bn_kb_lobby())
    except Exception:
        pass
    await c.answer()