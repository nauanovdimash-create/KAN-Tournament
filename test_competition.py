import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from competition import Competition, parse_time
from teams import TeamStore


class CompetitionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = TeamStore(Path(temp.name) / "test.sqlite3")
        self.comp = Competition(self.store)
        self.owners = {}
        for n in range(1, 4):
            players = [{"nick": f"P{i}", "id": str(n * 100 + i)} for i in range(5)]
            team = self.store.save(f"Team {n}", players, 1000 + n, None)
            self.store.review(team, "approved")
            self.owners[team] = 1000 + n
        self.tid = self.store.create_tournament("KAN 1")

    def test_full_tournament(self):
        for owner in self.owners.values():
            self.assertTrue(self.comp.apply(self.tid, owner, 42))
            self.assertFalse(self.comp.apply(self.tid, owner, 42))
        for app in self.comp.applications(self.tid):
            self.assertTrue(self.comp.accept(app["id"], 42))
        self.assertTrue(self.comp.start(self.tid, 42))
        self.assertFalse(self.comp.start(self.tid, 42))
        matches = self.comp.matches(self.tid)
        self.assertEqual(len(matches), 2)
        match = next(m for m in matches if m["b"])
        self.assertFalse(self.comp.apply(self.tid, 9999))
        self.assertTrue(self.comp.schedule(match["id"], "2027-01-01T18:00:00+03:00", 42))
        self.assertEqual(parse_time("2027-01-01T18:00:00+03:00"), "2027-01-01T15:00:00+00:00")
        self.assertEqual(self.comp.report(match["id"], 9999, 2, 1), "unavailable")
        self.assertEqual(self.comp.report(match["id"], self.owners[match["a"]], 2, 1), "waiting")
        self.assertEqual(self.comp.report(match["id"], self.owners[match["b"]], 1, 2), "disputed")
        self.assertTrue(self.comp.resolve(match["id"], 2, 1, 42))
        self.assertFalse(self.comp.resolve(match["id"], 2, 1, 42))
        final = self.comp.matches(self.tid)[-1]
        self.assertEqual(final["round_no"], 2)
        self.assertEqual(self.comp.report(final["id"], self.owners[final["a"]], 3, 1), "waiting")
        self.assertEqual(self.comp.report(final["id"], self.owners[final["b"]], 3, 1), "done")
        self.assertEqual(self.comp.history(self.tid)["champion_id"], final["a"])
        self.assertTrue(self.comp.notices())
        self.assertTrue(self.comp.audit_log())
        self.assertIn("matches", self.comp.export())

    def test_duplicate_player_and_permissions(self):
        team = self.store.get_team(1)
        with self.assertRaises(ValueError):
            self.store.save("Other", team["players"], 9999, None)
        self.assertFalse(self.comp.apply(self.tid, 9999))
        with self.assertRaises(ValueError):
            parse_time("2027-01-01T12:00:00")

    def test_formats_and_channel_setting(self):
        players = self.store.get_team(1)["players"]
        solo = self.store.save("Team 1", players[:1], 1001, None)
        duo = self.store.save("Team 1", players[:2], 1001, None)
        self.store.review(solo, "approved")
        self.store.review(duo, "approved")
        self.assertEqual(len(self.store.by_owner_all(1001)), 3)
        cup = self.store.create_tournament("Solo", 1)
        self.assertFalse(self.store.add_entry(cup, duo))
        self.assertTrue(self.comp.apply(cup, 1001, 42))
        app = self.comp.applications(cup)[0]
        self.assertEqual(app["team_id"], solo)
        self.assertTrue(self.comp.accept(app["id"], 42))
        self.assertFalse(self.comp.start(cup, 42))
        self.comp.set_setting("channel_id", "-100123", 42)
        self.assertEqual(self.comp.setting("channel_id"), "-100123")

    def test_scheduled_event_closes_and_builds_bracket(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        end = (now + timedelta(minutes=10)).isoformat()
        start = (now + timedelta(minutes=20)).isoformat()
        tid = self.store.create_event("Duel", 1, "Rules", end, start)
        for n in (1, 2):
            team = self.store.save(f"Solo {n}", [{"nick": "P", "id": str(n * 100)}], 2000 + n, None)
            self.store.review(team, "approved")
            self.assertTrue(self.comp.apply(tid, 2000 + n, 42))
        self.assertTrue(all(a["status"] == "accepted" for a in self.comp.applications(tid)))
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE tournaments SET registration_until = ? WHERE id = ?",
                       ((now - timedelta(minutes=1)).isoformat(), tid))
        self.assertFalse(self.comp.apply(tid, 1001, 42))
        cup = self.comp.due_events()[0]
        self.comp.finish_registration(cup, 42)
        self.assertEqual(self.comp.due_events(), [])
        self.assertEqual(self.comp.matches(tid)[0]["scheduled"], start)

    def test_delete_tournament_cleans_related_data(self):
        for owner in list(self.owners.values())[:2]:
            self.comp.apply(self.tid, owner, 42)
        for app in self.comp.applications(self.tid):
            self.comp.accept(app["id"], 42)
        self.comp.start(self.tid, 42)
        other = self.store.create_tournament("Other")
        self.assertTrue(self.comp.delete_tournament(self.tid, 42))
        self.assertIsNone(self.store.tournament(self.tid))
        self.assertEqual(self.comp.matches(self.tid), [])
        self.assertEqual(self.comp.applications(self.tid), [])
        self.assertFalse(any(n["tournament_id"] == self.tid for n in self.comp.notices()))
        self.assertIsNotNone(self.store.tournament(other))
