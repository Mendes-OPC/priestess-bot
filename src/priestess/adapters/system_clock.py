from datetime import UTC, datetime


class SystemClock:
    """Implementação real do relógio. Nos testes, use um relógio fixo."""

    def now(self) -> datetime:
        return datetime.now(UTC)
