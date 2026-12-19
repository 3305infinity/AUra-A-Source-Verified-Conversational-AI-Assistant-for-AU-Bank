"""Deterministic banking arithmetic.

Kept in its own package so the rule is structural rather than remembered: no
module here imports a provider, a model or the orchestration graph. Arithmetic
is never delegated to a language model.
"""
