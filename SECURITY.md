# Security and cost controls

This project is designed so that a fresh clone cannot leak a credential or run up a bill.

**No key is needed.** Classification, extraction, validation and learning are rule based and run
offline. Every number in the README was measured with no API key present.

**The optional LLM assist is off by default** (`FDI_LLM_ENABLED=0`). When turned on:

- the default endpoint is a local model server, which is free;
- a hosted endpoint is refused unless token prices are configured, because spend could not be capped otherwise;
- a per-run call cap and a monthly spend cap are checked before each request is sent;
- the key is read from the environment only, is never written to disk or logs, and is scrubbed from error messages;
- anything the model returns must appear on the page, is marked as inferred, and still goes through the arithmetic checks.

**Secrets cannot be committed by accident.**

- `.env`, key files and local vocabularies are in `.gitignore`;
- `scripts/check_secrets.py` blocks credential patterns; install it as a pre-commit hook with `sh scripts/install_hooks.sh`;
- CI runs the same check on every push and uses no repository secrets.

**If a key is ever exposed:** revoke it at the provider first, then remove it from the code. Deleting the
commit is not enough, because the old value stays in history and in forks.

**Data.** The corpus is synthetic. Do not commit real client documents: they contain names, GSTINs
and amounts that belong to someone else.
