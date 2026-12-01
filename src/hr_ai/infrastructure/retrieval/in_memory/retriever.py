import string
from pathlib import Path

from hr_ai.domain.entities.policy import PolicyChunk


class InMemoryPolicyRetriever:
    """Simple keyword-scored retriever over policy Markdown files."""

    def __init__(self, policy_dir: Path) -> None:
        self._chunks = self._load(policy_dir)

    @staticmethod
    def _load(policy_dir: Path) -> list[PolicyChunk]:
        chunks: list[PolicyChunk] = []
        for path in sorted(policy_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            for index, paragraph in enumerate(
                item.strip() for item in text.split("\n\n") if item.strip()
            ):
                if paragraph.startswith("#"):
                    continue
                chunks.append(
                    PolicyChunk(
                        chunk_id=f"{path.stem}-{index}",
                        text=paragraph,
                        source=path.name,
                        score=0,
                    )
                )
        return chunks

    def retrieve(self, query: str, limit: int) -> list[PolicyChunk]:
        punctuation = str.maketrans("", "", string.punctuation)
        terms = set(query.lower().translate(punctuation).split())
        ranked: list[PolicyChunk] = []
        for chunk in self._chunks:
            words = set(chunk.text.lower().translate(punctuation).split())
            score = len(terms & words) / max(len(terms), 1)
            if score > 0:
                ranked.append(chunk.model_copy(update={"score": score}))
        return sorted(ranked, key=lambda item: item.score, reverse=True)[:limit]

    def refresh(self, chunks: list[PolicyChunk]) -> None:
        """Replace the process-local corpus after a document sync."""
        self._chunks = list(chunks)
