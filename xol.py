import telebot
import requests
import os
import sys
from datetime import datetime, timedelta
import threading
import time
import pytz
from threading import Lock
from io import BytesIO
import signal
import logging

# Настраиваем логирование для отслеживания проблем
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

TOKEN = '7770364922:AAG4RPfB6ES_eULlr0JlJuJsyYZWC01gaS4'

# ВАЖНО: для Docker нужно отключить threading и использовать простой polling
bot = telebot.TeleBot(TOKEN, threaded=False)  # threaded=False для Docker

# WeatherAPI ключ
WEATHERAPI_KEY = '47b03b29038d4ba58c9155941261002'
WEATHERAPI_URL = "https://api.weatherapi.com/v1"

# Структуры данных
user_data = {}
global_birthdays = {}
NOVOSIBIRSK_TZ = pytz.timezone('Asia/Novosibirsk')

# Блокировки и кэш
data_lock = Lock()
file_lock = Lock()
weather_cache = {}
cache_lock = Lock()
CACHE_TTL = 600

# Флаг для graceful shutdown
running = True


def signal_handler(signum, frame):
    """Обработка сигналов для graceful shutdown"""
    global running
    logger.info("Получен сигнал завершения, останавливаем бота...")
    running = False
    sys.exit(0)


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def load_birthdays():
    """Загрузка дней рождений из файлов"""
    try:
        # Персональные дни рождения
        if os.path.exists('birthdays.txt'):
            with open('birthdays.txt', 'r', encoding='utf-8', errors='ignore') as f:
                for line in f.readlines():
                    if line.strip():
                        user_id, name, day, month, year = line.strip().split('|')
                        user_id = int(user_id)
                        if user_id not in user_data:
                            init_user_data(user_id)
                        user_data[user_id]["birthdays"][name] = (
                            int(day), int(month), int(year) if year != 'None' else None)
            logger.info(f"Загружены персональные дни рождения")

        # Общие дни рождения
        if os.path.exists('global_birthdays.txt'):
            with open('global_birthdays.txt', 'r', encoding='utf-8', errors='ignore') as f:
                for line in f.readlines():
                    parts = line.strip().split('|')
                    if len(parts) >= 4 and line.strip():
                        name, day, month, year = parts[0], parts[1], parts[2], parts[3]
                        global_birthdays[name] = (
                            int(day), int(month), int(year) if year != 'None' else None)
            logger.info(f"Загружены общие дни рождения")
    except Exception as e:
        logger.error(f"Ошибка загрузки дней рождений: {e}")


def save_birthdays():
    """Синхронное сохранение дней рождений"""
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
        logger.debug("Дни рождения сохранены")
    except Exception as e:
        logger.error(f"Ошибка сохранения дней рождений: {e}")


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
    """Создание мини-главного меню"""
    markup = telebot.types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(
        telebot.types.KeyboardButton("🌤 Погода"),
        telebot.types.KeyboardButton("🎂 Дни рождения")
    )
    return markup


def create_main_menu_full():
    """Создание полного главного меню"""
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


def get_weather_data(city):
    """Получение погоды через WeatherAPI"""
    cache_key = f"weather_{city.lower()}"

    # Проверка кэша
    with cache_lock:
        if cache_key in weather_cache:
            cached_time, data = weather_cache[cache_key]
            if time.time() - cached_time < CACHE_TTL:
                logger.info(f"Использую кэш для {city}")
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

        logger.info(f"Запрос погоды для {city}")
        response = requests.get(url, params=params, timeout=10)

        if response.status_code == 200:
            data = response.json()
            with cache_lock:
                weather_cache[cache_key] = (time.time(), data)
            logger.info(f"✅ Успешно получена погода для {city}")
            return data
        else:
            logger.error(f"Ошибка API: {response.status_code}")
            return None

    except requests.exceptions.Timeout:
        logger.error(f"Таймаут при запросе погоды для {city}")
        return None
    except requests.exceptions.ConnectionError:
        logger.error(f"Ошибка подключения при запросе погоды для {city}")
        return None
    except Exception as e:
        logger.error(f"Ошибка при запросе погоды: {e}")
        return None


