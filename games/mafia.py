import asyncio
import random
from collections import Counter

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    MAFIA_DAY_SEC,
    MAFIA_MAX,
    MAFIA_MIN,
    MAFIA_NIGHT_SEC,
    MAFIA_REWARD_LOSE,
    MAFIA_REWARD_WIN,
    MAFIA_VOTE_SEC,
)
from core.db import conn, cur
from core.utils import add_logs, bot, ensure_user, esc, is_admin, mention

router = Router()


class MTeam:
    CITY = "city"
    MAFIA = "mafia"
    NEUTRAL = "neutral"


TEAM_NAMES = {"city": "Мирные", "mafia": "Мафия", "neutral": "Нейтрал"}
WIN_NAMES = {"city": "Мирные жители", "mafia": "Мафия", "maniac": "Маньяк", "jester": "Шут", "draw": "Ничья"}

MAFIA_ROLES = {
    "citizen": ("👤 Мирный житель", MTeam.CITY, "Спит ночью. Днём голосует.", False),
    "mafia": ("🔪 Мафия", MTeam.MAFIA, "Убивает ночью вместе с командой.", True),
    "don": ("🎩 Дон мафии", MTeam.MAFIA, "Глава мафии. Его выбор решает при ничьей.", True),
    "sheriff": ("🕵️ Шериф", MTeam.CITY, "Проверяет игрока ночью (узнаёт его команду).", True),
    "doctor": ("💉 Доктор", MTeam.CITY, "Лечит одного игрока ночью. Себя — один раз за игру.", True),
    "lover": ("💘 Любовница", MTeam.CITY, "Блокирует ночное действие игрока.", True),
    "maniac": ("🔨 Маньяк", MTeam.NEUTRAL, "Одиночка. Убивает ночью. Побеждает, если остался один.", True),
    "detective": ("🔎 Детектив", MTeam.CITY, "Проверяет игрока ночью (узнаёт его команду).", True),
    "bodyguard": ("🛡️ Телохранитель", MTeam.CITY, "Защищает игрока ночью. Если того атакуют — погибает сам.", True),
    "witch": ("🧙 Ведьма", MTeam.CITY, "1 раз за игру лечит и 1 раз травит (яд лечением не снять).", True),
    "jester": ("🃏 Шут", MTeam.NEUTRAL, "Побеждает, если его казнят днём.", False),
    "journalist": ("📰 Журналист", MTeam.CITY, "Проверяет игрока ночью (узнаёт его команду).", True),
}

NIGHT_ACTIONS = {
    "kill": {"mafia", "don", "maniac"},
    "check": {"sheriff", "journalist", "detective"},
    "heal": {"doctor", "witch"},
    "poison": {"witch"},
    "block": {"lover"},
    "guard": {"bodyguard"},
}

MAFIA_STATE: dict[int, dict] = {}
MAFIA_USER_GAME: dict[int, int] = {}
MAFIA_TASKS: set[asyncio.Task] = set()


