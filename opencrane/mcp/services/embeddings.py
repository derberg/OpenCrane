"""Embedding service for generating vector embeddings from chunks."""

import logging
import os
import random
import threading
import yaml
from typing import List, Dict, Any, Union
from sentence_transformers import SentenceTransformer
from opencrane.shared.config import get_config, resolve_trust_remote_code
from opencrane.shared.models.vector_chunk import DEFAULT_EMBEDDING_DIM, EmbeddingRecord, EmbeddingsFile, generate_chunk_id
from opencrane.shared.utils.search_text import search_text, text_format
from opencrane.shared.utils.embedding_prompts import format_document, resolve_document_prompt, resolve_query_prompt
import json
import hashlib
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def _dtype_kwarg_name() -> str:
    """Name of the from_pretrained dtype keyword for the installed transformers.

    transformers 4.56 renamed ``torch_dtype`` to ``dtype`` and logs a
    deprecation warning for the old name; older releases know only ``torch_dtype``.
    """
    import transformers
    from packaging.version import Version

    return "dtype" if Version(transformers.__version__) >= Version("4.56") else "torch_dtype"


def encoder_model_kwargs(dtype: str) -> Dict[str, Any]:
    """Keyword arguments for SentenceTransformer that load the weights in *dtype*.

    float32 is the library default, so it adds nothing.
    """
    if dtype == "float32":
        return {}
    import torch

    return {"model_kwargs": {_dtype_kwarg_name(): getattr(torch, dtype)}}


def cast_to_dtype(model, dtype: str) -> str:
    """Cast *model* to *dtype* and return the dtype of its first parameter.

    The ``model_kwargs`` dtype does not reach every model: the remote code of
    ``nomic-ai/*`` models overrides ``from_pretrained`` and drops ``dtype``, so
    the weights stay float32. Casting after the load applies the setting to
    every model. Returns *dtype* when the model exposes no parameters.
    """
    import torch

    model.to(getattr(torch, dtype))
    try:
        first = next(iter(model.parameters()), None)
    except TypeError:
        first = None
    return str(first.dtype).removeprefix("torch.") if first is not None else dtype


# Query encodes from concurrent searches and the health probe share one model.
# Some models are not safe to run in parallel: the remote code of nomic-bert
# caches rotary position tensors on the module, and two concurrent forward
# passes leave the cached length and tensors out of step. Every later shorter
# query then fails with "The size of tensor a (N) must match the size of
# tensor b (M)" until a longer query rebuilds the cache.
_query_encode_lock = threading.Lock()


def encode_query(model, texts: List[str]):
    """Encode query *texts* with *model*, one call at a time per process."""
    with _query_encode_lock:
        return model.encode(texts, batch_size=8, show_progress_bar=False)


