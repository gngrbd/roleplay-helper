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


async def ak_use_tag(answer,
