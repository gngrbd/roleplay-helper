import asyncio
import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import DAY, MSG_NORM_WEEK, NEW_DAYS, OWNER_ID, POST_MIN_LEN, POST_NORM
from core.db import conn, cur
from core.utils import (
    LAST_MSG,
    NO_RIGHTS,
    POST_TAG_RE,
    UNKNOWN_AT,
    admin_ids,
    bind_tag,
    bot,
    ensure_user,
    esc,
    fmt_ts,
    full_perms,
    get_user,
    is_admin,
    is_silent,
    main_chat,
    mention,
    name_of,
    norm_tag,
    pick_target,
    reply_lines,
    resolve,
    send_lines,
    tag_disp,
    tag_owner,
    to_staff,
    user_handle,
    user_tags,
)
from handlers.profile import week_msgs_map

router = Router()


def cleanup_active(chat_id: int) -> bool:
    cur.execute("SELECT 1 FROM cleanup_state WHERE chat_id=%s", (chat_id,))
    return cur.fetchone() is not None


def cleanup_groups(chat_id: int, admins: set[int]) -> dict[str, list[str]]:
    now = time.time()
    g = {"ok": [], "posts": [], "new": [], "rest": []}
    wm = week_msgs_map(chat_id)
    cur.execute(
        "SELECT user_id,tg_name,rp_nick,post_count,rest_until,joined,tag FROM users "
        "WHERE chat_id=%s AND left_chat=0",
        (chat_id,),
    )
    for uid, name, nick, posts, rest, joined, tg in cur.fetchall():
        if uid in admins:
            continue
        msgs = wm.get(uid, 0)
        stat = (
            f"{mention(uid, name, nick)}{f' «{esc(tg)}»' if tg else ''} — "
            f"посты {posts}/{POST_NORM}, сообщения {msgs}/{MSG_NORM_WEEK}"
        )
        if now - (joined or 0) < NEW_DAYS * DAY:
            g["new"].append(stat)
        elif rest > now:
            g["rest"].append(stat)
        elif posts >= POST_NORM and msgs >= MSG_NORM_WEEK:
            g["ok"].append(stat)
        else:
            partial = (0 < posts < POST_NORM) or (0 < msgs < MSG_NORM_WEEK)
            g["posts"].append(stat + (" ⚠️ варн" if partial else ""))
    return g


async def send_cleanup_report(chat_id: int, preview: bool = False):
    admins = await admin_ids(chat_id) or {OWNER_ID}
    g = cleanup_groups(chat_id, admins)
    head = (
        f"🧹 <b>Чистка. Итоги недели{' (предварительно)' if preview else ''}</b>\n"
        f"Норма: {POST_NORM} поста (свой #хештег, «+пост» или вручную) и {MSG_NORM_WEEK} сообщений в неделю. "
        f"Админы не учитываются; нью и рестники показаны отдельно и в «недобрали» не попадают."
    )
    lines = []
    for title, key in (
        ("✅ Набрали норму", "ok"),
        ("📝 Недобрали", "posts"),
        (f"🆕 Нью (в беседе до {NEW_DAYS} дн.)", "new"),
        ("🛌 В ресте (не засчитываются)", "rest"),
    ):
        lines.append(f"\n<b>{title} ({len(g[key])}):</b>")
        lines += ["• " + x for x in g[key]] or ["—"]
    lines.append(
        "\n⚠️ — кандидаты на варн (набрана только часть нормы). Варн выдаёт админ: «варн» ответом или @ником.\n"
        "Засчитать забытый пост: «пост» ответом на игрока. Обновить итоги: «чистка итог». Закончить: «чистка конец»."
    )
    await send_lines(chat_id, head, lines)


async def start_cleanup(chat_id: int) -> bool:
    if cleanup_active(chat_id):
        return False
    admins = await admin_ids(chat_id)
    if admins is None:
        return False
    admins.discard(bot.id)
    ids = sorted(admins)
    hidden = lambda b: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in b)
    batches = [ids[i : i + 30] for i in range(0, len(ids), 30)] or [[]]
    for n, b in enumerate(batches):
        await bot.send_message(
            chat_id,
            ("🧹 <b>Время чистки.</b>\nАдмин состав, созыв! Закрываю чат и показываю итоги недели." if n == 0 else "🪽")
            + hidden(b),
        )
        if n < len(batches) - 1:
            await asyncio.sleep(1.5)
    perms = "NOLOCK"
    try:
        chat = await bot.get_chat(chat_id)
        saved = chat.permissions.model_dump_json(exclude_none=True) if chat.permissions else ""
        await bot.set_chat_permissions(chat_id, types.ChatPermissions(can_send_messages=False))
        perms = saved
        await bot.send_message(chat_id, "🔒 Чат закрыт: пишут только админы.")
    except Exception as e:
        await bot.send_message(chat_id, f"🪽 Не смог закрыть чат: {esc(e)}{NO_RIGHTS}")
    cur.execute(
        "INSERT INTO cleanup_state(chat_id,started,perms) VALUES(%s,%s,%s) "
        "ON CONFLICT (chat_id) DO UPDATE SET started=EXCLUDED.started, perms=EXCLUDED.perms",
        (chat_id, time.time(), perms),
    )
    conn.commit()
    await send_cleanup_report(chat_id)
    return True


