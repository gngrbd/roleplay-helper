import random
import time

from aiogram import F, Router, types

from config import PICKUP_CHANCE, PICKUP_EVERY
from core.db import conn, cur
from core.texts import PICKUP_AUTO
from core.utils import ensure_user, remember_msg, today_str
from games.mini import games_text
from handlers.cleanup import hashtag_post
from handlers.fun import logos_pickup

router = Router()

pickup_counter: dict[int, int] = {}


@router.message(F.chat.type.in_({"group", "supergroup"}))
async def track(m: types.Message):
    remember_msg(m)
    try:
        await games_text(m)
    except Exception as e:
        print(f"games_text: {e}")

    u = m.from_user
    if not u or u.is_bot:
        return
    text = m.text or m.caption or ""
    if not text or text.startswith("/"):
        return

    ensure_user(m.chat.id, u)
    now = time.time()
    cur.execute("UPDATE users SET last_active=%s WHERE chat_id=%s AND user_id=%s", (now, m.chat.id, u.id))
    cur.execute(
        "INSERT INTO msg_stats(chat_id,user_id,day,cnt) VALUES(%s,%s,%s,1) "
        "ON CONFLICT(chat_id,user_id,day) DO UPDATE SET cnt=msg_stats.cnt+1",
        (m.chat.id, u.id, today_str()),
    )
    conn.commit()

    await hashtag_post(m)

    n = pickup_counter.get(m.chat.id, 0) + 1
    if n >= PICKUP_EVERY:
        n = 0
        if random.random() < PICKUP_CHANCE:
            await logos_pickup(m.chat.id, PICKUP_AUTO, reply_to=m, name=u.full_name)
    pickup_counter[m.chat.id] = n
