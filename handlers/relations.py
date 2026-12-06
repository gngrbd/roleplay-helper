import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import BOND_MAX, MAX_SOROLS
from core.db import conn, cur
from core.utils import (
    UNKNOWN_AT,
    ensure_user,
    get_user,
    is_admin,
    is_creator,
    mention,
    name_of,
    pick_target,
    pick_targets,
    reply_lines,
    today_str,
)

router = Router()

BOND_LEVELS = [
    (0, "Незнакомцы", "🫥"),
    (30, "Знакомые", "🙂"),
    (100, "Приятели", "😊"),
    (250, "Друзья", "🤝"),
    (450, "Близкие", "💛"),
    (700, "Родные души", "💞"),
    (1000, "Нерушимая связь", "💍"),
]


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


# ---------- Соролы и браки (база) ----------
def sorols_of(cid: int, uid: int) -> list[int]:
    cur.execute(
        "SELECT CASE WHEN user_a=%s THEN user_b ELSE user_a END "
        "FROM rp_sorols WHERE chat_id=%s AND (user_a=%s OR user_b=%s)",
        (uid, cid, uid, uid),
    )
    return [r[0] for r in cur.fetchall()]


def are_sorols(cid: int, a: int, b: int) -> bool:
    a, b = _pair(a, b)
    cur.execute("SELECT 1 FROM rp_sorols WHERE chat_id=%s AND user_a=%s AND user_b=%s", (cid, a, b))
    return cur.fetchone() is not None


def add_sorol(cid: int, a: int, b: int):
    a, b = _pair(a, b)
    cur.execute(
        "INSERT INTO rp_sorols(chat_id,user_a,user_b,created) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (cid, a, b, time.time()),
    )
    conn.commit()


def del_sorol(cid: int, a: int, b: int):
    a, b = _pair(a, b)
    cur.execute("DELETE FROM rp_sorols WHERE chat_id=%s AND user_a=%s AND user_b=%s", (cid, a, b))
    conn.commit()


def spouse_of(cid: int, uid: int):
    cur.execute(
        "SELECT CASE WHEN user_a=%s THEN user_b ELSE user_a END "
        "FROM rp_marriages WHERE chat_id=%s AND (user_a=%s OR user_b=%s)",
        (uid, cid, uid, uid),
    )
    r = cur.fetchone()
    return r[0] if r else None


def add_marriage(cid: int, a: int, b: int):
    a, b = _pair(a, b)
    cur.execute(
        "INSERT INTO rp_marriages(chat_id,user_a,user_b,created) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (cid, a, b, time.time()),
    )
    conn.commit()


def del_marriage(cid: int, uid: int):
    cur.execute("DELETE FROM rp_marriages WHERE chat_id=%s AND (user_a=%s OR user_b=%s)", (cid, uid, uid))
    conn.commit()


def rel_line(cid: int, uid: int) -> str:
    sp = spouse_of(cid, uid)
    ss = sorols_of(cid, uid)
    return f"Брак: {name_of(cid, sp) if sp else '—'}\nСоролы: {', '.join(name_of(cid, x) for x in ss) or '—'}"


# ---------- Предложения и принудительные пары ----------
async def offer(m: types.Message, kind: str, args: str = ""):
    if m.chat.type == "private":
        return
    cid, p = m.chat.id, m.from_user
    tid, tname, _ = pick_target(m, args, True)
    if tid == 0:
        return await m.reply(UNKNOWN_AT)
    if tid is None:
        return await m.reply("Ответом на сообщение игрока или @юзернеймом. Или никак.")
    if tid == p.id:
        return await m.reply("Себе — нельзя. Мне лень объяснять почему.")
    ensure_user(cid, p)
    if kind == "s":
        if are_sorols(cid, p.id, tid):
            return await m.reply("Вы и так соролы.")
        if len(sorols_of(cid, p.id)) >= MAX_SOROLS:
            return await m.reply(f"У тебя уже {MAX_SOROLS} соролов. Хватит с тебя.")
        if len(sorols_of(cid, tid)) >= MAX_SOROLS:
            return await m.reply(f"У него уже {MAX_SOROLS} соролов.")
        text = f"💞 {mention(p.id, p.full_name)} предлагает {mention(tid, tname)} стать соролами. Примешь?"
    else:
        if spouse_of(cid, p.id):
            return await m.reply("Ты уже в браке. Сначала разведись.")
        if spouse_of(cid, tid):
            return await m.reply("Он уже в браке.")
        text = f"💍 {mention(p.id, p.full_name)} делает предложение {mention(tid, tname)}: вступить в брак. Согласие?"
    kb = InlineKeyboardBuilder()
    kb.button(text="🐰 Да", callback_data=f"{kind}y_{p.id}_{tid}")
    kb.button(text="🪽 Нет", callback_data=f"{kind}n_{p.id}_{tid}")
    await m.answer(text, reply_markup=kb.as_markup())