def format_weather_message(weather_data, username):
    """Форматирование сообщения о погоде"""
    if not weather_data or 'current' not in weather_data:
        return None, None

    current = weather_data.get('current', {})
    location = weather_data.get('location', {})
    forecast = weather_data.get('forecast', {}).get('forecastday', [])

    city_name = location.get('name', 'Неизвестный город')
    country = location.get('country', '')
    temp_c = current.get('temp_c', 'Н/Д')
    feelslike_c = current.get('feelslike_c', 'Н/Д')
    humidity = current.get('humidity', 'Н/Д')
    wind_kph = current.get('wind_kph', 'Н/Д')
    condition = current.get('condition', {}).get('text', 'Н/Д')

    icon_url = current.get('condition', {}).get('icon')
    if icon_url and icon_url.startswith('//'):
        icon_url = 'https:' + icon_url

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


def send_weather_with_icon(user_id, full_text, icon_url):
    """Отправка погоды с иконкой"""
    if icon_url:
        try:
            response = requests.get(icon_url, timeout=5)
            if response.status_code == 200:
                img_data = BytesIO(response.content)
                bot.send_photo(user_id, img_data,
                               caption=full_text,
                               reply_markup=create_back_button())
                return
        except Exception as e:
            logger.error(f"Ошибка загрузки иконки: {e}")

    # Если не получилось с иконкой, отправляем без неё
    bot.send_message(user_id, full_text, reply_markup=create_back_button())


# Обработчики команд
@bot.message_handler(commands=['start'])
def start(message):
    """Полное главное меню"""
    logger.info(f"Пользователь {message.from_user.id} запустил бота")
    markup = create_main_menu_full()
    text = ('👋 Привет! Я бот, который помогает помнить о важном и быть в курсе погоды.\n\n'
            '📌 Вот что я умею:\n'
            '1️⃣ Напоминать о днях рождения\n'
            '2️⃣ Показывать погоду\n\n'
            '👇 Выберите нужный раздел в меню ниже:')
    bot.send_message(message.chat.id, text, reply_markup=markup)


@bot.message_handler(commands=['help', 'помощь'])
def help_command(message):
    """Команда помощи"""
    start(message)


@bot.message_handler(commands=['weather', 'погода'])
def weather_command(message):
    """Обработчик команды погоды"""
    bot.send_message(message.chat.id, 'Введите название города:',
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_city_input)


@bot.message_handler(func=lambda message: message.text in ["🌤 Погода", "/Погода"])
def weather_button(message):
    """Обработчик кнопки погоды"""
    bot.send_message(message.chat.id, 'Введите название города:',
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_city_input)


@bot.message_handler(commands=['birthday', 'дни_рождения'])
def birthday_command(message):
    """Обработчик команды дней рождения"""
    show_birthday_menu(message)


@bot.message_handler(func=lambda message: message.text in ["🎂 Дни рождения", "/Дни_рождения"])
def birthday_button(message):
    """Обработчик кнопки дней рождения"""
    show_birthday_menu(message)


def show_birthday_menu(message):
    """Показать меню дней рождения"""
    markup = create_birthdays_menu()
    bot.send_message(message.chat.id, "Выберите действие:", reply_markup=markup)


@bot.message_handler(func=lambda message: message.text == "🔙 Назад")
def back_handler(message):
    """Обработчик кнопки Назад"""
    markup = create_main_menu_mini()
    bot.send_message(message.chat.id, "Главное меню:", reply_markup=markup)


@bot.message_handler(func=lambda message: message.text == "Добавить день рождения")
def add_birthday(message):
    """Добавление дня рождения"""
    bot.send_message(message.chat.id, "Введите имя человека:",
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_birthday_name)


def process_birthday_name(message):
    """Обработка имени для дня рождения"""
    if message.text == "🔙 Назад":
        show_birthday_menu(message)
        return

    bot.send_message(message.chat.id,
                     f"Введите дату рождения для {message.text} (ДД.ММ или ДД.ММ.ГГГГ):",
                     reply_markup=create_back_button())
    bot.register_next_step_handler(message, process_birthday_date, message.text)


