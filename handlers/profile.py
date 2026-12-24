import datetime
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject

from config import (
    BUNKER_MAX,
    BUNKER_MIN,
    DAY,
    INACTIVE_KICK_DAYS,
    INACTIVE_REMIND_DAYS,
    MAFIA_MAX,
    MAFIA_MIN,
    MSG_NORM_WEEK,
    MSK,
    NEW_DAYS,
    POST_NORM,
    TAG_SELF,
    WARN_LIMIT,
)
from core.db import conn, cur
from core.utils import (
    EMOJI_RE,
    HR,
    MEDALS,
    UNKNOWN_AT,
    admin_ids,
    awards_of,
    bar,
    clip,
    days_word,
    emojify,
    ensure_user,
    esc,
    fmt_n,
    fmt_ts,
    get_user,
    is_admin,
    mention,
    month_start_str,
    name_of,
    pick_target,
    plain_name,
    rich,
    sec,
    set_field,
    tag_of,
    tags_line,
    tg_set_tag,
    today_str,
    vis_len,
    week_start_str,
)

router = Router()

PERIOD_TITLE = {"day": "сегодня", "week": "за неделю", "month": "за месяц", "all": "за всё время"}


def msg_counts(cid: int, uid: int):
    cur.execute(
        "SELECT COALESCE(SUM(CASE WHEN day=%s THEN cnt END),0),"
        "COALESCE(SUM(CASE WHEN day>=%s THEN cnt END),0),"
        "COALESCE(SUM(CASE WHEN day>=%s THEN cnt END),0),"
        "COALESCE(SUM(cnt),0) FROM msg_stats WHERE chat_id=%s AND user_id=%s",
        (today_str(), week_start_str(), month_start_str(), cid, uid),
    )
    return cur.fetchone()


def week_msgs_map(cid: int) -> dict[int, int]:
    cur.execute(
        "SELECT user_id,SUM(cnt) FROM msg_stats WHERE chat_id=%s AND day>=%s GROUP BY user_id",
        (cid, week_start_str()),
    )
    return dict(cur.fetchall())


def get_banner(uid: int) -> str:
    cur.execute("SELECT file_id FROM banners WHERE user_id=%s", (uid,))
    r = cur.fetchone()
    return r[0] if r else ""


