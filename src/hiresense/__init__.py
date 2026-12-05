"""HireSense AI: local-first AI resume screening.

The package is organised so that every layer can be imported without a Groq
API key. Only :mod:`hiresense.services.llm_service` needs credentials, and it
reads them lazily when an LLM call is actually made.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
