# Web editor and deployment configuration

The public source includes the current multi-profile editor, PWA shell, and Hermes CLI.
All deployment-specific values belong in a private environment, not this repository.

Set these on the CLI and editor service **before** pointing either at an existing database.
A shared private `runtime-config.json` in the state directory `~/.hermes/cashback-promokodovich/` can contain the same keys as string-valued JSON entries. This lets the existing scheduled CLI and editor use identical settings without changing the scheduler. Set owner-only permissions (0600 on Linux); never commit it. Environment variables override the file. Set `CASHBACK_CONFIG_FILE` to an explicit file path when necessary; an explicitly missing file fails closed. For `CASHBACK_PROFILES_JSON`, the value inside the file is a JSON-encoded string.

- `CASHBACK_HERMES_HOME`: private state directory.
- `CASHBACK_DEFAULT_PROFILE`: unchanged existing default profile key.
- `CASHBACK_PROFILES_JSON`: JSON array of triples [profile key, display name, Hermes recipient key]. For a fresh test database, the defaults are primary and secondary. Existing installations must retain the exact identities already stored.
- `CASHBACK_TIMEZONE`: valid IANA timezone; default UTC for fresh tests.
- `CASHBACK_WEB_DATA`: private deployed static snapshot path.
- `CASHBACK_HELPER_ROOT`: directory of the existing Hermes integration scripts. The integration itself is not included in this repository.
- `CASHBACK_ORIGIN`: exact HTTPS frontend origin, no trailing slash; default example.invalid placeholder.
- `CASHBACK_AUTH_FILE`: private editor credential file; never publish it.
- `CASHBACK_API_PORT`: loopback editor port.

The external Telegram transport is expected to provide `people_reminders.resolve_person(display_name)` returning (configured Hermes recipient key, recipient object) and `send_telegram(target, message)`. The editor checks the resolved Hermes recipient key and target before delivery. No recipient address is in the public source.

The editor protects writes using an origin check, a same-site secure session cookie, profile-specific credentials, and single-use expiring Telegram codes. The frontend and snapshot remain readable to authorized deployment users; deployment operators must restrict access to private data at the hosting layer. Cache Storage and localStorage retain offline snapshots; never expose or commit them.

## Test locally with synthetic data

```text
python -m unittest -v test_api_server
python tests/pwa_baseline.py
```

Runtime dependencies: Flask, itsdangerous; browser smoke test also uses Playwright Chromium.
No live profile/database, Telegram recipient, production credentials or network calls are necessary.
Do not deploy the example environment against an existing installation. Backup the private DB and config, verify existing profile identity and deployment configuration, and test the exact accepted release before rollout.
