@echo off
rem タスク スケジューラから呼ぶ用。--apply は動作確認が済んでから付ける。
cd /d %~dp0
python -m calsync -c config.toml run
