from pathlib import Path

from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.services.policy_search import rank_policy_chunks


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
        return rank_policy_chunks(self._chunks, query, limit)

    def refresh(self, chunks: list[PolicyChunk]) -> None:
        """Replace the process-local corpus after a document sync."""
        self._chunks = list(chunks)
