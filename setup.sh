#!/usr/bin/env bash
# 가상환경 생성 + 의존성 설치. 사용자 컴퓨터(macOS/Linux)에서 직접 실행하세요.
#   ./setup.sh          # .venv 생성 후 editable 설치
#   source .venv/bin/activate
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
VENV="${VENV_DIR:-.venv}"

echo "▶ Python: $($PY --version)"
echo "▶ 가상환경 생성: $VENV"
"$PY" -m venv "$VENV"

# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

echo
echo "✅ 완료."
echo "   활성화 :  source $VENV/bin/activate"
echo "   데모   :  python -m bottleuniverse"
echo "   API    :  export ANTHROPIC_API_KEY=sk-ant-...   # (선택: 실제 라벨 인식)"
echo "             uvicorn bottleuniverse.api:app --reload   →  http://localhost:8000/docs"
