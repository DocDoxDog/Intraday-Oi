"""Quarantine namespace for modules that are proven unused by production imports.

Do not move a module here until an import audit confirms that active production
entrypoints no longer depend on it.
"""
