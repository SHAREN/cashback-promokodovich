# Source baseline synchronization

This snapshot brings the existing multi-profile monthly editor, profile-specific bank/reward settings,
copy-to-next-month draft, mobile branding, offline shell and Hermes profile reminders into version control.
No weekly feature is included.

Public artifacts are the application code, docs, existing publicly served UI image assets, and synthetic tests.
Private user identifiers, deployment host/path values and Telegram routes were replaced with external
configuration and placeholder examples. No runtime database, data.json, auth file, token, personal
cashback selections, or external Hermes helper implementation is included.
The original runtime snapshot remains private. The source branch is based directly on the existing public main,
not on the private snapshot commit.

Source equivalence is semantic, not byte-identical: private configuration must be supplied at release time.
The published source contains no production configuration values, and this synchronization does not deploy.
