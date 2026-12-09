"""Lexical search with optional local dense retrieval and reciprocal rank fusion."""
import threading


class Retriever:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self._model = None
        self._lock = threading.Lock()
        self._vectors = {}

    def _model_for_encoding(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self.settings.embedding_model)
            return self._model

    def search(self, query, limit=10, source_ids=None, uploads_only=False):
        lexical = self.store.search(query, limit=limit * 3, source_ids=source_ids, uploads_only=uploads_only)
        if self.settings.retrieval_mode != "hybrid":
            return lexical[:limit]
        chunks = self.store.all_chunks(source_ids, uploads_only)
        if not chunks:
            self._vectors.clear()
            return []
        model = self._model_for_encoding()
        live = {chunk["chunk_id"] for chunk in chunks}
        self._vectors = {key: value for key, value in self._vectors.items() if key in live}
        missing = [chunk for chunk in chunks if chunk["chunk_id"] not in self._vectors]
        if missing:
            embeddings = model.encode([c["text"] for c in missing], normalize_embeddings=True)
            self._vectors.update(zip((c["chunk_id"] for c in missing), embeddings))
        # Encoding runs outside the lock so concurrent hybrid queries do not serialise on the model.
        query_vector = model.encode(query, normalize_embeddings=True)
        with self._lock:
            ranked = sorted(chunks, key=lambda c: -float(self._vectors[c["chunk_id"]] @ query_vector))
            dense = [c for c in ranked[:limit * 3] if float(self._vectors[c["chunk_id"]] @ query_vector) >= 0.25]
        scores, rows = {}, {}
        for results in (lexical, dense):
            for rank, item in enumerate(results):
                key = item["chunk_id"]
                scores[key] = scores.get(key, 0) + 1 / (60 + rank + 1)
                rows[key] = item
        return [rows[key] for key in sorted(scores, key=scores.get, reverse=True)[:limit]]
