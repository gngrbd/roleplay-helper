import aiohttp

CITY_ALIASES = {
    "питер": "Санкт-Петербург",
    "спб": "Санкт-Петербург",
    "санкт петербург": "Санкт-Петербург",
    "мск": "Москва",
    "москва сити": "Москва",
    "екб": "Екатеринбург",
    "ека": "Екатеринбург",
    "нск": "Новосибирск",
    "новосиб": "Новосибирск",
    "нн": "Нижний Новгород",
    "нижний": "Нижний Новгород",
    "краснодар": "Краснодар",
    "ростов": "Ростов-на-Дону",
    "владик": "Владивосток",
    "казань": "Казань",
    "калининград": "Калининград",
}

WMO = {
    0: "☀️ ясно",
    1: "🌤 в основном ясно",
    2: "⛅ переменная облачность",
    3: "☁️ пасмурно",
    45: "🌫 туман",
    48: "🌫 изморозь",
    51: "🌦 лёгкая морось",
    53: "🌦 морось",
    55: "🌧 сильная морось",
    56: "🌧 ледяная морось",
    57: "🌧 ледяная морось",
    61: "🌧 небольшой дождь",
    63: "🌧 дождь",
    65: "🌧 сильный дождь",
    66: "🌧 ледяной дождь",
    67: "🌧 ледяной дождь",
    71: "🌨 небольшой снег",
    73: "🌨 снег",
    75: "❄️ сильный снег",
    77: "🌨 снежная крупа",
    80: "🌦 ливень",
    81: "🌧 сильный ливень",
    82: "⛈ очень сильный ливень",
    85: "🌨 снегопад",
    86: "❄️ сильный снегопад",
    95: "⛈ гроза",
    96: "⛈ гроза с градом",
    99: "⛈ сильная гроза с градом",
}


async def fetch_weather(city: str):
    """Реальная погода через Open-Meteo (без ключа). Возвращает (название, current) или None."""
    q = CITY_ALIASES.get(city.strip().lower(), city.strip())
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as ses:
        async with ses.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": q, "count": 1, "language": "ru"},
        ) as r:
            geo = (await r.json()).get("results")
        if not geo:
            return None
        g = geo[0]
        async with ses.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": g["latitude"],
                "longitude": g["longitude"],
                "timezone": "auto",
                "wind_speed_unit": "ms",
                "current": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "precipitation,weather_code,wind_speed_10m,pressure_msl"
                ),
            },
        ) as r:
            cur_w = (await r.json())["current"]
    place = ", ".join(
        x
        for x in (
            g.get("name"),
            g.get("admin1") if g.get("admin1") != g.get("name") else None,
            g.get("country"),
        )
        if x
    )
    return place, cur_w