async def force_pair(m: types.Message, args: str, kind: str):
    ts = pick_targets(m, args)
    if len(ts) < 2:
        return await m.reply("Два игрока: «соролы @user1 @user2» или «брак @user1 @user2».")
    (a, _), (b, _) = ts[0], ts[1]
    if 0 in (a, b):
        return await m.reply(UNKNOWN_AT)
    if a == b:
        return await m.reply("Это один и тот же человек.")
    cid = m.chat.id
    if kind == "s":
        if are_sorols(cid, a, b):
            return await m.reply("Они и так соролы.")
        add_sorol(cid, a, b)
        await m.reply(f"💞 {name_of(cid, a)} и {name_of(cid, b)} теперь соролы. По решению админа. 🎉")
    else:
        del_marriage(cid, a)
        del_marriage(cid, b)
        add_marriage(cid, a, b)
        await m.reply(f"💍 {name_of(cid, a)} и {name_of(cid, b)} теперь в браке. По решению админа. 🎉")


def _args_of(m: types.Message, cmd: CommandObject | None, *phrases: str) -> str:
    if cmd and cmd.args:
        return cmd.args
    return re.sub(r"(?i)^\s*(?:" + "|".join(phrases) + r")", "", m.text or "") if phrases else ""


@router.message(Command("sorol_offer", "сорольство"))
@router.message(F.text.lower().startswith(("предложить сорольство", "стать соролами")))
async def propose_sorol(m: types.Message, cmd: CommandObject = None):
    args = _args_of(m, cmd, "предложить сорольство", "стать соролами")
    if m.chat.type != "private" and len(pick_targets(m, args)) >= 2:
        if not await is_admin(m.chat.id, m.from_user.id):
            return await m.reply("Соединять соролов могут только админы.")
        return await force_pair(m, args, "s")
    await offer(m, "s", args)


@router.message(Command("marry", "брак"))
@router.message(F.text.lower().startswith(("предложить брак", "вступить в брак")))
async def propose_marry(m: types.Message, cmd: CommandObject = None):
    args = _args_of(m, cmd, "предложить брак", "вступить в брак")
    if m.chat.type != "private" and len(pick_targets(m, args)) >= 2:
        if not await is_admin(m.chat.id, m.from_user.id):
            return await m.reply("Заключать браки без согласия могут только админы.")
        return await force_pair(m, args, "m")
    await offer(m, "m", args)


@router.callback_query(F.data.regexp(r"^[sm][yn]_\d+_\d+$"))
async def union_cb(c: types.CallbackQuery):
    act, pid, tid = c.data.split("_")
    kind, ans = act[0], act[1]
    pid, tid = int(pid), int(tid)
    if c.from_user.id != tid:
        return await c.answer("Это не тебе.", show_alert=True)
    if ans == "n":
        await c.message.edit_text("💔 Отклонено.")
        return await c.answer()
    cid = c.message.chat.id
    u1, u2 = get_user(cid, pid), get_user(cid, tid)
    if not u1 or not u2:
        await c.message.edit_text("🪽 Не вышло.")
        return await c.answer()
    n1, n2 = mention(pid, u1[0], u1[1]), mention(tid, u2[0], u2[1])
    if kind == "s":
        if are_sorols(cid, pid, tid) or len(sorols_of(cid, pid)) >= MAX_SOROLS or len(sorols_of(cid, tid)) >= MAX_SOROLS:
            await c.message.edit_text("🪽 Уже не получится.")
            return await c.answer()
        add_sorol(cid, pid, tid)
        await c.message.edit_text(f"💞 {n1} и {n2} теперь соролы! 🎉")
    else:
        if spouse_of(cid, pid) or spouse_of(cid, tid):
            await c.message.edit_text("🪽 Кто-то уже в браке.")
            return await c.answer()
        add_marriage(cid, pid, tid)
        await c.message.edit_text(f"💍 {n1} и {n2} теперь в браке! 🎉")
    await c.answer()


