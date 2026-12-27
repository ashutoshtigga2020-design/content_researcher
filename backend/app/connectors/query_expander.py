"""Topic synonym, scientific-name, and archival query builder."""

ARCHIVAL_SYNONYM_MAP: dict[str, list[str]] = {
    "tasmanian tiger": ["Thylacinus cynocephalus", "thylacine archival film"],
    "thylacine": ["Thylacinus cynocephalus", "Tasmanian tiger archival footage"],
    "dodo": ["Raphus cucullatus", "dodo extinct bird archive"],
    "passenger pigeon": ["Ectopistes migratorius", "passenger pigeon historical"],
    "woolly mammoth": ["Mammuthus primigenius", "mammoth fossil archive"],
    "ivory-billed woodpecker": ["Campephilus principalis", "ivory-billed woodpecker film"],
    "carolina parakeet": ["Conuropsis carolinensis", "Carolina parakeet archive"],
    "great auk": ["Pinguinus impennis", "great auk museum specimen"],
    "quagga": ["Equus quagga quagga", "quagga archival photograph"],
    "apollo 11": ["Apollo 11 NASA archival film", "moon landing 1969 public domain"],
    "wright brothers": ["Wright Flyer 1903 archival film", "early aviation public domain"],
}


def expand_topic_queries(topic: str, max_queries: int = 4) -> list[str]:
    """Expand a user topic into scientific names and archival search queries."""
    cleaned = " ".join(topic.strip().split())
    if not cleaned:
        return []

    queries: list[str] = [cleaned]
    lowered = cleaned.lower()

    for key, synonyms in ARCHIVAL_SYNONYM_MAP.items():
        if key in lowered or lowered in key:
            queries.extend(synonyms)

    queries.append(f"{cleaned} archival footage")
    queries.append(f"{cleaned} public domain")

    deduped: list[str] = []
    seen: set[str] = set()
    for q in queries:
        norm = q.strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            deduped.append(q.strip())
        if len(deduped) >= max_queries:
            break

    return deduped
