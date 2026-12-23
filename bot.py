from aiogram import Dispatcher, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext


import asyncio
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from core.db import init_db
from core.middlewares import CmdAlias, LogosPrefix, MsgCounter, SilentGrid
import core.utils as utils
from core.utils import bot, load_grid

from handlers.join import router as join_router
from handlers.forms import router as forms_router
from handlers.profile import router as profile_router
from handlers.moderation import router as moderation_router
from handlers.cleanup import router as cleanup_router
from handlers.relations import router as relations_router
from handlers.rp import router as rp_router
from handlers.economy import router as economy_router
from handlers.fun import router as fun_router
from games.mafia import router as mafia_router
from games.bunker import router as bunker_router
from games.mini import router as mini_router
from handlers.tracking import router as tracking_router
from services.scheduler import start_scheduler


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())

    # Middleware: порядок важен!
    dp.message.outer_middleware(LogosPrefix())
    dp.message.outer_middleware(SilentGrid())
    dp.message.outer_middleware(MsgCounter())
    dp.message.middleware(CmdAlias())

    @dp.message(Command("cancel", "отмена"))
    async def global_cancel(m: types.Message, state: FSMContext):
        await state.clear()
        await m.answer("🦇 Отменено.")

    # Роутеры команд (tracking_router ВСЕГДА должен быть последним!)
    dp.include_router(join_router)
    dp.include_router(forms_router)
    dp.include_router(profile_router)
    dp.include_router(moderation_router)
    dp.include_router(cleanup_router)
    dp.include_router(relations_router)
    dp.include_router(rp_router)
    dp.include_router(economy_router)
    dp.include_router(fun_router)
    dp.include_router(mafia_router)
    dp.include_router(bunker_router)
    dp.include_router(mini_router)
    dp.include_router(tracking_router)

    return dp


async def main():
    init_db()
    load_grid()

    try:
        utils.BOT_USERNAME = (await bot.get_me()).username or ""
    except Exception as e:
        print(f"get_me: {e}")

    start_scheduler()

    dp = build_dispatcher()
    print("🦇 Логос запущен. Мне лень, но я работаю.")
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
