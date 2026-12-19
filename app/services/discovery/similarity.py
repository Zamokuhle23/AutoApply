from __future__ import annotations

import math
from collections import Counter

from app.services import textutils


def _terms(text: str) -> Counter[str]:
    tokens = Counter(textutils.keyword_tokens(text or ""))
    for skill in textutils.extract_skills(text or ""):
        tokens[skill.lower()] += 1
    return tokens


class ProfileSimilarity:
    """TF-IDF cosine similarity between the candidate profile and job descriptions."""

    def __init__(self, profile_text: str, corpus_texts: list[str]):
        documents = [_terms(text) for text in corpus_texts]
        self.total = len(documents)
        document_frequency: Counter[str] = Counter()
        for document in documents:
            document_frequency.update(document.keys())
        default_idf = math.log((1 + self.total) / 1) + 1
        self.idf = {
            term: math.log((1 + self.total) / (1 + count)) + 1
            for term, count in document_frequency.items()
        }
        self.default_idf = default_idf
        self.profile = self._vector(_terms(profile_text))
        self.available = bool(self.profile)

    def _vector(self, terms: Counter[str]) -> dict[str, float]:
        values = {
            term: (1 + math.log(count)) * self.idf.get(term, self.default_idf)
            for term, count in terms.items()
        }
        norm = math.sqrt(sum(value * value for value in values.values())) or 1.0
        return {term: value / norm for term, value in values.items()}

    def score_text(self, text: str) -> float:
        if not self.profile:
            return 0.0
        vector = self._vector(_terms(text))
        return sum(value * vector.get(term, 0.0) for term, value in self.profile.items())

    def score_item(self, item: dict) -> float:
        text = " ".join(
            str(item.get(key, "")) for key in ("title", "description", "location")
        )
        return self.score_text(text)
