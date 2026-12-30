"""Classified cover intervals: true covers must fire quickly, false ones must not."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sensor", "tablet"))

from server import cover_ready, drop_ready, hold_ready

HOLD_MS = 150
FLOOR = 5
LIMIT = 45
STABLE_MM = 20
FAR_MM = 100
MAX_DELAY_MS = 400
FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "sensor_classified.json")


def load_intervals():
    with open(FIXTURE, "r", encoding="utf-8") as handle:
        return json.load(handle)


def replay(samples):
    buf = []
    first_hit = None
    for point in samples:
        ts = point["t"]
        mm = point["mm"]
        buf.append((ts, mm))
        while buf and buf[0][0] < ts - 1.2:
            buf.pop(0)
        if first_hit is None and cover_ready(buf, HOLD_MS, FLOOR, LIMIT, STABLE_MM):
            first_hit = ts
    return first_hit


def entry_time(samples, hit):
    before = [point for point in samples if point["t"] <= hit]
    last_far = None
    for point in before:
        if point["mm"] >= FAR_MM:
            last_far = point["t"]
    if last_far is not None:
        for point in before:
            if point["t"] > last_far and FLOOR <= point["mm"] <= LIMIT:
                return point["t"]
    last_low = None
    for point in before:
        if point["mm"] < FLOOR:
            last_low = point["t"]
    if last_low is None:
        return before[0]["t"]
    for point in before:
        if point["t"] > last_low and FLOOR <= point["mm"] <= LIMIT:
            return point["t"]
    return hit


class ClassifiedIntervalTest(unittest.TestCase):
    def test_classified_intervals(self):
        intervals = load_intervals()
        self.assertEqual(len(intervals), 16)
        self.assertEqual(sum(1 for item in intervals if item["mark"] == "ok"), 4)
        self.assertEqual(sum(1 for item in intervals if item["mark"] == "bad"), 12)
        for item in intervals:
            hit = replay(item["samples"])
            if item["mark"] == "ok":
                self.assertIsNotNone(hit, "korrekt %s wurde nicht erkannt" % item["clock"])
                delay_ms = (hit - entry_time(item["samples"], hit)) * 1000
                self.assertLessEqual(
                    delay_ms,
                    MAX_DELAY_MS,
                    "korrekt %s brauchte %.0f ms" % (item["clock"], delay_ms),
                )
            else:
                self.assertIsNone(hit, "falsch %s hat ausgeloest" % item["clock"])

    def test_drop_is_required_for_the_far_cover(self):
        item = next(entry for entry in load_intervals() if entry["clock"] == "23:34:48.102")
        buf = []
        hit = None
        drop_mm = None
        for point in item["samples"]:
            ts = point["t"]
            mm = point["mm"]
            buf.append((ts, mm))
            while buf and buf[0][0] < ts - 1.2:
                buf.pop(0)
            if hit is None and drop_ready(buf, HOLD_MS, FLOOR, LIMIT, STABLE_MM):
                hit = ts
                last_far = None
                entry_mm = None
                for sample_ts, sample_mm in buf:
                    if sample_mm >= FAR_MM:
                        last_far = sample_mm
                        entry_mm = None
                    elif entry_mm is None and last_far is not None and FLOOR <= sample_mm <= LIMIT:
                        entry_mm = sample_mm
                drop_mm = last_far - entry_mm
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(drop_mm, FAR_MM)
        hover = [(0.00, 28), (0.05, 26), (0.10, 30), (0.16, 27), (0.22, 29)]
        self.assertFalse(drop_ready(hover, HOLD_MS, FLOOR, LIMIT, STABLE_MM))
        self.assertFalse(cover_ready(hover, HOLD_MS, FLOOR, LIMIT, STABLE_MM))

    def test_hold_window_rejects_usb_gap(self):
        samples = [(0.0, 23), (0.291, 15)]
        self.assertFalse(hold_ready(samples, HOLD_MS, FLOOR, LIMIT, STABLE_MM))

    def test_hold_window_rejects_spread(self):
        samples = [(0.00, 8), (0.05, 30), (0.10, 12), (0.16, 28)]
        self.assertFalse(hold_ready(samples, HOLD_MS, FLOOR, LIMIT, STABLE_MM))
        self.assertFalse(cover_ready(samples, HOLD_MS, FLOOR, LIMIT, STABLE_MM))
        self.assertTrue(hold_ready(samples, HOLD_MS, FLOOR, LIMIT, 22))

    def test_bounce_does_not_add_a_hidden_wait(self):
        samples = [(0.0, 120), (0.05, 28), (0.10, 3), (0.16, 34), (0.22, 75)]
        t = 0.30
        while t <= 1.70:
            samples.append((t, 26))
            t += 0.04
        self.assertIsNone(replay([{"t": ts, "mm": mm} for ts, mm in samples]))

    def test_pre_interval_drop_matches_correct_cover(self):
        item = next(entry for entry in load_intervals() if entry["clock"] == "23:34:48.102")
        on = item["on"]
        before = [point for point in item["samples"] if point["t"] <= on]
        last_far = None
        entry = None
        for point in before:
            if point["mm"] >= FAR_MM:
                last_far = point
                entry = None
            elif entry is None and last_far is not None and FLOOR <= point["mm"] <= LIMIT:
                entry = point
        self.assertIsNotNone(last_far)
        self.assertIsNotNone(entry)
        self.assertLessEqual(entry["t"] - last_far["t"], 0.05)
        self.assertGreaterEqual(last_far["mm"] - entry["mm"], FAR_MM)
        hit = replay(item["samples"])
        self.assertIsNotNone(hit)
        self.assertLessEqual((hit - entry["t"]) * 1000, 250)

    def test_rapid_drop_turns_on_after_the_hold(self):
        drops = [
            [
                (0.000, 396), (0.031, 77), (0.053, 9), (0.163, 25), (0.190, 30),
                (0.224, 30), (0.231, 21), (0.238, 26), (0.267, 30), (0.291, 28),
                (0.315, 28), (0.354, 26),
            ],
            [
                (0.000, 170), (0.036, 89), (0.045, 9), (0.069, 26), (0.100, 25),
                (0.116, 30), (0.139, 27), (0.163, 26), (0.189, 29), (0.212, 30),
                (0.239, 30),
            ],
        ]
        for samples in drops:
            buf = []
            hit = None
            entry = None
            for ts, mm in samples:
                if entry is None and 10 <= mm <= 40:
                    entry = ts
                buf.append((ts, mm))
                if hit is None and drop_ready(buf, 150, 10, 40, 20):
                    hit = ts
            self.assertIsNotNone(hit)
            self.assertLessEqual((hit - entry) * 1000, 200)


if __name__ == "__main__":
    unittest.main()
