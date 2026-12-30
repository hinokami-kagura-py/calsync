"""偽のカレンダー（FakeBackend）で同期ロジックを検証する。実サービスには触らない。"""
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from calsync import config as cfgmod
from calsync.backends.fake import FakeBackend
from calsync.cli import RunLog, run_job
from calsync.model import Event

JST = ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)


def ev(title, day, hour=10, allday=False, **kw):
    if allday:
        s = date(2026, 12, day)
        return Event(key="", summary=title, start=s, end=s + timedelta(days=1), **kw)
    s = datetime(2026, 12, day, hour, tzinfo=JST)
    return Event(key="", summary=title, start=s, end=s + timedelta(hours=1), **kw)


def make_cfg(tmp, jobs_toml):
    p = Path(tmp) / "config.toml"
    p.write_text('timezone="Asia/Tokyo"\n[icloud]\napple_id="x@example.com"\n'
                 '[safety]\nmax_deletes_per_run=3\nmax_delete_ratio=0.5\n' + jobs_toml,
                 encoding="utf-8")
    return cfgmod.load(p)


ONE_WAY = '''
[[jobs]]
name="g2i"
source={service="google", calendars=["primary"]}
dest={service="icloud", calendar="Google同期"}
'''
TWO_WAY = ONE_WAY + '''
[[jobs]]
name="i2g"
source={service="icloud", calendars=["ホーム"]}
dest={service="google", calendar="iCloud同期"}
'''


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.g, self.i = FakeBackend("google"), FakeBackend("icloud")
        self.b = {"google": self.g, "icloud": self.i}

    def run_all(self, cfg, apply=True, allow_delete=True):
        log = RunLog(cfg.workdir, cfg.tz)
        return [run_job(j, cfg, apply, allow_delete, log, backends=self.b, now=NOW)
                for j in cfg.jobs]

    def test_dry_run_writes_nothing(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        self.g.add("primary", ev("会議", 16))
        (plan, res), = self.run_all(cfg, apply=False)
        self.assertEqual(plan.count("create"), 1)
        self.assertIsNone(res)
        self.assertEqual(self.i.events("Google同期"), [])

    def test_create_then_idempotent(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        self.g.add("primary", ev("会議", 16))
        self.g.add("primary", ev("休み", 17, allday=True))
        self.run_all(cfg)
        self.assertEqual(len(self.i.events("Google同期")), 2)
        (plan, _), = self.run_all(cfg)
        self.assertEqual((plan.count("create"), plan.count("update"), plan.count("skip")), (0, 0, 2))

    def test_update_on_change(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        src = self.g.add("primary", ev("会議", 16))
        self.run_all(cfg)
        self.g.cals["primary"][src.native_id].summary = "会議（場所変更）"
        (plan, _), = self.run_all(cfg)
        self.assertEqual(plan.count("update"), 1)
        self.assertEqual(self.i.events("Google同期")[0].summary, "会議（場所変更）")

    def test_delete_propagates_only_with_flag(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        a = self.g.add("primary", ev("A", 16))
        self.g.add("primary", ev("B", 17))
        self.g.add("primary", ev("C", 18))
        self.run_all(cfg)
        del self.g.cals["primary"][a.native_id]
        (plan, res), = self.run_all(cfg, allow_delete=False)
        self.assertEqual((plan.count("delete"), res["delete"], res["delete_skipped"]), (1, 0, 1))
        self.assertEqual(len(self.i.events("Google同期")), 3)
        (plan, res), = self.run_all(cfg, allow_delete=True)
        self.assertEqual(res["delete"], 1)
        self.assertEqual(len(self.i.events("Google同期")), 2)

    def test_never_touches_unmanaged_events_in_dest(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        self.i.add("Google同期", ev("手で入れた予定", 20))
        self.run_all(cfg)
        self.assertEqual([e.summary for e in self.i.events("Google同期")], ["手で入れた予定"])

    def test_empty_source_blocks_mass_delete(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        for d in (16, 17):
            self.g.add("primary", ev(f"予定{d}", d))
        self.run_all(cfg)
        self.g.fail_list = True             # 取得失敗で0件が返る状況
        (plan, res), = self.run_all(cfg, allow_delete=True)
        self.assertIn("0件", plan.blocked_deletes)
        self.assertEqual(res["delete"], 0)
        self.assertEqual(len(self.i.events("Google同期")), 2)

    def test_delete_cap(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        evs = [self.g.add("primary", ev(f"予定{d}", d)) for d in range(16, 26)]
        self.run_all(cfg)
        for e in evs[:4]:                   # 上限3件を超える削除
            del self.g.cals["primary"][e.native_id]
        (plan, res), = self.run_all(cfg, allow_delete=True)
        self.assertTrue(plan.blocked_deletes)
        self.assertEqual(res["delete"], 0)

    def test_two_way_mirror_no_loop(self):
        cfg = make_cfg(self.tmp, TWO_WAY)
        self.g.add("primary", ev("Google側", 16))
        self.i.add("ホーム", ev("iCloud側", 17))
        for _ in range(3):
            self.run_all(cfg)
        self.assertEqual([e.summary for e in self.i.events("Google同期")], ["Google側"])
        self.assertEqual([e.summary for e in self.g.events("iCloud同期")], ["iCloud側"])
        self.assertEqual(self.i.events("ホーム")[0].summary, "iCloud側")  # 元は無傷
        self.assertEqual(len(self.g.events("primary")), 1)

    def test_mirror_in_source_is_ignored(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        self.g.add("primary", ev("ミラー", 16, managed_job="other", managed_src="x"))
        (plan, _), = self.run_all(cfg)
        self.assertEqual(plan.src_count, 0)

    def test_busy_only_hides_title(self):
        cfg = make_cfg(self.tmp, ONE_WAY.replace('dest={service="icloud", calendar="Google同期"}',
                                                 'dest={service="icloud", calendar="Google同期"}\nmode="busy_only"'))
        self.g.add("primary", ev("極秘の打合せ", 16, location="本社"))
        self.run_all(cfg)
        m = self.i.events("Google同期")[0]
        self.assertEqual((m.summary, m.location), ("予定あり", ""))

    def test_config_rejects_loop_and_primary(self):
        with self.assertRaises(cfgmod.ConfigError):
            make_cfg(self.tmp, ONE_WAY + '''
[[jobs]]
name="bad"
source={service="icloud", calendars=["Google同期"]}
dest={service="google", calendar="iCloud同期"}
''')
        with self.assertRaises(cfgmod.ConfigError):
            make_cfg(self.tmp, ONE_WAY.replace('calendar="Google同期"', 'calendar="primary"').replace('service="icloud", calendar', 'service="google", calendar'))
        with self.assertRaises(cfgmod.ConfigError):
            make_cfg(self.tmp, ONE_WAY.replace('apple_id', 'x') + '\n[google]\npassword="x"\n')

    def test_log_and_mapping_written(self):
        cfg = make_cfg(self.tmp, ONE_WAY)
        self.g.add("primary", ev("会議", 16))
        self.run_all(cfg)
        self.assertTrue(list((Path(self.tmp) / "logs").glob("run_*.jsonl")))
        self.assertTrue((Path(self.tmp) / "state" / "mapping_g2i.json").exists())


if __name__ == "__main__":
    unittest.main()
