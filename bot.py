import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

from teams import PostgresTeamStore, TeamStore, parse_player
from competition import Competition
from competition_bot import register_competition
from navigation import register_navigation, has_reply_action, route_reply, reply_keyboard

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)
dp = Dispatcher()
dp.message.filter(F.chat.type == "private")


@dp.message(has_reply_action)
async def reply_navigation(message: Message, state: FSMContext):
    await route_reply(message, state, nav_navigate)
database_url = os.getenv("DATABASE_URL", "").strip()
if database_url:
    store = PostgresTeamStore(database_url)
else:
    log.warning("DATABASE_URL не задан. SQLite может потерять данные при деплое.")
    store = TeamStore(os.getenv("DB_PATH", "teams.sqlite3"))
competition = Competition(store)
ADMIN_ID = os.getenv("ADMIN_ID", "").strip()
if ADMIN_ID and not ADMIN_ID.isdigit():
    raise RuntimeError("ADMIN_ID должен быть числовым Telegram ID")


def keyboard(*rows):
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=text) for text in row] for row in rows],
        resize_keyboard=True,
    )


MENU = keyboard(["🏆 Турниры", "📝 Регистрация"], ["👥 Мои команды", "📊 Рейтинг"],
                ["📞 Поддержка", "🏠 Главное меню"])
CANCEL = keyboard(["❌ Отмена", "🏠 Главное меню"])
CONFIRM = keyboard(["✅ Отправить"], ["❌ Отмена"])
MENU_ITEMS = {"🏆 Турниры", "📝 Регистрация", "👥 Мои команды",
              "📊 Рейтинг", "📞 Поддержка"}


class Registration(StatesGroup):
    name = State()
    player = State()
    logo = State()
    confirm = State()


class Interaction(StatesGroup):
    support = State()
    admin_logo = State()


def team_text(team):
    lines = [f"Команда: {team['name']}", "Состав (ник — Standoff 2 ID):"]
    for index, player in enumerate(team["players"], 1):
        suffix = " (капитан)" if index == 1 else ""
        lines.append(f"{index}. {player['nick']} — {player['id']}{suffix}")
    return "\n".join(lines)


STATUS = {"pending": "На рассмотрении", "approved": "Одобрена", "rejected": "Отклонена",
          "archived": "В архиве"}


def is_admin(user):
    return bool(ADMIN_ID and user and str(user.id) == ADMIN_ID)


def inline(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
        for row in rows
    ])


competition_handler = register_competition(dp, store, competition, is_admin)


async def show_team(message, team):
    if team.get("logo"):
        await message.answer_photo(team["logo"], caption=team_text(team))
    else:
        await message.answer(team_text(team))


@dp.message(Command("rename", "edit", "logo", "archive", "archives", "delete", "restore", "points",
                    "tcreate", "tournaments", "tadd", "tremove", "tclose", "topen", "reply"))
