import html
import json
import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from config import DAY, MAX_DEFER_DAYS, MAX_REST_DAYS, OWNER_ID, REST_COOLDOWN_DAYS
from core.db import conn, cur
from core.utils import (
    bind_tag,
    bot,
    chat_title,
    clip,
    days_word,
    dm_safe,
    ensure_user,
    esc,
    fix_handle,
    fmt_ts,
    get_user,
    is_admin,
    is_silent,
    link_button,
    main_chat,
    mention,
    name_of,
    norm_tag,
    send_chunks,
    split_text,
    staff_ok,
    staff_targets,
    tag_disp,
    tag_owner,
    tags_line,
    to_staff,
    user_handle,
    user_tags,
    vis_len,
)
from handlers.join import (
    first_visit,
    join_start,
    own_roles,
    sorol_close,
    sorol_menu,
    sorol_mine,
)
from services.telegraph import html_to_nick, telegraph_publish

router = Router()

AK_MAX = 3500
AK_FIRST = (
    "📝 <b>Анкета персонажа.</b> (/cancel — отмена)\n"
    "Ответь на вопросы по шаблону. В конце анкета уйдёт админам на одобрение.\n\n<b>1. ФИО:</b>"
)
REPORT_NOTE = "Никто не увидит вашу жалобу, кроме владельца."

MENU_ITEMS = [
    ("join", "🚪 Вступить"),
    ("book", "📌 Забронировать"),
    ("anketa", "📝 Сдать анкету"),
    ("rest", "🐰 Взять рест"),
    ("defer", "⏳ Взять отсрочку"),
    ("report", "🪽 Жалоба"),
    ("q", "🦇 Вопрос"),
    ("sorol", "💞 Поиск сорола"),
]
MENU_NEEDS_CHAT = {"anketa", "rest", "report", "defer"}
MENU_LABELS = {t: k for k, t in MENU_ITEMS}


class SorolForm(StatesGroup):
    role = State()
    age_gender = State()
    post_size = State()
    criteria = State()


class RestForm(StatesGroup):
    role = State()
    days = State()
    reason = State()


class ReportForm(StatesGroup):
    target = State()
    reason = State()


class QuestionForm(StatesGroup):
    text = State()


class AnketaForm(StatesGroup):
    fio = State()
    age = State()
    character = State()
    role = State()
    bio = State()
    headcanons = State()
    design = State()
    hashtag = State()
    username = State()
    photos = State()


class ReadyForm(StatesGroup):
    wait = State()


class DeferForm(StatesGroup):
    reason = State()


def menu_kb():
    kb = ReplyKeyboardBuilder()
    for _, t in MENU_ITEMS:
        kb.button(text=t)
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True, is_persistent=True, input_field_placeholder="Выбери кнопку")


async def dm_chats_of(uid: int) -> list[int]:
    cur.execute("SELECT chat_id FROM users WHERE user_id=%s AND left_chat=0", (uid,))
    ids = [r[0] for r in cur.fetchall() if not is_silent(r[0])]
    mc = main_chat()
    return [mc] if mc and mc in ids else ids


def defer_block(cid: int, uid: int):
    row = get_user(cid, uid)
    if not row:
        return "🪽 Не нашёл тебя в этой беседе."
    if row[3]:
        return "🦇 Анкета уже принята. Отсрочка тебе не нужна."
    cur.execute("SELECT status FROM deferrals WHERE chat_id=%s AND user_id=%s", (cid, uid))
    st = [x[0] for x in cur.fetchall()]
    if "pending" in st:
        return "🪽 Заявка уже висит. Админы в курсе. Жди."
    if "approved" in st:
        return "🪽 Отсрочку ты уже брал. Второй не будет."
    return None


async def rest_block(cid: int, uid: int):
    row = get_user(cid, uid)
    if not row:
        return "🪽 Не нашёл тебя в этой беседе."
    if await is_admin(cid, uid):
        return "🦇 Ты модер. Рест тебе не нужен."
    now = time.time()
    if row[4] and row[4] > now:
        return f"🛌 Ты и так в ресте до {fmt_ts(row[4])}."
    cur.execute("SELECT 1 FROM rest_requests WHERE chat_id=%s AND user_id=%s AND status='pending'", (cid, uid))
    if cur.fetchone():
        return "🪽 Заявка на рест уже висит. Админы в курсе. Жди."
    if row[5] and now - row[5] < REST_COOLDOWN_DAYS * DAY:
        return (
            f"🪽 Рест недавно был. Следующий можно взять через "
            f"{days_word(int((row[5] + REST_COOLDOWN_DAYS * DAY - now) // DAY) + 1)}."
        )
    return None


