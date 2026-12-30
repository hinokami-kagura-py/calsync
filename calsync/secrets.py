"""認証情報は OS の資格情報ストア（Windows は資格情報マネージャー）に置く。
設定ファイルやログには書かない。"""
from __future__ import annotations

import getpass

SERVICE = "calsync"


def _kr():
    import keyring
    return keyring


def get(name: str) -> str | None:
    return _kr().get_password(SERVICE, name)


def put(name: str, value: str) -> None:
    _kr().set_password(SERVICE, name, value)


def prompt_and_store(name: str, label: str) -> None:
    v = getpass.getpass(f"{label}（入力は表示されません）: ").strip()
    if not v:
        raise SystemExit("空なので保存しませんでした")
    put(name, v)
    print(f"{label}を資格情報ストアに保存しました（{SERVICE} / {name}）")
