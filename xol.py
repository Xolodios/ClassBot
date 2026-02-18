import telebot
import requests
import os
from datetime import datetime, timedelta
import threading
import time
import pytz
from threading import Lock
from io import BytesIO
import socket
import dns.resolver

TOKEN = '7770364922:AAG4RPfB6ES_eULlr0JlJuJsyYZWC01gaS4'
bot = telebot.TeleBot(TOKEN, threaded=True, num_threads=10)

proxies = {
    'http': 'http://proxy-server:8.8.8.8',
}

# WeatherAPI ключ (замените на свой!)
WEATHERAPI_KEY = '47b03b29038d4ba58c9155941261002'  # ЗАМЕНИТЕ НА СВОЙ КЛЮЧ!
WEATHERAPI_URL = "https://api.weatherapi.com/v1"

# Структуры данных
user_data = {}  # {user_id: {"birthdays": {}, "last_message": {...}}}
global_birthdays = {}  # {"name": (day, month, year)}
NOVOSIBIRSK_TZ = pytz.timezone('Asia/Novosibirsk')

# Блокировки и кэш
data_lock = Lock()
file_lock = Lock()
weather_cache = {}
cache_lock = Lock()
CACHE_TTL = 600  # 10 минут


def load_birthdays():
    """Загрузка дней рождений из файлов"""
    try:
        # Персональные дни рождения
        if os.path.exists('birthdays.txt'):
            with open('birthdays.txt', 'r', encoding='utf-8', errors='ignore') as f:
                for line in f.readlines():
                    user_id, name, day, month, year = line.strip().split('|')
                    user_id = int(user_id)
                    if user_id not in user_data:
                        init_user_data(user_id)
                    user_data[user_id]["birthdays"][name] = (
                        int(day), int(month), int(year) if year != 'None' else None)

        # Общие дни рождения
        if os.path.exists('global_birthdays.txt'):
            with open('global_birthdays.txt', 'r', encoding='utf-8', errors='ignore') as f:
                for line in f.readlines():
                    parts = line.strip().split('|')
                    if len(parts) >= 4:
                        name, day, month, year = parts[0], parts[1], parts[2], parts[3]
                        global_birthdays[name] = (
                            int(day), int(month), int(year) if year != 'None' else None)
    except Exception as e:
        print(f"Ошибка загрузки дней рождений: {e}")


def save_birthdays_async():
    """Асинхронное сохранение дней рождений"""

    def save_task():
        try:
            # Персональные дни рождения
            with open('birthdays.txt', 'w', encoding='utf-8') as f:
                with data_lock:
                    for user_id, data in user_data.items():
                        for name, (day, month, year) in data["birthdays"].items():
                            f.write(f"{user_id}|{name}|{day}|{month}|{year or 'None'}\n")

            # Общие дни рождения
            with open('global_birthdays.txt', 'w', encoding='utf-8') as f:
                with data_lock:
                    for name, (day, month, year) in global_birthdays.items():
                        f.write(f"{name}|{day}|{month}|{year or 'None'}\n")
        except Exception as e:
            print(f"Ошибка сохранения дней рождений: {e}")

    threading.Thread(target=save_task, daemon=True).start()


def init_user_data(user_id):
    """Инициализация данных пользователя"""
    with data_lock:
        if user_id not in user_data:
            user_data[user_id] = {
                "birthdays": {},
                "last_message": None
            }


def create_back_button():
    """Создание кнопки 'Назад'"""
    markup = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(telebot.types.KeyboardButton("🔙 Назад"))
    return markup


def create_main_menu_mini():
    """Создание мини-главного меню (2 кнопки)"""
    markup = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(
        telebot.types.KeyboardButton("🌤 Погода"),
        telebot.types.KeyboardButton("🎂 Дни рождения")
    )
    return markup


def create_main_menu_full():
    """Создание полного главного меню (с подробным описанием)"""
    markup = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(
        telebot.types.KeyboardButton("/Погода"),
        telebot.types.KeyboardButton("/Дни_рождения")
    )
    return markup