async def start_form(user: types.User, answer, state: FSMContext, kind: str, cid: int = 0):
    if kind == "sorol":
        return await sorol_menu(answer, user.id, state)
    if kind == "defer":
        try:
            if (await bot.get_chat_member(cid, user.id)).status in ("left", "kicked"):
                return await answer("🪽 Не вижу тебя в этом чате.")
        except Exception:
            return await answer("🪽 Не могу проверить чат. Напиши там хоть раз и попробуй снова.")
        if await is_admin(cid, user.id):
            return await answer("🦇 Ты модер. Тебя анкета не кикает.")
        ensure_user(cid, user)
        why = defer_block(cid, user.id)
        if why:
            return await answer(why)
        await state.clear()
        left = max(0, (get_user(cid, user.id)[2] - time.time()) // DAY)
        kb = InlineKeyboardBuilder()
        for dd in range(1, MAX_DEFER_DAYS + 1):
            kb.button(text=days_word(dd), callback_data=f"dd_{cid}_{dd}")
        kb.adjust(4)
        return await answer(
            f"⏳ <b>Отсрочка анкеты.</b>\nДо дедлайна осталось {days_word(left)}. "
            "На сколько просишь? Отсрочка одна на человека. (/cancel — отмена)",
            reply_markup=kb.as_markup(),
        )
    if kind == "rest":
        ensure_user(cid, user)
        why = await rest_block(cid, user.id)
        if why:
            return await answer(why)
        await state.clear()
        await state.update_data(chat_id=cid)
        await state.set_state(RestForm.role)
        return await answer("🪽 <b>Заявка на рест.</b> (/cancel — отмена)\n\n<b>1. Роль:</b>")
    if kind == "report":
        await state.clear()
        await state.update_data(chat_id=cid)
        await state.set_state(ReportForm.target)
        return await answer(
            f"🪽 <b>Жалоба.</b> (/cancel — отмена)\n<i>{REPORT_NOTE}</i>\n\n"
            "<b>1. На кого жалуешься? (ID или @юзернейм)</b>"
        )
    if kind == "anketa":
        try:
            st = (await bot.get_chat_member(cid, user.id)).status
            if st in ("left", "kicked"):
                return await answer("🪽 Не вижу тебя в этом чате.")
        except Exception:
            return await answer("🪽 Не могу проверить чат. Напиши там хоть раз и попробуй снова.")
        ensure_user(cid, user)
        await state.clear()
        kb = InlineKeyboardBuilder()
        kb.button(text="🤖 Сдать с помощью бота", callback_data=f"am_b_{cid}")
        kb.button(text="📎 Прислать готовую анкету", callback_data=f"am_r_{cid}")
        kb.adjust(1)
        return await answer("📝 <b>Сдать анкету.</b> Как сдаём?", reply_markup=kb.as_markup())
    if kind == "q":
        await state.clear()
        await state.set_state(QuestionForm.text)
        return await answer("🦇 <b>Вопрос по сюжету.</b>\nНапиши вопрос — я передам.")


@router.message(Command("menu", "меню"))
async def cmd_menu(m: types.Message, state: FSMContext):
    if m.chat.type != "private":
        return
    await state.clear()
    await m.answer("🦇 Выбирай. Только быстро.", reply_markup=menu_kb())


@router.message(F.chat.type == "private", F.text.in_(set(MENU_LABELS)))
async def menu_pick(m: types.Message, state: FSMContext):
    kind = MENU_LABELS[m.text]
    if kind in ("join", "book"):
        return await join_start(m, state, kind)
    if kind not in MENU_NEEDS_CHAT:
        return await start_form(m.from_user, m.answer, state, kind)
    chats = await dm_chats_of(m.from_user.id)
    if not chats:
        return await m.answer("🪽 Не нашёл тебя ни в одной беседе. Напиши хоть раз в чате, где я есть, и жми снова.")
    if len(chats) == 1:
        return await start_form(m.from_user, m.answer, state, kind, chats[0])
    await state.clear()
    kb = InlineKeyboardBuilder()
    for cid in chats[:20]:
        kb.button(text=(await chat_title(cid))[:40], callback_data=f"mc_{kind}_{cid}")
    kb.adjust(1)
    await m.answer("🦇 В какой беседе?", reply_markup=kb.as_markup())


@router.callback_query(F.data.startswith("mc_"))
async def menu_chat_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    try:
        _, kind, cid = c.data.split("_", 2)
        cid = int(cid)
    except ValueError:
        return await c.answer()
    await c.answer()
    if kind not in MENU_NEEDS_CHAT or cid not in await dm_chats_of(c.from_user.id):
        return await c.message.answer("🪽 Эта беседа недоступна.")
    await start_form(c.from_user, c.message.answer, state, kind, cid)


@router.message(Command("start"))
async def cmd_start(m: types.Message, state: FSMContext):
    if m.chat.type != "private":
        return
    fresh = first_visit(m.from_user.id) and m.from_user.id != OWNER_ID
    a = (m.text or "").split()
    try:
        if len(a) > 1:
            for pre in ("sorol", "rest", "report", "anketa", "defer"):
                if a[1].startswith(pre + "_"):
                    return await start_form(m.from_user, m.answer, state, pre, int(a[1].split("_", 1)[1]))
            if a[1].startswith("shop_"):
                from handlers.economy import shop_dm
                return await shop_dm(m, int(a[1].split("_", 1)[1]))
            if a[1].startswith("q_"):
                return await start_form(m.from_user, m.answer, state, "q")
    except ValueError:
        pass
    if m.from_user.id == OWNER_ID:
        await m.answer(
            "🦇 <b>Ты — владелец.</b>\n\n"
            "Добавить анекдот: /addjoke текст\n"
            "Добавить цитату: /addquote текст\n"
            "Анкеты, вопросы, заявки и отсрочки приходят в админ-группу, а сюда — только жалобы.",
            reply_markup=menu_kb(),
        )
    elif fresh:
        await m.answer("🦇 Я Логос. Добро пожаловать. Чтобы вступить, выбери роль.", reply_markup=menu_kb())
        await join_start(m, state)
    else:
        await m.answer(
            "🦇 Я Логос. Мне лень объяснять, так что просто жми кнопку.\n"
            "<i>Если ты играешь в мафию — всё в порядке, роли будут приходить сюда.</i>",
            reply_markup=menu_kb(),
        )


@router.message(Command("cancel", "отмена"))
async def cmd_cancel(m: types.Message, state: FSMContext):
    await state.clear()
    await m.answer("🦇 Отменено.")


# ---------- Анкета сорола ----------
@router.message(SorolForm.role)
async def s1(m: types.Message, state: FSMContext):
    await state.update_data(role=m.text)
    await state.set_state(SorolForm.age_gender)
    await m.answer("<b>2. Желаемые пол/возраст сорола:</b>")


@router.message(SorolForm.age_gender)
async def s2(m: types.Message, state: FSMContext):
    await state.update_data(age_gender=m.text)
    await state.set_state(SorolForm.post_size)
    kb = InlineKeyboardBuilder()
    for x in ("Малострочник", "Среднестрочник", "Многострочник", "Разнострочник"):
        kb.button(text=x, callback_data=f"ps_{x}")
    kb.adjust(1)
    await m.answer("<b>3. Желаемый размер постов сорола:</b>", reply_markup=kb.as_markup())


async def ask_criteria(state: FSMContext, size: str, send):
    await state.update_data(post_size=size)
    await state.set_state(SorolForm.criteria)
    await send("<b>4. Критерии к соролу:</b>\n<i>Что важно: пожелания, табу, жанры, активность. Если нет — напиши «нет».</i>")


@router.callback_query(SorolForm.post_size, F.data.startswith("ps_"))
async def s3b(c: types.CallbackQuery, state: FSMContext):
    size = c.data.split("_", 1)[1]
    await c.message.edit_text(f"<b>3. Желаемый размер постов сорола:</b> {esc(size)}")
    await ask_criteria(state, size, c.message.answer)
    await c.answer()


@router.message(SorolForm.post_size)
async def s3t(m: types.Message, state: FSMContext):
    await ask_criteria(state, m.text or "", m.answer)


@router.message(SorolForm.criteria)
async def s4(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    un = f"@{u.username}" if u.username else user_handle(u.id)
    for old in sorol_mine(u.id):
        sorol_close(old, u.id)
    cur.execute(
        "INSERT INTO sorol_search(chat_id,user_id,tg_name,username,own_role,want_role,age_gender,post_size,criteria,created) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (
            d.get("chat_id") or 0, u.id, u.full_name, un, own_roles(u.id),
            clip(d.get("role"), 200), clip(d.get("age_gender"), 200),
            clip(d.get("post_size"), 100), clip(m.text, 1500), time.time(),
        ),
    )
    sid = cur.fetchone()[0]
    conn.commit()
    kb = InlineKeyboardBuilder()
    kb.button(text="🗑 Убрать из поиска", callback_data=f"sxa_{sid}")
    await to_staff(
        f"📩 <b>Поиск сорола</b> №{sid}\nОт: {mention(u.id, u.full_name)} {esc(un)}\n"
        + (f"Роль: {esc(own_roles(u.id))} {tags_line(u.id)}\n" if own_roles(u.id) or tags_line(u.id) else "")
        + f"Желаемая роль сорола: {esc(d.get('role'))}\nЖелаемые пол/возраст сорола: {esc(d.get('age_gender'))}\n"
        f"Желаемый размер постов сорола: {esc(d.get('post_size'))}\nКритерии к соролу: {esc(m.text)}\n\n"
        "<i>Анкета попала в список поиска. Нашёлся сорол — убери её кнопкой.</i>",
        reply_markup=kb.as_markup(),
    )
    await state.clear()
    await m.answer(
        "✅ Анкета сорола в списке поиска. Её увидят новички и те, кто листает список. "
        "Когда сорол найдётся, админы уберут анкету."
    )


# ---------- Заявка на рест (в админ-чат с кнопками) ----------
@router.message(RestForm.role)
async def r1(m: types.Message, state: FSMContext):
    await state.update_data(role=clip(m.text, 200))
    await state.set_state(RestForm.days)
    await m.answer(f"<b>2. Срок в днях (от 1 до {MAX_REST_DAYS}):</b>")


@router.message(RestForm.days)
async def r2(m: types.Message, state: FSMContext):
    dm = re.match(r"\s*(\d+)", m.text or "")
    if not dm or not 1 <= int(dm.group(1)) <= MAX_REST_DAYS:
        return await m.answer(f"🪽 Напиши число от 1 до {MAX_REST_DAYS}.")
    await state.update_data(days=int(dm.group(1)))
    await state.set_state(RestForm.reason)
    await m.answer("<b>3. Причина:</b>")


@router.message(RestForm.reason)
async def r3(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    cid, days = d.get("chat_id"), d.get("days")
    await state.clear()
    if not cid or not days:
        return await m.answer("🪽 Заявка потерялась. Нажми «🐰 Взять рест» и начни заново.")
    why = await rest_block(cid, u.id)
    if why:
        return await m.answer(why)
    cur.execute(
        "INSERT INTO rest_requests(chat_id,user_id,role,days,reason,requested) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
        (cid, u.id, d.get("role", ""), days, clip(m.text, 300), time.time()),
    )
    rid = cur.fetchone()[0]
    conn.commit()
    row = get_user(cid, u.id)
    title = await chat_title(cid)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Дать рест на {days_word(days)}", callback_data=f"rs_y_{rid}")
    kb.button(text="❌ Отказать", callback_data=f"rs_n_{rid}")
    kb.adjust(1)
    ok = await to_staff(
        f"🛌 <b>Заявка на рест</b>\nОт: {mention(u.id, u.full_name, row[1] if row else None)} · беседа: {esc(title)}\n"
        f"Роль: {esc(d.get('role'))}\nСрок: {days_word(days)}\nПричина: {esc(m.text)}",
        reply_markup=kb.as_markup(),
    )
    if not ok:
        cur.execute("DELETE FROM rest_requests WHERE id=%s", (rid,))
        conn.commit()
        return await m.answer("🪽 Не смог передать админам. Попробуй позже.")
    await m.answer("🪽 Заявка передана админам. Как решат — напишу сюда, а рест бот выдаст сам.")


@router.callback_query(F.data.regexp(r"^rs_[yn]_\d+$"))
async def rest_cb(c: types.CallbackQuery):
    _, ans, rid = c.data.split("_")
    rid = int(rid)
    cur.execute("SELECT chat_id,user_id,days,status FROM rest_requests WHERE id=%s", (rid,))
    r = cur.fetchone()
    if not r:
        return await c.answer("Заявки нет.", show_alert=True)
    cid, uid, days, status = r
    if not (await staff_ok(c) or (c.message.chat.id == cid and await is_admin(cid, c.from_user.id))):
        return await c.answer("Решают только админы.", show_alert=True)
    if c.from_user.id == uid and c.from_user.id != OWNER_ID:
        return await c.answer("Свою заявку не решают.", show_alert=True)
    if status != "pending":
        return await c.answer("Уже решено.", show_alert=True)
    who = mention(c.from_user.id, c.from_user.full_name)

    async def done(text: str):
        try:
            await c.message.edit_text((c.message.html_text or "") + text, reply_markup=None)
        except Exception:
            pass

    if ans == "n":
        cur.execute("UPDATE rest_requests SET status='rejected',decided_by=%s WHERE id=%s", (c.from_user.id, rid))
        conn.commit()
        await done(f"\n\n❌ Отказал: {who}")
        await dm_safe(uid, "🪽 В ресте отказано. Будь на связи в чате.")
        return await c.answer()
    u = get_user(cid, uid)
    now = time.time()
    if not u:
        cur.execute("UPDATE rest_requests SET status='closed' WHERE id=%s", (rid,))
        conn.commit()
        await done("\n\n🪽 Заявка неактуальна: игрока нет в беседе.")
        return await c.answer()
    if u[4] and u[4] > now or (u[5] and now - u[5] < REST_COOLDOWN_DAYS * DAY):
        cur.execute("UPDATE rest_requests SET status='closed' WHERE id=%s", (rid,))
        conn.commit()
        await done("\n\n🪽 Заявка неактуальна: игрок уже в ресте или брал его недавно.")
        return await c.answer()
    until = now + days * DAY
    cur.execute("UPDATE users SET rest_until=%s,last_rest_taken=%s WHERE chat_id=%s AND user_id=%s", (until, now, cid, uid))
    cur.execute("UPDATE rest_requests SET status='approved',decided_by=%s WHERE id=%s", (c.from_user.id, rid))
    conn.commit()
    await done(f"\n\n✅ Выдал: {who}. Рест до {fmt_ts(until)}.")
    try:
        await bot.send_message(
            cid, f"🛌 {name_of(cid, uid)} уходит в рест на {days_word(days)} (до {fmt_ts(until)}). Выдал: {who}."
        )
    except Exception as e:
        print(f"rest announce {cid}: {e}")
    await dm_safe(uid, f"🛌 Рест одобрен на {days_word(days)} (до {fmt_ts(until)}). Отдыхай.")
    await c.answer("Выдал")


# ---------- Отсрочка из ЛС ----------
@router.callback_query(F.data.regexp(r"^dd_-?\d+_\d+$"))
async def defer_days_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    _, cid, days = c.data.split("_")
    cid, days = int(cid), int(days)
    if not 1 <= days <= MAX_DEFER_DAYS:
        return await c.answer()
    await c.answer()
    why = defer_block(cid, c.from_user.id)
    if why:
        return await c.message.answer(why)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await state.clear()
    await state.update_data(chat_id=cid, days=days)
    await state.set_state(DeferForm.reason)
    await c.message.answer(
        f"Отсрочка на {days_word(days)}.\n<b>Причина?</b> Напиши одним сообщением или «-». (/cancel — отмена)"
    )


@router.message(DeferForm.reason, F.text)
async def defer_reason_msg(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    cid, days = d.get("chat_id"), d.get("days")
    await state.clear()
    if not cid or not days:
        return await m.answer("🪽 Заявка потерялась. Нажми «⏳ Взять отсрочку» и начни заново.")
    why = defer_block(cid, u.id)
    if why:
        return await m.answer(why)
    reason = clip(m.text, 200)
    reason = "" if reason in ("-", "—") else reason
    cur.execute(
        "INSERT INTO deferrals(chat_id,user_id,reason,requested,days) VALUES(%s,%s,%s,%s,%s) RETURNING id",
        (cid, u.id, reason, time.time(), days),
    )
    did = cur.fetchone()[0]
    conn.commit()
    row = get_user(cid, u.id)
    left = max(0, (row[2] - time.time()) // DAY)
    title = await chat_title(cid)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Дать на {days_word(days)}", callback_data=f"df_y_{did}")
    kb.button(text="❌ Отказать", callback_data=f"df_n_{did}")
    kb.adjust(1)
    ok = await to_staff(
        f"🦇 <b>Просьба об отсрочке анкеты</b>\n{mention(u.id, u.full_name, row[1])} · беседа: {esc(title)}\n"
        f"Просит {days_word(days)} (до дедлайна осталось {days_word(left)}).\nПричина: {esc(reason) or '—'}",
        reply_markup=kb.as_markup(),
    )
    if not ok:
        cur.execute("DELETE FROM deferrals WHERE id=%s", (did,))
        conn.commit()
        return await m.answer("🪽 Не смог передать админам. Попробуй позже.")
    await m.answer("✅ Просьба передана админам. Как решат — напишу сюда.")


# ---------- Жалоба и Вопрос ----------
@router.message(ReportForm.target)
async def rep1(m: types.Message, state: FSMContext):
    await state.update_data(target=m.text)
    await state.set_state(ReportForm.reason)
    await m.answer("<b>2. Причина жалобы:</b>")


@router.message(ReportForm.reason)
async def rep2(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    await bot.send_message(
        OWNER_ID,
        f"🪽 <b>Жалоба</b>\nОт: {mention(u.id, u.full_name)}\nНа: {esc(d.get('target'))}\nПричина: {esc(m.text)}",
    )
    await state.clear()
    await m.answer(f"🪽 Принял. Разберусь. Может быть.\n<i>{REPORT_NOTE}</i>")


@router.message(QuestionForm.text)
async def q1(m: types.Message, state: FSMContext):
    await to_staff(
        f"🦇 <b>Вопрос по сюжету</b>\nОт: {mention(m.from_user.id, m.from_user.full_name)}\n\n{esc(m.text)}"
    )
    await state.clear()
    await m.answer("🦇 Передал админам. Жди, пока у меня появится желание ответить.")


# ---------- Анкета персонажа (шаблон + готовая) ----------
def _ak_text(m: types.Message) -> str:
    return m.html_text or ""


async def _ak_step(m: types.Message, state: FSMContext, field: str, nxt: State, label: str, hint: str = ""):
    if len(m.text or m.caption or "") > AK_MAX:
        return await m.answer(f"🪽 Слишком длинно: до {AK_MAX} символов. Сократи и пришли ещё раз.")
    await state.update_data(**{field: _ak_text(m)})
    await state.set_state(nxt)
    await m.answer(f"<b>{label}</b>{hint}")


async def ask_photos(answer, n: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово / без фото", callback_data="ak_done")
    await answer(
        f"<b>{n}. Фото:</b>\nПришли одно или несколько фото (до 10). Когда закончишь — нажми «Готово». Фото не нужно — тоже «Готово».",
        reply_markup=kb.as_markup(),
    )


async def ak_use_tag(answer, state: FSMContext, tag: str, uid: int = 0):
    o = tag_owner(tag)
    un = o[1] if o and o[0] == uid and o[1] else ""
    await state.update_data(hashtag=norm_tag(tag), tagauto=True)
    if un:
        await state.update_data(username=un, photos=[], mg=None)
        await state.set_state(AnketaForm.photos)
        await answer(f"<i>Хештег #{esc(tag)} и юз {esc(un)} бот уже запомнил, вводить их не нужно.</i>")
        return await ask_photos(answer, 8)
    await state.set_state(AnketaForm.username)
    await answer(
        f"<b>8. Ваш юзернейм:</b>\n<i>Хештег #{esc(tag)} бот уже запомнил, вводить его не нужно. "
        "Напиши @ник или «-», чтобы взять текущий из Телеграма.</i>"
    )


@router.message(AnketaForm.fio, F.text)
async def ak1(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "fio", AnketaForm.age, "2. Возраст:")


@router.message(AnketaForm.age, F.text)
async def ak2(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "age", AnketaForm.character, "3. Характер:")


@router.message(AnketaForm.character, F.text)
async def ak3(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "character", AnketaForm.role, "4. Роль в сюжете, сфера деятельности, местонахождение:")


@router.message(AnketaForm.role, F.text)
async def ak4(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "role", AnketaForm.bio, "5. Биография:")


@router.message(AnketaForm.bio, F.text)
async def ak5(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "bio", AnketaForm.headcanons, "6. Хэдканоны:")


@router.message(AnketaForm.headcanons, F.text)
async def ak6(m: types.Message, state: FSMContext):
    await _ak_step(
        m, state, "headcanons", AnketaForm.design, "7. Оформление:",
        "\n<i>Напиши фразу, в которой спрячут твою ссылку (например: «Читать об Иване»). "
        "Если есть пожелания по оформлению, ссылки, референсы — добавь. Это увидят только админы, в Telegraph не попадёт.</i>",
    )


@router.message(AnketaForm.design, F.text)
async def ak6b(m: types.Message, state: FSMContext):
    if len(m.text or m.caption or "") > AK_MAX:
        return await m.answer(f"🪽 Слишком длинно: до {AK_MAX} символов. Сократи и пришли ещё раз.")
    await state.update_data(design=_ak_text(m))
    tags = user_tags(m.from_user.id)
    if len(tags) == 1:
        return await ak_use_tag(m.answer, state, tags[0], m.from_user.id)
    await state.set_state(AnketaForm.hashtag)
    if len(tags) > 1:
        await state.update_data(tag_opts=tags[:10])
        kb = InlineKeyboardBuilder()
        for i, t in enumerate(tags[:10]):
            kb.button(text=f"#{t}", callback_data=f"akt_{i}")
        kb.button(text="✏️ Другой хештег", callback_data="akt_x")
        kb.adjust(2)
        return await m.answer(
            "<b>8. Для какой роли анкета?</b>\n<i>Выбери хештег, который бот уже запомнил.</i>",
            reply_markup=kb.as_markup(),
        )
    await m.answer("<b>8. Ваш хештег:</b>\n<i>Например: #Иван. По нему бот будет засчитывать твои посты в норму.</i>")


@router.callback_query(AnketaForm.hashtag, F.data.regexp(r"^akt_(x|\d+)$"))
async def ak_tag_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    d = await state.get_data()
    g = c.data[4:]
    if g == "x":
        try:
            await c.message.edit_text("<b>8. Ваш хештег:</b>\n<i>Напиши хештег, например: #Иван.</i>")
        except Exception:
            pass
        return
    opts = d.get("tag_opts") or []
    if int(g) >= len(opts):
        return
    try:
        await c.message.edit_text(f"Хештег: <b>#{esc(opts[int(g)])}</b>")
    except Exception:
        pass
    await ak_use_tag(c.message.answer, state, opts[int(g)], c.from_user.id)


@router.message(AnketaForm.hashtag, F.text)
async def ak7(m: types.Message, state: FSMContext):
    tag = norm_tag(m.text)
    if not re.fullmatch(r"\w{2,40}", tag):
        return await m.answer("🪽 Хештег — 2–40 букв, цифр или «_», без пробелов и дефисов. Например: #Иван")
    r = tag_owner(tag)
    if r and r[0] != m.from_user.id:
        return await m.answer("🪽 Этот хештег уже занят. Придумай другой.")
    await state.update_data(hashtag=tag)
    await state.set_state(AnketaForm.username)
    await m.answer("<b>9. Ваш юзернейм:</b>\n<i>Напиши @ник или «-», чтобы взять текущий из Телеграма.</i>")


@router.message(AnketaForm.username, F.text)
async def ak8(m: types.Message, state: FSMContext):
    t = clip(m.text, 64)
    n = 9 if (await state.get_data()).get("tagauto") else 10
    if t in ("-", "—", ""):
        t = f"@{m.from_user.username}" if m.from_user.username else (user_handle(m.from_user.id) or "нет")
    t = fix_handle(t)
    await state.update_data(username=t, photos=[], mg=None)
    await state.set_state(AnketaForm.photos)
    await ask_photos(m.answer, n)


@router.message(AnketaForm.photos, F.photo)
async def ak_photo(m: types.Message, state: FSMContext):
    d = await state.get_data()
    ph = list(d.get("photos", []))
    if len(ph) >= 10:
        return await m.answer("Максимум 10 фото. Жми «Готово».")
    ph.append(m.photo[-1].file_id)
    await state.update_data(photos=ph)
    if m.media_group_id and d.get("mg") == m.media_group_id:
        return
    await state.update_data(mg=m.media_group_id)
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово", callback_data="ak_done")
    await m.answer("📷 Фото принято. Ещё или «Готово».", reply_markup=kb.as_markup())


@router.message(AnketaForm.photos, F.text)
async def ak_photo_text(m: types.Message, state: FSMContext):
    if (m.text or "").strip().lower() in ("готово", "пропустить", "-", "нет"):
        return await ak_finish(m.from_user, state)
    await m.answer("Пришли фото или нажми «Готово».")


@router.callback_query(AnketaForm.photos, F.data == "ak_done")
async def ak_done_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    await ak_finish(c.from_user, state)


def anketa_text(a: dict, head: bool = True) -> str:
    s = (
        f"📋 <b>Анкета #{a['id']}</b>\nОт: {mention(a['user_id'], a['tg_name'])} · чат: {esc(a['chat_title'])}\n\n"
        if head
        else ""
    )
    return s + (
        f"<b>ФИО:</b> {a['fio']}\n<b>Возраст:</b> {a['age']}\n<b>Характер:</b> {a['charac']}\n"
        f"<b>Роль в сюжете, сфера деятельности, местонахождение:</b> {a['role']}\n<b>Биография:</b> {a['bio']}\n"
        f"<b>Хэдканоны:</b> {a['head']}\n<b>Хештег:</b> #{esc(tag_disp(a['hashtag']))}\n<b>Юзернейм:</b> {esc(a['username'])}"
        f"\n\n🎨 <b>Оформление</b> <i>(только для админов, в Telegraph не попадёт; тут фраза для ссылки)</i>:\n{a.get('design') or '—'}"
    )


async def ak_finish(user: types.User, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    if not d.get("fio"):
        return await bot.send_message(user.id, "🪽 Анкета потерялась. Начни заново: +анкета в чате.")
    cid = d["chat_id"]
    photos = d.get("photos", [])
    cur.execute(
        "INSERT INTO anketas(chat_id,user_id,fio,age,charac,role,bio,head,design,hashtag,username,photos,created) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (
            cid, user.id, d["fio"], d["age"], d["character"], d["role"], d["bio"],
            d["headcanons"], d.get("design", ""), d["hashtag"], d["username"], json.dumps(photos), time.time(),
        ),
    )
    aid = cur.fetchone()[0]
    conn.commit()
    title = await chat_title(cid)
    a = dict(
        id=aid, user_id=user.id, tg_name=user.full_name, chat_title=title,
        fio=d["fio"], age=d["age"], charac=d["character"], role=d["role"],
        bio=d["bio"], head=d["headcanons"], design=d.get("design", ""),
        hashtag=d["hashtag"], username=d["username"],
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Одобрить", callback_data=f"ak_y_{aid}")
    kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}")
    delivered = 0
    for t in staff_targets():
        try:
            if len(photos) == 1:
                await bot.send_photo(t, photos[0])
            elif photos:
                await bot.send_media_group(t, [types.InputMediaPhoto(media=f) for f in photos])
            try:
                await send_chunks(t, anketa_text(a), kb.as_markup())
            except Exception:
                plain = html.unescape(re.sub(r"<[^>]+>", "", anketa_text(a)).strip())
                parts = split_text(plain)
                for k, part in enumerate(parts):
                    await bot.send_message(
                        t, part, parse_mode=None, reply_markup=kb.as_markup() if k == len(parts) - 1 else None
                    )
            delivered += 1
        except Exception as e:
            print(f"анкета → {t}: {e}")
    if not delivered:
        return await bot.send_message(user.id, "🪽 Не смог отправить анкету админам. Попробуй позже.")
    await bot.send_message(user.id, "✅ Анкета отправлена админам на одобрение. Как решат — напишу сюда.")


@router.callback_query(F.data.regexp(r"^am_[br]_-?\d+$"))
async def anketa_mode_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    await c.answer()
    _, mode, cid = c.data.split("_", 2)
    cid = int(cid)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if mode == "b":
        await state.clear()
        await state.update_data(chat_id=cid, photos=[])
        await state.set_state(AnketaForm.fio)
        return await c.message.answer(AK_FIRST)
    await state.clear()
    await state.update_data(chat_id=cid, started=False, mg=None)
    await state.set_state(ReadyForm.wait)
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово", callback_data="ar_done")
    await c.message.answer(
        "📎 <b>Пришли свою готовую анкету.</b>\nТекст и/или фото, можно несколькими сообщениями. "
        "Закончишь — нажми «Готово». (/cancel — отмена)",
        reply_markup=kb.as_markup(),
    )


@router.message(ReadyForm.wait)
async def ready_anketa_msg(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    cid = d["chat_id"]
    targets = staff_targets()
    if not d.get("started"):
        title = await chat_title(cid)
        await state.update_data(started=True)
        for t in targets:
            try:
                await bot.send_message(t, f"📎 <b>Готовая анкета</b>\nОт: {mention(u.id, u.full_name)} · чат: {esc(title)}")
            except Exception as e:
                print(f"готовая анкета → {t}: {e}")
    for t in targets:
        try:
            await bot.copy_message(t, m.chat.id, m.message_id)
        except Exception as e:
            print(f"copy → {t}: {e}")
    if m.media_group_id and d.get("mg") == m.media_group_id:
        return
    await state.update_data(mg=m.media_group_id)
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово", callback_data="ar_done")
    await m.answer("📨 Принято. Пришли ещё или нажми «Готово».", reply_markup=kb.as_markup())


@router.callback_query(ReadyForm.wait, F.data == "ar_done")
async def ready_anketa_done(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    d = await state.get_data()
    await state.clear()
    u = c.from_user
    if not d.get("started"):
        return await c.message.answer("🪽 Ты ещё ничего не прислал. Нажми «📝 Сдать анкету» и начни заново.")
    cid = d["chat_id"]
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Засчитать", callback_data=f"rk_y_{cid}_{u.id}")
    kb.button(text="❌ Отклонить", callback_data=f"rk_n_{cid}_{u.id}")
    kb.adjust(2)
    await to_staff(f"👆 Готовая анкета от {mention(u.id, u.full_name)}. Засчитать?", reply_markup=kb.as_markup())
    await c.message.answer("✅ Анкета отправлена админам. Как решат — напишу сюда.")


@router.callback_query(F.data.regexp(r"^rk_[yn]_-?\d+_\d+$"))
async def ready_anketa_cb(c: types.CallbackQuery):
    if not await staff_ok(c):
        return await c.answer("Решают только админы.", show_alert=True)
    _, ans, cid, uid = c.data.split("_")
    cid, uid = int(cid), int(uid)
    who = mention(c.from_user.id, c.from_user.full_name)
    if ans == "y":
        cur.execute("UPDATE users SET anketa_done=1 WHERE chat_id=%s AND user_id=%s", (cid, uid))
        tags = user_tags(uid)
        tg = tags[0] if tags else f"id{uid}"
        cur.execute(
            "INSERT INTO anketa_posts(chat_id,message_id,tag,user_id,username,posted_by,link,created) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (chat_id,message_id,tag) DO NOTHING",
            (cid, c.message.message_id, tg, uid, user_handle(uid), c.from_user.id, "", time.time()),
        )
        conn.commit()
        await dm_safe(uid, "✅ Твою анкету засчитали.")
        verdict = "✅ Засчитал"
    else:
        await dm_safe(uid, "❌ Анкету отклонили. Можно исправить и прислать заново: кнопка «📝 Сдать анкету».")
        verdict = "❌ Отклонил"
    try:
        await c.message.edit_text((c.message.html_text or "") + f"\n\n{verdict}: {who}", reply_markup=None)
    except Exception:
        pass
    await c.answer("Готово")


@router.callback_query(F.data.regexp(r"^ak_[ynw]_\d+$"))
async def anketa_cb(c: types.CallbackQuery):
    if not await staff_ok(c):
        return await c.answer("Анкеты решают админы.", show_alert=True)
    _, ans, aid = c.data.split("_")
    aid = int(aid)
    cur.execute(
        "SELECT chat_id,user_id,fio,age,charac,role,bio,head,hashtag,username,photos,status FROM anketas WHERE id=%s",
        (aid,),
    )
    r = cur.fetchone()
    if not r:
        return await c.answer("Анкеты нет.", show_alert=True)
    cid, uid, fio, age, charac, role, bio, head, tag, uname, photos, status = r
    if status != "pending":
        return await c.answer("Уже решено.", show_alert=True)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if ans == "n":
        cur.execute("UPDATE anketas SET status='rejected' WHERE id=%s", (aid,))
        conn.commit()
        await c.message.answer(f"❌ Анкета #{aid} отклонена.")
        await dm_safe(uid, "❌ Админы отклонили твою анкету. Можно исправить и подать заново: +анкета")
        return await c.answer()
    await c.answer("Публикую…")
    a = dict(
        id=aid, user_id=uid, tg_name="", chat_title="", fio=fio, age=age,
        charac=charac, role=role, bio=bio, head=head, hashtag=tag, username=uname,
    )
    url, failed = "", 0
    if ans == "y":
        try:
            url, failed = await telegraph_publish(a, json.loads(photos or "[]"))
        except Exception as e:
            kb = InlineKeyboardBuilder()
            kb.button(text="🔁 Повторить", callback_data=f"ak_y_{aid}")
            kb.button(text="✅ Одобрить без статьи", callback_data=f"ak_w_{aid}")
            kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}")
            kb.adjust(1)
            return await c.message.answer(
                f"🪽 Telegraph не принял анкету #{aid}: {esc(str(e)[:300])}", reply_markup=kb.as_markup()
            )
    cur.execute("UPDATE anketas SET status='approved',url=%s WHERE id=%s", (url, aid))
    nick_val = html_to_nick(fio)
    if vis_len(nick_val) > 60:
        nick_val = clip(nick_val, 60)
    cur.execute(
        "UPDATE users SET anketa_done=1,rp_nick=COALESCE(NULLIF(rp_nick,''),%s) WHERE chat_id=%s AND user_id=%s",
        (nick_val, cid, uid),
    )
    taken = not bind_tag(tag, uid, uname, aid)
    cur.execute(
        "INSERT INTO anketa_posts(chat_id,message_id,tag,user_id,username,posted_by,link,created) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (chat_id,message_id,tag) DO NOTHING",
        (cid, aid, tag, uid, uname or user_handle(uid), c.from_user.id, url, time.time()),
    )
    conn.commit()
    note = (
        (f"\n⚠️ {failed} фото не загрузилось в Telegraph (они у тебя выше в этом чате)." if failed else "")
        + ("\n⚠️ Хештег уже занят другим игроком — не привязан." if taken else "")
    )
    await c.message.answer(
        f"✅ Анкета #{aid} одобрена и засчитана игроку. " + (f"Статья: {url}" if url else "Без статьи.") + note
    )
    await dm_safe(
        uid,
        "✅ Твоя анкета одобрена и засчитана! "
        + (f"Статья: {url}\n" if url else "")
        + (f"Посты с хештегом #{tag} будут засчитываться в норму автоматически." if not taken else ""),
    )


# ---------- Команды владельца и кнопки-ссылки ----------
@router.message(Command("addjoke"))
async def addj(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID:
        return
    if not cmd.args:
        return await m.reply("Текст?")
    cur.execute("INSERT INTO jokes(text) VALUES(%s)", (cmd.args,))
    conn.commit()
    await m.reply("🦇 Запомнил.")


@router.message(Command("addquote"))
async def addq(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID:
        return
    if not cmd.args:
        return await m.reply("Текст?")
    cur.execute("INSERT INTO quotes_lib(text) VALUES(%s)", (cmd.args,))
    conn.commit()
    await m.reply("🦇 Запомнил.")


@router.message(Command("sorol", "сорол"))
async def sorol_link(m: types.Message):
    await link_button(m, "", "🦇 Анкета сорола", f"sorol_{m.chat.id}", "Жми. Или не жми. Мне похуй.")


@router.message(Command("get_rest", "rest_form", "заявка", "рест_заявка"))
async def rest_link(m: types.Message):
    await link_button(m, "", "🐰 Заявка на рест", f"rest_{m.chat.id}", "Жми, если хочешь свалить.")


@router.message(Command("report", "жб", "жалоба"))
async def report_link(m: types.Message):
    await link_button(m, "", "🪽 Жалоба", f"report_{m.chat.id}", "Жалуйся. Мне всё равно.")


@router.message(Command("question", "вопрос"))
async def question_link(m: types.Message):
    await link_button(m, "", "🦇 Вопрос по сюжету", "q_1", "Спрашивай. Я подумаю, отвечать ли.")
