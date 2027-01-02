#!/usr/bin/env bash
# Retrieval gate: index the invented documents in tests/fixtures/eval with a
# small embedding model and fail when a retrieval score drops below its minimum.
# Extra arguments go to `opencrane eval`, for example --json report.json.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -f "$ROOT/.venv/bin/activate" ]; then
    source "$ROOT/.venv/bin/activate"
fi
TREE="$(git -C "$ROOT" rev-parse 'HEAD^{tree}' 2>/dev/null || true)"
FIXTURES="$ROOT/tests/fixtures/eval"
MODEL="sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION="1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

# A pinned revision, so a new upload of the model cannot move the scores.
EMBEDDING_MODEL="$(python - "$MODEL" "$MODEL_REVISION" <<'PY'
import sys
from huggingface_hub import snapshot_download

print(snapshot_download(sys.argv[1], revision=sys.argv[2],
                        allow_patterns=["*.json", "*.txt", "model.safetensors"]))
PY
)"
export EMBEDDING_MODEL
export AI_DOCS_CHUNKS_FILE="$WORK_DIR/chunks.json"
export AI_DOCS_EMBEDDINGS_FILE="$WORK_DIR/embeddings.json"
export MILVUS_DB_PATH="$WORK_DIR/milvus.db"
# Settings from the caller's shell must not change what the gate measures.
unset EMBEDDING_QUERY_PROMPT EMBEDDING_DOCUMENT_PROMPT EMBEDDING_DTYPE EMBEDDING_DEVICE \
    EMBEDDING_MAX_SEQ_LENGTH AI_DOCS_EMBEDDINGS_BACKEND YAML_CRD_THRESHOLD_TOKENS \
    YAML_TREE_CHUNKING_ENABLED YAML_DEDUP_K8S_SCHEMAS PROSE_SPLIT_HEADING_DEPTH \
    PROSE_MAX_CHUNK_TOKENS PROSE_MIN_CHUNK_TOKENS \
    PROSE_KEEP_HEADING_ONLY_SECTIONS HYBRID_ALPHA HYBRID_FUSION \
    HYBRID_CANDIDATE_POOL HYBRID_RRF_K SEMANTIC_MIN_SCORE BM25_TOKENIZER RERANKER_MODEL MILVUS_COLLECTION \
    OPENCRANE_CONFIG MAPPING_FILE

cd "$WORK_DIR"
opencrane chunk --llmstxt-dir "$FIXTURES/bundle"
opencrane embed
opencrane index
# Minimums sit one or two questions below the scores measured when the gate was
# added. Raise them when retrieval gets better. Lower one only with a reason.
opencrane eval "$FIXTURES/questions.yaml" \
    --min semantic.recall@5=0.87 --min semantic.mrr=0.88 \
    --min keyword.recall@5=0.95 --min keyword.mrr=0.84 \
    --min hybrid.recall@1=0.82 --min hybrid.recall@5=0.95 --min hybrid.mrr=0.94 \
    "$@"

# --help scores nothing, and --min can lower a minimum, so neither is a pass.
case " $* " in
    *" --help "*|*" --min "*|*" --min="*) exit 0 ;;
esac
# A failure to record the pass must not fail the gate.
"$ROOT/scripts/record-check.sh" eval-gate "$TREE" || true