def create_birthdays_menu():
    """Создание меню дней рождения"""
    markup = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(
        telebot.types.KeyboardButton("Добавить день рождения"),
        telebot.types.KeyboardButton("Мои дни рождения")
    )
    markup.add(
        telebot.types.KeyboardButton("Общие дни рождения"),
        telebot.types.KeyboardButton("Ближайшие дни рождения")
    )
    markup.add(telebot.types.KeyboardButton("🔙 Назад"))
    return markup

def format_weather_message(weather_data, username):
    """Форматирование сообщения о погоде из WeatherAPI"""
    if not weather_data or 'current' not in weather_data:
        return None, None

    current = weather_data.get('current', {})
    location = weather_data.get('location', {})
    forecast = weather_data.get('forecast', {}).get('forecastday', [])

    # Текущая погода
    city_name = location.get('name', 'Неизвестный город')
    country = location.get('country', '')
    temp_c = current.get('temp_c', 'Н/Д')
    feelslike_c = current.get('feelslike_c', 'Н/Д')
    humidity = current.get('humidity', 'Н/Д')
    wind_kph = current.get('wind_kph', 'Н/Д')
    condition = current.get('condition', {}).get('text', 'Н/Д')

    # Иконка
    icon_url = current.get('condition', {}).get('icon')
    if icon_url and icon_url.startswith('//'):
        icon_url = 'https:' + icon_url

    # Формируем текст текущей погоды
    if country:
        current_text = (f'🌍 Город: {city_name}, {country}\n'
                        f'🌡 Температура: {temp_c}°C (ощущается {feelslike_c}°C)\n'
                        f'📝 {condition}\n'
                        f'💧 Влажность: {humidity}%\n'
                        f'💨 Ветер: {wind_kph} км/ч')
    else:
        current_text = (f'🌍 Город: {city_name}\n'
                        f'🌡 Температура: {temp_c}°C (ощущается {feelslike_c}°C)\n'
                        f'📝 {condition}\n'
                        f'💧 Влажность: {humidity}%\n'
                        f'💨 Ветер: {wind_kph} км/ч')

    # Прогноз
    forecast_text = "📅 Прогноз на 3 дня:\n"

    if forecast:
        for i, day_data in enumerate(forecast[:3]):
            date = datetime.strptime(day_data['date'], '%Y-%m-%d').strftime('%d.%m')
            day_info = day_data.get('day', {})
            max_temp = day_info.get('maxtemp_c', 'Н/Д')
            min_temp = day_info.get('mintemp_c', 'Н/Д')
            condition_day = day_info.get('condition', {}).get('text', 'Н/Д')

            if i == 0:
                day_name = "Сегодня"
            elif i == 1:
                day_name = "Завтра"
            else:
                day_name = date

            forecast_text += f"• {day_name}: {condition_day}, {min_temp}°C...{max_temp}°C\n"
    else:
        forecast_text += "Прогноз временно недоступен"

    full_text = f'Привет, {username}!\n\n{current_text}\n\n{forecast_text}'

    return full_text, icon_url

def diagnose_connection():
    """Диагностика сетевого подключения к WeatherAPI"""
    print("\n🔍 Диагностика подключения...")

    # Проверка DNS
    try:
        dns_resolver = dns.resolver.Resolver()
        dns_resolver.timeout = 3
        dns_resolver.lifetime = 3
        answers = dns_resolver.resolve('api.weatherapi.com', 'A')
        print(f"✅ DNS резолвинг: {answers[0].address}")
    except Exception as e:
        print(f"❌ Ошибка DNS: {e}")

    # Проверка соединения
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        result = sock.connect_ex(('api.weatherapi.com', 443))
        if result == 0:
            print("✅ TCP соединение на порт 443 установлено")
        else:
            print(f"❌ TCP соединение не установлено (код: {result})")
        sock.close()
    except Exception as e:
        print(f"❌ Ошибка соединения: {e}")

    # Проверка через HTTP
    try:
        import requests
        response = requests.get('https://api.weatherapi.com/v1/current.json',
                                params={'q': 'London'}, timeout=5)
        print(f"✅ HTTP запрос выполнен, статус: {response.status_code}")
    except requests.exceptions.Timeout:
        print("❌ Таймаут HTTP запроса")
    except requests.exceptions.ConnectionError:
        print("❌ Ошибка подключения HTTP")
    except Exception as e:
        print(f"❌ Другая ошибка: {e}")


