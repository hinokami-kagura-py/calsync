"""同期の判定（ルールベース）と実行。

方式は「ミラー」: 元カレンダーの予定を、同期専用のカレンダーへ片方向でコピーする。
- 書き込むのは同期先カレンダーだけ。元カレンダーには一切書かない。
- 同期先で触るのは、このツールが作った印（job 名）付きの予定だけ。
- 同期先カレンダーを別ジョブの同期元にすることは設定検査で拒否する（ループ防止）。
- 元側にミラーの印付き予定があっても読み飛ばす（二重のループ防止）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .model import Event


@dataclass
class Action:
    op: str             # create / update / delete / skip
    src_key: str
    summary: str
    start: str
    native_id: str = ""
    reason: str = ""


@dataclass
class Plan:
    job: str
    actions: list[Action] = field(default_factory=list)
    blocked_deletes: str = ""   # 削除を止めた理由（空なら止めていない）
    src_count: int = 0
    managed_count: int = 0

    def count(self, op: str) -> int:
        return sum(1 for a in self.actions if a.op == op)

    def summary_line(self) -> str:
        s = (f"[{self.job}] 元 {self.src_count} 件 / ミラー {self.managed_count} 件 → "
             f"追加 {self.count('create')}・更新 {self.count('update')}・"
             f"削除 {self.count('delete')}・据え置き {self.count('skip')}")
        if self.blocked_deletes:
            s += f"\n  ※削除は実行しません: {self.blocked_deletes}"
        return s


def build_plan(job: str, sources: list[Event], managed: list[Event], mode: str,
               max_deletes: int, max_delete_ratio: float) -> Plan:
    plan = Plan(job=job)
    src_by_key: dict[str, Event] = {}
    for ev in sources:
        if ev.managed_job:           # 他ジョブのミラーは元として扱わない
            continue
        src_by_key[ev.key] = ev
    plan.src_count = len(src_by_key)

    mirror_by_src: dict[str, Event] = {}
    dup: list[Event] = []
    for m in managed:
        if m.managed_src in mirror_by_src:
            dup.append(m)            # 同じ元予定のミラーが2つある → 余分は削除候補
        else:
            mirror_by_src[m.managed_src] = m
    plan.managed_count = len(managed)

    for key, ev in sorted(src_by_key.items(), key=lambda kv: str(kv[1].start)):
        fp = ev.fingerprint(mode)
        m = mirror_by_src.get(key)
        if m is None:
            plan.actions.append(Action("create", key, ev.summary, str(ev.start)))
        elif m.managed_hash != fp:
            plan.actions.append(Action("update", key, ev.summary, str(ev.start),
                                       native_id=m.native_id))
        else:
            plan.actions.append(Action("skip", key, ev.summary, str(ev.start),
                                       native_id=m.native_id))

    deletes = [Action("delete", m.managed_src, m.summary, str(m.start),
                      native_id=m.native_id, reason="元予定が見つからない")
               for k, m in mirror_by_src.items() if k not in src_by_key]
    deletes += [Action("delete", m.managed_src, m.summary, str(m.start),
                       native_id=m.native_id, reason="重複ミラー") for m in dup]

    # 安全装置: 元の取得失敗やアカウント違いで全消しになるのを防ぐ
    if deletes:
        if plan.src_count == 0:
            plan.blocked_deletes = "元カレンダーが0件で返ってきた（取得失敗の疑い）"
        elif len(deletes) > max_deletes:
            plan.blocked_deletes = f"削除候補 {len(deletes)} 件が上限 {max_deletes} 件を超えた"
        elif managed and len(deletes) / len(managed) > max_delete_ratio:
            plan.blocked_deletes = (f"削除候補がミラーの {len(deletes)/len(managed):.0%} で"
                                    f"上限 {max_delete_ratio:.0%} を超えた")
    plan.actions.extend(deletes)
    return plan


def execute(plan: Plan, backend, cal: str, sources: list[Event], mode: str,
            allow_delete: bool, log) -> dict:
    """plan を実行する。1件の失敗で止めず、結果を数える。"""
    src_by_key = {e.key: e for e in sources}
    res = {"create": 0, "update": 0, "delete": 0, "delete_skipped": 0, "error": 0}
    for a in plan.actions:
        try:
            if a.op == "create":
                a.native_id = backend.create(cal, plan.job, src_by_key[a.src_key], mode)
                res["create"] += 1
            elif a.op == "update":
                backend.update(cal, a.native_id, plan.job, src_by_key[a.src_key], mode)
                res["update"] += 1
            elif a.op == "delete":
                if not allow_delete or plan.blocked_deletes:
                    res["delete_skipped"] += 1
                    continue
                backend.delete(cal, a.native_id)
                res["delete"] += 1
            else:
                continue
            log("applied", job=plan.job, op=a.op, src=a.src_key, summary=a.summary,
                start=a.start, native_id=a.native_id)
        except Exception as e:  # noqa: BLE001
            res["error"] += 1
            log("error", job=plan.job, op=a.op, src=a.src_key, error=repr(e))
    return res