async def manage(message: Message, state: FSMContext):
    if not is_admin(message.from_user):
        await message.answer("Нет доступа.")
        return
    parts = message.text.split(maxsplit=2)
    cmd = parts[0].split("@")[0].lower()
    try:
        if cmd == "/archives":
            page = int(parts[1]) if len(parts) == 2 else 1
            if not 1 <= page <= 100000 or len(parts) > 2:
                raise ValueError
            teams = store.archived_teams(page)
            await message.answer("\n".join(f"#{t['id']} {t['name']}" for t in teams) or "Архив пуст.")
            return
        if cmd == "/tournaments":
            rows = [[(f"#{t['id']} {t['name']} {'🟢' if t['active'] else '⚪'}", f"adm_t:{t['id']}")]
                    for t in store.tournaments(False)]
            await message.answer("Выбери турнир." if rows else "Турниров пока нет.",
                                 reply_markup=inline(rows) if rows else None)
            return
        if cmd == "/tcreate":
            if len(parts) < 2 or not 2 <= len(message.text.split(maxsplit=1)[1]) <= 80:
                raise ValueError
            tid = store.create_tournament(message.text.split(maxsplit=1)[1])
            competition.log_action(message.from_user.id, f"create tournament={tid}")
            await message.answer(f"Турнир #{tid} создан.")
            return
        if len(parts) < 2 or not parts[1].isascii() or not parts[1].isdigit() or len(parts[1]) > 18:
            raise ValueError
        ident = int(parts[1])
        tail = parts[2] if len(parts) > 2 else ""
        if cmd == "/reply":
            if not tail:
                raise ValueError
            await message.bot.send_message(ident, f"📞 Поддержка KAN\n{tail}")
            await message.answer("Ответ отправлен.")
            return
        if cmd in ("/topen", "/tclose"):
            ok = store.set_tournament_active(ident, cmd == "/topen")
        elif cmd in ("/tadd", "/tremove"):
            if not tail.isascii() or not tail.isdigit() or len(tail) > 18:
                raise ValueError
            if competition.started(ident):
                await message.answer("Состав участников после создания сетки менять нельзя.")
                return
            ok = (store.add_entry if cmd == "/tadd" else store.remove_entry)(ident, int(tail))
        else:
            team = store.get_team(ident)
            if not team:
                await message.answer("Команда не найдена.")
                return
            if cmd in ("/archive", "/edit") and competition.team_in_matches(ident, active_only=True):
                await message.answer("Команда участвует в незавершённом турнире.")
                return
            if cmd == "/delete" and competition.team_in_matches(ident):
                await message.answer("Команда есть в истории матчей. Можно архивировать после завершения турнира.")
                return
            if cmd == "/logo":
                await state.set_state(Interaction.admin_logo)
                await state.update_data(team_id=ident)
                await message.answer("Отправь новое фото эмблемы.", reply_markup=CANCEL)
                return
            if cmd == "/rename":
                if not 2 <= len(tail) <= 40:
                    raise ValueError
                ok = store.update_team(ident, "name", tail)
            elif cmd == "/edit":
                fields = tail.split(maxsplit=1)
                if len(fields) != 2 or fields[0] not in ("1", "2", "3", "4", "5"):
                    raise ValueError
                player = parse_player(fields[1])
                if not player:
                    raise ValueError
                players = team["players"]
                index = int(fields[0]) - 1
                if index >= len(players):
                    raise ValueError
                if any(p["id"] == player["id"] for i, p in enumerate(players) if i != index):
                    raise ValueError
                players[index] = player
                ok = store.update_team(ident, "players", players)
            elif cmd == "/points":
                if not tail.isascii() or not tail.isdigit() or len(tail) > 7:
                    raise ValueError
                ok = store.update_team(ident, "points", int(tail))
            elif cmd == "/archive":
                ok = store.archive_team(ident)
            elif cmd == "/restore":
                ok = store.restore_team(ident)
            elif cmd == "/delete":
                await message.answer(f"Удалить команду #{ident} «{team['name']}» навсегда? "
                                     "Запись и участие в турнирах будут удалены.",
                                     reply_markup=inline([[("🗑 Удалить навсегда", f"del_team:{ident}"),
                                                           ("Отмена", "del_cancel:0")]]))
                return
            else:
                raise ValueError
        await message.answer("✅ Готово." if ok else "Не найдено, уже добавлено или действие недоступно.")
        if ok:
            competition.log_action(message.from_user.id, f"{cmd} id={ident}")
    except (ValueError, OverflowError) as exc:
        if str(exc) == "У капитана уже есть команда или название занято":
            await message.answer(str(exc) + ".")
            return
        await message.answer("Проверь формат команды. Справка /admin.")
    except store.integrity_errors:
        await message.answer("Такое название уже занято.")


@dp.callback_query(F.data.startswith("del_team:") | F.data.startswith("del_cancel:"))
async def delete_confirmation(query: CallbackQuery):
    if not is_admin(query.from_user):
        await query.answer("Нет доступа.", show_alert=True)
        return
    if query.data.startswith("del_cancel:"):
        await query.message.edit_reply_markup(reply_markup=None)
        await query.answer("Отменено.")
        return
    try:
        team_id = int(query.data.split(":")[1])
    except ValueError:
        await query.answer("Некорректный ID.", show_alert=True)
        return
    if competition.team_in_matches(team_id):
        await query.answer("Команда есть в истории матчей. Удаление недоступно.", show_alert=True)
        return
    deleted = store.delete_team(team_id)
    if deleted:
        competition.cleanup_team(team_id)
        competition.log_action(query.from_user.id, f"delete team={team_id}")
    await query.message.edit_reply_markup(reply_markup=None)
    await query.answer("Команда удалена." if deleted else "Команда уже удалена.", show_alert=True)


@dp.callback_query(F.data.startswith("adm_t:") | F.data.startswith("adm_add:") |
                   F.data.startswith("adm_pick:") | F.data.startswith("view_t:") |
                   F.data.startswith("join_t:"))