# Добавляем несколько провайдеров погоды для надежности
WEATHER_PROVIDERS = [
    {
        'name': 'WeatherAPI (основной)',
        'url': 'https://api.weatherapi.com/v1/forecast.json',
        'key': WEATHERAPI_KEY,
        'params': lambda city: {
            'key': WEATHERAPI_KEY,
            'q': city,
            'days': 3,
            'lang': 'ru',
            'aqi': 'no',
            'alerts': 'no'
        }
    },
    {
        'name': 'Open-Meteo (бесплатный, без ключа)',
        'url': 'https://api.open-meteo.com/v1/forecast',
        'params': lambda city: None  # Требуется геокодинг
    }
]


def get_coordinates(city):
    """Получение координат города через OpenStreetMap"""
    try:
        url = "https://nominatim.openstreetmap.org/search"
        params = {
            'q': city,
            'format': 'json',
            'limit': 1
        }
        headers = {
            'User-Agent': 'WeatherBot/1.0'
        }
        response = requests.get(url, params=params, headers=headers, timeout=5)
        if response.status_code == 200 and response.json():
            data = response.json()[0]
            return float(data['lat']), float(data['lon'])
    except Exception as e:
        print(f"Ошибка геокодинга: {e}")
    return None, None


def get_weather_openmeteo(city):
    """Получение погоды через Open-Meteo (бесплатно, без ключа)"""
    lat, lon = get_coordinates(city)
    if not lat or not lon:
        return None

    try:
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            'latitude': lat,
            'longitude': lon,
            'current_weather': 'true',
            'daily': 'weathercode,temperature_2m_max,temperature_2m_min',
            'forecast_days': 3,
            'timezone': 'auto'
        }
        response = requests.get(url, params=params, timeout=5)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"Ошибка Open-Meteo: {e}")
    return None


def get_weather_data_with_fallback(city):
    """Получение данных о погоде с несколькими попытками и разными провайдерами"""

    # Пробуем WeatherAPI
    data = get_weather_data_weatherapi(city)
    if data:
        return data, 'weatherapi'

    # Пробуем Open-Meteo как fallback
    data = get_weather_openmeteo(city)
    if data:
        return data, 'openmeteo'

    return None, None


def get_weather_data_weatherapi(city):
    """Получение погоды через WeatherAPI"""
    cache_key = f"weather_{city.lower()}"

    with cache_lock:
        if cache_key in weather_cache:
            cached_time, data = weather_cache[cache_key]
            if time.time() - cached_time < CACHE_TTL:
                return data

    try:
        url = f"{WEATHERAPI_URL}/forecast.json"
        params = {
            'key': WEATHERAPI_KEY,
            'q': city,
            'days': 3,
            'lang': 'ru',
            'aqi': 'no',
            'alerts': 'no'
        }

        # Пробуем с разными таймаутами
        for timeout in [3]:
            try:
                response = requests.get(url, params=params, timeout=timeout)
                if response.status_code == 200:
                    data = response.json()
                    with cache_lock:
                        weather_cache[cache_key] = (time.time(), data)
                    print(f"✅ WeatherAPI успешно для {city}")
                    return data
                elif response.status_code == 403:
                    print("⚠️ Доступ к WeatherAPI заблокирован (403)")
                    return None
            except requests.exceptions.Timeout:
                print(f"⚠️ Таймаут {timeout}с для WeatherAPI")
                continue
            except Exception as e:
                print(f"⚠️ Ошибка: {e}")
                continue

        return None

    except Exception as e:
        print(f"❌ Ошибка WeatherAPI: {e}")
        return None


