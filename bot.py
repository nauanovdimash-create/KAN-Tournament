import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup

from teams import PostgresTeamStore, TeamStore, parse_player

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)
dp = Dispatcher()
dp.message.filter(F.chat.type == "private")
database_url = os.getenv("DATABASE_URL", "").strip()
if database_url:
    store = PostgresTeamStore(database_url)
else:
    log.warning("DATABASE_URL не задан. SQLite может потерять данные при деплое.")
    store = TeamStore(os.getenv("DB_PATH", "teams.sqlite3"))
ADMIN_ID = os.getenv("ADMIN_ID", "").strip()
if ADMIN_ID and not ADMIN_ID.isdigit():
    raise RuntimeError("ADMIN_ID должен быть числовым Telegram ID")


def keyboard(*rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=text) for text in row] for row in rows],
        resize_keyboard=True,
    )


MENU = keyboard(["🏆 Турниры"], ["📝 Регистрация"], ["👥 Мои команды"],
                ["📊 Рейтинг"], ["📞 Поддержка"])
CANCEL = keyboard(["❌ Отмена"])
CONFIRM = keyboard(["✅ Отправить"], ["❌ Отмена"])
MENU_ITEMS = {"🏆 Турниры", "📝 Регистрация", "👥 Мои команды",
              "📊 Рейтинг", "📞 Поддержка"}


class Registration(StatesGroup):
    name = State()
    player = State()
    confirm = State()


def team_text(team):
    lines = [f"Команда: {team['name']}", "Состав (ник — Standoff 2 ID):"]
    for index, player in enumerate(team["players"], 1):
        suffix = " (капитан)" if index == 1 else ""
        lines.append(f"{index}. {player['nick']} — {player['id']}{suffix}")
    return "\n".join(lines)


STATUS = {"pending": "На рассмотрении", "approved": "Одобрена", "rejected": "Отклонена"}


@dp.message(Command("admin", "pending", "teams", "approve", "reject"))
async def admin_commands(message: Message):
    if not ADMIN_ID or str(message.from_user.id) != ADMIN_ID:
        await message.answer("Нет доступа к административным командам.")
        return
    parts = message.text.split()
    command = parts[0].split("@")[0].lower()
    if command == "/admin":
        await message.answer(
            "🔐 Панель администратора\n"
            "/pending — заявки на рассмотрении\n"
            "/teams — все команды\n"
            "/approve ID — одобрить заявку\n"
            "/reject ID — отклонить заявку\n"
            "/admin — эта справка\n\n"
            "Для следующей страницы списка используй /teams 2 или /pending 2."
        )
        return
    if command in ("/pending", "/teams"):
        try:
            page = int(parts[1]) if len(parts) == 2 else 1
            if page < 1 or page > 100000 or len(parts) > 2:
                raise ValueError
        except ValueError:
            await message.answer("Укажи номер страницы, например /teams 2.")
            return
        teams = store.list_teams(page, pending_only=command == "/pending")
        if not teams:
            await message.answer("На этой странице команд нет.")
            return
        await message.answer(f"Страница {page}")
        for team in teams:
            await message.answer(f"#{team['id']} · {STATUS.get(team['status'], team['status'])}\n"
                                 f"{team_text(team)}\nTelegram ID капитана: {team['owner_id']}")
        return
    if len(parts) != 2 or not parts[1].isascii() or not parts[1].isdigit() or len(parts[1]) > 18:
        await message.answer("Укажи ID заявки, например /approve 1 или /reject 1.")
        return
    status = "approved" if command == "/approve" else "rejected"
    team = store.review(int(parts[1]), status)
    if not team:
        await message.answer("Заявка не найдена или уже рассмотрена.")
        return
    await message.answer(f"Заявка #{team['id']}: {STATUS[status]}.")
    try:
        await message.bot.send_message(team["owner_id"], f"Команда «{team['name']}»: {STATUS[status]}.")
    except Exception:
        log.warning("Не удалось уведомить капитана заявки %s", team["id"])


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("👑 KAN TOURNAMENT\n\nПлатформа турниров Standoff 2.\nВыбери раздел:", reply_markup=MENU)


@dp.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Твой Telegram ID: {message.from_user.id}")


@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Регистрация отменена.", reply_markup=MENU)


