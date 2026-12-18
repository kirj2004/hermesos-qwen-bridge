# Credential-provider boundary — sanitized review note

The WB-02 service requires an explicit credential-provider object for production requests and does not silently fall back to an environment token. The relevant service import and call sites are visible in `source_snapshot/wizards/services/finance_overview.py`.

The local candidate also contains a Windows DPAPI-backed provider implementation. That implementation is deliberately not copied into this public bridge because it contains local vault-path and credential-storage access details. This is a security redaction, not evidence that the credential provider is absent.

For architecture review, assess:
- the provider interface and purpose scoping visible at service call sites;
- whether credentials are obtained only at the intended boundary;
- whether errors/logging/views avoid exposing token material;
- what runtime/secret-store evidence is still missing.

Do not infer the exact vault location, inspect local secrets, request credentials, or propose publishing the omitted implementation.
