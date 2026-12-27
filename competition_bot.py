import json
import os
from contextlib import closing

from aiogram.filters import Command
from aiogram.types import BufferedInputFile

from teams import parse_player


def register_competition(dp, store, comp, is_admin):
    admin_commands = {"applications", "accept", "decline", "startcup", "schedule", "resolve", "journal", "backup"}
    commands = admin_commands | {"join", "bracket", "history", "score", "roster", "rosterteam", "matches", "mymatches"}

    def label(team_id):
        if team_id is None:
            return "Автопроход"
        team = store.get_team(team_id)
        return f"#{team_id} {team['name']}" if team else f"#{team_id}"

    @dp.message(Command(*sorted(commands)))
    async def competition_command(message):
        user = message.from_user
        parts = message.text.split()
        cmd = parts[0].split("@")[0][1:].lower()
        args = parts[1:]
        if cmd in admin_commands and not is_admin(user):
            await message.answer("Нет доступа.")
            return
        try:
            def numbers(count):
                if len(args) != count or any(not a.isascii() or not a.isdigit() or len(a) > 18 for a in args):
                    raise ValueError
                return [int(a) for a in args]

            if cmd == "join":
                tid, = numbers(1)
                ok = comp.apply(tid, user.id, int(os.getenv("ADMIN_ID") or 0))
                await message.answer("Заявка отправлена." if ok else "Заявка уже есть или регистрация недоступна.")
            elif cmd == "applications":
                tid, = numbers(1)
                rows = comp.applications(tid)
                await message.answer("\n".join(f"#{r['id']} · {label(r['team_id'])} · {r['status']}" for r in rows)[:4000]
                                     or "Заявок нет.")
            elif cmd in ("accept", "decline"):
                ident, = numbers(1)
                ok = (comp.accept if cmd == "accept" else comp.reject)(ident, user.id)
                await message.answer("Готово." if ok else "Заявка недоступна.")
            elif cmd == "startcup":
                tid, = numbers(1)
                await message.answer("Сетка создана." if comp.start(tid, user.id)
                                     else "Нужен открытый турнир с минимум двумя командами без сетки.")
            elif cmd == "schedule":
                if len(args) != 2 or not args[0].isdigit():
                    raise ValueError
                ok = comp.schedule(int(args[0]), args[1], user.id)
                await message.answer("Время назначено." if ok else "Матч недоступен.")
            elif cmd in ("score", "resolve"):
                mid, a, b = numbers(3)
                if cmd == "resolve":
                    await message.answer("Результат установлен." if comp.resolve(mid, a, b, user.id) else "Матч недоступен или счёт неверен.")
                else:
                    result = comp.report(mid, user.id, a, b)
                    await message.answer({"invalid": "Счёт должен быть разным, от 0 до 99.",
                                          "unavailable": "Матч недоступен для этой команды.",
                                          "waiting": "Счёт принят. Ждём второго капитана.",
                                          "disputed": "Счета различаются. Администратор рассмотрит спор.",
                                          "done": "Результат подтверждён."}[result])
                    if result == "disputed":
                        with closing(store.connect()) as db, db:
                            comp.notice(db, int(os.getenv("ADMIN_ID") or 0),
                                        f"Спор по матчу #{mid}.")
            elif cmd in ("bracket", "history", "matches"):
                tid, = numbers(1)
                tournament = store.tournament(tid)
                if not tournament:
                    await message.answer("Турнир не найден.")
                    return
                run = comp.history(tid)
                lines = [f"🏆 {tournament['name']}"]
                if run and run["champion_id"]:
                    lines.append("Чемпион: " + label(run["champion_id"]))
                for m in comp.matches(tid):
                    score = f" {m['score_a']}:{m['score_b']}" if m["score_a"] is not None else ""
                    lines.append(f"R{m['round_no']} · #{m['id']} · {label(m['a'])} / {label(m['b'])}{score}"
                                 f" · {m['state']} · {m['scheduled'] or 'время не назначено'}")
                if len(lines) == 1:
                    lines.append("Сетка ещё не создана.")
                for i in range(0, len(lines), 15):
                    await message.answer("\n".join(lines[i:i+15]))
            elif cmd in ("roster", "rosterteam"):
                if cmd == "rosterteam":
                    if len(args) < 4 or not args[0].isdigit():
                        raise ValueError
                    team = store.get_team(int(args[0]))
                    if not team or team["owner_id"] != user.id:
                        await message.answer("Нет доступа к команде.")
                        return
                    args = args[1:]
                else:
                    team = store.by_owner(user.id)
                if not team or comp.roster_locked(team["id"]):
                    await message.answer("Состав недоступен для изменения. Команда должна быть вне турниров.")
                    return
                if len(args) < 3 or args[0] not in tuple(str(i) for i in range(1, len(team["players"]) + 1)):
                    raise ValueError
                player = parse_player(" ".join(args[1:]))
                if not player:
                    raise ValueError
                players = team["players"]
                players[int(args[0])-1] = player
                store.update_team(team["id"], "players", players)
                store.update_team(team["id"], "status", "pending")
                with closing(store.connect()) as db, db:
                    db.execute("UPDATE teams SET notified = 0 WHERE id = ?", (team["id"],))
                    comp.audit(db, user.id, f"roster team={team['id']}")
                await message.answer("Состав изменён и отправлен на повторное рассмотрение.")
            elif cmd == "mymatches":
                rows = comp.my_matches(user.id)
                lines = [f"Турнир #{m['tournament_id']} · матч #{m['id']} · {label(m['a'])} / {label(m['b'])}"
                         f" · {m['scheduled'] or 'время не назначено'} · {m['state']}" for m in rows]
                for i in range(0, len(lines), 10):
                    await message.answer("\n".join(lines[i:i+10]))
                if not lines:
                    await message.answer("Матчей вашей команды пока нет.")
            elif cmd == "journal":
                await message.answer("\n".join(f"{r['created']} · {r['actor']} · {r['action']}" for r in comp.audit_log()[:25])
                                     or "Журнал пуст.")
            elif cmd == "backup":
                data = json.dumps(comp.export(), ensure_ascii=False, indent=2).encode()
                await message.answer_document(BufferedInputFile(data, filename="kan-backup.json"),
                                              caption="Личная копия данных. Храни файл в безопасном месте.")
        except (ValueError, OverflowError):
            await message.answer("Проверь аргументы. Справка /thelp. Игрок уже состоит в другой команде, если состав не принят.")

    @dp.message(Command("thelp"))
    async def competition_help(message):
        text = ("🏆 Турниры\n/join ID — подать заявку капитана\n/bracket ID — сетка и расписание\n"
                "/mymatches — матчи своей команды\n"
                "/score ID счёт_A счёт_B — сообщить счёт в порядке команд сетки\n"
                "/roster номер Ник ID — заменить игрока до участия в турнире")
        if is_admin(message.from_user):
            text += ("\n\nАдминистратор\n/applications ID — заявки турнира\n/accept ID и /decline ID — решение по заявке\n"
                     "/startcup ID — создать сетку\n/schedule ID 2027-01-01T18:00:00+03:00 — время матча\n"
                     "/resolve ID счёт_A счёт_B — решить спор\n/history ID — история турнира\n"
                     "/journal — журнал\n/backup — экспорт базы")
        await message.answer(text)

    return competition_command
