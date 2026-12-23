#!/bin/bash
# Quick launcher for the Mac workspace where this project was built.
set -euo pipefail

project_dir="$(cd "$(dirname "$0")" && pwd)"
workspace_dir="$(cd "$project_dir/../.." && pwd)"
python="$workspace_dir/work/pdf-qa-venv/bin/python"
server="$workspace_dir/work/ollama-runtime/llama-server"

if [[ ! -x "$python" ]]; then
    echo "Local workspace setup was not found. Follow the setup steps in README.md."
    exit 1
fi

export FASTEMBED_CACHE_PATH="$workspace_dir/work/embeddings"
export HF_HUB_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1
export TESSDATA_PREFIX="${TESSDATA_PREFIX:-$workspace_dir/work/tessdata}"

if [[ $# -eq 0 ]]; then
    set -- --gui
fi

for argument in "$@"; do
    if [[ "$argument" == "--search-only" ]]; then
        exec "$python" "$project_dir/app.py" "$@"
    fi
done

export DOCUMENT_QA_MODEL="${DOCUMENT_QA_MODEL:-qwen2.5:3b}"
case "$DOCUMENT_QA_MODEL" in
    qwen2.5:3b)
        model="$workspace_dir/work/ollama-models/qwen2.5-3b-instruct-q4_k_m.gguf"
        port=11435
        ;;
    qwen2.5:1.5b)
        model="$workspace_dir/work/ollama-models/qwen2.5-1.5b-instruct-q4_0.gguf"
        port=11434
        ;;
    *)
        echo "The local launcher supports qwen2.5:3b and qwen2.5:1.5b."
        exit 1
        ;;
esac
export DOCUMENT_QA_LLM_URL="http://127.0.0.1:$port/v1/chat/completions"
models_url="http://127.0.0.1:$port/v1/models"

if [[ ! -x "$server" || ! -f "$model" ]]; then
    echo "Local model setup was not found. Follow the setup steps in README.md."
    exit 1
fi

server_pid=""
cleanup() {
    if [[ -n "$server_pid" ]]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if ! curl --silent --fail --max-time 2 "$models_url" >/dev/null; then
    echo "Starting the local language model..."
    "$server" -m "$model" --alias "$DOCUMENT_QA_MODEL" --host 127.0.0.1 --port "$port" \
        --ctx-size 8192 --parallel 1 >"$workspace_dir/work/local-model-$port.log" 2>&1 &
    server_pid=$!

    for ((attempt = 0; attempt < 60; attempt++)); do
        if curl --silent --fail --max-time 1 "$models_url" >/dev/null; then
            break
        fi
        if ! kill -0 "$server_pid" 2>/dev/null; then
            echo "The model server stopped. Check work/local-model-$port.log."
            exit 1
        fi
        sleep 1
    done
    if ! curl --silent --fail --max-time 2 "$models_url" >/dev/null; then
        echo "The model took too long to start. Try again."
        exit 1
    fi
fi

"$python" "$project_dir/app.py" "$@"