def format_weather_message_universal(weather_data, provider, city, username):
    """Универсальное форматирование погоды из разных источников"""

    if provider == 'weatherapi':
        return format_weather_message(weather_data, username)

    elif provider == 'openmeteo':
        try:
            current = weather_data.get('current_weather', {})
            daily = weather_data.get('daily', {})

            temp = current.get('temperature', 'Н/Д')
            wind = current.get('windspeed', 'Н/Д')

            # Коды погоды Open-Meteo
            weather_codes = {
                0: 'Ясно', 1: 'В основном ясно', 2: 'Переменная облачность',
                3: 'Пасмурно', 45: 'Туман', 48: 'Изморозь',
                51: 'Морось', 53: 'Морось', 55: 'Морось',
                61: 'Дождь', 63: 'Дождь', 65: 'Дождь',
                71: 'Снег', 73: 'Снег', 75: 'Снег',
                80: 'Ливень', 81: 'Ливень', 82: 'Ливень',
                95: 'Гроза'
            }

            code = current.get('weathercode', 0)
            condition = weather_codes.get(code, 'Неизвестно')

            text = (f'🌍 Город: {city}\n'
                    f'🌡 Температура: {temp}°C\n'
                    f'📝 {condition}\n'
                    f'💨 Ветер: {wind} км/ч')

            return text, None

        except Exception as e:
            print(f"Ошибка форматирования Open-Meteo: {e}")
            return None, None

    return None, None


def send_weather_robust(user_id, city, username):
    """Надежная отправка погоды с несколькими источниками"""

    def weather_task():
        # Сначала пытаемся получить из кэша
        cache_key = f"weather_{city.lower()}"
        with cache_lock:
            if cache_key in weather_cache:
                cached_time, cached_data = weather_cache[cache_key]
                if time.time() - cached_time < CACHE_TTL:
                    # Используем кэшированные данные
                    provider = cached_data.get('provider', 'weatherapi')
                    if provider == 'weatherapi':
                        full_text, icon_url = format_weather_message(cached_data['data'], username)
                    else:
                        full_text, icon_url = format_weather_message_universal(
                            cached_data['data'], provider, city, username)

                    if full_text:
                        send_weather_message(user_id, full_text, icon_url, cached=True)
                        return

        # Пробуем получить свежие данные
        data, provider = get_weather_data_with_fallback(city)

        if not data:
            bot.send_message(user_id,
                             f'❌ Не удалось получить погоду для города "{city}".\n'
                             f'Проблемы с подключением к сервисам погоды.\n'
                             f'Попробуйте позже.',
                             reply_markup=create_back_button())
            return

        # Кэшируем результат
        with cache_lock:
            weather_cache[cache_key] = (time.time(), {
                'data': data,
                'provider': provider
            })

        # Форматируем и отправляем
        if provider == 'weatherapi':
            full_text, icon_url = format_weather_message(data, username)
        else:
            full_text, icon_url = format_weather_message_universal(data, provider, city, username)

        if full_text:
            send_weather_message(user_id, full_text, icon_url)
        else:
            bot.send_message(user_id, f'❌ Ошибка обработки данных погоды для "{city}".',
                             reply_markup=create_back_button())

    threading.Thread(target=weather_task, daemon=True).start()


def send_weather_message(user_id, full_text, icon_url, cached=False):
    """Отправка сообщения с погодой"""
    if cached:
        full_text = f"{full_text}\n\n⏱ (кэшированные данные)"

    if icon_url:
        try:
            response = requests.get(icon_url, stream=True, timeout=3)
            if response.status_code == 200:
                img_data = BytesIO()
                for chunk in response.iter_content(1024):
                    img_data.write(chunk)
                img_data.seek(0)

                bot.send_photo(user_id, img_data,
                               caption=full_text,
                               reply_markup=create_back_button())
            else:
                bot.send_message(user_id, full_text,
                                 reply_markup=create_back_button())
        except Exception as e:
            print(f"Ошибка загрузки иконки: {e}")
            bot.send_message(user_id, full_text,
                             reply_markup=create_back_button())
    else:
        bot.send_message(user_id, full_text,
                         reply_markup=create_back_button())


