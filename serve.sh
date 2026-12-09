#!/usr/bin/env bash
# Phaethon Code's brain: Qwen3.8-27B, served by vLLM on this pod's GPU, reachable only from this pod.
#
#   bash serve.sh          start it in the background, and wait until it's ready
#   bash serve.sh stop     stop it (and free the GPU)
#   bash serve.sh log      watch what it's doing (Ctrl+C to stop watching; it keeps running)
#
# On an A100 80 GB it runs the full model (bf16, about 54 GB); on an H100 or newer, Qwen's official FP8
# version (about 28 GB, and faster). MODEL=... chooses another model, LEN=... another context length,
# UTIL=... how much of the GPU's memory it may take (0.92; less leaves room for training alongside it), and
# LORA=folder puts Phaethon-Code-Nyx's learning on top (a LoRA adapter, served as "phaethon-code").
set -uo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8000}"
LEN="${LEN:-65536}"
VENV="${VENV:-/workspace/vllm-env}"
export HF_HOME="${HF_HOME:-/workspace/hf}"
mkdir -p logs
PIDFILE=logs/brain.pid
LOG=logs/brain.log

up() {
  python3 - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
urllib.request.urlopen('http://127.0.0.1:%s/v1/models' % sys.argv[1], timeout=5)
PY
}
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

case "${1:-start}" in
  stop)
    if running; then kill -TERM -- "-$(cat "$PIDFILE")" 2>/dev/null || kill "$(cat "$PIDFILE")"; echo "Stopped the brain."
    else echo "The brain isn't running."; fi
    rm -f "$PIDFILE"; exit 0 ;;
  log) exec tail -n 40 -f "$LOG" ;;
  start|here) ;;
  *) echo "Use: bash serve.sh   (or: bash serve.sh stop, bash serve.sh log)"; exit 1 ;;
esac

if running && up; then echo "The brain is already running, on port $PORT."; exit 0; fi

if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "There's no NVIDIA GPU here. The brain needs one: run this on a GPU pod (the README says which)."; exit 1
fi
GPU=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
MEM=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | tr -d ' ')
CAP=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -1 | tr -d ' ')
MAJOR=${CAP%%.*}
NEED=0; DISK=0
if [ -z "${MODEL:-}" ]; then
  if [[ "$MAJOR" =~ ^[0-9]+$ ]] && [ "$MAJOR" -ge 9 ]; then MODEL=Qwen/Qwen3.8-27B-FP8; NEED=40000; DISK=32
  else MODEL=Qwen/Qwen3.8-27B; NEED=75000; DISK=58; fi
fi
echo "GPU: $GPU ($((MEM / 1024)) GB). Brain: $MODEL"
if [ "$MEM" -lt "$NEED" ]; then
  echo "$MODEL needs a GPU with 80 GB of memory (an A100 80GB or an H100); this one has $((MEM / 1024)) GB."; exit 1
fi
mkdir -p "$HF_HOME"
FREE=$(df -Pk "$HF_HOME" | awk 'NR==2 {print int($4 / 1048576)}')
if [ ! -d "$HF_HOME/hub/models--${MODEL//\//--}" ] && [ "$FREE" -lt "$DISK" ]; then
  echo "The model is about $DISK GB to download, and $HF_HOME only has $FREE GB free."
  echo "Make the pod's volume bigger (Edit Pod, Volume Disk), or delete things from /workspace."; exit 1
fi

if [ ! -x "$VENV/bin/vllm" ]; then
  echo "Installing vLLM into $VENV, kept apart from the pod's own Python (once; about 5-10 minutes)..."
  command -v uv >/dev/null 2>&1 || python3 -m pip install -q uv || exit 1
  uv venv -q --python 3.12 "$VENV" || exit 1
  uv pip install -q --python "$VENV/bin/python" "vllm>=0.17" --torch-backend=auto || exit 1
fi

# SEQS: requests at once. Qwen3.8 is part Mamba, and vLLM won't start if this is more than the Mamba cache holds (its
# default, 1024, is: "max_num_seqs exceeds available Mamba cache blocks"). 128 is plenty for practice and teaching.
ARGS=(serve "$MODEL" --host 127.0.0.1 --port "$PORT" --max-model-len "$LEN" --gpu-memory-utilization "${UTIL:-0.92}"
      --max-num-seqs "${SEQS:-128}"
      --enable-prefix-caching --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3)
if [ -n "${LORA:-}" ]; then
  if [ ! -f "$LORA/adapter_config.json" ]; then echo "LORA=$LORA isn't a LoRA adapter (it has no adapter_config.json)."; exit 1; fi
  RANK=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['r'])" "$LORA/adapter_config.json")
  ARGS+=(--enable-lora --max-lora-rank "$RANK" --lora-modules "phaethon-code=$LORA")
  echo "With Phaethon-Code-Nyx's learning on top: $LORA (rank $RANK)"
fi
if [ "${1:-start}" = here ]; then exec "$VENV/bin/vllm" "${ARGS[@]}"; fi

setsid nohup "$VENV/bin/vllm" "${ARGS[@]}" >"$LOG" 2>&1 < /dev/null &
echo $! > "$PIDFILE"
echo "Starting the brain. The first time, it downloads the model (about $DISK GB): that can take 10-20 minutes."
echo "(It keeps going if you close this. To watch it: bash serve.sh log)"
SECS=0
until up; do
  if ! running; then
    echo; echo "The brain stopped before it was ready. The end of its log ($LOG):"; tail -n 30 "$LOG"; exit 1
  fi
  sleep 10; SECS=$((SECS + 10))
  LAST=$(tail -n 1 "$LOG" 2>/dev/null | tr -d '\r' | cut -c1-110)
  printf '\r  %3d min  %-110s' $((SECS / 60)) "$LAST"
done
echo; echo "The brain is ready (port $PORT). Now: python3 coder.py --check"