async def tournament_callback(query: CallbackQuery):
    bits = query.data.split(":")
    if bits[0] not in ("view_t", "join_t") and not is_admin(query.from_user):
        await query.answer("Нет доступа.", show_alert=True)
        return
    try:
        tid = int(bits[1])
        tournament = store.tournament(tid)
        if not tournament or (bits[0] in ("view_t", "join_t") and not tournament["active"]):
            await query.answer("Турнир недоступен.", show_alert=True)
            return
        if bits[0] == "join_t":
            ok = competition.apply(tid, query.from_user.id, int(ADMIN_ID or 0))
            await query.answer("Заявка отправлена." if ok else "Заявка уже есть или подача недоступна.", show_alert=True)
            return
        if bits[0] == "adm_add":
            if competition.started(tid):
                await query.answer("Сетка уже создана.", show_alert=True)
                return
            ok = store.add_entry(tid, int(bits[2]))
            if ok:
                competition.log_action(query.from_user.id, f"add tournament={tid} team={bits[2]}")
            await query.answer("Добавлено." if ok else "Недоступно или уже добавлено.", show_alert=True)
            return
        if bits[0] == "adm_pick":
            page = int(bits[2])
            teams = store.approved_teams(page)
            rows = [[(t["name"], f"adm_add:{tid}:{t['id']}")] for t in teams]
            if page > 1:
                rows.append([("⬅️", f"adm_pick:{tid}:{page-1}")])
            if len(teams) == 10:
                rows.append([("➡️", f"adm_pick:{tid}:{page+1}")])
            await query.message.answer("Выбери одобренную команду." if teams else "Одобренных команд нет.",
                                       reply_markup=inline(rows) if rows else None)
        else:
            teams = store.participants(tid)
            text = f"🏆 {tournament['name']}\n" + ("\n".join(f"#{t['id']} {t['name']}" for t in teams) or "Команд пока нет.")
            rows = [[("➕ Добавить команду", f"adm_pick:{tid}:1")]]
            markup = inline(rows) if bits[0] == "adm_t" and tournament["active"] else None
            if bits[0] == "view_t":
                text += f"\nСетка и расписание — /bracket {tid}"
                if not competition.started(tid):
                    markup = inline([[("📝 Подать заявку", f"join_t:{tid}")]])
            await query.message.answer(text, reply_markup=markup)
        await query.answer()
    except (ValueError, IndexError):
        await query.answer("Некорректная кнопка.", show_alert=True)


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
            "/teams — одобренные команды\n"
            "/approve ID — одобрить заявку\n"
            "/reject ID — отклонить заявку\n"
            "/rename ID название — переименовать\n"
            "/edit ID номер ник игровой_ID — изменить игрока\n"
            "/logo ID — заменить эмблему\n"
            "/archive ID — убрать в архив\n"
            "/archives — список архива\n"
            "/delete ID — удалить навсегда с подтверждением\n"
            "/restore ID — вернуть на рассмотрение\n"
            "/points ID число — установить очки\n"
            "/tcreate название — создать турнир\n"
            "/tournaments — выбрать турнир и добавить команды\n"
            "/tadd турнир_ID команда_ID — добавить\n"
            "/tremove турнир_ID команда_ID — убрать\n"
            "/tclose ID и /topen ID — закрыть и открыть\n"
            "/reply Telegram_ID текст — ответить в поддержку\n"
            "/admin — эта справка\n\n"
            "/thelp — управление матчами и турнирами\n"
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
        teams = store.list_teams(page, pending_only=True) if command == "/pending" else store.approved_teams(page)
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
    competition.log_action(message.from_user.id, f"{command} team={team['id']}")
    await message.answer(f"Заявка #{team['id']}: {STATUS[status]}.")
    try:
        await message.bot.send_message(team["owner_id"], f"Команда «{team['name']}»: {STATUS[status]}.")
    except Exception:
        log.warning("Не удалось уведомить капитана заявки %s", team["id"])


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    payload = (message.text or "").split(maxsplit=1)
    if len(payload) == 2 and payload[1].startswith("cup_"):
        ident = payload[1][4:]
        if ident.isascii() and ident.isdigit() and len(ident) <= 18:
            cup = store.tournament(int(ident))
            if cup and cup["active"]:
                await message.answer(f"🏆 {cup['name']} · {cup['team_size']}×{cup['team_size']}",
                                     reply_markup=reply_keyboard(message.from_user, [
                                         [("🏆 Открыть турнир", f"ui:cup:{ident}")],
                                         [("🏠 Меню", "ui:home")]]))
                return
    await message.answer("👑 KAN TOURNAMENT\n\nПлатформа турниров Standoff 2.\nВыбери раздел:",
                         reply_markup=nav_home(message.from_user))


