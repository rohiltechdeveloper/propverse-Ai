# PROPVERSE AI — Property Memory (`memory/`)

Property-isolated memory system tracking verification IDs, document IDs, AI finding summaries, risk outcomes, and human reviewer decisions per `property_reference`.

- **Isolation & Access Control:** `MemoryAccessContext` enforces `allowed_property_reference` on every read and write, raising `PropertyIsolationViolationError` on cross-property access.
- **Provenance & Freshness:** Historical AI findings always carry `ai_findings_human_verified=False` and `historical_ai_findings_unverified=True`, and never auto-validate old documents.
- **Storage Adapter:** Uses thread-safe `InMemoryPropertyMemoryStore` (`in_memory_dev_adapter`) for development and defines `PropertyMemoryStorageProtocol` for future production database persistence.
