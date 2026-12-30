"""バックエンド共通インターフェース。

list_source(cal, start, end)        -> 元予定（繰り返しは回ごとに展開済み）
list_managed(cal, job, start, end)  -> このツールが job として作ったミラーだけ
create(cal, job, src, mode)         -> native_id
update(cal, native_id, job, src, mode)
delete(cal, native_id)
"""
from __future__ import annotations

from datetime import datetime
from typing import Protocol

from ..model import Event


class Backend(Protocol):
    service: str

    def resolve_calendar(self, name_or_id: str) -> str: ...
    def list_calendars(self) -> list[tuple[str, str]]: ...
    def list_source(self, cal: str, start: datetime, end: datetime) -> list[Event]: ...
    def list_managed(self, cal: str, job: str, start: datetime, end: datetime) -> list[Event]: ...
    def create(self, cal: str, job: str, src: Event, mode: str) -> str: ...
    def update(self, cal: str, native_id: str, job: str, src: Event, mode: str) -> None: ...
    def delete(self, cal: str, native_id: str) -> None: ...
