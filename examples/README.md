# QuotaForge sample configuration files

- `openai-compatible-provider.json` — create an OpenAI-compatible provider (`POST /api/providers`).
- `openai-compatible-account.json` — create an API-key account (`POST /api/accounts`); the `credential` field is a placeholder and is stored only in the OS keyring / encrypted vault.
- `codex-account.json` — create a Codex account using the official ChatGPT login (`auth_mode: chatgpt_login`); `config.codex_home` isolates the official CLI login for multi-account setups.

Never commit real keys. See `docs/DEPLOYMENT.md` for step-by-step platform onboarding.