def check_birthday_reminders():
    """Проверка дней рождений для напоминаний"""
    while True:
        try:
            today = datetime.now(NOVOSIBIRSK_TZ)
            tomorrow = today + timedelta(days=1)

            with data_lock:
                for user_id, data in user_data.items():
                    reminders = []

                    # Персональные дни рождения
                    for name, (day, month, year) in data["birthdays"].items():
                        if (day, month) == (tomorrow.day, tomorrow.month):
                            age = f" ({tomorrow.year - year} лет)" if year else ""
                            reminders.append(f"Завтра день рождения у {name}{age}!")

                    # Общие дни рождения
                    for name, (day, month, year) in global_birthdays.items():
                        if (day, month) == (tomorrow.day, tomorrow.month):
                            age = f" ({tomorrow.year - year} лет)" if year else ""
                            reminders.append(f"Завтра общий день рождения у {name}{age}!")

                    if reminders:
                        try:
                            bot.send_message(user_id, "\n".join(reminders))
                        except:
                            pass

            # Спим до следующей проверки (в 00:00 по Новосибирску)
            now = datetime.now(NOVOSIBIRSK_TZ)
            next_day = now + timedelta(days=1)
            next_check = NOVOSIBIRSK_TZ.localize(datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0))
            sleep_seconds = (next_check - now).total_seconds()
            time.sleep(max(60, sleep_seconds))

        except Exception as e:
            print(f"Ошибка в check_birthday_reminders: {e}")
            time.sleep(3600)


# Обработчики команд

@bot.message_handler(commands=['start'])
def start(message):
    """Полное главное меню с подробным описанием (только при /start)"""
    markup = create_main_menu_full()

    text = (
        '👋 Привет! Я бот, который помогает помнить о важном и быть в курсе погоды.\n\n'
        '📌 Вот что я умею:\n'
        '1️⃣ Напоминать о днях рождения\n'
        '— Просто добавьте имя и дату рождения друга или родственника\n'
        '— Я сам напомню вам за день до праздника 🎉\n'
        '— Можно посмотреть весь список или ближайшие дни рождения\n\n'
        '2️⃣ Показывать погоду\n'
        '— Мгновенно выдам прогноз по любому городу\n'
        '— Расскажу: температура, ощущается, влажность, ветер, описание\n'
        '— А ещё дам прогноз на 3 дня вперёд ☀️🌧🌨\n\n'
        '👇 Выберите нужный раздел в меню ниже:')

    bot.send_message(message.chat.id, text, reply_markup=markup)


@bot.message_handler(commands=['помощь', 'help', 'Помощь', 'Help'])
def help_command(message):
    """Команда помощи - показывает полное меню"""
    start(message)


@bot.message_handler(commands=['погода', 'Погода', '/weather', '/Weather'])
def weather_command_handler(message):
    """Обработчик команды погоды"""
    bot.send_message(message.chat.id, 'Введите название города:',
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_custom_city)


@bot.message_handler(func=lambda message: message.text in ["🌤 Погода", "/Погода", "Погода"])
def weather_button_handler(message):
    """Обработчик кнопки погоды"""
    bot.send_message(message.chat.id, 'Введите название города:',
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_custom_city)


@bot.message_handler(commands=['дни_рождения', 'Дни_рождения', '/birthday', '/Birthday'])
def birthday_command_handler(message):
    """Обработчик команды дней рождения"""
    birthday_menu_handler(message)


@bot.message_handler(func=lambda message: message.text in ["🎂 Дни рождения", "/Дни_рождения", "Дни рождения"])
def birthday_menu_handler(message):
    """Обработчик кнопки дней рождения - показывает меню дней рождения"""
    markup = create_birthdays_menu()
    bot.send_message(message.chat.id, "Выберите действие:", reply_markup=markup)


@bot.message_handler(func=lambda message: message.text == "🔙 Назад")
def back_handler(message):
    """Обработчик кнопки Назад - всегда возвращает в мини-главное меню"""
    markup = create_main_menu_mini()
    bot.send_message(message.chat.id, "Главное меню:", reply_markup=markup)