@dp.message(F.text.in_(MENU_ITEMS))
async def menu(message: Message, state: FSMContext):
    await state.clear()
    if message.text == "📝 Регистрация":
        existing = store.by_owner(message.from_user.id)
        if existing:
            await message.answer("Команда уже сохранена. Посмотри её в «Мои команды».", reply_markup=MENU)
            return
        await state.set_state(Registration.name)
        await message.answer("Введи название команды (2–40 символов).", reply_markup=CANCEL)
    elif message.text == "👥 Мои команды":
        team = store.by_owner(message.from_user.id)
        await message.answer(team_text(team) + f"\nСтатус: {STATUS.get(team['status'], team['status'])}."
                             if team else "У тебя пока нет сохранённой команды.", reply_markup=MENU)
    else:
        answers = {
            "🏆 Турниры": "Список турниров пока не открыт.",
            "📊 Рейтинг": "Рейтинг команд пока не открыт.",
            "📞 Поддержка": "По вопросам обращайся к администрации.",
        }
        await message.answer(answers[message.text], reply_markup=MENU)


@dp.message(Registration.name)
async def name_step(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not 2 <= len(name) <= 40 or "\n" in name:
        await message.answer("Введи название текстом, от 2 до 40 символов.")
        return
    if store.name_exists(name):
        await message.answer("Такое название уже занято. Введи другое.")
        return
    await state.update_data(name=name, players=[])
    await state.set_state(Registration.player)
    await message.answer("Данные капитана: отправь ник и Standoff 2 ID через пробел.\nПример: Captain 123456789")


@dp.message(Registration.player)
async def player_step(message: Message, state: FSMContext):
    player = parse_player(message.text)
    if not player:
        await message.answer("Введи ник и числовой Standoff 2 ID через пробел. Пример: Player 123456789")
        return
    data = await state.get_data()
    players = data["players"]
    if any(p["id"] == player["id"] for p in players):
        await message.answer("Этот игровой ID уже есть в составе. Введи другой.")
        return
    players.append(player)
    await state.update_data(players=players)
    if len(players) < 5:
        await message.answer(f"Игрок {len(players)}/5 добавлен. Введи ник и ID игрока {len(players) + 1}.")
        return
    await state.set_state(Registration.confirm)
    await message.answer(team_text(data | {"players": players}) + "\n\nОтправить заявку администрации?",
                         reply_markup=CONFIRM)


@dp.message(Registration.confirm)
async def confirm_step(message: Message, state: FSMContext):
    if message.text != "✅ Отправить":
        await message.answer("Нажми «Отправить» или «Отмена».", reply_markup=CONFIRM)
        return
    data = await state.get_data()
    user = message.from_user
    try:
        team_id = store.save(data["name"], data["players"], user.id, user.username)
    except ValueError:
        await state.clear()
        await message.answer("Команда или название уже зарегистрированы. Проверь «Мои команды».",
                             reply_markup=MENU)
        return
    await state.clear()
    await message.answer("✅ Заявка сохранена и поставлена в очередь для администрации.", reply_markup=MENU)
    log.info("Saved team %s", team_id)


@dp.message()
async def fallback(message: Message):
    await message.answer("Выбери раздел в меню.", reply_markup=MENU)


async def deliver_notifications(bot: Bot):
    if not ADMIN_ID:
        log.warning("ADMIN_ID не задан. Уведомления сохранены в очереди.")
        return
    while True:
        try:
            pending = store.pending()
        except Exception:
            log.exception("Не удалось прочитать очередь уведомлений")
            await asyncio.sleep(15)
            continue
        for team in pending:
            contact = f"@{team['username']}" if team["username"] else "без username"
            text = (f"📥 Новая заявка #{team['id']}\n\n{team_text(team)}\n\n"
                    f"Капитан в Telegram: {contact}\nTelegram ID: {team['owner_id']}\n\n"
                    f"/approve {team['id']}\n/reject {team['id']}")
            try:
                await bot.send_message(int(ADMIN_ID), text)
                store.mark_sent(team["id"])
            except Exception:
                log.exception("Не удалось доставить заявку %s", team["id"])
        await asyncio.sleep(15)


async def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN не задан!")
    bot = Bot(token=token)
    worker = asyncio.create_task(deliver_notifications(bot))
    try:
        log.info("KAN TOURNAMENT BOT запущен")
        await dp.start_polling(bot)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