def process_birthday_date(message, name):
    """Обработка даты для дня рождения"""
    if message.text == "🔙 Назад":
        bot.send_message(message.chat.id, "Введите имя человека:",
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_birthday_name)
        return

    try:
        parts = message.text.split('.')
        if len(parts) == 2:
            day, month = map(int, parts)
            year = None
        elif len(parts) == 3:
            day, month, year = map(int, parts)
        else:
            raise ValueError("Неверный формат")

        if not (1 <= day <= 31 and 1 <= month <= 12):
            raise ValueError("Некорректная дата")

        user_id = message.chat.id
        init_user_data(user_id)

        with data_lock:
            user_data[user_id]["birthdays"][name] = (day, month, year)

        save_birthdays()

        age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
        bot.send_message(user_id,
                         f"✅ День рождения {name} ({day:02d}.{month:02d}{age_info}) сохранен!",
                         reply_markup=create_back_button())

        logger.info(f"Пользователь {user_id} добавил день рождения: {name}")

    except (ValueError, IndexError):
        bot.send_message(message.chat.id,
                         "❌ Ошибка! Введите дату в формате ДД.ММ или ДД.ММ.ГГГГ",
                         reply_markup=create_back_button())
        bot.register_next_step_handler(message, process_birthday_date, name)


@bot.message_handler(func=lambda message: message.text == "Мои дни рождения")
def show_my_birthdays(message):
    """Показать личные дни рождения"""
    user_id = message.chat.id
    init_user_data(user_id)

    with data_lock:
        if not user_data[user_id]["birthdays"]:
            bot.send_message(user_id, "У вас нет сохраненных дней рождений.",
                             reply_markup=create_back_button())
            return

        response = "📅 Ваши дни рождения:\n"
        for name, (day, month, year) in user_data[user_id]["birthdays"].items():
            age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
            response += f"• {name}: {day:02d}.{month:02d}{age_info}\n"

    bot.send_message(user_id, response, reply_markup=create_back_button())


@bot.message_handler(func=lambda message: message.text == "Общие дни рождения")
def show_global_birthdays(message):
    """Показать общие дни рождения"""
    if not global_birthdays:
        bot.send_message(message.chat.id, "Нет сохраненных общих дней рождений.",
                         reply_markup=create_back_button())
        return

    response = "📅 Общие дни рождения:\n"
    with data_lock:
        for name, (day, month, year) in global_birthdays.items():
            age_info = f" (будет {datetime.now().year - year} лет)" if year else ""
            response += f"• {name}: {day:02d}.{month:02d}{age_info}\n"

    bot.send_message(message.chat.id, response, reply_markup=create_back_button())


@bot.message_handler(func=lambda message: message.text == "Ближайшие дни рождения")
def show_nearest(message):
    """Показать ближайшие дни рождения"""
    user_id = message.chat.id
    init_user_data(user_id)

    today = datetime.now(NOVOSIBIRSK_TZ)
    upcoming = []

    # Личные
    with data_lock:
        for name, (day, month, year) in user_data[user_id]["birthdays"].items():
            bday = NOVOSIBIRSK_TZ.localize(datetime(today.year, month, day))
            if bday < today:
                bday = NOVOSIBIRSK_TZ.localize(datetime(today.year + 1, month, day))
            days = (bday - today).days
            if 0 <= days <= 30:
                age = f" ({today.year - year})" if year else ""
                upcoming.append((days, name, day, month, age, "личный"))

    # Общие
    with data_lock:
        for name, (day, month, year) in global_birthdays.items():
            bday = NOVOSIBIRSK_TZ.localize(datetime(today.year, month, day))
            if bday < today:
                bday = NOVOSIBIRSK_TZ.localize(datetime(today.year + 1, month, day))
            days = (bday - today).days
            if 0 <= days <= 30:
                age = f" ({today.year - year})" if year else ""
                upcoming.append((days, name, day, month, age, "общий"))

    if not upcoming:
        bot.send_message(user_id, "В ближайшие 30 дней дней рождений нет.",
                         reply_markup=create_back_button())
        return

    upcoming.sort()
    response = "🎂 Ближайшие дни рождения:\n"
    for days, name, day, month, age, typ in upcoming:
        if days == 0:
            when = "Сегодня"
        elif days == 1:
            when = "Завтра"
        else:
            when = f"Через {days} дней"
        response += f"• {when}: {name} ({day:02d}.{month:02d}){age} ({typ})\n"

    bot.send_message(user_id, response, reply_markup=create_back_button())


