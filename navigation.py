from aiogram import F
from aiogram.fsm.state import State, StatesGroup


class Navigation(StatesGroup):
    input = State()
    channel_post = State()


class ActionMessage:
    """Reuse existing handlers while preserving the person who pressed the button."""
    def __init__(self, message, user, text, markup=None):
        self.message = message
        self.from_user = user
        self.text = text
        self.markup = markup

    async def answer(self, text, **kwargs):
        if self.markup and "reply_markup" not in kwargs:
            kwargs["reply_markup"] = self.markup
        return await self.message.answer(text, **kwargs)

    def __getattr__(self, name):
        return getattr(self.message, name)


def register_navigation(dp, store, comp, is_admin, inline, handlers, menu_items):
    admin_commands = {
        "rename", "edit", "logo", "archive", "delete", "restore", "points", "tcreate",
        "topen", "tclose", "tadd", "tremove", "applications", "accept", "decline",
        "startcup", "schedule", "resolve", "journal", "backup", "reply", "approve", "reject",
    }
    competition_commands = {"join", "bracket", "history", "score", "roster", "rosterteam", "mymatches",
                            "applications", "accept", "decline", "startcup", "schedule",
                            "resolve", "journal", "backup"}
    review_commands = {"approve", "reject"}

    def button(label, action):
        return (label, "ui:" + action)

    def home(user):
        rows = [[button("🏆 Турниры", "cups:0"), button("📝 Регистрация", "menu:reg")],
                [button("👥 Моя команда", "myteam"), button("📊 Рейтинг", "menu:rank")],
                [button("📞 Поддержка", "menu:support"), button("🎮 Мои матчи", "mymatches")]]
        if is_admin(user):
            rows.append([button("⚙️ Панель администратора", "admin")])
        return inline(rows)

    def back(action="home"):
        return [button("⬅️ Назад", action), button("🏠 Меню", "home")]

    async def execute(message, user, text, state):
        proxy = ActionMessage(message, user, text, inline([back()]))
        if text in menu_items:
            await handlers["menu"](proxy, state)
            return
        cmd = text.split()[0].lstrip("/").split("@")[0]
        if cmd in admin_commands and not is_admin(user):
            await message.answer("Нет доступа.")
            return
        if cmd in admin_commands:
            fields = text.split()
            destination = f"atcup:{fields[1]}" if cmd in ("tadd", "tremove", "topen", "tclose", "startcup") and len(fields) > 1 else "admin"
            proxy.markup = inline([back(destination)])
        if cmd in competition_commands:
            await handlers["competition"](proxy)
        elif cmd in review_commands:
            await handlers["review"](proxy)
        else:
            await handlers["manage"](proxy, state)

    async def send(message, text, rows):
        await message.answer(text, reply_markup=inline(rows))

    def page_rows(items, page, prefix, label, size=8):
        rows = [[button(label(item), f"{prefix}:{item['id']}")] for item in items]
        nav = []
        if page:
            nav.append(button("◀️", f"{prefix}_page:{page-1}"))
        if len(items) == size:
            nav.append(button("▶️", f"{prefix}_page:{page+1}"))
        if nav:
            rows.append(nav)
        return rows

    async def show_admin(message):
        await send(message, "⚙️ Панель администратора", [
            [button("🏆 Турниры", "admincups"), button("👥 Команды", "adminteams")],
            [button("📊 Очки команд", "pointslist:0"), button("📣 Канал", "channel")],
            [button("📋 Журнал", "adminrun:journal"), button("💾 Копия базы", "adminrun:backup")],
            back(),
        ])

    @dp.message(F.text == "⚙️ Панель администратора")
    async def admin_menu(message, state):
        await state.clear()
        if is_admin(message.from_user):
            await show_admin(message)
        else:
            await message.answer("Нет доступа.")

    @dp.callback_query(F.data.startswith("ui:"))
    async def navigate(query, state):
        user, message = query.from_user, query.message
        if not message:
            await query.answer()
            return
        parts = query.data[3:].split(":")
        action, args = parts[0], parts[1:]
        admin_actions = {"admin", "admincups", "adminteams", "status", "team", "pointslist",
                         "atcup", "atapps", "app", "atadd", "atremove", "atmatch", "atmatchdetail", "atconfirm",
                         "teamedit", "wizardadmin", "adminrun", "replyto", "days", "hours", "minutes",
                         "channel", "connectchannel", "postchannel", "publish", "cupsize", "regsize"}
        if action in admin_actions and not is_admin(user):
            await query.answer("Нет доступа.", show_alert=True)
            return
        await query.answer()
        if action == "publish":
            data = await state.get_data()
            if not data.get("post_id") or not data.get("channel_id"):
                await message.answer("Черновик устарел. Создай публикацию заново.")
                return
            try:
                await message.bot.copy_message(int(data["channel_id"]), user.id, data["post_id"])
            except Exception:
                await message.answer("Не удалось опубликовать. Проверь права бота в канале.")
                return
            await state.clear()
            await send(message, "✅ Опубликовано в канале.", [back("admin")])
            return
        await state.clear()
        try:
            if action == "home":
                await message.answer("👑 KAN TOURNAMENT", reply_markup=home(user))
            elif action == "admin":
                await show_admin(message)
            elif action == "menu":
                items = {"reg": "📝 Регистрация", "team": "👥 Мои команды",
                         "rank": "📊 Рейтинг", "support": "📞 Поддержка"}
                await execute(message, user, items[args[0]], state)
            elif action == "regsize":
                await handlers["register"](message, user, state, int(args[0]))
            elif action == "channel":
                channel = comp.setting("channel_id")
                await send(message, "📣 Канал" + (f" · {channel}" if channel else " · не подключён"),
                           [[button("🔗 Подключить канал", "connectchannel")],
                            [button("✉️ Новая публикация", "postchannel")], back("admin")])
            elif action == "connectchannel":
                await state.set_state(Navigation.input)
                await state.update_data(command="channel", mode="channel")
                await send(message, "Введи @username канала или его числовой ID. Бот должен быть администратором с правом публикации.",
                           [back("channel")])
            elif action == "postchannel":
                if not comp.setting("channel_id"):
                    await send(message, "Сначала подключи канал.", [[button("🔗 Подключить", "connectchannel")], back("channel")])
                    return
                await state.set_state(Navigation.channel_post)
                await send(message, "Пришли текст, фото, видео, файл или голосовое сообщение для публикации.", [back("channel")])
            elif action == "cupsize":
                size = int(args[0])
                if size not in (1, 2, 5):
                    return
                await state.set_state(Navigation.input)
                await state.update_data(command="tcreate", mode="cupname", size=size)
                await send(message, f"Введи название турнира {size}×{size}.", [back("admincups")])
            elif action == "myteam":
                teams = store.by_owner_all(user.id)
                rows = [[button(f"{t['name']} · {t['team_size']}×{t['team_size']}", f"mydetail:{t['id']}")] for t in teams]
                rows.append([button("➕ Регистрация", "menu:reg")])
                await send(message, "👥 Мои команды" if teams else "У тебя пока нет команды.", rows + [back()])
            elif action == "mydetail":
                team = store.get_team(int(args[0]))
                if not team or team["owner_id"] != user.id:
                    await message.answer("Команда недоступна.")
                    return
                if not team:
                    await send(message, "У тебя пока нет команды.", [[button("📝 Регистрация", "menu:reg")], back()])
                    return
                rows = []
                if not comp.roster_locked(team["id"]):
                    rows.append([button("✏️ Изменить состав", f"myedit:{team['id']}")])
                rows.append(back("myteam"))
                text = f"{team['name']} · {team['status']}\n" + "\n".join(
                    f"{i+1}. {p['nick']} — {p['id']}" for i, p in enumerate(team["players"]))
                if team.get("logo"):
                    await message.answer_photo(team["logo"], caption=text, reply_markup=inline(rows))
                else:
                    await send(message, text, rows)
            elif action == "myedit":
                team = store.get_team(int(args[0]))
                if not team or team["owner_id"] != user.id or comp.roster_locked(team["id"]):
                    await message.answer("Состав сейчас недоступен.")
                    return
                rows = [[button(f"{i+1}. {p['nick']}", f"wizard:rosterteam {team['id']} {i+1}")]
                        for i, p in enumerate(team["players"])]
                await send(message, "Выбери игрока.", rows + [back(f"mydetail:{team['id']}")])
            elif action == "cups":
                page = int(args[0])
                cups = store.tournaments()
                subset = cups[page*8:page*8+8]
                rows = [[button(f"{t['name']} · {t['team_size']}×{t['team_size']}", f"cup:{t['id']}")] for t in subset]
                if page:
                    rows.append([button("◀️", f"cups:{page-1}")])
                if len(cups) > (page+1)*8:
                    rows.append([button("▶️", f"cups:{page+1}")])
                rows.extend([[button("🎮 Мои матчи", "mymatches")], back()])
                await send(message, "🏆 Действующие турниры" if subset else "Турниров пока нет.", rows)
            elif action == "cup":
                tid = int(args[0])
                cup = store.tournament(tid)
                if not cup or not cup["active"]:
                    await message.answer("Турнир недоступен.")
                    return
                rows = [[button("📋 Сетка и расписание", f"run:bracket {tid}")]]
                if not comp.started(tid):
                    rows.append([button("📝 Подать заявку", f"run:join {tid}")])
                rows.append(back("cups:0"))
                await send(message, "🏆 " + cup["name"], rows)
            elif action == "mymatches":
                matches = comp.my_matches(user.id)
                rows = [[button(f"Матч #{m['id']} · {m['state']}", f"match:{m['id']}:{m['tournament_id']}")]
                        for m in matches[:15]]
                await send(message, "🎮 Выбери матч." if rows else "Матчей пока нет.", rows + [back("cups:0")])
            elif action == "match":
                mid, tid = map(int, args)
                rows = []
                if any(m["id"] == mid and m["state"] == "waiting" for m in comp.my_matches(user.id)):
                    rows.append([button("✍️ Сообщить счёт", f"scores:score:{mid}")])
                await send(message, f"Матч #{mid}. Счёт вводится в порядке команд сетки.",
                           rows + [[button("📋 Сетка", f"run:bracket {tid}")], back("mymatches")])
            elif action in ("run", "adminrun"):
                text = "/" + args[0]
                if action == "run" and text.split()[0][1:] in admin_commands:
                    return
                await execute(message, user, text, state)
            elif action in ("wizard", "wizardadmin"):
                # Admin-only actions are checked again when input is submitted.
                text = args[0]
                cmd = text.split()[0]
                if cmd in admin_commands and not is_admin(user):
                    return
                prompts = {
                    "tcreate": "Введи название турнира.",
                    "rename": "Введи новое название команды.",
                    "edit": "Введи ник и игровой ID через пробел.",
                    "points": "Введи число очков.",
                    "schedule": "Введи дату и время по UTC+3 в формате 2027-01-01 18:00.",
                    "score": "Введи счёт двух команд в порядке сетки, например 10 7.",
                    "resolve": "Введи итоговый счёт двух команд, например 10 7.",
                    "roster": "Введи новый ник и игровой ID через пробел.",
                    "rosterteam": "Введи новый ник и игровой ID через пробел.",
                    "reply": "Введи ответ пользователю.",
                }
                if cmd not in prompts:
                    return
                await state.set_state(Navigation.input)
                await state.update_data(command=text, mode=cmd)
                await send(message, prompts[cmd], [back()])
            elif action == "scores":
                mode, mid = args[0], int(args[1])
                if mode not in ("score", "resolve") or (mode == "resolve" and not is_admin(user)):
                    return
                if len(args) == 2:
                    choices = [button(str(n), f"scores:{mode}:{mid}:{n}") for n in range(16)]
                    title = "Выбери счёт первой команды."
                else:
                    first = int(args[2])
                    choices = [button(str(n), f"scorefinish:{mode}:{mid}:{first}:{n}")
                               for n in range(16) if n != first]
                    title = "Выбери счёт второй команды."
                rows = [choices[i:i+4] for i in range(0, len(choices), 4)]
                rows.append([button("Ввести вручную", f"wizard:{mode} {mid}")])
                await send(message, title, rows + [back("cups:0")])
            elif action == "scorefinish":
                mode, mid, a, b = args
                if mode not in ("score", "resolve"):
                    return
                await execute(message, user, f"/{mode} {int(mid)} {int(a)} {int(b)}", state)
            elif action == "days":
                from datetime import datetime, timedelta, timezone
                mid = int(args[0])
                today = datetime.now(timezone(timedelta(hours=3))).date()
                choices = [button((today + timedelta(days=i)).strftime("%d.%m"),
                                  f"hours:{mid}:{(today + timedelta(days=i)).isoformat()}") for i in range(14)]
                await send(message, "Выбери дату матча (UTC+3).",
                           [choices[i:i+4] for i in range(0, len(choices), 4)]
                           + [[button("Другая дата", f"wizardadmin:schedule {mid}")], back("admin")])
            elif action == "hours":
                mid, day = int(args[0]), args[1]
                choices = [button(f"{h:02}:00", f"minutes:{mid}:{day}:{h}") for h in range(24)]
                await send(message, "Выбери час (UTC+3).",
                           [choices[i:i+6] for i in range(0, 24, 6)] + [back(f"days:{mid}")])
            elif action == "minutes":
                mid, day, hour = int(args[0]), args[1], int(args[2])
                choices = [button(f"{m:02}", f"timefinish:{mid}:{day}:{hour}:{m}") for m in (0, 15, 30, 45)]
                await send(message, "Выбери минуты.", [choices, back(f"hours:{mid}:{day}")])
            elif action == "timefinish":
                if not is_admin(user):
                    return
                mid, day, hour, minute = args
                from datetime import datetime
                stamp = datetime.fromisoformat(f"{day}T{int(hour):02}:{int(minute):02}:00+03:00").isoformat()
                await execute(message, user, f"/schedule {int(mid)} {stamp}", state)
            elif action == "admincups":
                page = int(args[0]) if args else 0
                cups = store.tournaments(False)
                rows = [[button(f"#{t['id']} {t['name']}", f"atcup:{t['id']}")] for t in cups[page*8:page*8+8]]
                nav = []
                if page:
                    nav.append(button("◀️", f"admincups:{page-1}"))
                if len(cups) > (page+1)*8:
                    nav.append(button("▶️", f"admincups:{page+1}"))
                await send(message, "🏆 Турниры", rows + ([nav] if nav else [])
                           + [[button("➕ Создать турнир", "cupformat")], back("admin")])
            elif action == "cupformat":
                if not is_admin(user):
                    return
                await send(message, "Выбери формат турнира.",
                           [[button("1×1", "cupsize:1"), button("2×2 · Союзники", "cupsize:2"),
                             button("5×5", "cupsize:5")], back("admincups")])
            elif action == "atcup":
                tid = int(args[0])
                cup = store.tournament(tid)
                if not cup:
                    return
                rows = [[button("📥 Заявки", f"atapps:{tid}")],
                        [button("🎮 Матчи", f"atmatch:{tid}")],
                        [button("📋 Сетка", f"run:bracket {tid}")]]
                if not comp.started(tid):
                    rows.extend([[button("➕ Добавить команду", f"atadd:{tid}:0")],
                                 [button("➖ Убрать команду", f"atremove:{tid}")]])
                rows.append([button("🔒 Закрыть", f"adminrun:tclose {tid}") if cup["active"]
                             else button("🔓 Открыть", f"adminrun:topen {tid}")])
                if not comp.started(tid):
                    rows.append([button("🚀 Создать сетку", f"atconfirm:{tid}")])
                await send(message, f"{cup['name']} · {cup['team_size']}×{cup['team_size']}", rows + [back("admincups")])
            elif action == "atconfirm":
                tid = int(args[0])
                await send(message, "Создать сетку? После этого состав участников фиксируется.",
                           [[button("✅ Подтвердить", f"adminrun:startcup {tid}")], back(f"atcup:{tid}")])
            elif action == "atapps":
                tid = int(args[0])
                page = int(args[1]) if len(args) > 1 else 0
                apps = [a for a in comp.applications(tid) if a["status"] == "pending"]
                rows = [[button(f"Заявка #{a['id']} · команда #{a['team_id']}", f"app:{a['id']}:{tid}")]
                        for a in apps[page*8:page*8+8]]
                nav = []
                if page:
                    nav.append(button("◀️", f"atapps:{tid}:{page-1}"))
                if len(apps) > (page+1)*8:
                    nav.append(button("▶️", f"atapps:{tid}:{page+1}"))
                await send(message, "📥 Заявки на турнир" if rows else "Новых заявок нет.",
                           rows + ([nav] if nav else []) + [back(f"atcup:{tid}")])
            elif action == "app":
                aid, tid = map(int, args)
                await send(message, f"Заявка #{aid}", [[button("✅ Принять", f"adminrun:accept {aid}"),
                           button("❌ Отклонить", f"adminrun:decline {aid}")], back(f"atapps:{tid}")])
            elif action in ("atadd", "atremove"):
                tid = int(args[0])
                if action == "atadd":
                    page = int(args[1])
                    cup = store.tournament(tid)
                    if not cup:
                        return
                    teams = store.approved_for_size(cup["team_size"], page + 1)
                    rows = [[button(t["name"], f"adminrun:tadd {tid} {t['id']}")] for t in teams]
                    if page:
                        rows.append([button("◀️", f"atadd:{tid}:{page-1}")])
                    if len(teams) == 10:
                        rows.append([button("▶️", f"atadd:{tid}:{page+1}")])
                else:
                    rows = []
                    for t in store.participants(tid):
                        rows.append([button(t["name"], f"adminrun:tremove {tid} {t['id']}")])
                await send(message, "Выбери команду." if rows else "Команд нет.", rows + [back(f"atcup:{tid}")])
            elif action == "atmatch":
                tid = int(args[0])
                page = int(args[1]) if len(args) > 1 else 0
                matches = comp.matches(tid)
                rows = [[button(f"Матч #{m['id']} · {m['state']}", f"atmatchdetail:{m['id']}:{tid}")]
                        for m in matches[page*8:page*8+8]]
                nav = []
                if page:
                    nav.append(button("◀️", f"atmatch:{tid}:{page-1}"))
                if len(matches) > (page+1)*8:
                    nav.append(button("▶️", f"atmatch:{tid}:{page+1}"))
                await send(message, "Выбери матч." if rows else "Матчей пока нет.",
                           rows + ([nav] if nav else []) + [back(f"atcup:{tid}")])
            elif action == "atmatchdetail":
                mid, tid = map(int, args)
                await send(message, f"Матч #{mid}", [[button("🕒 Назначить время", f"days:{mid}")],
                           [button("⚖️ Установить результат", f"scores:resolve:{mid}")], back(f"atmatch:{tid}")])
            elif action in ("adminteams", "status", "team", "teamedit", "pointslist"):
                if action == "adminteams":
                    await send(message, "👥 Команды", [
                        [button("⏳ На рассмотрении", "status:pending:0")],
                        [button("✅ Одобренные", "status:approved:0")],
                        [button("❌ Отклонённые", "status:rejected:0")],
                        [button("🗄 Архив", "status:archived:0")], back("admin")])
                elif action == "status":
                    status, page = args[0], int(args[1])
                    teams = store.teams_by_status(status, page + 1)
                    rows = [[button(f"#{t['id']} {t['name']}", f"team:{t['id']}")] for t in teams]
                    nav = []
                    if page:
                        nav.append(button("◀️", f"status:{status}:{page-1}"))
                    if len(teams) == 8:
                        nav.append(button("▶️", f"status:{status}:{page+1}"))
                    await send(message, "Выбери команду." if rows else "Команд нет.", rows + ([nav] if nav else []) + [back("adminteams")])
                elif action == "pointslist":
                    page = int(args[0])
                    teams = store.approved_teams(page + 1)
                    nav = []
                    if page:
                        nav.append(button("◀️", f"pointslist:{page-1}"))
                    if len(teams) == 10:
                        nav.append(button("▶️", f"pointslist:{page+1}"))
                    await send(message, "Выбери команду для изменения очков.",
                               [[button(t["name"], f"wizardadmin:points {t['id']}")] for t in teams]
                               + ([nav] if nav else []) + [back("admin")])
                else:
                    tid = int(args[0])
                    team = store.get_team(tid)
                    if not team:
                        return
                    if action == "teamedit":
                        rows = [[button(f"{i+1}. {p['nick']}", f"wizardadmin:edit {tid} {i+1}")]
                                for i, p in enumerate(team["players"])]
                        await send(message, "Выбери игрока.", rows + [back(f"team:{tid}")])
                    else:
                        rows = [[button("✏️ Название", f"wizardadmin:rename {tid}"),
                                 button("👤 Состав", f"teamedit:{tid}")],
                                [button("🖼 Эмблема", f"adminrun:logo {tid}")]]
                        if team["status"] == "pending":
                            rows.append([button("✅ Одобрить", f"adminrun:approve {tid}"),
                                         button("❌ Отклонить", f"adminrun:reject {tid}")])
                        rows.append([button("♻️ Восстановить", f"adminrun:restore {tid}") if team["status"] == "archived"
                                     else button("🗄 Архив", f"adminrun:archive {tid}"),
                                     button("🗑 Удалить", f"adminrun:delete {tid}")])
                        rows.append([button("🏅 Очки", f"wizardadmin:points {tid}")])
                        await send(message, f"#{tid} {team['name']} · {team['status']}", rows + [back("adminteams")])
            elif action == "replyto":
                await state.set_state(Navigation.input)
                await state.update_data(command=f"reply {int(args[0])}", mode="reply")
                await send(message, "Введи ответ пользователю.", [back("admin")])
        except (ValueError, IndexError, KeyError):
            await message.answer("Кнопка устарела. Открой главное меню.", reply_markup=home(user))

    @dp.message(Navigation.input)
    async def input_value(message, state):
        data = await state.get_data()
        command, mode = data["command"], data["mode"]
        if (mode in admin_commands or mode in ("channel", "cupname")) and not is_admin(message.from_user):
            await state.clear()
            return
        value = (message.text or "").strip()
        if not value:
            await message.answer("Введи текст.")
            return
        if mode == "cupname":
            if not 2 <= len(value) <= 80 or "\n" in value:
                await message.answer("Название должно содержать от 2 до 80 символов.")
                return
            tid = store.create_tournament(value, data["size"])
            comp.log_action(message.from_user.id, f"create tournament={tid} format={data['size']}")
            await state.clear()
            await send(message, f"Турнир #{tid} создан.", [[button("🏆 Открыть", f"atcup:{tid}")], back("admincups")])
            return
        if mode == "channel":
            try:
                target = int(value) if value.lstrip("-").isdigit() else value
                if not isinstance(target, int) and not target.startswith("@"):
                    raise ValueError
                chat = await message.bot.get_chat(target)
                if chat.type != "channel":
                    raise ValueError
                member = await message.bot.get_chat_member(chat.id, message.bot.id)
                if member.status != "creator" and not (
                    member.status == "administrator" and member.can_post_messages
                ):
                    raise ValueError
            except Exception:
                await message.answer("Канал недоступен. Проверь адрес и право бота публиковать сообщения.")
                return
            comp.set_setting("channel_id", str(chat.id), message.from_user.id)
            await state.clear()
            await send(message, f"Канал «{chat.title}» подключён.", [back("channel")])
            return
        if mode == "schedule":
            from datetime import datetime, timedelta, timezone
            try:
                value = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(
                    tzinfo=timezone(timedelta(hours=3))).isoformat()
            except ValueError:
                await message.answer("Формат даты YYYY-MM-DD HH:MM.")
                return
        await state.clear()
        await execute(message, message.from_user, "/" + command + " " + value, state)

    @dp.message(Navigation.channel_post)
    async def channel_post(message, state):
        if not is_admin(message.from_user):
            await state.clear()
            return
        if not any((message.text, message.photo, message.video, message.document,
                    message.voice, message.audio, message.animation)):
            await message.answer("Пришли текст, фото, видео, файл или голосовое сообщение.")
            return
        channel = comp.setting("channel_id")
        if not channel:
            await state.clear()
            await message.answer("Канал не подключён.")
            return
        await state.update_data(post_id=message.message_id, channel_id=channel)
        await message.copy_to(message.chat.id, reply_markup=inline([
            [button("📣 Опубликовать", "publish"), button("❌ Отмена", "channel")]]))

    return home
