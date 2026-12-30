"""予定の共通表現。どのサービスから来た予定もこの形にそろえてから比較する。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone, tzinfo
from typing import Optional

BUSY_TITLE = "予定あり"


@dataclass
class Event:
    key: str                      # 元予定を一意に表すキー（繰り返しは回ごと）
    summary: str
    start: date | datetime        # 終日なら date、時刻ありなら tz 付き datetime
    end: date | datetime
    description: str = ""
    location: str = ""
    native_id: str = ""           # サービス側の ID（更新・削除に使う）
    managed_job: str = ""         # このツールが作ったミラーなら、そのジョブ名
    managed_src: str = ""         # ミラーの元予定キー
    managed_hash: str = ""        # ミラー作成時の内容ハッシュ
    extra: dict = field(default_factory=dict)

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def payload(self, mode: str = "full") -> dict:
        """ミラーに書く内容。mode=busy_only なら件名だけ伏せ、場所と説明を落とす。"""
        if mode == "busy_only":
            return {"summary": BUSY_TITLE, "description": "", "location": "",
                    "start": _norm(self.start), "end": _norm(self.end)}
        return {"summary": self.summary or "", "description": self.description or "",
                "location": self.location or "",
                "start": _norm(self.start), "end": _norm(self.end)}

    def fingerprint(self, mode: str = "full") -> str:
        s = json.dumps(self.payload(mode), ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _norm(v: date | datetime) -> str:
    if isinstance(v, datetime):
        if v.tzinfo is None:
            raise ValueError("tz なし datetime は正規化前に tz を付けること")
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return v.isoformat()


def ensure_aware(v: date | datetime, tz: tzinfo) -> date | datetime:
    """浮動時刻（tz なし）を設定のタイムゾーンとみなす。"""
    if isinstance(v, datetime) and v.tzinfo is None:
        return v.replace(tzinfo=tz)
    return v


def start_as_datetime(v: date | datetime, tz: tzinfo) -> datetime:
    if isinstance(v, datetime):
        return v
    return datetime(v.year, v.month, v.day, tzinfo=tz)


def mirror_uid(job: str, src_key: str) -> str:
    h = hashlib.sha1(f"{job}\n{src_key}".encode("utf-8")).hexdigest()
    return f"calsync-{h}@calsync.local"


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def parse_date_or_iso(s: str) -> Optional[date | datetime]:
    if not s:
        return None
    if len(s) == 10:
        return date.fromisoformat(s)
    return parse_iso(s)
