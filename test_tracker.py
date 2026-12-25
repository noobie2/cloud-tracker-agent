import unittest
from datetime import datetime, timezone
import tracker

IST = tracker.get_tz("Asia/Kolkata")


def at(day_hhmm):
    # 2026-01-01 HH:MM in IST, returned as UTC
    d = datetime(2026, 1, 1, *map(int, day_hhmm.split(":")), tzinfo=IST)
    return d.astimezone(timezone.utc)


class TestPrice(unittest.TestCase):
    def test_generic_rupee(self):
        self.assertEqual(tracker.parse_price("<div>₹18,499</div>", {}), 18499.0)

    def test_regex(self):
        html = '<span class="a-price-whole">24,999</span>'
        self.assertEqual(tracker.parse_price(html, {"price_regex": r'a-price-whole">([\d,]+)'}), 24999.0)

    def test_no_price(self):
        self.assertIsNone(tracker.parse_price("sold out", {}))


class TestAlert(unittest.TestCase):
    def test_below_target_alerts_once(self):
        self.assertTrue(tracker.should_alert(18000, 25000, None, target=20000))
        self.assertFalse(tracker.should_alert(18000, 18000, 18000, target=20000))

    def test_big_drop_without_target(self):
        self.assertTrue(tracker.should_alert(8500, 10000, None, drop_pct=10))
        self.assertFalse(tracker.should_alert(9800, 10000, None, drop_pct=10))


class TestSchedule(unittest.TestCase):
    TASK = {"schedule": {"timezone": "Asia/Kolkata", "windows": [
        {"start": "08:00", "end": "20:00", "every_minutes": 60},
        {"start": "23:00", "end": "04:00", "every_minutes": 30}]}}

    def test_day_window(self):
        st = {"last_checked_at": at("10:00").isoformat()}
        self.assertTrue(tracker.task_due(self.TASK, st, at("11:00")))
        self.assertFalse(tracker.task_due(self.TASK, st, at("10:30")))

    def test_night_window_crosses_midnight(self):
        st = {"last_checked_at": at("01:30").isoformat()}
        self.assertTrue(tracker.task_due(self.TASK, st, at("02:00")))
        self.assertFalse(tracker.task_due(self.TASK, st, at("01:45")))

    def test_gap_not_due(self):
        st = {"last_checked_at": at("04:00").isoformat()}
        self.assertFalse(tracker.task_due(self.TASK, st, at("06:00")))

    def test_first_check_due(self):
        self.assertTrue(tracker.task_due(self.TASK, {}, at("09:00")))

    def test_paused_never_due(self):
        self.assertFalse(tracker.task_due({**self.TASK, "paused": True}, {}, at("09:00")))


class TestFeedAndFlight(unittest.TestCase):
    def test_rss(self):
        raw = b"""<rss version="2.0"><channel><item><title> A </title>
        <link>https://x/1</link></item></channel></rss>"""
        self.assertEqual(tracker.parse_feed(raw), [{"title": "A", "link": "https://x/1"}])

    def test_min_fare(self):
        payload = {"best_flights": [{"price": 6500}], "other_flights": [{"price": 5800}, {"price": 7000}]}
        self.assertEqual(tracker.extract_min_fare(payload), 5800)

    def test_commands_add_list_remove(self):
        tasks, state = [], {"tasks": {}}
        reply = tracker.handle_command("/add flight DEL BOM 2027-01-15 6000", tasks, state)
        self.assertIn("Added task1", reply)
        self.assertEqual(tasks[0]["max_price"], 6000.0)
        self.assertIn("task1", tracker.handle_command("/list", tasks, state))
        tracker.handle_command("/remove task1", tasks, state)
        self.assertEqual(tasks, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