@bot.message_handler(func=lambda message: message.text in [
    "Добавить день рождения",
    "Мои дни рождения",
    "Общие дни рождения",
    "Ближайшие дни рождения"
])
def handle_birthday_actions(message):
    """Обработка действий с днями рождения"""
    if message.text == "Добавить день рождения":
        bot.send_message(message.chat.id, "Введите имя человека:",
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_name_step)
    elif message.text == "Мои дни рождения":
        list_birthdays(message, personal=True)
    elif message.text == "Общие дни рождения":
        list_birthdays(message, personal=False)
    elif message.text == "Ближайшие дни рождения":
        show_nearest_birthdays(message)


def process_name_step(message):
    """Обработка ввода имени для дня рождения"""
    if message.text == "🔙 Назад":
        # Возвращаемся в меню дней рождения
        markup = create_birthdays_menu()
        bot.send_message(message.chat.id, "Выберите действие:", reply_markup=markup)
        return

    bot.send_message(message.chat.id,
                     f"Введите дату рождения для {message.text} (в формате ДД.ММ.ГГГГ, например, 15.05.1990):\n(Год можно пропустить)",
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_date_step, message.text)


def process_date_step(message, name):
    """Обработка ввода даты рождения"""
    if message.text == "🔙 Назад":
        # Возвращаемся к вводу имени
        bot.send_message(message.chat.id, "Введите имя человека:",
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_name_step)
        return

    try:
        date_parts = message.text.split('.')
        if len(date_parts) == 2:
            day, month = map(int, date_parts)
            year = None
        elif len(date_parts) == 3:
            day, month, year = map(int, date_parts)
        else:
            raise ValueError("Неверный формат даты")

        if not (1 <= day <= 31 and 1 <= month <= 12):
            raise ValueError("Некорректная дата")

        user_id = message.chat.id
        init_user_data(user_id)
        with data_lock:
            user_data[user_id]["birthdays"][name] = (day, month, year)

        save_birthdays_async()

        age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
        bot.send_message(user_id, f"✅ День рождения {name} ({day:02d}.{month:02d}{age_info}) сохранен!",
                         reply_markup=create_back_button())

    except (ValueError, IndexError) as e:
        print(e)
        bot.send_message(message.chat.id,
                         "❌ Ошибка! Введите дату в формате ДД.ММ или ДД.ММ.ГГГГ (например, 15.05 или 15.05.1990)",
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_date_step, name)


def list_birthdays(message, personal=True):
    """Показать список дней рождений"""
    user_id = message.chat.id
    init_user_data(user_id)

    if personal:
        with data_lock:
            if not user_data[user_id]["birthdays"]:
                bot.send_message(user_id, "У вас нет сохраненных персональных дней рождений.",
                                 reply_markup=create_back_button())
                return

            response = "📅 Ваши дни рождения:\n"
            for name, (day, month, year) in user_data[user_id]["birthdays"].items():
                age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
                response += f"• {name}: {day:02d}.{month:02d}{age_info}\n"
    else:
        if not global_birthdays:
            bot.send_message(user_id, "Нет сохраненных общих дней рождений.",
                             reply_markup=create_back_button())
            return

        response = "📅 Общие дни рождения:\n"
        with data_lock:
            for name, (day, month, year) in global_birthdays.items():
                age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
                response += f"• {name}: {day:02d}.{month:02d}{age_info}\n"

    bot.send_message(user_id, response, reply_markup=create_back_button())