@dp.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Твой Telegram ID: {message.from_user.id}")


@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Регистрация отменена.", reply_markup=nav_home(message.from_user))


@dp.message(F.text == "🏠 Главное меню")
async def home_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("👑 KAN TOURNAMENT", reply_markup=nav_home(message.from_user))


@dp.message(F.text.in_(MENU_ITEMS))
async def menu(message: Message, state: FSMContext):
    await state.clear()
    if message.text == "📝 Регистрация":
        await message.answer("Выбери размер команды.", reply_markup=reply_keyboard(message.from_user, [
            [("1×1 · Дуэль", "ui:regsize:1"), ("2×2 · Союзники", "ui:regsize:2")],
            [("5×5 · Соревновательный", "ui:regsize:5")],
            [("🏠 Меню", "ui:home")]]))
    elif message.text == "👥 Мои команды":
        teams = store.by_owner_all(message.from_user.id)
        if teams:
            for team in teams:
                await show_team(message, team)
                await message.answer(f"{team['team_size']}×{team['team_size']} · {STATUS.get(team['status'], team['status'])}.", reply_markup=nav_home(message.from_user))
        else:
            await message.answer("У тебя пока нет сохранённой команды.", reply_markup=nav_home(message.from_user))
    elif message.text == "🏆 Турниры":
        tournaments = store.tournaments()
        rows = [[(t["name"], f"view_t:{t['id']}")] for t in tournaments]
        await message.answer("Выбери турнир. Капитаны могут подать заявку через /join ID." if rows else "Действующих турниров пока нет.",
                             reply_markup=inline(rows) if rows else nav_home(message.from_user))
    elif message.text == "📊 Рейтинг":
        teams = store.ranking()
        text = "\n".join(f"{i}. {t['name']} — {t['points']} очк." for i, t in enumerate(teams, 1))
        await message.answer("📊 Рейтинг команд\n" + (text or "Пока нет одобренных команд."), reply_markup=nav_home(message.from_user))
    elif message.text == "📞 Поддержка":
        await state.set_state(Interaction.support)
        await message.answer("Напиши сообщение или пришли фото. Оно поступит администратору.", reply_markup=CANCEL)
    else:
        answers = {
            "🏆 Турниры": "Список турниров пока не открыт.",
            "📊 Рейтинг": "Рейтинг команд пока не открыт.",
            "📞 Поддержка": "По вопросам обращайся к администрации.",
        }
        await message.answer(answers[message.text], reply_markup=nav_home(message.from_user))


async def start_registration(message, user, state, size):
    if size not in (1, 2, 5):
        return
    if store.by_owner(user.id, size):
        await message.answer("Команда этого формата уже сохранена. Посмотри её в разделе «Моя команда».")
        return
    await state.clear()
    await state.update_data(size=size)
    await state.set_state(Registration.name)
    await message.answer(f"Регистрация {size}×{size}. Введи название команды (2–40 символов).", reply_markup=CANCEL)


