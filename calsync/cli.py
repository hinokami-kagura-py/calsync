"""コマンドライン。既定は試し運転（何も書き込まない）。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config as cfgmod
from . import engine


class RunLog:
    """実行ごとに logs/run_YYYYMMDD_HHMMSS.jsonl を書く（変更ログ）。"""

    def __init__(self, workdir: Path, tz):
        self.dir = workdir / "logs"
        self.dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(tz).strftime("%Y%m%d_%H%M%S")
        self.path = self.dir / f"run_{stamp}.jsonl"
        self.tz = tz

    def __call__(self, kind: str, **kw):
        rec = {"t": datetime.now(self.tz).isoformat(timespec="seconds"), "kind": kind, **kw}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


class Lock:
    """定期実行が重なったときの二重起動防止。"""

    def __init__(self, workdir: Path):
        self.path = workdir / "calsync.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)  # 初回は workdir がまだ無い
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            age = datetime.now().timestamp() - self.path.stat().st_mtime
            if age < 3600:
                raise SystemExit("別の calsync が実行中です（calsync.lock）。1時間以上古ければ消してください")
            self.path.unlink()
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *a):
        self.path.unlink(missing_ok=True)


def make_backend(service: str, cfg, job=None):
    if service == "google":
        from .backends.google import GoogleBackend
        return GoogleBackend(cfg.tz, skip_declined=job.skip_declined if job else True)
    from .backends.icloud import ICloudBackend
    return ICloudBackend(cfg.apple_id, cfg.tz)


def save_mapping(workdir: Path, job: str, plan: engine.Plan):
    """対応表（元予定キー → ミラーの ID）の保存。正本は同期先の印だが、控えとして残す。"""
    d = workdir / "state"
    d.mkdir(parents=True, exist_ok=True)
    rows = {a.src_key: {"native_id": a.native_id, "summary": a.summary, "start": a.start}
            for a in plan.actions if a.op in ("create", "update", "skip") and a.native_id}
    (d / f"mapping_{job}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                                           encoding="utf-8")


def run_job(job, cfg, apply: bool, allow_delete: bool, log, backends=None, now=None):
    now = now or datetime.now(timezone.utc)
    start, end = now - timedelta(days=cfg.past_days), now + timedelta(days=cfg.future_days)
    b = backends or {}
    src_b = b.get(job.src_service) or make_backend(job.src_service, cfg, job)
    dst_b = b.get(job.dst_service) or make_backend(job.dst_service, cfg, job)
    dst = dst_b.resolve_calendar(job.dst_calendar)
    sources = []
    for c in job.src_calendars:
        sources += src_b.list_source(src_b.resolve_calendar(c), start, end)
    managed = dst_b.list_managed(dst, job.name, start, end)
    plan = engine.build_plan(job.name, sources, managed, job.mode,
                             cfg.max_deletes, cfg.max_delete_ratio)
    log("plan", job=job.name, apply=apply, allow_delete=allow_delete,
        window=[start, end], blocked_deletes=plan.blocked_deletes,
        actions=[a.__dict__ for a in plan.actions if a.op != "skip"])
    res = None
    if apply:
        res = engine.execute(plan, dst_b, dst, sources, job.mode, allow_delete, log)
        save_mapping(cfg.workdir, job.name, plan)
        log("result", job=job.name, **res)
    return plan, res


def print_plan(plan: engine.Plan, apply: bool, allow_delete: bool, res, verbose: bool):
    print(plan.summary_line())
    for a in plan.actions:
        if a.op == "skip" and not verbose:
            continue
        mark = {"create": "+", "update": "~", "delete": "-", "skip": "="}[a.op]
        extra = f"（{a.reason}）" if a.reason else ""
        print(f"  {mark} {a.start[:16]}  {a.summary}{extra}")
    if not apply:
        print("  → 試し運転です。書き込みは --apply を付けたときだけ行います")
    elif plan.count("delete") and (not allow_delete or plan.blocked_deletes):
        print("  → 削除は実行していません（--allow-delete が無いか、安全装置で停止）")
    if res:
        print(f"  結果: {res}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="calsync", description="Google⇔iCloud カレンダーのミラー同期")
    p.add_argument("-c", "--config", default="config.toml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config", help="設定の検査だけ行う")
    sub.add_parser("set-icloud-password", help="iCloud のアプリ用パスワードを資格情報ストアに保存")
    sub.add_parser("google-login", help="ブラウザで Google にサインインしてトークンを保存")
    lc = sub.add_parser("list-calendars", help="カレンダー名と ID を表示")
    lc.add_argument("service", choices=["google", "icloud"])
    r = sub.add_parser("run", help="同期（既定は試し運転）")
    r.add_argument("--apply", action="store_true", help="実際に書き込む")
    r.add_argument("--allow-delete", action="store_true", help="元から消えた予定のミラーを削除する")
    r.add_argument("--job", help="このジョブだけ実行")
    r.add_argument("-v", "--verbose", action="store_true", help="変更なしの予定も表示")
    a = p.parse_args(argv)

    if a.cmd == "set-icloud-password":
        from . import secrets
        from .backends.icloud import PASSWORD_NAME
        secrets.prompt_and_store(PASSWORD_NAME, "iCloud のアプリ用パスワード")
        return 0
    try:
        cfg = cfgmod.load(a.config)
    except cfgmod.ConfigError as e:
        print(f"設定エラー: {e}", file=sys.stderr)
        return 2
    if a.cmd == "check-config":
        for j in cfg.jobs:
            print(f"OK  {j.name}: {j.src_service}{j.src_calendars} → {j.dst_service}「{j.dst_calendar}」 mode={j.mode}")
        return 0
    if a.cmd == "google-login":
        from .backends.google import login
        login(cfg.client_secret_file)
        return 0
    if a.cmd == "list-calendars":
        for cid, name in make_backend(a.service, cfg).list_calendars():
            print(f"{name}\t{cid}")
        return 0

    jobs = [j for j in cfg.jobs if not a.job or j.name == a.job]
    if not jobs:
        print(f"ジョブ {a.job} がありません", file=sys.stderr)
        return 2
    rc = 0
    with Lock(cfg.workdir):
        log = RunLog(cfg.workdir, cfg.tz)
        for j in jobs:
            try:
                plan, res = run_job(j, cfg, a.apply, a.allow_delete, log)
                print_plan(plan, a.apply, a.allow_delete, res, a.verbose)
                if res and res["error"]:
                    rc = 1
            except Exception as e:  # noqa: BLE001
                log("job_failed", job=j.name, error=repr(e))
                print(f"[{j.name}] 失敗: {e}", file=sys.stderr)
                rc = 1
        print(f"ログ: {log.path}")
    return rc
