"""通信なしで、各バックエンドの書き出し→読み戻しが一致するかを確かめる。"""
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import icalendar

from calsync.backends.google import GoogleBackend
from calsync.backends.icloud import ICloudBackend
from calsync.model import Event

JST = ZoneInfo("Asia/Tokyo")


def samples():
    s = datetime(2026, 12, 16, 10, 30, tzinfo=JST)
    d = date(2026, 12, 17)
    return [Event(key="g:primary:abc", summary="会議", description="議題\n2行目", location="本社",
                  start=s, end=s + timedelta(hours=1)),
            Event(key="g:primary:def_20261217", summary="休み", start=d, end=d + timedelta(days=1))]


class Offline(unittest.TestCase):
    def test_icloud_roundtrip(self):
        b = ICloudBackend.__new__(ICloudBackend)
        b.tz = JST
        for src in samples():
            for mode in ("full", "busy_only"):
                text = b._ical("g2i", src, mode)
                self.assertNotIn("VALARM", text)
                comp = icalendar.Calendar.from_ical(text).walk("VEVENT")[0]
                back = b._to_event("Google同期", SimpleNamespace(url="https://x/1.ics"), comp)
                self.assertEqual(back.managed_job, "g2i")
                self.assertEqual(back.managed_src, src.key)
                self.assertEqual(back.managed_hash, src.fingerprint(mode))
                # 読み戻した内容から計算したハッシュも一致（無限更新にならない）
                self.assertEqual(back.fingerprint("full"), src.fingerprint(mode))

    def test_icloud_floating_time_gets_tz(self):
        b = ICloudBackend.__new__(ICloudBackend)
        b.tz = JST
        comp = icalendar.Calendar.from_ical(
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:u1\nDTSTART:20261216T100000\n"
            "DTEND:20261216T110000\nSUMMARY:浮動\nEND:VEVENT\nEND:VCALENDAR\n").walk("VEVENT")[0]
        e = b._to_event("ホーム", SimpleNamespace(url="u"), comp)
        self.assertEqual(e.start.tzinfo, JST)

    def test_google_roundtrip(self):
        b = GoogleBackend.__new__(GoogleBackend)
        b.tz = JST
        for src in samples():
            body = b._body("i2g", src, "full")
            self.assertEqual(body["reminders"], {"useDefault": False, "overrides": []})
            back = b._to_event("cal", {**body, "id": "x1"})
            self.assertEqual(back.managed_src, src.key)
            self.assertEqual(back.fingerprint("full"), src.fingerprint("full"))


if __name__ == "__main__":
    unittest.main()