def process_city_input(message):
    """Обработка ввода города"""
    if message.text == "🔙 Назад":
        markup = create_main_menu_mini()
        bot.send_message(message.chat.id, "Главное меню:", reply_markup=markup)
        return

    if message.text.startswith('/'):
        bot.send_message(message.chat.id, "Пожалуйста, введите название города.")
        bot.register_next_step_handler(message, process_city_input)
        return

    # Отправляем сообщение о начале поиска
    bot.send_chat_action(message.chat.id, 'typing')

    # Получаем погоду
    weather_data = get_weather_data(message.text.strip())

    if not weather_data:
        bot.send_message(message.chat.id,
                         f'❌ Не удалось получить погоду для "{message.text}".\n'
                         f'Проверьте название города.',
                         reply_markup=create_back_button())
        return

    # Форматируем и отправляем
    full_text, icon_url = format_weather_message(weather_data, message.from_user.first_name)
    if full_text:
        send_weather_with_icon(message.chat.id, full_text, icon_url)
    else:
        bot.send_message(message.chat.id,
                         f'❌ Ошибка обработки данных для "{message.text}".',
                         reply_markup=create_back_button())


@bot.message_handler(func=lambda message: True)
def handle_all(message):
    """Обработка всех остальных сообщений"""
    # Игнорируем команды и кнопки
    if (message.text.startswith('/') or
            message.text in ["🔙 Назад", "🌤 Погода", "🎂 Дни рождения"] or
            message.text in ["Добавить день рождения", "Мои дни рождения",
                             "Общие дни рождения", "Ближайшие дни рождения"]):
        return

    # Считаем, что это город для погоды
    if message.text and len(message.text.strip()) > 1:
        process_city_input(message)
    else:
        markup = create_main_menu_mini()
        bot.send_message(message.chat.id,
                         "Выберите действие из меню:",
                         reply_markup=markup)


def check_reminders():
    """Поток для проверки напоминаний"""
    while running:
        try:
            now = datetime.now(NOVOSIBIRSK_TZ)
            tomorrow = now + timedelta(days=1)

            reminders = []
            with data_lock:
                for user_id, data in user_data.items():
                    user_reminders = []
                    for name, (day, month, year) in data["birthdays"].items():
                        if (day, month) == (tomorrow.day, tomorrow.month):
                            age = f" ({tomorrow.year - year} лет)" if year else ""
                            user_reminders.append(f"Завтра день рождения у {name}{age}!")

                    for name, (day, month, year) in global_birthdays.items():
                        if (day, month) == (tomorrow.day, tomorrow.month):
                            age = f" ({tomorrow.year - year} лет)" if year else ""
                            user_reminders.append(f"Завтра общий день рождения у {name}{age}!")

                    if user_reminders:
                        reminders.append((user_id, user_reminders))

            # Отправляем напоминания
            for user_id, user_reminders in reminders:
                try:
                    bot.send_message(user_id, "\n".join(user_reminders))
                    logger.info(f"Отправлено напоминание пользователю {user_id}")
                except Exception as e:
                    logger.error(f"Ошибка отправки напоминания {user_id}: {e}")

            # Ждем до следующего дня
            next_check = now.replace(hour=0, minute=0, second=0) + timedelta(days=1)
            sleep_time = (next_check - now).total_seconds()
            time.sleep(max(60, sleep_time))

        except Exception as e:
            logger.error(f"Ошибка в check_reminders: {e}")
            time.sleep(3600)


# Загрузка данных
load_birthdays()

# Установка команд бота
bot.set_my_commands([
    telebot.types.BotCommand("start", "Главное меню"),
    telebot.types.BotCommand("help", "Помощь"),
    telebot.types.BotCommand("weather", "Погода"),
    telebot.types.BotCommand("birthday", "Дни рождения"),
])

if __name__ == '__main__':
    logger.info("=" * 50)
    logger.info("🤖 Бот запускается...")
    logger.info(f"Токен: {TOKEN[:10]}...")
    logger.info("=" * 50)

    # Запускаем поток с напоминаниями
    reminder_thread = threading.Thread(target=check_reminders, daemon=True)
    reminder_thread.start()

    # Основной цикл с обработкой ошибок
    while running:
        try:
            logger.info("Бот начинает polling...")
            bot.polling(none_stop=True, interval=1, timeout=30)
        except Exception as e:
            logger.error(f"Критическая ошибка в polling: {e}")
            logger.info("Перезапуск через 5 секунд...")
            time.sleep(5)
