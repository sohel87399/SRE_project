"""
Data models for the outreach pipeline.
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Company:
    """Represents a lookalike company discovered via Ocean.io."""
    domain: str
    name: Optional[str] = None
    relevance_score: Optional[float] = None

    def __repr__(self) -> str:
        return f"Company(domain={self.domain!r}, name={self.name!r})"


@dataclass
class Contact:
    """Represents a decision-maker contact found via Prospeo."""
    first_name: str
    last_name: str
    title: str
    company: str
    domain: str
    email: str
    full_name: str = field(init=False)

    def __post_init__(self) -> None:
        self.full_name = f"{self.first_name} {self.last_name}".strip()

    def __repr__(self) -> str:
        return (
            f"Contact({self.full_name!r}, {self.title!r} "
            f"@ {self.company!r} <{self.email!r}>)"
        )
