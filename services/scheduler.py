import random
import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import (
    DAY,
    INACT_QUESTIONS,
    INACTIVE_KICK_DAYS,
    INACTIVE_REMIND_DAYS,
    MSK,
)
from core.db import conn, cur
from core.utils import admin_ids, bot, days_word, esc, is_silent, mention, name_of, set_field
from handlers.cleanup import cleanup_active, end_cleanup, start_cleanup


async def hourly_check():
    now = time.time()
    cur.execute("SELECT chat_id FROM chats")
    for (chat_id,) in cur.fetchall():
        if cleanup_active(chat_id) or is_silent(chat_id):
            continue
        admins = await admin_ids(chat_id)
        if admins is None:
            continue
        cur.execute(
            "SELECT user_id,tg_name,rp_nick,anketa_deadline,anketa_done,"
            "rest_until,last_active,last_ping,inact_ping "
            "FROM users WHERE chat_id=%s AND left_chat=0",
            (chat_id,),
        )
        for uid, name, nick, deadline, done, rest, last_active, last_ping, inact_ping in cur.fetchall():
            if uid in admins:
                continue
            mt = mention(uid, name, nick)
            try:
                if not done:
                    if now > deadline:
                        await bot.ban_chat_member(chat_id, uid)
                        await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                        cur.execute("DELETE FROM users WHERE chat_id=%s AND user_id=%s", (chat_id, uid))
                        conn.commit()
                        await bot.send_message(chat_id, f"🦇 {mt} исключён: анкета не сдана. Мне было лень ждать.")
                        continue
                    if deadline - now < DAY and now - last_ping > DAY:
                        set_field(chat_id, uid, "last_ping", now)
                        await bot.send_message(chat_id, f"🪽 {mt}, меньше суток на анкету. Шевелись.")

                if (
                    rest < now
                    and last_active
                    and INACTIVE_REMIND_DAYS * DAY < now - last_active <= INACTIVE_KICK_DAYS * DAY
                    and (inact_ping or 0) < last_active
                ):
                    set_field(chat_id, uid, "inact_ping", now)
                    n = int((now - last_active) // DAY)
                    await bot.send_message(
                        chat_id,
                        f"🪽 {mt}, {random.choice(INACT_QUESTIONS)} Тебя не было {days_word(n)}. "
                        f"Загляни в чат, иначе через {days_word(max(1, INACTIVE_KICK_DAYS - n))} будет кик.",
                    )

                if rest < now and last_active and now - last_active > INACTIVE_KICK_DAYS * DAY:
                    await bot.ban_chat_member(chat_id, uid)
                    await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                    cur.execute("DELETE FROM users WHERE chat_id=%s AND user_id=%s", (chat_id, uid))
                    conn.commit()
                    await bot.send_message(
                        chat_id, f"🦇 {mt} исключён за неактив ({days_word(INACTIVE_KICK_DAYS)}). Мне похуй."
                    )
            except Exception as e:
                print(f"Ошибка hourly_check {uid}: {e}")


async def sunday_cleanup():
    cur.execute("SELECT chat_id FROM chats")
    chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        if is_silent(cid):
            continue
        try:
            await start_cleanup(cid)
        except Exception as e:
            print(f"Чистка {cid}: {e}")


async def monday_close():
    cur.execute("SELECT chat_id FROM cleanup_state")
    chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        if is_silent(cid):
            continue
        try:
            await end_cleanup(cid)
        except Exception as e:
            print(f"Закрытие чистки {cid}: {e}")


async def remind_check():
    cur.execute("SELECT id,chat_id,user_id,text FROM reminders WHERE done=0 AND due<=%s", (time.time(),))
    for rid, chat_id, uid, text in cur.fetchall():
        try:
            await bot.send_message(chat_id, f"🦇 {name_of(chat_id, uid)}, ты должен: {esc(text)}")
        except Exception:
            pass
        cur.execute("UPDATE reminders SET done=1 WHERE id=%s", (rid,))
        conn.commit()


async def loans_check_job():
    try:
        from handlers.economy import loans_check
        await loans_check()
    except Exception as e:
        print(f"loans_check: {e}")


async def book_check_job():
    try:
        from handlers.join import book_check
        await book_check()
    except Exception as e:
        print(f"book_check: {e}")


def start_scheduler() -> AsyncIOScheduler:
    sched = AsyncIOScheduler(timezone=MSK)
    sched.add_job(hourly_check, "interval", hours=1)
    sched.add_job(sunday_cleanup, "cron", day_of_week="sun", hour=17, minute=0)
    sched.add_job(monday_close, "cron", day_of_week="mon", hour=0, minute=0)
    sched.add_job(remind_check, "interval", minutes=1)
    sched.add_job(loans_check_job, "interval", hours=1)
    sched.add_job(book_check_job, "interval", hours=1)
    sched.start()
    return sched
