"""Google Calendar API バックエンド。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone, tzinfo

from .. import secrets
from ..model import Event, parse_iso

SCOPES = ["https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.readonly"]
TOKEN_NAME = "google_token"


def login(client_secret_file: str) -> None:
    """ブラウザで Google にサインインし、トークンを資格情報ストアに保存する。"""
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(client_secret_file, SCOPES)
    creds = flow.run_local_server(port=0)
    _store(creds)
    print("Google のトークンを保存しました")


def _store(creds) -> None:
    # Windows の資格情報マネージャーは1件の長さに上限があるので、
    # 毎回作り直せるアクセストークンは保存せず、リフレッシュトークン側だけ残す
    d = json.loads(creds.to_json())
    d.pop("token", None)
    d.pop("expiry", None)
    secrets.put(TOKEN_NAME, json.dumps(d))


def _creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    raw = secrets.get(TOKEN_NAME)
    if not raw:
        raise RuntimeError("Google 未ログインです。先に `google-login` を実行してください")
    creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
    if not creds.refresh_token:
        raise RuntimeError("Google のトークンが無効です。`google-login` をやり直してください")
    try:
        creds.refresh(Request())
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("Google のトークンを更新できません（期限切れ・取り消しの可能性）。"
                           "`google-login` をやり直してください") from e
    return creds


class GoogleBackend:
    service = "google"

    def __init__(self, tz: tzinfo, skip_declined: bool = True):
        from googleapiclient.discovery import build
        self.api = build("calendar", "v3", credentials=_creds(), cache_discovery=False)
        self.tz = tz
        self.skip_declined = skip_declined

    def _x(self, req):
        return req.execute(num_retries=3)

    def list_calendars(self):
        out, tok = [], None
        while True:
            r = self._x(self.api.calendarList().list(pageToken=tok))
            out += [(c["id"], c.get("summary", "")) for c in r.get("items", [])]
            tok = r.get("nextPageToken")
            if not tok:
                return out

    def resolve_calendar(self, name_or_id: str) -> str:
        if name_or_id == "primary" or "@" in name_or_id:
            return name_or_id
        hits = [cid for cid, name in self.list_calendars() if name == name_or_id]
        if len(hits) != 1:
            raise RuntimeError(f"Google のカレンダー「{name_or_id}」が {len(hits)} 件見つかりました。ID で指定してください")
        return hits[0]

    def _events(self, cal, start, end, **kw):
        tok = None
        while True:
            r = self._x(self.api.events().list(
                calendarId=cal, timeMin=start.isoformat(), timeMax=end.isoformat(),
                singleEvents=True, showDeleted=False, maxResults=2500, pageToken=tok, **kw))
            yield from r.get("items", [])
            tok = r.get("nextPageToken")
            if not tok:
                return

    def _to_event(self, cal, it) -> Event | None:
        if it.get("status") == "cancelled":
            return None
        s, e = it.get("start", {}), it.get("end", {})
        if "date" in s:
            start, end = date.fromisoformat(s["date"]), date.fromisoformat(e["date"])
        else:
            start, end = parse_iso(s["dateTime"]), parse_iso(e["dateTime"])
        priv = it.get("extendedProperties", {}).get("private", {})
        return Event(key=f"g:{cal}:{it['id']}", summary=it.get("summary", ""),
                     description=it.get("description", ""), location=it.get("location", ""),
                     start=start, end=end, native_id=it["id"],
                     managed_job=priv.get("calsync_job", ""),
                     managed_src=priv.get("calsync_src", ""),
                     managed_hash=priv.get("calsync_hash", ""))

    def list_source(self, cal, start, end):
        out = []
        for it in self._events(cal, start, end):
            if self.skip_declined and any(a.get("self") and a.get("responseStatus") == "declined"
                                          for a in it.get("attendees", [])):
                continue
            ev = self._to_event(cal, it)
            if ev:
                out.append(ev)
        return out

    def list_managed(self, cal, job, start, end):
        out = []
        for it in self._events(cal, start, end, privateExtendedProperty=f"calsync_job={job}"):
            ev = self._to_event(cal, it)
            if ev:
                out.append(ev)
        return out

    def _body(self, job, src: Event, mode):
        p = src.payload(mode)
        if src.all_day:
            t = {"start": {"date": src.start.isoformat()}, "end": {"date": src.end.isoformat()}}
        else:
            t = {"start": {"dateTime": src.start.isoformat()},
                 "end": {"dateTime": src.end.isoformat()}}
        return {"summary": p["summary"], "description": p["description"],
                "location": p["location"], **t,
                "reminders": {"useDefault": False, "overrides": []},  # ミラーで通知を二重に鳴らさない
                "extendedProperties": {"private": {
                    "calsync_job": job, "calsync_src": src.key,
                    "calsync_hash": src.fingerprint(mode)}}}

    def create(self, cal, job, src, mode):
        r = self._x(self.api.events().insert(calendarId=cal, body=self._body(job, src, mode)))
        return r["id"]

    def update(self, cal, native_id, job, src, mode):
        self._x(self.api.events().update(calendarId=cal, eventId=native_id,
                                         body=self._body(job, src, mode)))

    def delete(self, cal, native_id):
        # 念のため、印付きのミラーであることを確かめてから消す
        it = self._x(self.api.events().get(calendarId=cal, eventId=native_id))
        if not it.get("extendedProperties", {}).get("private", {}).get("calsync_job"):
            raise RuntimeError("ミラーの印がない予定は削除しません")
        self._x(self.api.events().delete(calendarId=cal, eventId=native_id))
