import datetime
import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    DAY,
    DEFAULT_MUTE_MIN,
    DEFAULT_WARN_DAYS,
    DEFER_DAYS,
    MAX_DEFER_DAYS,
    MAX_REST_DAYS,
    OWNER_ID,
    REST_COOLDOWN_DAYS,
    WARN_LIMIT,
)
from core.db import conn, cur
from core.utils import (
    GRID,
    GRID_ROLES,
    NO_RIGHTS,
    ROLE_LABEL,
    UNKNOWN_AT,
    admin_ids,
    bot,
    chat_title,
    clip,
    days_word,
    dm_safe,
    ensure_user,
    esc,
    fmt_dur,
    fmt_ts,
    full_perms,
    get_user,
    is_admin,
    is_creator,
    link_button,
    main_chat,
    mention,
    name_of,
    parse_duration,
    pick_target,
    reply_lines,
    resolve,
    set_field,
    set_main_chat,
    staff_ok,
    staff_targets,
)

router = Router()

ROLE_WORDS = {
    "рп": "rp", "ролевая": "rp", "ролевой": "rp", "rp": "rp",
    "флуд": "flood", "флудилка": "flood", "flood": "flood",
    "анкеты": "anketa", "анкета": "anketa", "anketa": "anketa", "anketas": "anketa",
    "админ": "admin", "админка": "admin", "админы": "admin", "админ-группа": "admin", "админгруппа": "admin", "admin": "admin",
    "сброс": "", "снять": "", "none": "",
}

ROLE_HELP = (
    "🎭 <b>ролевая</b>: бот молчит, но читает «#» посты\n"
    "💬 <b>флуд</b>: это главная беседа, только тут бот говорит\n"
    "🛡 <b>админ-группа</b>: бот говорит, сюда приходят заявки на вступление\n"
    "📋 <b>анкеты</b>: бот молчит, но запоминает анкеты: #хештег, чья она и где лежит, и сообщает админам\n"
    "▫️ <b>без типа</b>: бот молчит, только глобан"
)


# ---------- Админы бота ----------
@router.message(Command("admins", "админы", "модеры"))
async def admins_list(m: types.Message):
    if m.chat.type == "private":
        return
    cur.execute("SELECT user_id,level FROM admins WHERE chat_id=%s", (m.chat.id,))
    rows = cur.fetchall()
    if not rows:
        return await m.reply("Модеров нет. Всё держится на мне. Как всегда.")
    lv = {1: "Мл. админ", 2: "Ст. админ", 3: "Владелец"}
    await m.reply(
        "🦇 <b>Модерация:</b>\n" + "\n".join(f"{name_of(m.chat.id, u)} — {lv.get(l, '?')}" for u, l in rows)
    )