async def end_cleanup(chat_id: int) -> bool:
    cur.execute("SELECT perms FROM cleanup_state WHERE chat_id=%s", (chat_id,))
    r = cur.fetchone()
    if not r:
        return False
    if r[0] != "NOLOCK":
        try:
            await bot.set_chat_permissions(
                chat_id, types.ChatPermissions.model_validate_json(r[0]) if r[0] else full_perms()
            )
        except Exception as e:
            await bot.send_message(
                chat_id,
                f"🪽 Не смог открыть чат: {esc(e)}{NO_RIGHTS}\nОткрой вручную и повтори «чистка конец».",
            )
            return False
    cur.execute("UPDATE users SET post_count=0,flood_count=0 WHERE chat_id=%s", (chat_id,))
    cur.execute("DELETE FROM cleanup_state WHERE chat_id=%s", (chat_id,))
    conn.commit()
    await bot.send_message(chat_id, "🔓 Чистка закончена. Чат открыт, счётчики недели обнулены. Новая неделя пошла.")
    return True


@router.message(Command("cleanup", "чистка"))
async def cmd_cleanup(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    cid = m.chat.id
    sub = (cmd.args or "").strip().lower()
    active = cleanup_active(cid)
    if sub in ("конец", "end", "стоп", "завершить", "финиш"):
        if not active:
            return await m.reply("🦇 Чистка не идёт.")
        return await end_cleanup(cid)
    if sub in ("итог", "итоги", "статус", "report") or (active and not sub):
        return await send_cleanup_report(cid, preview=not active)
    if active:
        return await m.reply("🦇 Чистка уже идёт. «чистка итог» — показать итоги, «чистка конец» — закончить.")
    if not await start_cleanup(cid):
        await m.reply("🪽 Не получилось начать чистку.")


@router.message(Command("закрыть"))
async def cmd_close(m: types.Message, cmd: CommandObject):
    if (cmd.args or "").strip().lower().startswith("чистк"):
        await cmd_cleanup(m, CommandObject(prefix="/", command="чистка", args="конец"))


# ---------- Учёт постов (+пост и #хештег) ----------
def count_post_message(cid: int, msg_id: int) -> bool:
    cur.execute("INSERT INTO counted_posts(chat_id,message_id) VALUES(%s,%s) ON CONFLICT DO NOTHING", (cid, msg_id))
    conn.commit()
    return cur.rowcount == 1


def msg_link(chat, msg_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{msg_id}"
    s = str(chat.id)
    return f"https://t.me/c/{s[4:]}/{msg_id}" if s.startswith("-100") else ""


async def notify_owner_post(chat, user: types.User, tag_txt: str, posts: int, msg_id: int):
    link = msg_link(chat, msg_id)
    try:
        await to_staff(
            f"📝 Пост засчитан: {mention(user.id, user.full_name)}{tag_txt}\n"
            f"Норма: {posts}/{POST_NORM}\nЧат: {esc(chat.title)}" + (f"\n{link}" if link else ""),
            disable_web_page_preview=True,
        )
    except Exception:
        pass


async def hashtag_post(m: types.Message):
    u = m.from_user
    text = m.text or m.caption or ""
    if not u or u.is_bot or not text or text.startswith("/"):
        return
    src = m.chat.id
    mc = main_chat()
    target = mc or src
    for tg in {norm_tag(x) for x in POST_TAG_RE.findall(text)}:
        cur.execute("SELECT 1 FROM hashtags WHERE tag=%s AND user_id=%s", (tg, u.id))
        if not cur.fetchone():
            continue
        if target != src:
            try:
                if (await bot.get_chat_member(target, u.id)).status in ("left", "kicked"):
                    return
            except Exception:
                return
        if not count_post_message(src, m.message_id):
            return
        ensure_user(target, u)
        cur.execute("UPDATE users SET post_count=post_count+1 WHERE chat_id=%s AND user_id=%s", (target, u.id))
        conn.commit()
        await notify_owner_post(
            m.chat,
            u,
            f" (#{tg}{' → в главную' if target != src else ''})",
            get_user(target, u.id)[7],
            m.message_id,
        )
        return


async def anketa_chat_post(m: types.Message):
    """Беседа с типом «анкеты»: молча запоминает #хештег, автора и ссылку, и сообщает админам."""
    u = m.from_user
    text = m.text or m.caption or ""
    if not u or u.is_bot or not text:
        return
    tags = [norm_tag(x) for x in POST_TAG_RE.findall(text)]
    if not tags:
        return
    link = msg_link(m.chat, m.message_id)
    saved = []
    for tg in dict.fromkeys(tags):
        o = tag_owner(tg)
        uid = o[0] if o else u.id
        un = (o[1] if o and o[1] else "") or user_handle(uid) or (f"@{u.username}" if u.username else "")
        cur.execute(
            "INSERT INTO anketa_posts(chat_id,message_id,tag,user_id,username,posted_by,link,created) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (chat_id,message_id,tag) DO NOTHING",
            (m.chat.id, m.message_id, tg, uid, un, u.id, link, time.time()),
        )
        if cur.rowcount == 1:
            saved.append((tg, uid, un))
    conn.commit()
    if saved:
        lines = [f"#{esc(tag_disp(tg))} — {esc(un) or mention(uid, str(uid))}" for tg, uid, un in saved]
        await to_staff(
            f"📋 <b>Новая анкета в архиве</b>\n" + "\n".join(lines) + (f"\n{link}" if link else ""),
            disable_web_page_preview=True,
        )


@router.message(Command("addpost", "пост", "добавить_пост"))
async def cmd_addpost(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    args = (cmd.args or "").strip()
    if (
        await is_admin(cid, m.from_user.id)
        and not is_silent(cid)
        and (
            args
            or (
                m.reply_to_message
                and m.reply_to_message.from_user
                and m.reply_to_message.from_user.id != m.from_user.id
            )
        )
    ):
        uid, _, rest = pick_target(m, args, True)
        if uid == 0:
            return await m.reply(UNKNOWN_AT)
        if uid is None:
            return await m.reply("Ответом на сообщение игрока или @юзернеймом. Можно с числом: «пост 2» или «пост -1».")
        n = 1
        if rest.strip():
            try:
                n = int(rest.split()[0])
            except ValueError:
                return await m.reply("Число постов — цифрой.")
        if n == 0 or abs(n) > 10:
            return await m.reply("От -10 до 10, не ноль.")
        if not get_user(cid, uid):
            return await m.reply(UNKNOWN_AT)
        cur.execute(
            "UPDATE users SET post_count=GREATEST(0,post_count+%s) WHERE chat_id=%s AND user_id=%s",
            (n, cid, uid),
        )
        conn.commit()
        return await m.reply(
            f"📝 {name_of(cid, uid)}: {'пост засчитан' if n > 0 else 'пост снят'}. "
            f"Теперь {get_user(cid, uid)[7]}/{POST_NORM}."
        )

    u = m.from_user
    r = m.reply_to_message
    if r and r.from_user and r.from_user.id == u.id:
        mid, text = r.message_id, (r.text or r.caption or "")
    elif r:
        return await m.reply("📝 Засчитать можно только свой пост.")
    else:
        last = LAST_MSG.get((cid, u.id))
        if not last:
            return await m.reply(
                "📝 «+пост» — ответом на свой пост или сразу после него: засчитаю твоё последнее сообщение."
            )
        mid, text = last
    if POST_MIN_LEN and len(text) < POST_MIN_LEN:
        return await m.reply(f"📝 Слишком короткий пост (нужно от {POST_MIN_LEN} символов).")
    target = main_chat() or cid
    if target != cid:
        try:
            if (await bot.get_chat_member(target, u.id)).status in ("left", "kicked"):
                return await m.reply("📝 Тебя нет в главной беседе сетки.")
        except Exception:
            return await m.reply("📝 Не смог проверить тебя в главной беседе.")
    if not count_post_message(cid, mid):
        return await m.reply("📝 Этот пост уже засчитан.")
    ensure_user(target, u)
    cur.execute("UPDATE users SET post_count=post_count+1 WHERE chat_id=%s AND user_id=%s", (target, u.id))
    conn.commit()
    posts = get_user(target, u.id)[7]
    await m.reply(f"📝 Пост засчитан. Теперь {posts}/{POST_NORM}.")
    await notify_owner_post(m.chat, u, " (+пост" + (" → в главную)" if target != cid else ")"), posts, mid)


# ---------- Хештеги и Картотека ----------
@router.message(Command("hashtags", "хештеги"))
async def cmd_hashtags(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" and m.from_user.id != OWNER_ID:
        return
    args = ((cmd.args if cmd else "") or "").strip()
    if args and m.chat.type != "private":
        tid, tname, _ = pick_target(m, args, True)
        if tid == 0:
            return await m.reply(UNKNOWN_AT)
        if tid:
            tags = user_tags(tid)
            return await m.reply(
                f"🔖 Хештеги {mention(tid, tname)}: " + (" ".join("#" + esc(tag_disp(t)) for t in tags) or "нет.")
            )
    cur.execute("SELECT tag,user_id,COALESCE(username,'') FROM hashtags ORDER BY tag")
    rows = cur.fetchall()
    if not rows:
        return await m.reply("🔖 Хештегов пока нет.")
    lines = [f"• #{esc(tag_disp(tg))} — {esc(un) or mention(uid, str(uid))}" for tg, uid, un in rows]
    await reply_lines(m, f"🔖 <b>Хештеги ({len(rows)}):</b>", lines)


@router.message(Command("hashtag", "хештег"))
async def cmd_hashtag(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    if not await is_admin(m.chat.id, m.from_user.id):
        return await m.reply("Только админ.")
    args = ((cmd.args if cmd else "") or "").strip()
    if not args:
        return await m.reply("🔖 «хештег #тег @ник» — привязать. «хештег убрать #тег» — отвязать. «хештеги» — список.")
    low = args.lower()
    if low.startswith(("убрать", "удалить", "снять")):
        tg = norm_tag(args.split(None, 1)[1] if " " in args else "")
        if not tg:
            return await m.reply("Укажи хештег: «хештег убрать #тег».")
        cur.execute("DELETE FROM hashtags WHERE tag=%s", (tg,))
        conn.commit()
        return await m.reply(f"🔖 Хештег #{esc(tg)} удалён." if cur.rowcount else "🔖 Такого хештега нет.")
    mm = POST_TAG_RE.search(args)
    if not mm:
        return await m.reply("Укажи хештег с #: «хештег #Иван @ник».")
    tg = norm_tag(mm.group(1))
    rest = (args[: mm.start()] + " " + args[mm.end() :]).strip()
    r = await resolve(m, rest)
    if not r:
        return
    uid, name, _ = r
    if not bind_tag(tg, uid, user_handle(uid)):
        return await m.reply(f"🪽 Хештег #{esc(tg)} уже занят другим игроком.")
    await m.reply(f"🔖 Хештег #{esc(tag_disp(tg))} закреплён за {mention(uid, name)}.")


def _kartoteka_page(rows, i: int):
    n = len(rows)
    i %= n
    _, tag, uid, un, link, created = rows[i]
    text = (
        f"📂 <b>Картотека анкет</b> · {i + 1}/{n}\n\n"
        f"🔖 <b>#{esc(tag_disp(tag))}</b>\n"
        f"👤 {esc(un) or mention(uid, str(uid))}\n"
        f"📅 {fmt_ts(created)}"
        + (f"\n🔗 <a href='{esc(link)}'>Открыть анкету</a>" if link else "")
    )
    kb = InlineKeyboardBuilder()
    if n > 1:
        kb.row(
            types.InlineKeyboardButton(text="◀", callback_data=f"kt_{(i - 1) % n}"),
            types.InlineKeyboardButton(text=f"{i + 1}/{n}", callback_data="noop"),
            types.InlineKeyboardButton(text="▶", callback_data=f"kt_{(i + 1) % n}"),
        )
    return text, kb.as_markup() if n > 1 else None


@router.message(Command("kartoteka", "картотека", "архив", "архив_анкет"))
async def cmd_kartoteka(m: types.Message, cmd: CommandObject = None):
    if m.chat.type != "private" and not await is_admin(m.chat.id, m.from_user.id):
        return
    if m.chat.type == "private" and m.from_user.id != OWNER_ID:
        return
    cur.execute("SELECT id,tag,user_id,username,link,created FROM anketa_posts ORDER BY id DESC")
    rows = cur.fetchall()
    if not rows:
        return await m.reply("📂 В картотеке пока пусто.")
    q = ((cmd.args if cmd else "") or "").strip()
    idx = 0
    if q:
        ql = norm_tag(q)
        for k, r in enumerate(rows):
            if r[1] == ql or ql in (r[3] or "").lower():
                idx = k
                break
    text, kb = _kartoteka_page(rows, idx)
    await m.reply(text, reply_markup=kb, disable_web_page_preview=True)


@router.callback_query(F.data.regexp(r"^kt_\d+$"))
async def kartoteka_cb(c: types.CallbackQuery):
    if c.message.chat.type != "private" and not await is_admin(c.message.chat.id, c.from_user.id):
        return await c.answer("Только админы.", show_alert=True)
    cur.execute("SELECT id,tag,user_id,username,link,created FROM anketa_posts ORDER BY id DESC")
    rows = cur.fetchall()
    if not rows:
        return await c.answer("Картотека пуста.", show_alert=True)
    await c.answer()
    text, kb = _kartoteka_page(rows, int(c.data[3:]))
    try:
        await c.message.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass
