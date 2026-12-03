
"""Local semantic similarity model. No API key or hosted inference required."""
import os
from functools import lru_cache

MODEL_NAME=os.getenv("LOCAL_EMBEDDING_MODEL","sentence-transformers/all-MiniLM-L6-v2")

@lru_cache(maxsize=1)
def _load_model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL_NAME)

def _chunks(text, limit=1800):
    text=" ".join((text or "").split())
    return [text[i:i+limit] for i in range(0,min(len(text),9000),limit)] or [""]

def semantic_similarity(resume_text,jd_text):
    """Returns a supporting semantic signal; never a hiring probability."""
    try:
        model=_load_model()
        vectors=model.encode([resume_text[:9000],jd_text[:9000]],normalize_embeddings=True)
        import numpy as np
        score=float(np.dot(vectors[0],vectors[1]))
        return {"score":round(max(0,min(100,score*100))),"model":MODEL_NAME,
                "method":"SentenceTransformer cosine similarity","available":True,
                "note":"Supplementary semantic similarity; it does not replace skill/evidence scoring."}
    except Exception as exc:
        # Lightweight local fallback. It is not presented as a transformer model.
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity
            matrix=TfidfVectorizer(ngram_range=(1,2),stop_words="english").fit_transform(
                [resume_text[:9000],jd_text[:9000]])
            score=float(cosine_similarity(matrix[0:1],matrix[1:2])[0][0])
            return {"score":round(score*100),"model":"TF-IDF local fallback",
                    "method":"TF-IDF cosine similarity","available":True,
                    "note":"Transformer model unavailable; using a transparent local lexical fallback."}
        except Exception:
            return {"score":0,"model":"unavailable","method":"none","available":False,
                    "note":"Install optional local ML dependencies to enable semantic similarity."}