@dp.message(Registration.name)
async def name_step(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not 2 <= len(name) <= 40 or "\n" in name:
        await message.answer("Введи название текстом, от 2 до 40 символов.")
        return
    data = await state.get_data()
    if store.name_exists(name, data.get("size", 5)):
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
    size = data.get("size", 5)
    if len(players) < size:
        await message.answer(f"Игрок {len(players)}/{size} добавлен. Введи ник и ID игрока {len(players) + 1}.")
        return
    await state.set_state(Registration.logo)
    await message.answer("Пришли фото эмблемы или логотипа команды как фотографию.")


@dp.message(Registration.logo)
async def logo_step(message: Message, state: FSMContext):
    if not message.photo:
        await message.answer("Пришли изображение как фотографию Telegram.")
        return
    await state.update_data(logo=message.photo[-1].file_id)
    data = await state.get_data()
    await state.set_state(Registration.confirm)
    await message.answer_photo(data["logo"], caption=team_text(data) + "\n\nОтправить заявку?",
                               reply_markup=CONFIRM)


@dp.message(Registration.confirm)
async def confirm_step(message: Message, state: FSMContext):
    if message.text != "✅ Отправить":
        await message.answer("Нажми «Отправить» или «Отмена».", reply_markup=CONFIRM)
        return
    data = await state.get_data()
    user = message.from_user
    try:
        team_id = store.save(data["name"], data["players"], user.id, user.username, data["logo"])
    except ValueError as exc:
        await state.clear()
        await message.answer(f"{exc}. Проверь состав или «Мои команды».",
                             reply_markup=nav_home(message.from_user))
        return
    await state.clear()
    await message.answer("✅ Заявка сохранена и поставлена в очередь для администрации.", reply_markup=nav_home(message.from_user))
    log.info("Saved team %s", team_id)


@dp.message(Interaction.admin_logo)
async def admin_logo(message: Message, state: FSMContext):
    if not is_admin(message.from_user):
        await state.clear()
        return
    if not message.photo:
        await message.answer("Пришли фото эмблемы.")
        return
    data = await state.get_data()
    store.update_team(data["team_id"], "logo", message.photo[-1].file_id)
    await state.clear()
    await message.answer("Эмблема обновлена.", reply_markup=nav_home(message.from_user))


@dp.message(Interaction.support)
async def support_message(message: Message, state: FSMContext):
    if not ADMIN_ID:
        await message.answer("Поддержка временно недоступна.")
        return
    try:
        await message.bot.send_message(int(ADMIN_ID), f"📞 Поддержка от {message.from_user.id}",
                                       reply_markup=inline([[("✉️ Ответить", f"ui:replyto:{message.from_user.id}")]]))
        await message.bot.copy_message(int(ADMIN_ID), message.chat.id, message.message_id)
    except Exception:
        log.exception("Ошибка доставки обращения")
        await message.answer("Не удалось доставить обращение. Попробуй позже.")
        return
    await message.answer("Обращение передано администратору. Можешь написать ещё или нажать «Отмена».")


nav_home, nav_navigate = register_navigation(dp, store, competition, is_admin, inline,
                               {"menu": menu, "manage": manage, "review": admin_commands,
                                "competition": competition_handler, "register": start_registration}, MENU_ITEMS)


@dp.message()
async def fallback(message: Message):
    await message.answer("Выбери раздел в меню.", reply_markup=nav_home(message.from_user))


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
                    f"Капитан в Telegram: {contact}\nTelegram ID: {team['owner_id']}")
            try:
                await bot.send_message(int(ADMIN_ID), text, reply_markup=inline([
                    [("✅ Одобрить", f"ui:adminrun:approve {team['id']}"),
                     ("❌ Отклонить", f"ui:adminrun:reject {team['id']}")],
                    [("👥 Команда", f"ui:team:{team['id']}")]]))
                if team.get("logo"):
                    await bot.send_photo(int(ADMIN_ID), team["logo"])
                store.mark_sent(team["id"])
            except Exception:
                log.exception("Не удалось доставить заявку %s", team["id"])
        await asyncio.sleep(15)


async def deliver_tournament_notices(bot: Bot):
    while True:
        try:
            for cup in competition.due_events():
                try:
                    competition.finish_registration(cup, int(ADMIN_ID or 0))
                except Exception:
                    log.exception("Не удалось завершить регистрацию турнира %s", cup["id"])
            competition.reminders()
            for notice in competition.notices():
                try:
                    markup = None
                    if str(notice["recipient"]) == ADMIN_ID:
                        import re
                        app = re.search(r"Заявка на турнир #(\d+)", notice["body"])
                        registered = re.search(r"Команда зарегистрирована на турнир #(\d+)", notice["body"])
                        dispute = re.search(r"Спор по матчу #(\d+)", notice["body"])
                        if app:
                            markup = inline([[("📥 Заявки", f"ui:atapps:{app.group(1)}")]])
                        elif registered:
                            markup = inline([[("🏆 Турнир", f"ui:atcup:{registered.group(1)}")]])
                        elif dispute:
                            markup = inline([[("⚖️ Решить спор", f"ui:scores:resolve:{dispute.group(1)}")]])
                    await bot.send_message(notice["recipient"], notice["body"], reply_markup=markup)
                    competition.sent(notice["id"])
                except Exception:
                    log.warning("Не удалось доставить уведомление %s", notice["id"])
        except Exception:
            log.exception("Ошибка очереди турнирных уведомлений")
        await asyncio.sleep(15)


async def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN не задан!")
    store.seed_first_tournament()
    bot = Bot(token=token)
    worker = asyncio.create_task(deliver_notifications(bot))
    tournament_worker = asyncio.create_task(deliver_tournament_notices(bot))
    try:
        log.info("KAN TOURNAMENT BOT запущен")
        await dp.start_polling(bot)
    finally:
        worker.cancel()
        tournament_worker.cancel()
        await asyncio.gather(worker, tournament_worker, return_exceptions=True)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