def show_nearest_birthdays(message):
    """Показать ближайшие дни рождения"""
    user_id = message.chat.id
    init_user_data(user_id)

    # Используем новосибирское время
    today = datetime.now(NOVOSIBIRSK_TZ)
    upcoming = []

    # Персональные дни рождения
    with data_lock:
        for name, (day, month, year) in user_data.get(user_id, {}).get("birthdays", {}).items():
            current_year = today.year
            bday_date = NOVOSIBIRSK_TZ.localize(datetime(current_year, month, day))

            if bday_date < today:
                bday_date = NOVOSIBIRSK_TZ.localize(datetime(current_year + 1, month, day))

            days_until = (bday_date - today).days

            if 0 <= days_until <= 30:
                age_info = f" (исполняется {current_year - year})" if year else ""
                upcoming.append((days_until, name, day, month, age_info, "личный"))

    # Общие дни рождения
    with data_lock:
        for name, (day, month, year) in global_birthdays.items():
            current_year = today.year
            bday_date = NOVOSIBIRSK_TZ.localize(datetime(current_year, month, day))

            if bday_date < today:
                bday_date = NOVOSIBIRSK_TZ.localize(datetime(current_year + 1, month, day))

            days_until = (bday_date - today).days

            if 0 <= days_until <= 30:
                age_info = f" (исполняется {current_year - year})" if year else ""
                upcoming.append((days_until, name, day, month, age_info, "общий"))

    if not upcoming:
        bot.send_message(user_id, "В ближайшие 30 дней дней рождения не предвидится.",
                         reply_markup=create_back_button())
        return

    upcoming.sort()
    response = "🎂 Ближайшие дни рождения:\n"
    for days, name, day, month, age_info, bday_type in upcoming:
        if days == 0:
            when = "Сегодня"
        elif days == 1:
            when = "Завтра"
        else:
            when = f"Через {days} дней"
        response += f"• {when}: {name} ({day:02d}.{month:02d}){age_info} ({bday_type})\n"

    bot.send_message(user_id, response, reply_markup=create_back_button())


def process_custom_city(message):
    """Обработка ввода города для погоды"""
    if message.text == "🔙 Назад":
        markup = create_main_menu_mini()
        bot.send_message(message.chat.id, "Главное меню:", reply_markup=markup)
        return

    # Проверяем, что это не команда
    if message.text.startswith('/'):
        bot.send_message(message.chat.id, "Пожалуйста, введите название города, а не команду.")
        bot.send_message(message.chat.id, 'Введите название города:',
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_custom_city)
        return

    send_weather_robust(message.chat.id, message.text, message.from_user.first_name)


@bot.message_handler(func=lambda message: True)
def handle_all_messages(message):
    """Обработка всех остальных сообщений (ввод города)"""
    # Игнорируем команды и кнопки, которые уже обработаны
    if (message.text.startswith('/') or
            message.text == "🔙 Назад" or
            message.text in ["🌤 Погода", "🎂 Дни рождения", "/Погода", "/Дни_рождения"] or
            message.text in ["Добавить день рождения", "Мои дни рождения",
                             "Общие дни рождения", "Ближайшие дни рождения"]):
        return

    # Если сообщение не пустое, считаем его городом для погоды
    if message.text and len(message.text.strip()) > 1:
        send_weather_robust(message.chat.id, message.text.strip(), message.from_user.first_name)
    else:
        # Показываем мини-меню для некорректного ввода
        markup = create_main_menu_mini()
        bot.send_message(message.chat.id,
                         "Я не понимаю ваш запрос.\n\nВыберите действие из меню:",
                         reply_markup=markup)


# Загрузка данных при старте
load_birthdays()

# Запуск потока для напоминаний
reminder_thread = threading.Thread(target=check_birthday_reminders)
reminder_thread.daemon = True
reminder_thread.start()

# Меню команд
bot.set_my_commands([
    telebot.types.BotCommand("start", "Полное главное меню"),
    telebot.types.BotCommand("help", "Помощь"),
    telebot.types.BotCommand("weather", "Узнать погоду"),
    telebot.types.BotCommand("birthday", "Управление днями рождения"),
])

if __name__ == '__main__':
    print("🤖 Бот запущен...")
    print("📱 Ожидание сообщений...")

    restart_delay = 5  # Начальная задержка перезапуска

    while True:
        try:
            print(f"\n{'=' * 50}")
            print(f"Запуск бота...")
            print(f"{'=' * 50}")

            bot.polling(none_stop=True, interval=0.1, timeout=30)

        except Exception as e:
            print(f"⚠️ Ошибка: {type(e).__name__}: {e}")
            print(f"🔄 Перезапуск через {restart_delay} секунд...")
            time.sleep(restart_delay)

            # Увеличиваем задержку при повторных ошибках (но не более 60 секунд)
            restart_delay = min(restart_delay * 1.5, 60)

            # Пытаемся остановить polling
            try:
                bot.stop_polling()
            except:
                pass