@router.message(Command("divorce", "развод"))
@router.message(F.text.lower().startswith(("развестись", "расторгнуть брак")))
async def divorce(m: types.Message):
    if m.chat.type == "private":
        return
    sp = spouse_of(m.chat.id, m.from_user.id)
    if not sp:
        return await m.reply("Ты не в браке. Свободен.")
    del_marriage(m.chat.id, m.from_user.id)
    await m.reply(f"💔 Брак с {name_of(m.chat.id, sp)} расторгнут. Живи дальше.")


@router.message(Command("unsorol", "разорвать_сорольство"))
@router.message(F.text.lower().startswith("разорвать сорольство"))
async def unsorol(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid, uid = m.chat.id, m.from_user.id
    mine = sorols_of(cid, uid)
    if not mine:
        return await m.reply("У тебя нет соролов. Свободен.")
    tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0:
        return await m.reply(UNKNOWN_AT)
    if tid is None and cmd and (cmd.args or "").strip().isdigit():
        tid = int(cmd.args.strip())
    if tid is None and len(mine) == 1:
        tid = mine[0]
    if tid is None:
        return await m.reply("С кем? Ответом на сообщение сорола, @юзернеймом или ID.")
    if tid not in mine:
        return await m.reply("Это не твой сорол.")
    del_sorol(cid, uid, tid)
    await m.reply(f"💔 Сорольство с {name_of(cid, tid)} разорвано. Живи дальше.")


@router.message(Command("sorols", "соролы"))
async def list_sorols(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    args = ((cmd.args if cmd else "") or "").strip()
    if args:
        ts = pick_targets(m, args)
        if len(ts) >= 2:
            if not await is_admin(m.chat.id, m.from_user.id):
                return await m.reply("Соединять соролов могут только админы.")
            return await force_pair(m, args, "s")
        if len(ts) == 1:
            uid = ts[0][0]
            if uid == 0:
                return await m.reply(UNKNOWN_AT)
            ss = sorols_of(m.chat.id, uid)
            return await m.reply(
                f"💞 Соролы {name_of(m.chat.id, uid)}: " + (", ".join(name_of(m.chat.id, x) for x in ss) or "нет.")
            )
    cur.execute("SELECT user_a,user_b FROM rp_sorols WHERE chat_id=%s", (m.chat.id,))
    rows = cur.fetchall()
    if not rows:
        return await m.reply("Соролов нет. Пусто, как в моей душе.")
    await reply_lines(m, "💞 <b>Соролы:</b>", [f"{name_of(m.chat.id, a)} + {name_of(m.chat.id, b)}" for a, b in rows])


@router.message(Command("marriages", "браки"))
async def list_marriages(m: types.Message):
    if m.chat.type == "private":
        return
    cur.execute("SELECT user_a,user_b FROM rp_marriages WHERE chat_id=%s", (m.chat.id,))
    rows = cur.fetchall()
    if not rows:
        return await m.reply("Браков нет. Любовь умерла. Или не рождалась.")
    await reply_lines(m, "💍 <b>Браки:</b>", [f"{name_of(m.chat.id, a)} + {name_of(m.chat.id, b)}" for a, b in rows])


@router.message(Command("sorol_force"))
async def force_sorol(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id):
        return
    await force_pair(m, cmd.args, "s")


@router.message(Command("marry_force"))
async def force_marry(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id):
        return
    await force_pair(m, cmd.args, "m")


# ---------- Семья ----------
@router.message(Command("adopt", "усыновить", "удочерить", "ребёнок"))
async def adopt(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    uid, name, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if uid == 0:
        return await m.reply(UNKNOWN_AT)
    if uid is None:
        return await m.reply("Ответом на сообщение или @юзернеймом.")
    p = m.from_user
    if p.id == uid:
        return await m.reply("Нет.")
    ensure_user(m.chat.id, p)
    cur.execute("INSERT INTO family(chat_id,parent,child) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING", (m.chat.id, p.id, uid))
    conn.commit()
    await m.reply(f"🪽 {mention(p.id, p.full_name)} теперь родитель {mention(uid, name)}. Поздравляю. Наверное.")


@router.message(Command("disown", "отказаться"))
async def disown(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    uid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if uid == 0:
        return await m.reply(UNKNOWN_AT)
    if uid is None:
        return
    cur.execute("DELETE FROM family WHERE chat_id=%s AND parent=%s AND child=%s", (m.chat.id, m.from_user.id, uid))
    conn.commit()
    await m.reply("🪽 Связь разорвана.")


@router.message(Command("children", "дети"))
async def children(m: types.Message):
    if m.chat.type == "private":
        return
    cur.execute("SELECT child FROM family WHERE chat_id=%s AND parent=%s", (m.chat.id, m.from_user.id))
    rows = cur.fetchall()
    if not rows:
        return await m.reply("Детей нет. Свобода.")
    await m.reply("🪽 <b>Твои дети:</b>\n" + "\n".join(name_of(m.chat.id, r[0]) for r in rows))


# ---------- Шкала отношений ----------
def bond_level(p: int) -> int:
    return max(i for i, (t, _, _) in enumerate(BOND_LEVELS) if p >= t)


def bond_label(p: int) -> str:
    _, n, e = BOND_LEVELS[bond_level(p)]
    return f"{e} {n}"


def bond_bar(p: int) -> str:
    k = round(10 * min(p, BOND_MAX) / BOND_MAX)
    if p > 0:
        k = max(1, k)
    return "▰" * k + "▱" * (10 - k)


def bond_get(cid: int, a: int, b: int) -> int:
    a, b = _pair(a, b)
    cur.execute("SELECT points FROM bonds WHERE chat_id=%s AND user_a=%s AND user_b=%s", (cid, a, b))
    r = cur.fetchone()
    return r[0] if r else 0


def bond_add(cid: int, a: int, b: int, pts: int, daily_cap=None) -> tuple[int, int]:
    a, b = _pair(a, b)
    today = today_str()
    cur.execute("SELECT points,day,day_gain FROM bonds WHERE chat_id=%s AND user_a=%s AND user_b=%s", (cid, a, b))
    r = cur.fetchone()
    p, d, g = r if r else (0, "", 0)
    if d != today:
        d, g = today, 0
    if daily_cap is not None:
        pts = max(0, min(pts, daily_cap - g))
    if pts <= 0 or p >= BOND_MAX:
        return p, p
    newp = min(BOND_MAX, p + pts)
    if daily_cap is not None:
        g += pts
    cur.execute(
        "INSERT INTO bonds(chat_id,user_a,user_b,points,day,day_gain) VALUES(%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (chat_id,user_a,user_b) DO UPDATE SET points=EXCLUDED.points, day=EXCLUDED.day, day_gain=EXCLUDED.day_gain",
        (cid, a, b, newp, d, g),
    )
    conn.commit()
    return p, newp


def bond_top_line(cid: int, uid: int) -> str:
    cur.execute(
        "SELECT CASE WHEN user_a=%s THEN user_b ELSE user_a END,points "
        "FROM bonds WHERE chat_id=%s AND (user_a=%s OR user_b=%s) ORDER BY points DESC LIMIT 1",
        (uid, cid, uid, uid),
    )
    r = cur.fetchone()
    return f"Лучшие отношения: {name_of(cid, r[0])} — {bond_label(r[1])} ({r[1]})" if r and r[1] > 0 else "Лучшие отношения: —"


def bond_card(cid: int, a: int, b: int) -> str:
    p = bond_get(cid, a, b)
    lvl = bond_level(p)
    st = []
    if spouse_of(cid, a) == b:
        st.append("💍 в браке")
    if are_sorols(cid, a, b):
        st.append("💞 соролы")
    nxt = f"До «{BOND_LEVELS[lvl + 1][1]}»: {BOND_LEVELS[lvl + 1][0] - p}" if lvl + 1 < len(BOND_LEVELS) else "Выше некуда."
    return f"💞 {name_of(cid, a)} ↔ {name_of(cid, b)}\n{bond_label(p)}\n{bond_bar(p)} {p}/{BOND_MAX}\n{nxt}" + (
        f"\n{' · '.join(st)}" if st else ""
    )


@router.message(Command("relations", "отношения", "шкала"))
async def cmd_relations(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    ensure_user(cid, m.from_user)
    tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0:
        return await m.reply(UNKNOWN_AT)
    if tid and tid != m.from_user.id:
        return await m.reply(bond_card(cid, m.from_user.id, tid))
    uid = m.from_user.id
    cur.execute(
        "SELECT CASE WHEN user_a=%s THEN user_b ELSE user_a END,points "
        "FROM bonds WHERE chat_id=%s AND (user_a=%s OR user_b=%s) AND points>0 ORDER BY points DESC LIMIT 8",
        (uid, cid, uid, uid),
    )
    rows = cur.fetchall()
    if not rows:
        return await m.reply("💞 Пока ни с кем. Рпд («рпд обнять» ответом) и плюшки из «магазин» растят шкалу.")
    await reply_lines(
        m, "💞 <b>Твои отношения:</b>", [f"{name_of(cid, o)} — {bond_label(p)} {bond_bar(p)} {p}" for o, p in rows]
    )