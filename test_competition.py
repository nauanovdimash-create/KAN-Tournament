import tempfile
import unittest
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
