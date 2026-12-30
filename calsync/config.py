"""設定の読み込みと検査。危ない設定はここで止める。"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass
class Job:
    name: str
    src_service: str
    src_calendars: list[str]
    dst_service: str
    dst_calendar: str
    mode: str = "full"
    skip_declined: bool = True


@dataclass
class Config:
    path: Path
    tz: ZoneInfo
    past_days: int
    future_days: int
    apple_id: str
    client_secret_file: str
    max_deletes: int
    max_delete_ratio: float
    workdir: Path
    jobs: list[Job] = field(default_factory=list)


class ConfigError(Exception):
    pass


def load(path: str | Path) -> Config:
    path = Path(path).resolve()
    d = tomllib.loads(path.read_text(encoding="utf-8"))
    for bad in ("password", "app_password", "token"):
        if bad in d.get("icloud", {}) or bad in d.get("google", {}):
            raise ConfigError(f"設定ファイルに {bad} を書かないでください。資格情報ストアに入れます")
    jobs = []
    for j in d.get("jobs", []):
        jobs.append(Job(name=j["name"], src_service=j["source"]["service"],
                        src_calendars=list(j["source"]["calendars"]),
                        dst_service=j["dest"]["service"], dst_calendar=j["dest"]["calendar"],
                        mode=j.get("mode", "full"), skip_declined=j.get("skip_declined", True)))
    s = d.get("safety", {})
    cfg = Config(path=path, tz=ZoneInfo(d.get("timezone", "Asia/Tokyo")),
                 past_days=int(d.get("window_past_days", 7)),
                 future_days=int(d.get("window_future_days", 180)),
                 apple_id=d.get("icloud", {}).get("apple_id", ""),
                 client_secret_file=d.get("google", {}).get("client_secret_file", ""),
                 max_deletes=int(s.get("max_deletes_per_run", 10)),
                 max_delete_ratio=float(s.get("max_delete_ratio", 0.3)),
                 workdir=(path.parent / d.get("workdir", ".")).resolve(), jobs=jobs)
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    names = [j.name for j in cfg.jobs]
    if len(names) != len(set(names)):
        raise ConfigError("ジョブ名が重複しています")
    if not cfg.jobs:
        raise ConfigError("jobs が空です")
    sources = {(j.src_service, c) for j in cfg.jobs for c in j.src_calendars}
    dests = [(j.dst_service, j.dst_calendar) for j in cfg.jobs]
    if len(dests) != len(set(dests)):
        raise ConfigError("同じ同期先カレンダーを複数のジョブで使えません")
    for j in cfg.jobs:
        if j.src_service not in ("google", "icloud") or j.dst_service not in ("google", "icloud"):
            raise ConfigError(f"{j.name}: service は google か icloud")
        if j.mode not in ("full", "busy_only"):
            raise ConfigError(f"{j.name}: mode は full か busy_only")
        if j.dst_calendar == "primary":
            raise ConfigError(f"{j.name}: 同期先にメインカレンダー(primary)は使えません。同期専用のカレンダーを作ってください")
        if (j.dst_service, j.dst_calendar) in sources:
            raise ConfigError(f"{j.name}: 同期先「{j.dst_calendar}」が別ジョブの同期元になっています（ループになるので不可）")
