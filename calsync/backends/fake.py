"""テスト・デモ用のメモリ上カレンダー。実サービスには一切つながない。"""
from __future__ import annotations

import copy
import itertools
from datetime import datetime, timezone

from ..model import Event, start_as_datetime


class FakeBackend:
    def __init__(self, service: str = "fake"):
        self.service = service
        self.cals: dict[str, dict[str, Event]] = {}
        self._ids = itertools.count(1)
        self.calls: list[tuple] = []
        self.fail_list = False

    # --- テスト用ヘルパ ---
    def add(self, cal: str, ev: Event) -> Event:
        ev = copy.deepcopy(ev)
        ev.native_id = ev.native_id or f"n{next(self._ids)}"
        self.cals.setdefault(cal, {})[ev.native_id] = ev
        return ev

    def events(self, cal: str) -> list[Event]:
        return list(self.cals.get(cal, {}).values())

    # --- Backend ---
    def resolve_calendar(self, name_or_id: str) -> str:
        self.cals.setdefault(name_or_id, {})
        return name_or_id

    def list_calendars(self):
        return [(c, c) for c in self.cals]

    def _in(self, ev, start, end):
        s = start_as_datetime(ev.start, timezone.utc)
        return start <= s < end

    def list_source(self, cal, start, end):
        if self.fail_list:
            return []
        out = []
        for ev in self.cals.get(cal, {}).values():
            if self._in(ev, start, end):
                e = copy.deepcopy(ev)
                if not e.key:
                    e.key = f"{self.service}:{cal}:{e.native_id}"
                out.append(e)
        return out

    def list_managed(self, cal, job, start, end):
        return [copy.deepcopy(e) for e in self.cals.get(cal, {}).values()
                if e.managed_job == job and self._in(e, start, end)]

    def _mirror(self, job, src, mode, native_id):
        p = src.payload(mode)
        return Event(key="", summary=p["summary"], description=p["description"],
                     location=p["location"], start=src.start, end=src.end,
                     native_id=native_id, managed_job=job, managed_src=src.key,
                     managed_hash=src.fingerprint(mode))

    def create(self, cal, job, src, mode):
        nid = f"n{next(self._ids)}"
        self.cals.setdefault(cal, {})[nid] = self._mirror(job, src, mode, nid)
        self.calls.append(("create", cal, src.key))
        return nid

    def update(self, cal, native_id, job, src, mode):
        self.cals[cal][native_id] = self._mirror(job, src, mode, native_id)
        self.calls.append(("update", cal, src.key))

    def delete(self, cal, native_id):
        del self.cals[cal][native_id]
        self.calls.append(("delete", cal, native_id))