@router.message(Command("banner", "баннер"))
async def cmd_banner(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    a = ((cmd.args if cmd else "") or "").strip().lower()
    if a in ("убрать", "удалить", "снять", "сброс"):
        cur.execute("DELETE FROM banners WHERE user_id=%s", (m.from_user.id,))
        conn.commit()
        return await m.reply("🦇 Баннер снят.")
    ph = (m.reply_to_message.photo if m.reply_to_message else None) or m.photo
    if not ph:
        return await m.reply(
            "🖼 Ответь командой «баннер» на фото, и оно станет баннером твоего профиля. «баннер убрать» — снять."
        )
    cur.execute(
        "INSERT INTO banners(user_id,file_id) VALUES(%s,%s) "
        "ON CONFLICT (user_id) DO UPDATE SET file_id=EXCLUDED.file_id",
        (m.from_user.id, ph[-1].file_id),
    )
    conn.commit()
    await m.reply("🖼 Баннер установлен. Смотри в «профиль».")


@router.message(
    F.photo,
    F.caption.lower().startswith(("баннер", "/баннер", "/banner")),
    F.chat.type.in_({"group", "supergroup"}),
)
async def banner_caption(m: types.Message):
    await cmd_banner(m, None)


@router.message(Command("profile", "профиль", "info", "инфо", "кто_ты"))
@router.message(F.text.lower().startswith(("логос кто я", "лог кто я", "кто я", "логос кто ты", "лог кто ты", "кто ты")))
async def profile(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    if cmd is not None:
        args = cmd.args or ""
    else:
        import re
        args = re.sub(r"(?i)^\s*(?:(?:логос|лог)\s+)?кто\s+(?:я|ты)\s*", "", m.text or "")
    rt = m.reply_to_message
    if rt and rt.from_user and rt.from_user.is_bot and not args.strip():
        return await m.reply("Я не веду досье на ботов.")
    tid, _, _ = pick_target(m, args, True)
    if tid == 0:
        return await m.reply(UNKNOWN_AT)
    if tid is None:
        ensure_user(cid, m.from_user)
        tid = m.from_user.id
    u = get_user(cid, tid)
    if not u:
        return await m.reply(UNKNOWN_AT)

    from handlers.economy import active_loan, score_label
    from handlers.moderation import count_warns
    from handlers.relations import bond_top_line, sorols_of, spouse_of

    now = time.time()
    mc = msg_counts(cid, tid)
    tg = tag_of(cid, tid)
    cur.execute(
        "SELECT credit_score,bankrupt_until,job,joined FROM users WHERE chat_id=%s AND user_id=%s",
        (cid, tid),
    )
    cs, bk, job, joined = cur.fetchone()
    loan = active_loan(cid, tid)
    aw = awards_of(cid, tid)

    flags = "  ·  🆕 <b>нью</b>" if joined and now - joined < NEW_DAYS * DAY else ""
    L = [f"🦇 <b>ПРОФИЛЬ</b>{flags}", HR, f"👤 <b>{mention(tid, u[0], u[1])}</b>"]
    badges = [
        x
        for x in (
            (f"🎖 {esc(u[15])}" if u[15] else ""),
            (f"🏷 {esc(tg)}" if tg else ""),
            (f"⭐ {esc(u[16])}" if u[16] else ""),
        )
        if x
    ]
    if badges:
        L.append("  ·  ".join(badges))
    meta = [
        x
        for x in ((f"🎂 {esc(u[13])}" if u[13] else ""), (f"🏙 {esc(u[14])}" if u[14] else ""))
        if x
    ]
    if meta:
        L.append("  ·  ".join(meta))
    ht = tags_line(tid)
    if ht:
        L.append(f"🔖 {ht}")
    if u[12]:
        L.append(f"<i>«{esc(u[12])}»</i>")

    anketa = "✅ принята" if u[3] else f"⏳ ещё {days_word(max(0, (u[2] - now) // DAY))}"
    L += [
        "",
        sec(
            "📊 <b>АКТИВНОСТЬ</b>",
            f"💬 сегодня <b>{mc[0]}</b>  ·  месяц <b>{mc[2]}</b>  ·  всего <b>{fmt_n(mc[3])}</b>",
            f"📅 неделя  {bar(mc[1], MSG_NORM_WEEK)}  <b>{mc[1]}/{MSG_NORM_WEEK}</b>",
            f"📝 посты   {bar(u[7], POST_NORM)}  <b>{u[7]}/{POST_NORM}</b>",
            f"📋 анкета: {anketa}",
        ),
    ]

    fin = [
        f"🦇 <b>{fmt_n(u[18])}</b> логсов  ·  ⭐ реп. <b>{u[19]}</b>",
        f"💼 {esc(job) if job else 'безработный'}  ·  🏦 рейтинг <b>{cs}</b> ({score_label(cs)})",
    ]
    if loan:
        fin.append(f"📉 долг <b>{fmt_n(loan[2])}</b> до {fmt_ts(loan[4])}" + (" ⚠️ просрочен" if loan[4] < now else ""))
    if bk > now:
        fin.append(f"🏴 банкрот до {fmt_ts(bk)}")
    L += ["", sec("💰 <b>ФИНАНСЫ</b>", *fin)]

    sp = spouse_of(cid, tid)
    ss = sorols_of(cid, tid)
    L += [
        "",
        sec(
            "💞 <b>ОТНОШЕНИЯ</b>",
            f"💍 брак: {name_of(cid, sp) if sp else '—'}",
            f"🦇 соролы: {', '.join(name_of(cid, x) for x in ss) if ss else '—'}",
            "🤝 " + bond_top_line(cid, tid).replace("Лучшие отношения: ", "лучшая связь: "),
        ),
    ]
    if aw:
        L += ["", sec("🏆 <b>НАГРАДЫ</b>", " · ".join(esc(a) for a in aw))]

    status = []
    if u[4] > now:
        status.append(f"🛌 рест до {fmt_ts(u[4])}")
    wn = count_warns(cid, tid)
    if wn:
        status.append(f"⚠️ варны {wn}/{WARN_LIMIT}")
    if status:
        L += ["", "  ·  ".join(status)]

    text = "\n".join(L)
    banner = get_banner(tid)
    if banner:
        try:
            if len(text) <= 1024:
                return await m.reply_photo(banner, caption=text)
            await m.reply_photo(banner)
        except Exception:
            pass
    await m.reply(text)


async def set_profile(m: types.Message, cmd: CommandObject, field: str, limit: int, ok: str, default=None):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, field, clip(cmd.args or default or "", limit))
    await m.reply(ok)


@router.message(Command("bio", "био", "о_себе", "описание"))
async def bio(m: types.Message, cmd: CommandObject):
    await set_profile(m, cmd, "bio", 300, "🦇 Записал. Наверное, это важно. Или нет.")


@router.message(Command("birthday", "др"))
async def bday(m: types.Message, cmd: CommandObject):
    await set_profile(m, cmd, "birthday", 30, "🦇 ДР записан. Поздравлю. Может быть.")


@router.message(Command("city", "город"))
async def city(m: types.Message, cmd: CommandObject):
    await set_profile(m, cmd, "city", 60, "🦇 Город записан.")


@router.message(Command("nick", "ник"))
async def nick_cmd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    ensure_user(cid, m.from_user)
    admin = await is_admin(cid, m.from_user.id)
    uid, text = m.from_user.id, emojify(m, cmd.args)
    if admin:
        t_uid, _, rest = pick_target(m, cmd.args)
        if t_uid == 0:
            return await m.reply(UNKNOWN_AT)
        if t_uid:
            uid, text = t_uid, emojify(m, rest)
    if vis_len(text) > 60:
        return await m.reply("Ник — до 60 символов.")
    set_field(cid, uid, "rp_nick", text)
    await m.reply(f"🦇 Ник: {rich(text)}. Теперь в РП-действиях он." if text else "🦇 Ник сброшен.")


@router.message(Command("title", "титул"))
async def title_cmd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    if not await is_admin(m.chat.id, m.from_user.id):
        return await m.reply("Только модер.")
    uid, name, text = pick_target(m, cmd.args)
    if uid == 0:
        return await m.reply(UNKNOWN_AT)
    if uid is None:
        ensure_user(m.chat.id, m.from_user)
        uid, name = m.from_user.id, m.from_user.full_name
    text = clip(text, 60)
    set_field(m.chat.id, uid, "title", text)
    await m.reply(
        f"🪽 {mention(uid, name)} получает титул: {esc(text)}."
        if text
        else f"🪽 У {mention(uid, name)} больше нет титула."
    )


@router.message(Command("tag", "тег"))
async def tag_cmd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    ensure_user(cid, m.from_user)
    admin = await is_admin(cid, m.from_user.id)
    if not admin and not TAG_SELF:
        return await m.reply("Тег выдаёт модер.")
    uid, name, text = m.from_user.id, m.from_user.full_name, (cmd.args or "").strip()
    if admin:
        t_uid, t_name, text = pick_target(m, cmd.args)
        if t_uid == 0:
            return await m.reply(UNKNOWN_AT)
        if t_uid:
            uid, name = t_uid, t_name
    text = text.strip()
    if not text:
        return await m.reply(
            "🪽 «+тег Текст» — поставить (ответом или @ником — другому, модеру). «+тег снять» — убрать. До 16 символов, без эмодзи."
        )
    if text.lower() in ("снять", "убрать", "сброс", "-"):
        text = ""
    if len(text) > 16:
        return await m.reply(f"🪽 Тег — до 16 символов, у тебя {len(text)}.")
    if EMOJI_RE.search(text):
        return await m.reply("🪽 Эмодзи в теге нельзя — Телеграм не пропускает.")
    set_field(cid, uid, "tag", text)
    note = ""
    try:
        await tg_set_tag(cid, uid, text)
    except Exception as e:
        note = (
            f"\n⚠️ В Телеграме тег не встал ({esc(str(e)[:150])}). В топе он будет. "
            "Боту нужны права админа с «Управление тегами»; админам/создателю тег поставить нельзя."
        )
    await m.reply(
        (f"🪽 {mention(uid, name)} получает тег: <b>{esc(text)}</b>." if text else f"🪽 Тег {mention(uid, name)} убран.")
        + note
    )


# ---------- Статы, топы, список, неактив ----------
def _period(arg: str) -> str:
    a = (arg or "").strip().lower()
    if a.startswith("н"):
        return "week"
    if a.startswith("м"):
        return "month"
    if a.startswith(("в", "a", "а")):
        return "all"
    return "day"


@router.message(Command("stats", "статы", "стата", "me", "я"))
async def cmd_stats(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0:
        return await m.reply(UNKNOWN_AT)
    if tid is None:
        ensure_user(cid, m.from_user)
        tid = m.from_user.id
    u = get_user(cid, tid)
    if not u:
        return await m.reply(UNKNOWN_AT)
    from handlers.moderation import count_warns

    now = time.time()
    mc = msg_counts(cid, tid)
    rest = f"до {datetime.datetime.fromtimestamp(u[4], MSK).strftime('%d.%m')}" if u[4] > now else "нет"
    anketa = "🪽 принята" if u[3] else f"🪽 ещё {days_word(max(0, (u[2] - now) // DAY))}"
    await m.reply(
        f"📊 <b>{mention(tid, u[0], u[1])}</b>\nАнкета: {anketa}\n"
        f"Сообщения: сегодня {mc[0]} · неделя {mc[1]}/{MSG_NORM_WEEK} · месяц {mc[2]} · всего {mc[3]}\n"
        f"Посты: {u[7]}/{POST_NORM}\nРест: {rest}\nВарны: {count_warns(cid, tid)}\nБаланс: {fmt_n(u[18])} 🦇"
    )


def top_block(cid: int, title: str, rows, unit: str, subtitle: str = "", me=None) -> str:
    mx = max(rows[0][1], 1)
    out = [f"🏆 <b>{title}</b>"]
    if subtitle:
        out.append(f"<i>{subtitle}</i>")
    out.append(HR)
    for i, (uid, val, extra) in enumerate(rows[:3]):
        out += [
            f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b>{extra}",
            f"      ┗ {bar(val, mx)}  <b>{fmt_n(val)}</b> {unit}",
        ]
    rest = [
        f"<b>{i}.</b> {plain_name(cid, uid)}{extra} — <b>{fmt_n(val)}</b>"
        for i, (uid, val, extra) in enumerate(rows[3:10], 4)
    ]
    if rest:
        out += ["", "<blockquote>" + "\n".join(rest) + "</blockquote>"]
    if me:
        out += ["", f"👉 Ты на <b>{me[0]}</b> месте — <b>{fmt_n(me[2])}</b> {unit}"]
    return "\n".join(out)


def _extra(tag: str, rest: float, now: float) -> str:
    return (f" «{esc(tag)}»" if tag else "") + (" 🛌 в ресте" if rest > now else "")


def _my_place(rows_all, uid: int):
    for i, r in enumerate(rows_all, 1):
        if r[0] == uid:
            return (i, uid, r[1]) if i > 10 else None
    return None


@router.message(Command("top", "топ"))
async def cmd_top(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    arg = ((cmd.args if cmd else "") or "").strip().lower()
    now = time.time()
    me = m.from_user.id
    hint = "\n\n<i>топ дня · недели · месяца · вся · постов · игр</i>"
    if arg.startswith(("игр", "мафи", "game")):
        return await cmd_gametop(m)
    if arg.startswith("пост"):
        cur.execute(
            "SELECT user_id,post_count,rest_until,tag FROM users "
            "WHERE chat_id=%s AND left_chat=0 AND post_count>0 ORDER BY post_count DESC",
            (cid,),
        )
        allr = cur.fetchall()
        if not allr:
            return await m.reply("Постов пока нет." + hint)
        return await m.reply(
            top_block(
                cid,
                "ТОП ПО ПОСТАМ",
                [(u, p, _extra(tg, r, now)) for u, p, r, tg in allr[:10]],
                "пост.",
                f"неделя · норма {POST_NORM}",
                _my_place(allr, me),
            )
            + hint
        )
    per = _period(arg)
    cond, par = {
        "day": ("AND s.day=%s", [today_str()]),
        "week": ("AND s.day>=%s", [week_start_str()]),
        "month": ("AND s.day>=%s", [month_start_str()]),
        "all": ("", []),
    }[per]
    cur.execute(
        f"SELECT s.user_id,SUM(s.cnt) AS c,u.rest_until,u.tag "
        f"FROM msg_stats s JOIN users u ON u.chat_id=s.chat_id AND u.user_id=s.user_id "
        f"WHERE s.chat_id=%s AND u.left_chat=0 {cond} "
        f"GROUP BY s.user_id, u.rest_until, u.tag ORDER BY c DESC",
        [cid] + par,
    )
    allr = cur.fetchall()
    if not allr:
        return await m.reply("Пусто. Все молчат. Красота.")
    await m.reply(
        top_block(
            cid,
            "ТОП ПО СООБЩЕНИЯМ",
            [(u, c, _extra(tg, r, now)) for u, c, r, tg in allr[:10]],
            "сообщ.",
            PERIOD_TITLE[per],
            _my_place(allr, me),
        )
        + hint
    )


def mafia_rank(wins: int) -> str:
    for lim, name in ((50, "👑 Легенда"), (25, "🎖 Мастер"), (10, "🎯 Хитрец"), (3, "🎲 Игрок")):
        if wins >= lim:
            return name
    return "🌱 Новичок"


@router.message(Command("gametop", "игротоп", "гтоп", "топигр"))
async def cmd_gametop(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    me = m.from_user.id
    cur.execute(
        "SELECT s.user_id,s.games,s.wins FROM mafia_stats s "
        "JOIN users u ON u.user_id=s.user_id AND u.chat_id=%s AND u.left_chat=0 "
        "WHERE s.games>0 ORDER BY s.wins DESC, (1.0*s.wins/s.games) DESC, s.games ASC",
        (cid,),
    )
    allr = cur.fetchall()
    cur.execute(
        "SELECT s.user_id,s.games,s.wins FROM bunker_stats s "
        "JOIN users u ON u.user_id=s.user_id AND u.chat_id=%s AND u.left_chat=0 "
        "WHERE s.games>0 ORDER BY s.wins DESC, s.games ASC LIMIT 5",
        (cid,),
    )
    bun = cur.fetchall()
    mini = []
    for title, key in (("🐊 Крокодил", "croc"), ("🔤 Виселица", "hang"), ("❓ Викторина", "quiz")):
        cur.execute(
            "SELECT s.user_id,s.games,s.wins FROM game_stats s "
            "JOIN users u ON u.user_id=s.user_id AND u.chat_id=%s AND u.left_chat=0 "
            "WHERE s.game=%s AND s.games>0 ORDER BY s.wins DESC, s.games ASC LIMIT 3",
            (cid, key),
        )
        rows = cur.fetchall()
        if rows:
            mini.append((title, rows))
    if not allr and not bun and not mini:
        return await m.reply(
            "🎮 <b>ИГРОВОЙ ТОП</b>\n" + HR + "\nВ игры ещё никто не играл. Начни: «мафия создать» или «бункер создать»."
        )
    out = ["🎮 <b>ИГРОВОЙ ТОП</b>", "<i>🎭 Мафия · по победам</i>", HR]
    mx = max(allr[0][2], 1) if allr else 1
    if not allr:
        out.append("Пока никто не играл")
    for i, (uid, g, w) in enumerate(allr[:3]):
        out += [
            f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b>  ·  {mafia_rank(w)}",
            f"      ┗ {bar(w, mx)}  <b>{w}</b> поб. из {g}  ·  {round(100 * w / g)}%",
        ]
    rest = [
        f"<b>{i}.</b> {plain_name(cid, uid)} — <b>{w}</b> поб. · {g} игр · {round(100 * w / g)}%"
        for i, (uid, g, w) in enumerate(allr[3:10], 4)
    ]
    if rest:
        out += ["", "<blockquote>" + "\n".join(rest) + "</blockquote>"]
    place = next((i for i, r in enumerate(allr, 1) if r[0] == me), None)
    if place:
        out += ["", f"👉 Ты на <b>{place}</b> месте — {allr[place - 1][2]} поб. из {allr[place - 1][1]}"]
    if bun:
        out += ["", "<i>🏚 Бункер · по победам</i>", HR] + [
            f"{MEDALS[i] if i < 3 else str(i + 1) + '.'} <b>{plain_name(cid, uid)}</b> — <b>{w}</b> поб. из {g}"
            for i, (uid, g, w) in enumerate(bun)
        ]
    for title, rows in mini:
        out += ["", f"<i>{title} · по победам</i>", HR] + [
            f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b> — <b>{w}</b> поб. из {g}"
            for i, (uid, g, w) in enumerate(rows)
        ]
    out += [
        "",
        f"<i>Играть: «мафия создать» ({MAFIA_MIN}–{MAFIA_MAX}) · «бункер создать» ({BUNKER_MIN}–{BUNKER_MAX})</i>",
    ]
    await m.reply("\n".join(out))


@router.message(Command("list", "список"))
async def cmd_list(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id):
        return
    if ((cmd.args if cmd else "") or "").strip().lower().startswith("анкет"):
        from handlers.moderation import cmd_anketas
        return await cmd_anketas(m)
    wm = week_msgs_map(m.chat.id)
    cur.execute(
        "SELECT user_id,tg_name,rp_nick,anketa_done,post_count,rest_until FROM users WHERE chat_id=%s AND left_chat=0",
        (m.chat.id,),
    )
    rows = cur.fetchall()
    now = time.time()
    if not rows:
        return await m.reply("Пусто.")
    lines = [
        f"• {mention(u, n, nick)} — посты {p}/{POST_NORM}, сообщ. {wm.get(u, 0)}/{MSG_NORM_WEEK}, "
        f"{'🛌' if r > now else ''}{'📋' if not d else ''}"
        for u, n, nick, d, p, r in rows
    ]
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) > 3500:
            await m.answer(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await m.answer(chunk)


@router.message(Command("inactive", "неактив", "неактивы"))
async def cmd_inactive(m: types.Message):
    if m.chat.type == "private":
        return
    cid = m.chat.id
    now = time.time()
    admins = await admin_ids(cid) or set()
    cur.execute(
        "SELECT user_id,last_active,rest_until FROM users WHERE chat_id=%s AND left_chat=0 AND last_active>0",
        (cid,),
    )
    rows = sorted(
        ((uid, int((now - la) // DAY), rest) for uid, la, rest in cur.fetchall() if now - la >= DAY),
        key=lambda r: -r[1],
    )
    if not rows:
        return await m.reply("🦇 Неактивных нет. Все на месте. Подозрительно.")
    out = [
        "😴 <b>НЕАКТИВ</b>",
        f"<i>напоминание с {INACTIVE_REMIND_DAYS} дн., кик после {INACTIVE_KICK_DAYS} дн.</i>",
        HR,
    ]
    for uid, d, rest in rows[:40]:
        note = (
            " 👑"
            if uid in admins
            else " 🛌 рест"
            if rest > now
            else (
                f" ⚠️ кик через {days_word(max(0, INACTIVE_KICK_DAYS - d + 1))}"
                if d >= INACTIVE_KICK_DAYS - 1
                else " 🔔"
                if d >= INACTIVE_REMIND_DAYS
                else ""
            )
        )
        out.append(f"• {plain_name(cid, uid)} — <b>{days_word(d)}</b>{note}")
    if len(rows) > 40:
        out.append(f"…и ещё {len(rows) - 40}")
    await m.reply("\n".join(out))