class EmbeddingService:
    """Service for generating and managing embeddings."""

    def __init__(self, model_name: str = None):
        self.config = get_config()
        self.model_name = model_name or self.config.embedding_model
        self.backend = (os.environ.get("AI_DOCS_EMBEDDINGS_BACKEND") or "").strip().lower()
        self.model = None
        self._load_model()

    def _mock_vector(self, text: Union[str, Dict, List], dimensions: int) -> List[float]:
        """Generate a mock embedding vector from text, dict, or list."""
        # Convert dict/list to string for hashing
        if isinstance(text, (dict, list)):
            text = yaml.dump(text, default_flow_style=False, allow_unicode=True)
        
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest(), "big")
        rng = random.Random(seed)
        return [rng.random() for _ in range(dimensions)]

    def _load_model(self):
        """Load the embedding model."""
        logger.info(f"Loading embedding model: {self.model_name}")

        if self.backend == "mock" or self.model_name == "mock":
            self.model = None
            logger.info("Using mock embeddings backend (no model load)")
            return

        config = self.config
        trust_remote_code = resolve_trust_remote_code(self.model_name, config.embedding_trust_remote_code)
        try:
            # Device defaults to CPU to avoid MPS memory issues on macOS
            self.model = SentenceTransformer(
                self.model_name,
                trust_remote_code=trust_remote_code,
                device=config.embedding_device,
                **encoder_model_kwargs(config.embedding_dtype),
            )
            loaded_dtype = cast_to_dtype(self.model, config.embedding_dtype)
            if config.embedding_max_seq_length > 0:
                self.model.max_seq_length = config.embedding_max_seq_length
            logger.info(
                f"Embedding model loaded successfully (device={config.embedding_device}, "
                f"dtype={loaded_dtype}, trust_remote_code={trust_remote_code})"
            )
        except Exception as e:
            logger.error(f"Failed to load embedding model: {e}")
            from opencrane.shared.config import remote_code_error

            hinted = remote_code_error(e, trust_remote_code, "EMBEDDING_TRUST_REMOTE_CODE")
            if hinted is None:
                raise
            raise hinted from e

    def generate_embeddings(self, chunks: List[Dict[str, Any]]) -> EmbeddingsFile:
        """Generate embeddings for a list of chunks.

        Args:
            chunks: List of chunk dictionaries from rag-chunks.json

        Returns:
            EmbeddingsFile with all embeddings
        """
        logger.info(f"Generating embeddings for {len(chunks)} chunks")

        # SHA-256 of the chunks serialized exactly as ChunkSerializer writes
        # chunks.json, so it equals the file hash `embed` checks to skip reruns
        chunks_json = json.dumps(chunks, indent=2, sort_keys=True, ensure_ascii=False)
        chunks_sha256 = hashlib.sha256(chunks_json.encode("utf-8")).hexdigest()

        embeddings = []
        # Convert chunk content to strings (handle dict/list content from tree walkers)
        texts = []
        for chunk in chunks:
            content = chunk['content']
            if isinstance(content, (dict, list)):
                text = yaml.dump(content, default_flow_style=False, allow_unicode=True)
                texts.append(search_text(text, content, chunk.get('metadata')))
            else:
                texts.append(search_text(content, content, chunk.get('metadata')))
        # The effective prompt (env, the model's own, or a known default) is
        # recorded in the file so `embed` re-embeds when it changes.
        document_prompt = resolve_document_prompt(self.model, self.model_name)
        texts = [format_document(text, document_prompt) for text in texts]

        try:
            if self.backend == "mock" or self.model_name == "mock":
                dimensions = DEFAULT_EMBEDDING_DIM
                vectors = [self._mock_vector(text, dimensions) for text in texts]
                logger.info(f"Generated {len(vectors)} mock vectors")
            else:
                if self.model is None:
                    raise RuntimeError("Embedding model is not loaded")

                # Encode in small batches (EMBEDDING_BATCH_SIZE) to bound memory use
                batch_size = self.config.embedding_batch_size
                vectors = self.model.encode(texts, batch_size=batch_size, show_progress_bar=True)
                # A float16 model returns float16 arrays; store float32 like the default model
                if hasattr(vectors, 'astype'):
                    vectors = vectors.astype("float32")
                # Convert to list if needed (some models return numpy arrays)
                if hasattr(vectors, 'tolist'):
                    vectors = vectors.tolist()
                logger.info(f"Encoded {len(vectors)} vectors")
        except Exception as e:
            logger.error(f"Failed to encode texts: {e}")
            raise

        for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
            # Use the chunk_id from the chunk data instead of regenerating it
            # This preserves unique IDs generated during chunking (with collision handling)
            chunk_id = chunk.get('chunk_id')
            if not chunk_id:
                # Fallback to generation only if chunk_id is missing (shouldn't happen with current pipeline)
                logger.warning(f"Chunk at index {i} missing chunk_id, regenerating")
                chunk_id = generate_chunk_id(
                    chunk['source_file'],
                    chunk['chunk_type'],
                    chunk.get('line_start'),
                    chunk['content']
                )
            record = EmbeddingRecord(
                chunk_index=i,
                chunk_id=chunk_id,
                vector=vector
            )
            embeddings.append(record)

        embeddings_file = EmbeddingsFile(
            model=self.model_name,
            dimensions=len(vectors[0]) if vectors else 0,
            created_at=datetime.now(timezone.utc).isoformat(),
            chunks_sha256=chunks_sha256,
            document_prompt=document_prompt,
            # Recorded so `index` can store it and the server embeds queries with it.
            query_prompt=resolve_query_prompt(self.model, self.model_name),
            text_format=text_format(chunks),
            embeddings=embeddings
        )

        logger.info(f"Generated embeddings file with {len(embeddings)} records")
        return embeddings_file

    def save_embeddings(self, embeddings_file: EmbeddingsFile, output_path: str):
        """Save embeddings to JSON file."""
        logger.info(f"Saving embeddings to {output_path}")
        with open(output_path, 'w') as f:
            json.dump(embeddings_file.model_dump(), f, indent=2)
        logger.info("Embeddings saved successfully")

    def load_embeddings(self, input_path: str) -> EmbeddingsFile:
        """Load embeddings from JSON file."""
        logger.info(f"Loading embeddings from {input_path}")
        with open(input_path, 'r') as f:
            data = json.load(f)
        embeddings_file = EmbeddingsFile(**data)
        logger.info(f"Loaded embeddings with {len(embeddings_file.embeddings)} records")
        return embeddings_file