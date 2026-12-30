# calsync

Google カレンダーと iCloud カレンダーの予定を、互いに写し合うツール。Windows のタスク スケジューラで15分ごとに動かしている。

個人の環境（Windows 11・Python 3.12）で動かしているものを公開している。ほかの環境での動作は確かめていない。

## 方式（ミラー同期）
双方向に「同じカレンダーを編集し合う」方式は採らず、片方向のコピーを2本並べる。

```
Google「primary」 ──コピー──▶ iCloud「Google（同期）」   ← 同期専用の新しいカレンダー
iCloud「ホーム」  ──コピー──▶ Google「iCloud（同期）」   ← 同期専用の新しいカレンダー
```

- 元カレンダーには一切書き込まない。書くのは同期専用カレンダーだけ。
- 同期先で触るのは、このツールが作った印（job 名・元予定キー・内容ハッシュ）付きの予定だけ。手で入れた予定は触らない。
- 同期先を別ジョブの同期元にする設定は起動時に拒否する（ループ防止）。元側に印付きの予定があっても読み飛ばす。
- 欠点: コピーされた予定を同期先で編集しても元には戻らない（次の実行で元の内容に上書きされる）。予定の編集は元カレンダーで行う。

## 安全装置
| 装置 | 内容 |
|---|---|
| 試し運転が既定 | `run` だけでは何も書かない。計画を表示してログに残すだけ。書き込みは `--apply` |
| 削除は別スイッチ | 元から消えた予定のミラー削除は `--allow-delete` を付けたときだけ |
| 一括削除の停止 | 元が0件で返ってきた・削除が上限件数（既定10）か割合（既定30%）を超えた、のどれかで削除だけ止める |
| 印の確認 | 更新・削除の直前に、相手が印付きのミラーであることをもう一度確かめる |
| 通知の二重鳴り防止 | ミラーには通知（アラーム）を付けない。出席者もコピーしないので招待メールは飛ばない |
| 変更ログ | `logs/run_YYYYMMDD_HHMMSS.jsonl` に計画と実行結果を1行ずつ記録 |
| 対応表 | `state/mapping_<job>.json` に「元予定 → ミラー」の対応を保存（正本は同期先の印、こちらは控え） |
| 二重起動防止 | `calsync.lock` で定期実行の重なりを防ぐ |
| 秘密情報 | パスワード・トークンは OS の資格情報ストア（Windows は資格情報マネージャー）。設定ファイルに書くと起動を拒否 |

## 同期の中身
- 件名・時刻（終日を含む）・場所・メモ。`mode = "busy_only"` なら件名を「予定あり」にして場所とメモを落とす。
- 繰り返し予定は回ごとに1件ずつコピーする（期間内の回だけ）。毎日の予定なら期間中の日数分できる。
- 自分が「不参加」と答えた Google の予定はコピーしない（`skip_declined`）。
- 期間は既定で過去7日〜先180日。

## セットアップ（Windows、Python 3.11 以上）
1. `pip install -r requirements.txt`
2. 同期専用カレンダーを作る: iCloud 側に「Google（同期）」、Google 側に「iCloud（同期）」。最初の確認用には「calsync テスト」などテスト用を作る。
3. iCloud: account.apple.com →「サインインとセキュリティ」→「アプリ用パスワード」で作成し、
   `python -m calsync -c config.toml set-icloud-password` で入力（画面に出ない・資格情報マネージャーに保存）。
4. Google:
   - Google Cloud Console で新規プロジェクト → 「Google Calendar API」を有効化
   - OAuth 同意画面: 種類は「外部」、自分をテストユーザーに追加
   - 「認証情報」→ OAuth クライアント ID →「デスクトップ アプリ」→ JSON をダウンロードし、`config.toml` の `client_secret_file` に置き場所を書く（共有フォルダやリポジトリの外に置く）
   - `python -m calsync -c config.toml google-login` でブラウザが開くのでサインイン
   - 注意: 公開ステータスが「テスト」のままだと、Google の仕様でサインインが7日で切れる。切れたら `google-login` をやり直すか、同意画面を「本番環境」に公開する（自分用なら審査なしで公開でき、サインイン時に「未確認のアプリ」警告が出る）。
5. `config.example.toml` を `config.toml` にコピーして編集。カレンダー名は `list-calendars google` / `list-calendars icloud` で確認。
6. `python -m calsync -c config.toml check-config`

## 最初の動作確認（テスト用カレンダー）
元カレンダーは読むだけで、書き込みはテスト用の2つだけに限る `config.test.toml` を使う。
1. Google に「calsyncテスト（iCloudから）」、iCloud に「calsyncテスト（Googleから）」を作る
2. `config.test.toml` の `apple_id` と `client_secret_file` を書き換える
3. `python -m calsync -c config.test.toml check-config`
4. `python -m calsync -c config.test.toml run -v`（試し運転。予定一覧と件数が出る）
5. 件数と中身がおかしくなければ `run --apply`、もう一度 `run` を実行して「追加0・更新0」になることを確認
6. 元の予定を1件動かして `run --apply` → テスト側も動くか、1件消して `run --apply --allow-delete` → テスト側も消えるか
7. ログは `test_run/logs/` に残る

## 使い方
```
python -m calsync -c config.toml run                       # 試し運転（何も書かない）
python -m calsync -c config.toml run --apply               # 追加・更新だけ書く
python -m calsync -c config.toml run --apply --allow-delete # 削除も反映
python -m calsync -c config.toml run --job google_to_icloud -v
```

## 定期実行（任意）
タスク スケジューラで `run_calsync.bat` を15分ごとに実行。配布時の bat は試し運転。動作確認が済んだら `--apply`（削除も反映するなら `--allow-delete`）を付ける。Windows にログインしている間だけ動く設定で使っている。

## コードを使わない代わりの手段
- Google →（読み取り専用で）iPhone/Mac: Google の「iCal 形式の非公開 URL」を Apple のカレンダーに照会カレンダーとして登録。片方向・編集不可。
- iCloud → Google: iCloud カレンダーを「公開」にして URL を Google の「URL で追加」に入れる。URL を知る人は誰でも見られる・Google 側の反映が数時間〜1日遅れることが多い（公式の保証なし）。
片方向で遅れてよいならこちらで足りる。このツールは「数分おき・書き込み可能なコピー・件名を伏せる」が要るときのもの。

## プライバシー
予定のデータは利用者の PC と Google・Apple の間だけでやり取りし、ほかへは送らない。詳しくは [PRIVACY.md](PRIVACY.md)。

## 検証
- `python -m unittest discover -s tests -t .`: 偽のカレンダーで16件（試し運転で書かない、二度流しても増えない、更新、削除スイッチ、一括削除の停止、手で入れた予定を触らない、双方向でループしない、件名伏せ、危ない設定の拒否、各サービス形式の書き出しと読み戻し）。
- 実際の Google と iCloud: テスト用カレンダーで、追加、二重に入らないこと、時刻の変更と削除の追いかけ、繰り返し予定が1回ずつ分かれることを確かめた。

## 注意
- ログと対応表（`logs/`、`state/`）には予定の件名が入る。人に渡さない。
- 毎日の繰り返し予定は、期間の日数分（既定で約180件）に分かれて入る。
