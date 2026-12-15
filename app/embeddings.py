from functools import lru_cache
from threading import Lock

from sentence_transformers import SentenceTransformer

from app.config import CONFIG


model_lock = Lock()


@lru_cache(maxsize=1)
def get_embedding_model():
    return SentenceTransformer(
        CONFIG["embedding"]["model"],
        device=CONFIG["embedding"]["device"],
    )


def encode(texts):
    with model_lock:
        model = get_embedding_model()

        return model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )