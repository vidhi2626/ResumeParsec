"""Public API for the fictional evaluation fixture corpus."""

from .corpus import FixtureCheck, FixtureInventory, generate_corpus, verify_corpus
from .rendering import GenerationError

__all__ = ["FixtureCheck", "FixtureInventory", "GenerationError", "generate_corpus", "verify_corpus"]
