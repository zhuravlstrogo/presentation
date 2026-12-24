#!/usr/bin/env bash
# Асгат в режиме скилла: чистая headless-сессия Claude Code со скиллом presentation, без .env проекта.
# Модель — через настройки самого Claude Code (как у сотрудника в VS Code).
#   bash experiments/asgat/skill/run.sh <имя> <модель> [effort]
set -u
cd "$(dirname "$0")/../../.."
ROOT=$PWD
NAME=${1:?имя}; MODEL=${2:?модель}; EFFORT=${3:-high}
OUT=$ROOT/experiments/asgat/skill/$NAME
SRC="$ROOT/data/Асгат_Глубокое_Аналитическое_Исследование_2026 (1).pdf"
mkdir -p "$OUT"
cp "$SRC" "$OUT/source.pdf"
python3 install.py --project "$OUT" --allow > "$OUT/install.log" 2>&1

REQ="Сделай презентацию для инвестиционных директоров, 10 слайдов, тезисы выбери самостоятельно. Исходный материал: source.pdf в текущей папке. Колоду создай в текущей папке. Работай автономно, ничего не спрашивай."
TOOLS="Read,Write,Edit,Glob,Grep,Skill,Agent,Task,TodoWrite,Bash(python3:*),Bash(python:*),Bash(/home/ubuntu/tools/venv/bin/python:*),Bash(ls:*)"

# переменные родительской сессии не передаём: это отдельная сессия, как у нового пользователя
cd "$OUT"
start=$(date +%s)
env -u CLAUDECODE -u CLAUDE_CODE_CHILD_SESSION -u CLAUDE_CODE_SESSION_ID -u CLAUDE_PID \
    -u CLAUDE_CODE_MESSAGING_SOCKET -u CLAUDE_CODE_MESSAGING_TOKEN -u CLAUDE_CODE_CHILD_NOTES_DIR \
    -u CLAUDE_CODE_SESSION_ATTENDED -u CLAUDE_EFFORT -u AI_AGENT -u CLAUDE_CODE_ENTRYPOINT \
    LANG=C.UTF-8 SOFFICE=/home/ubuntu/tools/libreoffice/soffice \
    CHROME_PATH=/home/ubuntu/tools/chrome/chrome-headless-shell DECK_PYTHON=/home/ubuntu/tools/venv/bin/python \
    CLAUDE_CODE_SUBAGENT_MODEL="$MODEL" \
  claude -p "$REQ" --model "$MODEL" --effort "$EFFORT" --output-format stream-json --verbose \
    --allowedTools "$TOOLS" --max-turns 150 < /dev/null > "$OUT/session.jsonl" 2> "$OUT/session.stderr"
code=$?
echo "{\"model\": \"$MODEL\", \"effort\": \"$EFFORT\", \"exit\": $code, \"seconds\": $(( $(date +%s) - start ))}" > "$OUT/run.json"
echo "done $NAME exit $code"