def mafia_deck(n: int) -> list[str]:
    mafia_cnt = max(1, n // 3)
    deck = ["don"] + ["mafia"] * (mafia_cnt - 1)
    if n >= 7:
        deck.append("jester")
    if n >= 9:
        deck.append("maniac")
    for r in ("sheriff", "doctor", "lover", "bodyguard", "witch", "detective", "journalist"):
        if len(deck) >= n:
            break
        deck.append(r)
    while len(deck) < n:
        deck.append("citizen")
    return deck[:n]


def mafia_get(chat_id: int):
    return MAFIA_STATE.get(chat_id)


def mf_player(g: dict, uid: int):
    return next((p for p in g["players"] if p["user_id"] == uid), None)


def mafia_alive(g: dict) -> list[dict]:
    return [p for p in g["players"] if p["alive"]]


def mf_team(p: dict) -> str:
    return MAFIA_ROLES[p["role"]][1]


def mf_nm(g: dict, uid: int) -> str:
    p = mf_player(g, uid)
    return esc(p["username"]) if p else "?"


def mafia_kb_lobby():
    kb = InlineKeyboardBuilder()
    kb.button(text="🟢 Войти", callback_data="mf:join")
    kb.button(text="🔴 Выйти", callback_data="mf:leave")
    kb.button(text="▶️ Старт", callback_data="mf:start")
    kb.adjust(2, 1)
    return kb.as_markup()


def mafia_kb_target(action: str, players: list[dict], skip: bool = True):
    kb = InlineKeyboardBuilder()
    for p in players:
        kb.button(text=p["username"][:30], callback_data=f"mf:{action}:{p['user_id']}")
    if skip:
        kb.button(text="⏭ Пропустить", callback_data=f"mf:{action}:skip")
    kb.adjust(1)
    return kb.as_markup()


def mafia_kb_vote(players: list[dict]):
    kb = InlineKeyboardBuilder()
    for p in players:
        kb.button(text=p["username"][:30], callback_data=f"mf:vote:{p['user_id']}")
    kb.button(text="⏭ Воздержаться", callback_data="mf:vote:skip")
    kb.adjust(1)
    return kb.as_markup()


async def mafia_pm(uid: int, text: str, kb=None) -> bool:
    try:
        await bot.send_message(uid, text, reply_markup=kb)
        return True
    except Exception:
        return False


def mafia_save_stats(uid: int, win: bool):
    cur.execute("INSERT INTO mafia_stats(user_id) VALUES(%s) ON CONFLICT DO NOTHING", (uid,))
    cur.execute("UPDATE mafia_stats SET games=games+1, wins=wins+%s WHERE user_id=%s", (1 if win else 0, uid))
    conn.commit()


def mf_lobby_text(g: dict) -> str:
    names = "\n".join(f"• {esc(p['username'])}" for p in g["players"]) or "—"
    return f"🎭 <b>Лобби мафии</b>\nИгроков: {len(g['players'])}/{MAFIA_MAX} (мин. {MAFIA_MIN})\n\n{names}"


def mf_join(g: dict, user: types.User):
    other = MAFIA_USER_GAME.get(user.id)
    if other is not None and other != g["chat_id"] and mafia_get(other):
        return "Ты уже в игре в другом чате."
    if mf_player(g, user.id):
        return "Ты уже в игре."
    if len(g["players"]) >= MAFIA_MAX:
        return "Полно."
    g["players"].append({"user_id": user.id, "username": user.full_name, "role": "", "alive": True})
    MAFIA_USER_GAME[user.id] = g["chat_id"]
    return None


def mf_leave(g: dict, uid: int):
    g["players"] = [p for p in g["players"] if p["user_id"] != uid]
    if MAFIA_USER_GAME.get(uid) == g["chat_id"]:
        MAFIA_USER_GAME.pop(uid, None)


def mf_cleanup(g: dict):
    for p in g["players"]:
        if MAFIA_USER_GAME.get(p["user_id"]) == g["chat_id"]:
            MAFIA_USER_GAME.pop(p["user_id"], None)
    if MAFIA_STATE.get(g["chat_id"]) is g:
        MAFIA_STATE.pop(g["chat_id"], None)


@router.message(Command("mafia_stats", "мафия_статы"))
async def mf_stats(m: types.Message):
    cur.execute("SELECT games,wins FROM mafia_stats WHERE user_id=%s", (m.from_user.id,))
    r = cur.fetchone() or (0, 0)
    await m.reply(f"🎭 Мафия: игр — <b>{r[0]}</b>, побед — <b>{r[1]}</b>")


@router.message(Command("mafia_roles", "мафия_роли"))
async def mf_roles(m: types.Message):
    lines = ["🎭 <b>Роли мафии:</b>\n"] + [
        f"{n} — <i>{d}</i> [{TEAM_NAMES[t]}]" for n, t, d, _ in MAFIA_ROLES.values()
    ]
    await m.reply("\n".join(lines))


@router.message(Command("mafia", "мафия"))
async def mf_main(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return await m.reply("Мафия только в групповых чатах.")
    args = (cmd.args or "").strip().lower()
    g = mafia_get(m.chat.id)
    if args in ("создать", "create", "new"):
        if g:
            return await m.reply("🎭 Игра уже есть. «мафия отмена» — чтобы сбросить.")
        g = MAFIA_STATE[m.chat.id] = {
            "chat_id": m.chat.id, "host_id": m.from_user.id, "phase": "lobby", "day": 0,
            "players": [], "night_actions": {}, "votes": {}, "flags": {}, "ev": None, "task": None,
        }
        err = mf_join(g, m.from_user)
        if err:
            MAFIA_STATE.pop(m.chat.id, None)
            return await m.reply(err)
        return await m.reply(
            mf_lobby_text(g)
            + "\n\nЖмите кнопки или «мафия войти».\n"
            "<i>Каждому игроку нужно один раз нажать Start у бота в ЛС — иначе роли не придут.</i>",
            reply_markup=mafia_kb_lobby(),
        )
    if args in ("войти", "join"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет. «мафия создать»")
        err = mf_join(g, m.from_user)
        return await m.reply(
            err or f"✅ {mention(m.from_user.id, m.from_user.full_name)} в игре. ({len(g['players'])}/{MAFIA_MAX})",
            reply_markup=None if err else mafia_kb_lobby(),
        )
    if args in ("выйти", "leave"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет.")
        mf_leave(g, m.from_user.id)
        return await m.reply("Ты вышел из лобби.")
    if args in ("старт", "start", "начать"):
        if not g or g["phase"] != "lobby":
            return await m.reply("Лобби нет.")
        if m.from_user.id != g["host_id"]:
            return await m.reply("Только создатель.")
        if len(g["players"]) < MAFIA_MIN:
            return await m.reply(f"Нужно минимум {MAFIA_MIN}.")
        return await mf_start_game(m.chat.id)
    if args in ("отмена", "cancel", "стоп"):
        if not g:
            return await m.reply("Игры нет.")
        if m.from_user.id != g["host_id"] and not await is_admin(m.chat.id, m.from_user.id):
            return await m.reply("Только создатель или админ.")
        if g.get("task"):
            g["task"].cancel()
        mf_cleanup(g)
        return await m.reply("🎭 Игра отменена.")
    if args in ("статы", "stats"):
        return await mf_stats(m)
    if args in ("роли", "roles"):
        return await mf_roles(m)
    if g:
        return await m.reply(
            f"🎭 <b>Мафия</b> — фаза: {g['phase']}, день {g['day']}\nИгроков: {len(g['players'])}\n"
            + ", ".join(esc(p["username"]) for p in g["players"])
        )
    await m.reply(
        "🎭 <b>Мафия</b>\n\nмафия создать · войти · выйти · старт · отмена · роли · статы\n"
        f"Игроков: {MAFIA_MIN}–{MAFIA_MAX}. Роли приходят в ЛС — нажми Start у бота."
    )


@router.callback_query(F.data.in_({"mf:join", "mf:leave", "mf:start"}))
async def mf_lobby_cb(c: types.CallbackQuery):
    g = mafia_get(c.message.chat.id)
    if not g or g["phase"] != "lobby":
        return await c.answer("Лобби нет.")
    action = c.data.split(":", 1)[1]
    if action == "join":
        err = mf_join(g, c.from_user)
        if err:
            return await c.answer(err, show_alert=True)
        await c.answer("В игре!")
    elif action == "leave":
        mf_leave(g, c.from_user.id)
        await c.answer("Вышел.")
    else:
        if c.from_user.id != g["host_id"]:
            return await c.answer("Только создатель.", show_alert=True)
        if len(g["players"]) < MAFIA_MIN:
            return await c.answer(f"Нужно минимум {MAFIA_MIN}.", show_alert=True)
        await c.answer("Старт!")
        if await mf_start_game(c.message.chat.id):
            try:
                await c.message.edit_text("🎬 Игра началась! Роли — в ЛС.")
            except Exception:
                pass
        return
    try:
        await c.message.edit_text(mf_lobby_text(g), reply_markup=mafia_kb_lobby())
    except Exception:
        pass


async def mf_start_game(chat_id: int) -> bool:
    g = mafia_get(chat_id)
    if not g or g["phase"] != "lobby":
        return False
    g["phase"] = "starting"
    bad = []
    for p in g["players"]:
        try:
            await bot.send_chat_action(p["user_id"], "typing")
        except Exception:
            bad.append(p)
    if bad:
        g["phase"] = "lobby"
        me = await bot.get_me()
        await bot.send_message(
            chat_id,
            "🎭 Не могу написать в ЛС: "
            + ", ".join(esc(p["username"]) for p in bad)
            + f"\nОткройте @{me.username}, нажмите Start и жмите «Старт» снова.",
        )
        return False
    deck = mafia_deck(len(g["players"]))
    random.shuffle(deck)
    for p, role in zip(g["players"], deck):
        p["role"] = role
    g["day"] = 0
    g["flags"] = {}
    await bot.send_message(chat_id, f"🎬 Игра началась! Игроков: {len(g['players'])}. Роли — в ЛС.")
    for p in g["players"]:
        name, team, desc, _ = MAFIA_ROLES[p["role"]]
        text = f"🎭 Твоя роль: <b>{name}</b>\nКоманда: <b>{TEAM_NAMES[team]}</b>\n\n{desc}"
        if p["role"] in ("mafia", "don"):
            mates = [
                esc(q["username"]) + f" ({MAFIA_ROLES[q['role']][0]})"
                for q in g["players"]
                if q["role"] in ("mafia", "don") and q["user_id"] != p["user_id"]
            ]
            text += f"\n\n🤝 Напарники: {', '.join(mates) or '—'}"
        await mafia_pm(p["user_id"], text)
    t = asyncio.create_task(mf_loop(g))
    g["task"] = t
    MAFIA_TASKS.add(t)
    t.add_done_callback(MAFIA_TASKS.discard)
    return True


async def mf_wait(g: dict, sec: int):
    try:
        await asyncio.wait_for(g["ev"].wait(), sec)
    except asyncio.TimeoutError:
        pass


async def mf_loop(g: dict):
    cid = g["chat_id"]
    try:
        while True:
            g["day"] += 1
            g["phase"] = "night"
            g["night_actions"] = {}
            g["ev"] = asyncio.Event()
            await bot.send_message(cid, f"🌙 <b>Ночь {g['day']}</b>\nГород засыпает... ({MAFIA_NIGHT_SEC} сек)")
            await mf_send_prompts(g)
            mf_night_ready(g)
            await mf_wait(g, MAFIA_NIGHT_SEC)
            report = mf_resolve_night(g)
            lines = [f"☀️ <b>Утро {g['day']}</b>"]
            for uid in report["killed"]:
                p = mf_player(g, uid)
                lines.append(f"💀 Убит: {esc(p['username'])} — {MAFIA_ROLES[p['role']][0]}")
            if not report["killed"]:
                lines.append("💤 Никто не погиб.")
            if report["saved"]:
                lines.append("💉 Кого-то спасли.")
            await bot.send_message(cid, "\n".join(lines))
            for uid, (tgt, team) in report["checks"].items():
                await mafia_pm(uid, f"🔎 {mf_nm(g, tgt)}: <b>{TEAM_NAMES[team]}</b>")
            for uid in report["blocked"]:
                await mafia_pm(uid, "💘 Тебя заблокировали на эту ночь.")
            w = mf_check_winner(g)
            if w:
                return await mf_end_game(g, w)

            g["phase"] = "day"
            await bot.send_message(
                cid,
                f"🗣 <b>Обсуждение</b> ({MAFIA_DAY_SEC} сек).\nЖивы: "
                + ", ".join(esc(p["username"]) for p in mafia_alive(g)),
            )
            await asyncio.sleep(MAFIA_DAY_SEC)

            g["phase"] = "vote"
            g["votes"] = {}
            g["ev"] = asyncio.Event()
            vm = await bot.send_message(
                cid, f"🗳 Голосование: кого казнить? ({MAFIA_VOTE_SEC} сек)", reply_markup=mafia_kb_vote(mafia_alive(g))
            )
            await mf_wait(g, MAFIA_VOTE_SEC)
            g["phase"] = "tally"
            try:
                await vm.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            counts = Counter(t for t in g["votes"].values() if t)
            victim = None
            if counts:
                top = max(counts.values())
                leaders = [u for u, n in counts.items() if n == top]
                if len(leaders) == 1:
                    victim = mf_player(g, leaders[0])
            if victim:
                victim["alive"] = False
                await bot.send_message(
                    cid,
                    f"⚖️ Казнён: {esc(victim['username'])} — {MAFIA_ROLES[victim['role']][0]} ({counts[victim['user_id']]} гол.)",
                )
                if victim["role"] == "jester":
                    return await mf_end_game(g, "jester")
            else:
                await bot.send_message(cid, "⚖️ Никто не казнён.")
            w = mf_check_winner(g)
            if w:
                return await mf_end_game(g, w)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"Мафия {cid}: {e!r}")
        try:
            await bot.send_message(cid, "🎭 Игра прервана из-за ошибки.")
        except Exception:
            pass
    finally:
        mf_cleanup(g)


async def mf_send_prompts(g: dict):
    alive = mafia_alive(g)
    for p in alive:
        role, uid = p["role"], p["user_id"]
        if not MAFIA_ROLES[role][3]:
            continue
        others = [q for q in alive if q["user_id"] != uid]
        if role in ("mafia", "don"):
            await mafia_pm(uid, "🔪 Кого убить?", mafia_kb_target("kill", [q for q in alive if mf_team(q) != MTeam.MAFIA]))
        elif role == "maniac":
            await mafia_pm(uid, "🔨 Кого убить?", mafia_kb_target("kill", others))
        elif role in ("sheriff", "journalist", "detective"):
            await mafia_pm(uid, "🔎 Кого проверить?", mafia_kb_target("check", others))
        elif role == "doctor":
            tl = [q for q in alive if not (q["user_id"] == uid and g["flags"].get(f"selfheal_{uid}"))]
            await mafia_pm(uid, "💉 Кого лечить?", mafia_kb_target("heal", tl))
        elif role == "lover":
            await mafia_pm(uid, "💘 Кого заблокировать?", mafia_kb_target("block", others))
        elif role == "bodyguard":
            await mafia_pm(uid, "🛡️ Кого защитить?", mafia_kb_target("guard", others))
        elif role == "witch":
            kb = InlineKeyboardBuilder()
            if not g["flags"].get(f"heal_{uid}"):
                kb.button(text="💚 Лечить", callback_data="mf:heal_menu:0")
            if not g["flags"].get(f"poison_{uid}"):
                kb.button(text="☠️ Отравить", callback_data="mf:poison_menu:0")
            kb.button(text="⏭ Пропустить", callback_data="mf:skip:0")
            kb.adjust(2, 1)
            await mafia_pm(uid, "🧙 Ведьма, выбери действие:", kb.as_markup())


def mf_night_ready(g: dict):
    need = [p["user_id"] for p in mafia_alive(g) if MAFIA_ROLES[p["role"]][3]]
    if all(u in g["night_actions"] for u in need) and g.get("ev"):
        g["ev"].set()


@router.callback_query(F.data.regexp(r"^mf:(kill|check|heal|poison|block|guard|skip|heal_menu|poison_menu):"))
async def mf_night_cb(c: types.CallbackQuery):
    uid = c.from_user.id
    chat_id = MAFIA_USER_GAME.get(uid)
    g = mafia_get(chat_id) if chat_id else None
    if not g or g["phase"] != "night":
        return await c.answer("Не время.", show_alert=True)
    me = mf_player(g, uid)
    if not me or not me["alive"]:
        return await c.answer("Ты не в игре.", show_alert=True)
    _, action, target = c.data.split(":", 2)
    role = me["role"]
    if uid in g["night_actions"]:
        return await c.answer("Ты уже выбрал.", show_alert=True)
    alive = mafia_alive(g)
    if action == "heal_menu":
        if role != "witch" or g["flags"].get(f"heal_{uid}"):
            return await c.answer("Нельзя.", show_alert=True)
        await c.message.edit_text("💚 Кого лечить?", reply_markup=mafia_kb_target("heal", alive))
        return await c.answer()
    if action == "poison_menu":
        if role != "witch" or g["flags"].get(f"poison_{uid}"):
            return await c.answer("Нельзя.", show_alert=True)
        await c.message.edit_text(
            "☠️ Кого травить?", reply_markup=mafia_kb_target("poison", [q for q in alive if q["user_id"] != uid])
        )
        return await c.answer()
    if action == "skip" or target == "skip":
        g["night_actions"][uid] = ("skip", 0)
        await c.message.edit_text("⏭ Пропущено.")
        await c.answer()
        return mf_night_ready(g)
    if role not in NIGHT_ACTIONS.get(action, ()):
        return await c.answer("Тебе это недоступно.", show_alert=True)
    try:
        tid = int(target)
    except ValueError:
        return await c.answer()
    tp = mf_player(g, tid)
    if not tp or not tp["alive"]:
        return await c.answer("Цель недоступна.", show_alert=True)
    if tid == uid and not (action == "heal" and (role == "witch" or not g["flags"].get(f"selfheal_{uid}"))):
        return await c.answer("Себя нельзя.", show_alert=True)
    if action == "kill" and role in ("mafia", "don") and mf_team(tp) == MTeam.MAFIA:
        return await c.answer("Это свой.", show_alert=True)
    if action == "heal" and role == "witch":
        if g["flags"].get(f"heal_{uid}"):
            return await c.answer("Зелье израсходовано.", show_alert=True)
        g["flags"][f"heal_{uid}"] = True
    if action == "heal" and role == "doctor" and tid == uid:
        g["flags"][f"selfheal_{uid}"] = True
    if action == "poison":
        if g["flags"].get(f"poison_{uid}"):
            return await c.answer("Ты уже травила!", show_alert=True)
        g["flags"][f"poison_{uid}"] = True
    g["night_actions"][uid] = (action, tid)
    await c.message.edit_text(f"✅ Принято: {esc(tp['username'])}")
    await c.answer()
    mf_night_ready(g)


def mf_resolve_night(g: dict) -> dict:
    P = {p["user_id"]: p for p in g["players"]}
    acts = {u: a for u, a in g["night_actions"].items() if P[u]["alive"] and a[0] != "skip"}
    blocked = {a[1] for a in acts.values() if a[0] == "block"}
    acts = {u: a for u, a in acts.items() if u not in blocked}
    report = {
        "killed": [],
        "saved": False,
        "checks": {},
        "blocked": [u for u in blocked if P[u]["alive"] and MAFIA_ROLES[P[u]["role"]][3]],
    }
    healed = {a[1] for a in acts.values() if a[0] == "heal"}
    guards = {a[1]: u for u, a in acts.items() if a[0] == "guard"}
    mv = {u: a[1] for u, a in acts.items() if a[0] == "kill" and P[u]["role"] in ("mafia", "don")}
    attacks = []
    if mv:
        cnt = Counter(mv.values())
        top = max(cnt.values())
        tied = [t for t, n in cnt.items() if n == top]
        don_pick = next((t for u, t in mv.items() if P[u]["role"] == "don" and t in tied), None)
        attacks.append(don_pick if don_pick is not None else random.choice(tied))
    attacks += [a[1] for u, a in acts.items() if a[0] == "kill" and P[u]["role"] == "maniac"]
    dead = []
    for tgt in attacks:
        if tgt in guards:
            dead.append(guards[tgt])
            report["saved"] = True
        elif tgt in healed:
            report["saved"] = True
        else:
            dead.append(tgt)
    dead += [a[1] for a in acts.values() if a[0] == "poison"]
    for u, a in acts.items():
        if a[0] == "check":
            report["checks"][u] = (a[1], mf_team(P[a[1]]))
    for uid in dict.fromkeys(dead):
        P[uid]["alive"] = False
        report["killed"].append(uid)
    g["night_actions"] = {}
    return report


@router.callback_query(F.data.startswith("mf:vote:"))
async def mf_vote_cb(c: types.CallbackQuery):
    g = mafia_get(c.message.chat.id)
    if not g or g["phase"] != "vote":
        return await c.answer("Не время.", show_alert=True)
    me = mf_player(g, c.from_user.id)
    if not me or not me["alive"]:
        return await c.answer("Ты не голосуешь.", show_alert=True)
    target = c.data.split(":", 2)[2]
    if target == "skip":
        g["votes"][me["user_id"]] = None
    else:
        try:
            tid = int(target)
        except ValueError:
            return await c.answer()
        tp = mf_player(g, tid)
        if not tp or not tp["alive"]:
            return await c.answer("Цель недоступна.", show_alert=True)
        if tid == me["user_id"]:
            return await c.answer("За себя нельзя.", show_alert=True)
        g["votes"][me["user_id"]] = tid
    await c.answer("Голос учтён.")
    if all(p["user_id"] in g["votes"] for p in mafia_alive(g)) and g.get("ev"):
        g["ev"].set()


def mf_check_winner(g: dict):
    alive = mafia_alive(g)
    if not alive:
        return "draw"
    mafia = [p for p in alive if mf_team(p) == MTeam.MAFIA]
    maniacs = [p for p in alive if p["role"] == "maniac"]
    if not mafia and not maniacs:
        return "city"
    if maniacs and not mafia and len(alive) <= 2:
        return "maniac"
    if mafia and not maniacs and len(mafia) >= len(alive) - len(mafia):
        return "mafia"
    return None


def mf_is_winner(role: str, winner: str) -> bool:
    team = MAFIA_ROLES[role][1]
    if winner == "city":
        return team == MTeam.CITY
    if winner == "mafia":
        return team == MTeam.MAFIA
    return role == winner and winner in ("maniac", "jester")


async def mf_end_game(g: dict, winner: str):
    cid = g["chat_id"]
    g["phase"] = "finished"
    text = f"🏆 <b>Игра окончена!</b>\nПобедили: <b>{WIN_NAMES[winner]}</b>\n\n"
    for p in g["players"]:
        win = mf_is_winner(p["role"], winner)
        mafia_save_stats(p["user_id"], win)
        ensure_user(cid, types.User(id=p["user_id"], is_bot=False, first_name=p["username"]))
        add_logs(cid, p["user_id"], MAFIA_REWARD_WIN if win else MAFIA_REWARD_LOSE)
        text += f"• {esc(p['username'])} — {MAFIA_ROLES[p['role']][0]} ({'жив' if p['alive'] else 'мёртв'}) {'🏆' if win else ''}\n"
    text += f"\n💰 Победителям +{MAFIA_REWARD_WIN} логсов, остальным +{MAFIA_REWARD_LOSE}."
    await bot.send_message(cid, text)