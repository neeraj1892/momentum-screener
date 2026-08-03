"""Shared input bundle passed to evidence/scenario/rating builders — keeps
each of those modules a pure function of already-computed fields, nothing
recomputed."""

from __future__ import annotations

from dataclasses import dataclass

from .waves import WaveLeg


@dataclass
class NarrativeContext:
    stage: int | None
    snapshot: dict
    leg: WaveLeg | None
    confluence: dict