@router.message(Command("promote", "повысить"))
async def promote(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_creator(m.chat.id, m.from_user.id):
        return await m.reply("Только владелец.")
    r = await resolve(m, cmd.args or "")
    if not r:
        return
    uid, name, rest = r
    try:
        level = int((rest or "1").split()[0])
    except ValueError:
        level = 1
    if level not in (1, 2, 3):
        return await m.reply("1/2/3.")
    cur.execute(
        "INSERT INTO admins(chat_id,user_id,level) VALUES(%s,%s,%s) "
        "ON CONFLICT (chat_id,user_id) DO UPDATE SET level=EXCLUDED.level",
        (m.chat.id, uid, level),
    )
    conn.commit()
    await m.reply(f"🪽 {mention(uid, name)} повышен до уровня {level}. Теперь может пользоваться командами модерации.")


@router.message(Command("demote", "понизить", "снять_админа"))
async def demote(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_creator(m.chat.id, m.from_user.id):
        return await m.reply("Только владелец.")
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r:
        return
    cur.execute("DELETE FROM admins WHERE chat_id=%s AND user_id=%s", (m.chat.id, r[0]))
    conn.commit()
    await m.reply(f"🪽 {mention(r[0], r[1])} лишён полномочий бота.")


# ---------- Наказания ----------
def add_pun(chat_id: int, uid: int, kind: str, reason: str, by: int, duration, active: int = 1) -> float:
    now = time.time()
    until = now + duration if duration else 0
    cur.execute(
        "INSERT INTO punishments(chat_id,user_id,kind,reason,issued_by,issued_at,until,active) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        (chat_id, uid, kind, reason, by, now, until, active),
    )
    conn.commit()
    return until


def count_warns(chat_id: int, uid: int) -> int:
    cur.execute(
        "SELECT COUNT(*) FROM punishments WHERE chat_id=%s AND user_id=%s "
        "AND kind='warn' AND active=1 AND (until=0 OR until>%s)",
        (chat_id, uid, time.time()),
    )
    return cur.fetchone()[0]


def _limit(sec):
    if sec is None:
        return None
    sec = max(int(sec), 60)
    return None if sec > 366 * 86400 else datetime.timedelta(seconds=sec)


async def apply_mute(chat_id: int, uid: int, sec):
    await bot.restrict_chat_member(
        chat_id, uid, permissions=types.ChatPermissions(can_send_messages=False), until_date=_limit(sec)
    )


async def apply_ban(chat_id: int, uid: int, sec):
    await bot.ban_chat_member(chat_id, uid, until_date=_limit(sec))


async def mod_guard(m: types.Message) -> bool:
    return m.chat.type != "private" and m.from_user and await is_admin(m.chat.id, m.from_user.id)


async def target_guard(m: types.Message, args: str):
    r = await resolve(m, args)
    if not r:
        return None
    uid, name, args = r
    if uid == bot.id:
        await m.reply("Ботов не трогаю.")
        return None
    if await is_creator(m.chat.id, uid):
        await m.reply("Владельца нельзя. Я не самоубийца.")
        return None
    if await is_admin(m.chat.id, uid) and not await is_creator(m.chat.id, m.from_user.id):
        await m.reply("Админов только владелец может трогать.")
        return None
    return uid, name, args


@router.message(Command("mute", "мут", "мьют"))
async def cmd_mute(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, args = r
    sec, forever, reason = parse_duration(args)
    if forever:
        sec = None
    elif sec is None:
        sec = DEFAULT_MUTE_MIN * 60
    try:
        await apply_mute(m.chat.id, uid, sec)
    except Exception as e:
        return await m.reply(f"🪽 Не вышло: {esc(e)}{NO_RIGHTS}")
    until = add_pun(m.chat.id, uid, "mute", reason, m.from_user.id, sec)
    await m.reply(
        f"🪽 {mention(uid, name)} заткнут "
        f"{'навсегда' if sec is None else f'на {fmt_dur(sec)} (до {fmt_ts(until)})'}.\n"
        f"Причина: {esc(reason) or '—'}"
    )


@router.message(Command("unmute", "размут", "анмут"))
async def cmd_unmute(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, _ = r
    try:
        await bot.restrict_chat_member(m.chat.id, uid, permissions=full_perms())
    except Exception as e:
        return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    cur.execute("UPDATE punishments SET active=0 WHERE chat_id=%s AND user_id=%s AND kind='mute'", (m.chat.id, uid))
    conn.commit()
    await m.reply(f"🐰 {mention(uid, name)} снова может говорить. Говори тише.")


@router.message(Command("ban", "бан"))
async def cmd_ban(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, args = r
    sec, forever, reason = parse_duration(args)
    try:
        await apply_ban(m.chat.id, uid, sec)
    except Exception as e:
        return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    until = add_pun(m.chat.id, uid, "ban", reason, m.from_user.id, sec)
    await m.reply(
        f"🦇 {mention(uid, name)} изгнан "
        f"{'навсегда' if sec is None else f'на {fmt_dur(sec)} (до {fmt_ts(until)})'}.\n"
        f"Причина: {esc(reason) or '—'}"
    )


@router.message(Command("unban", "разбан"))
async def cmd_unban(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, _ = r
    try:
        await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e:
        return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    cur.execute("UPDATE punishments SET active=0 WHERE chat_id=%s AND user_id=%s AND kind='ban'", (m.chat.id, uid))
    conn.commit()
    await m.reply(f"🐰 {mention(uid, name)} прощён. Не подведи.")


@router.message(Command("kick", "кик"))
async def cmd_kick(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, reason = r
    try:
        await bot.ban_chat_member(m.chat.id, uid)
        await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e:
        return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    add_pun(m.chat.id, uid, "kick", reason, m.from_user.id, None, 0)
    await m.reply(f"🦇 {mention(uid, name)} выдворен.\nПричина: {esc(reason) or '—'}")


@router.message(Command("warn", "варн", "пред"))
async def cmd_warn(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, args = r
    sec, forever, reason = parse_duration(args)
    if forever:
        sec = None
    elif sec is None:
        sec = DEFAULT_WARN_DAYS * DAY
    until = add_pun(m.chat.id, uid, "warn", reason, m.from_user.id, sec)
    n = count_warns(m.chat.id, uid)
    await m.reply(
        f"🪽 {mention(uid, name)} получает предупреждение ({n}/{WARN_LIMIT}).\n"
        f"Действует: {'бессрочно' if not until else 'до ' + fmt_ts(until)}\n"
        f"Причина: {esc(reason) or '—'}"
    )
    if n >= WARN_LIMIT:
        try:
            await apply_ban(m.chat.id, uid, None)
            add_pun(m.chat.id, uid, "ban", f"авто: {WARN_LIMIT} варна", bot.id, None)
            await m.answer(f"🦇 {mention(uid, name)} набрал {WARN_LIMIT} варна — бан навсегда.")
        except Exception as e:
            await m.answer(f"🪽 {esc(e)}{NO_RIGHTS}")


@router.message(Command("unwarn", "снять_варн", "анварн", "унварн"))
async def cmd_unwarn(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, _ = r
    cur.execute(
        "UPDATE punishments SET active=0 WHERE id=("
        "SELECT id FROM punishments WHERE chat_id=%s AND user_id=%s AND kind='warn' "
        "AND active=1 AND (until=0 OR until>%s) ORDER BY id DESC LIMIT 1)",
        (m.chat.id, uid, time.time()),
    )
    conn.commit()
    await m.reply(f"🐰 Один варн снят с {mention(uid, name)}. Осталось: {count_warns(m.chat.id, uid)}")


@router.message(Command("history", "история"))
async def cmd_history(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m):
        return
    r = await target_guard(m, cmd.args)
    if not r:
        return
    uid, name, _ = r
    cur.execute(
        "SELECT kind,reason,issued_at,until,active FROM punishments "
        "WHERE chat_id=%s AND user_id=%s ORDER BY id DESC LIMIT 10",
        (m.chat.id, uid),
    )
    rows = cur.fetchall()
    if not rows:
        return await m.reply(f"🦇 У {mention(uid, name)} чисто.")
    kinds = {"warn": "Варн", "mute": "Мут", "ban": "Бан", "kick": "Кик"}
    now = time.time()
    lines = []
    for kind, reason, issued, until, active in rows:
        live = bool(active) and (until == 0 or until > now)
        line = f"{'🪽' if live else '🦇'} {kinds.get(kind, kind)} · {fmt_ts(issued)}"
        if kind != "kick":
            line += ", бессрочно" if until == 0 else f", до {fmt_ts(until)}"
        if reason:
            line += f" — {esc(reason)}"
        lines.append(line)
    await m.reply(f"📋 История {mention(uid, name)}:\n" + "\n".join(lines))


@router.message(Command("punished", "наказания"))
async def cmd_punished(m: types.Message):
    if not await mod_guard(m):
        return
    cur.execute(
        "SELECT user_id,kind,reason,until FROM punishments "
        "WHERE chat_id=%s AND kind IN('mute','ban') AND active=1 AND (until=0 OR until>%s) "
        "ORDER BY id DESC LIMIT 30",
        (m.chat.id, time.time()),
    )
    rows = cur.fetchall()
    if not rows:
        return await m.reply("🦇 Сейчас никто не наказан.")
    lines = [
        f"{'🔇' if k == 'mute' else '⛔'} {name_of(m.chat.id, u)}"
        + (", бессрочно" if not until else f", до {fmt_ts(until)}")
        + (f" — {esc(r)}" if r else "")
        for u, k, r, until in rows
    ]
    await m.reply("\n".join(lines))


# ---------- Рест / анкета / заметка / награды ----------
@router.message(Command("rest", "рест"))
async def cmd_rest(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    r = await resolve(m, cmd.args)
    if not r:
        return
    uid, _, rest_args = r
    try:
        days = int((rest_args or "").split()[0])
    except (IndexError, ValueError):
        return await m.reply("Укажи число дней.")
    if not 1 <= days <= MAX_REST_DAYS:
        return await m.reply(f"1–{MAX_REST_DAYS}.")
    u = get_user(m.chat.id, uid)
    now = time.time()
    if not u:
        return await m.reply(UNKNOWN_AT)
    if u[5] and now - u[5] < REST_COOLDOWN_DAYS * DAY:
        return await m.reply("Рест недавно был.")
    cur.execute(
        "UPDATE users SET rest_until=%s,last_rest_taken=%s WHERE chat_id=%s AND user_id=%s",
        (now + days * DAY, now, m.chat.id, uid),
    )
    conn.commit()
    await m.reply(f"🛌 {mention(uid, u[0], u[1])} свалил в закат на {days_word(days)}.")


@router.message(Command("unrest", "унрест"))
async def cmd_unrest(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r:
        return
    set_field(m.chat.id, r[0], "rest_until", 0)
    await m.reply("🐰 Вернулся. Работай.")


@router.message(Command("anketa", "анкета"))
async def cmd_anketa(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    if await is_admin(cid, m.from_user.id):
        args0 = ((cmd.args if cmd else "") or "").strip().lower()
        if args0 in ("я", "мне", "сдана", "сдал", "сдала", "принята", "ок"):
            ensure_user(cid, m.from_user)
            cur.execute("UPDATE users SET anketa_done=1 WHERE chat_id=%s AND user_id=%s", (cid, m.from_user.id))
            conn.commit()
            return await m.reply(f"🪽 Анкета {mention(m.from_user.id, m.from_user.full_name)} принята.")
        uid, name, nick_text = pick_target(m, (cmd.args if cmd else "") or "", True)
        if uid == 0:
            return await m.reply(UNKNOWN_AT)
        if uid:
            if uid == m.from_user.id:
                ensure_user(cid, m.from_user)
            nick = clip(nick_text, 60) or None
            cur.execute(
                "UPDATE users SET anketa_done=1,rp_nick=COALESCE(%s,rp_nick) WHERE chat_id=%s AND user_id=%s",
                (nick, cid, uid),
            )
            conn.commit()
            return await m.reply(f"🪽 Анкета {mention(uid, name, nick)} принята.")
    ensure_user(cid, m.from_user)
    await link_button(m, "", "📝 Заполнить анкету", f"anketa_{cid}", "Анкета по шаблону — в личке бота. Жми.")


@router.message(Command("anketas", "анкеты", "список_анкет"))
async def cmd_anketas(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    cid = m.chat.id
    admins = await admin_ids(cid) or set()
    cur.execute(
        "SELECT user_id,tg_name,rp_nick,anketa_done,anketa_deadline FROM users "
        "WHERE chat_id=%s AND left_chat=0 ORDER BY tg_name",
        (cid,),
    )
    done, wait = [], []
    now = time.time()
    for uid, name, nick, d, dl in cur.fetchall():
        if uid in admins:
            continue
        label = esc(nick or name) + (f" ({esc(name)})" if nick and nick != name else "")
        if d:
            done.append(f"• {label}")
        else:
            wait.append(f"• {label} — ещё {days_word(max(0, (dl - now) // DAY))}")
    await reply_lines(m, f"📋 <b>Анкеты. Сдали ({len(done)}):</b>", done or ["—"])
    await reply_lines(m, f"⏳ <b>Не сдали ({len(wait)}):</b>", wait or ["—"])


@router.message(Command("note", "заметка"))
async def cmd_note(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    r = await resolve(m, cmd.args or "")
    if not r:
        return
    uid, _, text = r
    if not text:
        return await m.reply("Ответом/@юзом + текст.")
    set_field(m.chat.id, uid, "last_post_note", clip(text, 300))
    await m.reply("📝 Записал.")


@router.message(Command("award", "наградить"))
async def cmd_award(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    uid, name, text = pick_target(m, cmd.args)
    if uid == 0:
        return await m.reply(UNKNOWN_AT)
    text = clip(text, 60)
    if uid is None or not text:
        return await m.reply("Кого и чем: «наградить @ник секси» или ответом на сообщение.")
    cur.execute(
        "INSERT INTO awards(chat_id,user_id,name,issued_by,issued_at) VALUES(%s,%s,%s,%s,%s)",
        (m.chat.id, uid, text, m.from_user.id, time.time()),
    )
    conn.commit()
    await m.reply(f"🪽 {mention(uid, name)} награждён: {esc(text)}.")


# ---------- Отсрочка анкеты ----------
@router.message(Command("deferral", "отсрочка", "взять_отсрочку"))
@router.message(F.text.regexp(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?взять\s+отсрочку"))
async def cmd_deferral(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not m.from_user:
        return
    cid, u = m.chat.id, m.from_user
    ensure_user(cid, u)
    row = get_user(cid, u.id)
    if row[3]:
        return await m.reply("🦇 Анкета уже принята. Отсрочка тебе не нужна.")
    if await is_admin(cid, u.id):
        return await m.reply("🦇 Ты модер. Тебя анкета не кикает.")
    cur.execute("SELECT status FROM deferrals WHERE chat_id=%s AND user_id=%s", (cid, u.id))
    st = [r[0] for r in cur.fetchall()]
    if "pending" in st:
        return await m.reply("🪽 Заявка уже висит. Модеры в курсе. Жди.")
    if "approved" in st:
        return await m.reply("🪽 Отсрочку ты уже брал. Второй не будет.")
    if cmd is not None and cmd.args:
        reason = cmd.args
    else:
        reason = re.sub(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?взять\s+отсрочку[\s,:;]*", "", m.text or "")
    dm = re.match(r"\s*(\d+)\s*(?:д|дн|дня|дней|день|d)?\b\s*(.*)$", reason, re.I | re.S)
    days = DEFER_DAYS
    if dm:
        days = int(dm.group(1))
        reason = dm.group(2)
        if not 1 <= days <= MAX_DEFER_DAYS:
            return await m.reply(f"🪽 Отсрочка от 1 до {MAX_DEFER_DAYS} дней.")
    reason = clip(reason, 200)
    cur.execute(
        "INSERT INTO deferrals(chat_id,user_id,reason,requested,days) VALUES(%s,%s,%s,%s,%s) RETURNING id",
        (cid, u.id, reason, time.time(), days),
    )
    did = cur.fetchone()[0]
    conn.commit()
    mods = await admin_ids(cid) or set()
    mods.discard(bot.id)
    hidden = "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in sorted(mods)[:30])
    left = max(0, (row[2] - time.time()) // DAY)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Дать на {days_word(days)}", callback_data=f"df_y_{did}")
    kb.button(text="❌ Отказать", callback_data=f"df_n_{did}")
    kb.adjust(1)
    await m.answer(
        f"🦇 <b>Модеры, просьба об отсрочке анкеты.</b>\n"
        f"{mention(u.id, u.full_name, row[1])} просит отсрочку на {days_word(days)} "
        f"(до дедлайна осталось {days_word(left)}).\n"
        f"Причина: {esc(reason) or '—'}{hidden}",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.regexp(r"^df_[yn]_\d+$"))
async def deferral_cb(c: types.CallbackQuery):
    _, ans, did = c.data.split("_")
    did = int(did)
    cur.execute("SELECT chat_id,user_id,status,days FROM deferrals WHERE id=%s", (did,))
    r = cur.fetchone()
    if not r:
        return await c.answer("Заявки нет.", show_alert=True)
    cid, uid, status, days = r
    via_staff = c.message.chat.id != cid
    if via_staff and c.message.chat.id not in staff_targets():
        return await c.answer("Заявки нет.", show_alert=True)
    if not (await staff_ok(c) if via_staff else await is_admin(cid, c.from_user.id)):
        return await c.answer("Решают только модеры.", show_alert=True)
    if c.from_user.id == uid and c.from_user.id != OWNER_ID:
        return await c.answer("Свою заявку не решают.", show_alert=True)
    if status != "pending":
        return await c.answer("Уже решено.", show_alert=True)
    who = mention(c.from_user.id, c.from_user.full_name)
    if ans == "y":
        u = get_user(cid, uid)
        if not u or u[3]:
            cur.execute("UPDATE deferrals SET status='closed' WHERE id=%s", (did,))
            conn.commit()
            await c.message.edit_text("🪽 Заявка неактуальна: анкета уже принята или игрок ушёл.")
            return await c.answer()
        new_deadline = max(u[2], time.time()) + days * DAY
        cur.execute(
            "UPDATE users SET anketa_deadline=%s,last_ping=0 WHERE chat_id=%s AND user_id=%s",
            (new_deadline, cid, uid),
        )
        cur.execute("UPDATE deferrals SET status='approved',decided_by=%s WHERE id=%s", (c.from_user.id, did))
        conn.commit()
        await c.message.edit_text(
            f"🐰 {name_of(cid, uid)} получает отсрочку анкеты на {days_word(days)} "
            f"(до {fmt_ts(new_deadline)}). Выдал: {who}."
        )
        if via_staff:
            await dm_safe(uid, f"🐰 Тебе дали отсрочку анкеты на {days_word(days)} (до {fmt_ts(new_deadline)}). Успей сдать.")
    else:
        cur.execute("UPDATE deferrals SET status='rejected',decided_by=%s WHERE id=%s", (c.from_user.id, did))
        conn.commit()
        await c.message.edit_text(f"🪽 {name_of(cid, uid)}, в отсрочке отказано. Решил: {who}. Сдавай анкету.")
        if via_staff:
            await dm_safe(uid, "🪽 В отсрочке анкеты отказано. Сдавай анкету.")
    await c.answer()


# ---------- Сетка / главная беседа / тип беседы / глобан ----------
def set_chat_role(cid: int, role: str):
    GRID.add(cid)
    cur.execute("INSERT INTO grid(chat_id) VALUES(%s) ON CONFLICT DO NOTHING", (cid,))
    old = main_chat()
    if role == "flood":
        if old and old != cid:
            cur.execute("UPDATE grid SET role='' WHERE chat_id=%s AND role='flood'", (old,))
            GRID_ROLES.pop(old, None)
        set_main_chat(cid)
    elif old == cid:
        set_main_chat(0)
    cur.execute("UPDATE grid SET role=%s WHERE chat_id=%s", (role or "", cid))
    conn.commit()
    if role:
        GRID_ROLES[cid] = role
    else:
        GRID_ROLES.pop(cid, None)


def role_kb(cid: int):
    kb = InlineKeyboardBuilder()
    for r, t in ROLE_LABEL.items():
        kb.button(text=("✅ " if GRID_ROLES.get(cid) == r else "") + t, callback_data=f"gr_{cid}_{r}")
    kb.button(text="🚫 Без типа", callback_data=f"gr_{cid}_none")
    kb.adjust(1)
    return kb.as_markup()


@router.message(Command("grid", "сетка"))
async def cmd_grid(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID:
        return
    words = (cmd.args or "").split()
    if words and words[0].lower() in ("убрать", "удалить", "del", "remove"):
        ids = [x for x in words[1:] if x.lstrip("-").isdigit()] or ([str(m.chat.id)] if m.chat.type != "private" else [])
        if not ids:
            return await m.reply("Укажи ID: «сетка убрать -100123» (ID видны в «/сетка» в личке).")
        for x in ids:
            GRID.discard(int(x))
            GRID_ROLES.pop(int(x), None)
            cur.execute("DELETE FROM grid WHERE chat_id=%s", (int(x),))
            if main_chat() == int(x):
                set_main_chat(0)
        conn.commit()
        return await m.reply(f"🦇 Убрал из сетки: {', '.join(ids)}. Теперь там бот говорит как обычно.")
    ids = [x for x in words if x.lstrip("-").isdigit()]
    if not ids and m.chat.type != "private":
        ids = [str(m.chat.id)]
    for x in ids:
        GRID.add(int(x))
        cur.execute("INSERT INTO grid(chat_id) VALUES(%s) ON CONFLICT DO NOTHING", (int(x),))
    conn.commit()
    mc = main_chat()
    lines = [
        f"{'⭐' if c == mc else '▫️'} {esc(await chat_title(c))} <code>{c}</code> · {ROLE_LABEL.get(GRID_ROLES.get(c), 'тип не задан')}"
        for c in sorted(GRID)
    ]
    await m.reply(
        f"🦇 <b>Сетка: {len(GRID)}</b>\n"
        + ("\n".join(lines) or "—")
        + "\n\n<i>Тип беседы (ролевая / флуд = главная / админ-группа / анкеты): «роль_беседы». Без типа бот молчит и только банит.</i>"
    )


@router.message(Command("main", "главная", "главная_беседа", "основная"))
async def cmd_main(m: types.Message, cmd: CommandObject = None):
    if not m.from_user or m.from_user.id != OWNER_ID:
        return
    a = ((cmd.args if cmd else "") or "").strip().lower()
    if a in ("сброс", "снять", "off", "0"):
        old = main_chat()
        if old:
            set_chat_role(old, "")
        else:
            set_main_chat(0)
        return await m.reply("🦇 Главная (флуд) снята: бот теперь молчит во всех беседах сетки, кроме админ-группы.")
    target = None
    if a in ("тут", "здесь", "эта", "эту", "here") and m.chat.type != "private":
        target = m.chat.id
    elif a.lstrip("-").isdigit():
        target = int(a)
    if target is not None:
        set_chat_role(target, "flood")
        return await m.reply(
            f"⭐ Главная беседа (флуд): <b>{esc(await chat_title(target))}</b>\n"
            f"Только тут бот говорит. В остальных беседах сетки ({max(0, len(GRID) - 1)}) он молчит и умеет только банить (в ролевой ещё читает «#»)."
        )
    chats = set(GRID)
    if m.chat.type != "private":
        chats.add(m.chat.id)
    if not chats:
        return await m.reply("🦇 Сетка пуста. Добавь беседы: «сетка» в беседе или «сетка <id>».")
    kb = InlineKeyboardBuilder()
    mc = main_chat()
    for c in sorted(chats):
        kb.button(text=("⭐ " if c == mc else "") + (await chat_title(c))[:40], callback_data=f"gm_{c}")
    if mc:
        kb.button(text="🚫 Снять главную", callback_data="gm_0")
    kb.adjust(1)
    await m.reply(
        "⭐ <b>Главная беседа сетки = флуд</b>\nТолько в ней бот говорит. "
        "В остальных беседах сетки он молчит и умеет только банить.\nВыбери:",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.regexp(r"^gm_-?\d+$"))
async def main_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer("Это решает создатель.", show_alert=True)
    cid = int(c.data[3:])
    if cid:
        set_chat_role(cid, "flood")
    else:
        old = main_chat()
        if old:
            set_chat_role(old, "")
    txt = (
        f"⭐ Главная беседа (флуд): <b>{esc(await chat_title(cid))}</b>\nТолько тут бот говорит."
        if cid
        else "🦇 Главная (флуд) снята: бот молчит во всех беседах сетки, кроме админ-группы."
    )
    try:
        await c.message.edit_text(txt)
    except Exception:
        pass
    await c.answer("Готово")


@router.message(Command("chatrole", "роль_беседы", "тип_беседы"))
async def cmd_chatrole(m: types.Message, cmd: CommandObject = None):
    if not m.from_user or m.from_user.id != OWNER_ID:
        return
    a = ((cmd.args if cmd else "") or "").strip().lower().split()
    if m.chat.type != "private":
        cid = m.chat.id
        if a and a[0] in ROLE_WORDS:
            set_chat_role(cid, ROLE_WORDS[a[0]])
            return await m.reply(f"🦇 Тип беседы: {ROLE_LABEL.get(GRID_ROLES.get(cid), 'не задан')}.")
        return await m.reply(f"🦇 <b>Тип этой беседы</b>\n\n{ROLE_HELP}", reply_markup=role_kb(cid))
    if len(a) == 2 and a[0].lstrip("-").isdigit() and a[1] in ROLE_WORDS:
        set_chat_role(int(a[0]), ROLE_WORDS[a[1]])
        return await m.reply(f"🦇 {esc(await chat_title(int(a[0])))}: {ROLE_LABEL.get(GRID_ROLES.get(int(a[0])), 'тип не задан')}.")
    if not GRID:
        return await m.reply("🦇 Сетка пуста. Напиши «роль_беседы» прямо в нужной беседе или добавь её: «сетка».")
    kb = InlineKeyboardBuilder()
    for c in sorted(GRID):
        kb.button(
            text=f"{(await chat_title(c))[:30]} · {ROLE_LABEL.get(GRID_ROLES.get(c), 'тип не задан')}",
            callback_data=f"gc_{c}",
        )
    kb.adjust(1)
    await m.reply(f"🦇 <b>Какой беседе задать тип?</b>\n\n{ROLE_HELP}", reply_markup=kb.as_markup())


@router.callback_query(F.data.regexp(r"^gc_-?\d+$"))
async def chatrole_pick_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer("Это решает создатель.", show_alert=True)
    cid = int(c.data[3:])
    await c.answer()
    try:
        await c.message.edit_text(
            f"🦇 <b>{esc(await chat_title(cid))}</b>: какой тип?\n\n{ROLE_HELP}", reply_markup=role_kb(cid)
        )
    except Exception:
        pass


@router.callback_query(F.data.regexp(r"^gr_-?\d+_(rp|flood|admin|anketa|none)$"))
async def chatrole_set_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer("Это решает создатель.", show_alert=True)
    _, cid, role = c.data.split("_", 2)
    cid = int(cid)
    set_chat_role(cid, "" if role == "none" else role)
    await c.answer("Готово")
    try:
        await c.message.edit_text(
            f"🦇 <b>{esc(await chat_title(cid))}</b>: {ROLE_LABEL.get(GRID_ROLES.get(cid), 'тип не задан')}"
        )
    except Exception:
        pass


@router.message(Command("globalban", "глобан"))
async def cmd_globalban(m: types.Message, cmd: CommandObject = None):
    if m.from_user.id != OWNER_ID:
        return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r:
        return
    for cid in GRID | {m.chat.id}:
        try:
            await bot.ban_chat_member(cid, r[0])
        except Exception:
            pass
    await m.reply(f"🦇 {mention(r[0], r[1])} забанен по всей сетке.")


@router.message(Command("globalunban", "глоразбан"))
async def cmd_globalunban(m: types.Message, cmd: CommandObject = None):
    if m.from_user.id != OWNER_ID:
        return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r:
        return
    for cid in GRID | {m.chat.id}:
        try:
            await bot.unban_chat_member(cid, r[0], only_if_banned=True)
        except Exception:
            pass
    await m.reply(f"🐰 {mention(r[0], r[1])} разбанен по всей сетке.")
