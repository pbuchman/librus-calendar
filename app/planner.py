"""Provider-neutral, stateless, tool-free agenda planning boundary."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class PlannerIdentity:
    provider: str
    project: str
    model: str
    effort: str
    prompt_version: str
    redaction_version: str
    input_version: str


@dataclass(frozen=True)
class PlannerInput:
    """Only intended model inputs. Never place local CAS/credentials here."""
    prompt: str = field(repr=False)
    instructions: str = field(repr=False)
    schema: dict = field(repr=False)


@dataclass(frozen=True)
class PlannerOutput:
    plan: dict = field(repr=False)
    request_hash: str
    request_bytes: int
    attempts: int
    input_tokens: int
    output_tokens: int
    seconds: float


class Planner(Protocol):
    identity: PlannerIdentity

    def plan(self, request: PlannerInput) -> PlannerOutput: ...
