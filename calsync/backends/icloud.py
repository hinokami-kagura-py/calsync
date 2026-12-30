"""iCloud カレンダー（CalDAV）バックエンド。
認証は Apple ID のメールアドレス + アプリ用パスワード（資格情報ストアから読む）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo

from .. import secrets
from ..model import Event, ensure_aware

URL = "https://caldav.icloud.com"
PASSWORD_NAME = "icloud_app_password"


class ICloudBackend:
    service = "icloud"

    def __init__(self, apple_id: str, tz: tzinfo):
        import caldav
        pw = secrets.get(PASSWORD_NAME)
        if not pw:
            raise RuntimeError("iCloud のアプリ用パスワードが未登録です。`set-icloud-password` を実行してください")
        self.client = caldav.DAVClient(url=URL, username=apple_id, password=pw)
        self.principal = self.client.principal()
        self.tz = tz
        self._cals = {}

    def list_calendars(self):
        return [(str(c.url), c.get_display_name()) for c in self.principal.calendars()]

    def resolve_calendar(self, name_or_id: str) -> str:
        cals = self.principal.calendars()
        hits = [c for c in cals if c.get_display_name() == name_or_id or str(c.url) == name_or_id]
        if len(hits) != 1:
            raise RuntimeError(f"iCloud のカレンダー「{name_or_id}」が {len(hits)} 件見つかりました")
        self._cals[name_or_id] = hits[0]
        return name_or_id

    def _cal(self, name):
        if name not in self._cals:
            self.resolve_calendar(name)
        return self._cals[name]

    # --- 読み取り ---
    def _to_event(self, calname, obj, comp) -> Event | None:
        if str(comp.get("STATUS", "")).upper() == "CANCELLED":
            return None
        start = comp.decoded("DTSTART")
        if "DTEND" in comp:
            end = comp.decoded("DTEND")
        elif "DURATION" in comp:
            end = start + comp.decoded("DURATION")
        else:
            end = start + timedelta(days=1) if not isinstance(start, datetime) else start
        start, end = ensure_aware(start, self.tz), ensure_aware(end, self.tz)
        uid = str(comp.get("UID", ""))
        rid = comp.get("RECURRENCE-ID")
        rid_s = rid.to_ical().decode() if rid is not None else ""
        if not rid_s and "RRULE" in comp:   # 展開されなかった繰り返しの保険
            rid_s = str(start)
        return Event(key=f"i:{calname}:{uid}:{rid_s}", summary=str(comp.get("SUMMARY", "")),
                     description=str(comp.get("DESCRIPTION", "")),
                     location=str(comp.get("LOCATION", "")), start=start, end=end,
                     native_id=str(obj.url),
                     managed_job=str(comp.get("X-CALSYNC-JOB", "")),
                     managed_src=str(comp.get("X-CALSYNC-SRC", "")),
                     managed_hash=str(comp.get("X-CALSYNC-HASH", "")))

    def _search(self, calname, start, end, expand):
        cal = self._cal(calname)
        out = []
        for obj in cal.search(start=start, end=end, event=True, expand=expand):
            for comp in obj.icalendar_instance.walk("VEVENT"):
                ev = self._to_event(calname, obj, comp)
                if ev:
                    out.append(ev)
        return out

    def list_source(self, cal, start, end):
        return self._search(cal, start, end, expand=True)

    def list_managed(self, cal, job, start, end):
        return [e for e in self._search(cal, start, end, expand=False) if e.managed_job == job]

    # --- 書き込み ---
    def _ical(self, job, src: Event, mode) -> str:
        import icalendar
        from ..model import mirror_uid
        p = src.payload(mode)
        c = icalendar.Calendar()
        c.add("prodid", "-//calsync//JP")
        c.add("version", "2.0")
        e = icalendar.Event()
        e.add("uid", mirror_uid(job, src.key))
        e.add("dtstamp", datetime.now(timezone.utc))
        if src.all_day:
            e.add("dtstart", src.start)
            e.add("dtend", src.end)
        else:
            e.add("dtstart", src.start.astimezone(timezone.utc))
            e.add("dtend", src.end.astimezone(timezone.utc))
        e.add("summary", p["summary"])
        if p["description"]:
            e.add("description", p["description"])
        if p["location"]:
            e.add("location", p["location"])
        e.add("x-calsync-job", job)
        e.add("x-calsync-src", src.key)
        e.add("x-calsync-hash", src.fingerprint(mode))
        c.add_component(e)   # VALARM は付けない（通知の二重鳴りを防ぐ）
        return c.to_ical().decode("utf-8")

    def _check_managed(self, obj):
        obj.load()
        comps = list(obj.icalendar_instance.walk("VEVENT"))
        if not comps or not str(comps[0].get("X-CALSYNC-JOB", "")):
            raise RuntimeError("ミラーの印がない予定は変更・削除しません")

    def create(self, cal, job, src, mode):
        c = self._cal(cal)
        save = getattr(c, "add_event", None) or c.save_event
        obj = save(self._ical(job, src, mode))
        return str(obj.url)

    def update(self, cal, native_id, job, src, mode):
        obj = self._cal(cal).event_by_url(native_id)
        self._check_managed(obj)
        obj.data = self._ical(job, src, mode)
        obj.save()

    def delete(self, cal, native_id):
        obj = self._cal(cal).event_by_url(native_id)
        self._check_managed(obj)
        obj.delete()
