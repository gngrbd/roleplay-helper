import os
from zoneinfo import ZoneInfo

# Токен и база берутся ТОЛЬКО из переменных окружения (на bothost.ru они уже заданы)
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Задай BOT_TOKEN в переменных окружения!")

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise SystemExit("Задай DATABASE_URL в переменных окружения (PostgreSQL)!")

OWNER_ID = int(os.getenv("OWNER_ID", "8835780872"))

# Анкеты, посты, активность
ANKETA_DAYS = 14              # временно 14, пока ждём Neon; потом поменяешь на 5
POST_NORM = 1
NEW_DAYS = 7                  # «нью» — до N дней в беседе
MSG_NORM_WEEK = 150           # норма сообщений в неделю
POST_MIN_LEN = 0              # минимальная длина поста для «+пост» (0 — без ограничений)

# Неактив и рест
INACTIVE_KICK_DAYS = 5
INACTIVE_REMIND_DAYS = 2      # через сколько дней молчания бот спрашивает «как ты?»
MAX_REST_DAYS = 7
REST_COOLDOWN_DAYS = 30
INACT_QUESTIONS = [
    "Как ты?", "Что делаешь?", "Куда пропал(а)?", "Как дела?",
    "Всё хорошо?", "Чем занят(а)?", "Жив(а) там?", "Как настроение?", "Что нового?",
]

# Модерация и созывы
WARN_LIMIT = 3
WARN_LIMIT_MUTE_HOURS = 24
DEFAULT_WARN_DAYS = 30
DEFAULT_MUTE_MIN = 60
CALL_COOLDOWN_MIN = 10
TAG_SELF = False              # True — любой ставит тег себе; False — только модеры
DEFER_DAYS = 3                # отсрочка по умолчанию
MAX_DEFER_DAYS = 7            # максимум дней отсрочки

# Мафия
MAFIA_MIN, MAFIA_MAX = 5, 15
MAFIA_NIGHT_SEC, MAFIA_DAY_SEC, MAFIA_VOTE_SEC = 60, 90, 45
MAFIA_REWARD_WIN, MAFIA_REWARD_LOSE = 150, 30

# Бункер
BUNKER_MIN, BUNKER_MAX = 4, 12
BUNKER_DISC_SEC, BUNKER_VOTE_SEC = 60, 45
BUNKER_REWARD_WIN, BUNKER_REWARD_LOSE = 120, 20

# Подкаты
PICKUP_EVERY = 75
PICKUP_CHANCE = 0.85

# Личные РПД, работа, кредиты, отношения
RPD_MAX = 50
WORK_COOLDOWN_MIN = 60
CREDIT_START, CREDIT_MIN, CREDIT_MAX = 600, 300, 850
CREDIT_RATE, CREDIT_DAYS = 0.15, 7
CREDIT_PENALTY = 0.05
BANKRUPT_DAYS = 30
BOND_MAX = 1000
MAX_SOROLS = 5

# Время
MSK = ZoneInfo("Europe/Moscow")
DAY = 86400
