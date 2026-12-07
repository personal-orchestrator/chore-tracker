# chore-tracker

The girls report the chores they did to an Alexa custom skill; this service records them. Plan:
`docs/plans/chore-tracker.md` in the `personal-orchestrator/.github` repository.

## Endpoints

- `POST /alexa` — the skill endpoint, the only one on the public Funnel ingress. Every request is checked
  before anything else (`app/alexa_verification.py`): the skill id, a timestamp within 150 seconds, and
  Amazon's signature over the body with a certificate chain from `s3.amazonaws.com/echo.api/` that is valid
  for `echo-api.amazon.com` and chains to a root in `certifi`. Anything else gets 400.

Amazon's `ask-sdk-webservice-support` verifier was the first choice; it does not import on current OpenSSL
(its `oscrypto` dependency fails to detect the libcrypto version), so the checks are written with
`cryptography` as the plan's fallback.

## Configuration

Environment variables (or `.env`, gitignored):

| Variable | |
|---|---|
| `ALEXA_SKILL_ID` | required; requests for any other skill are rejected |
| `LOG_LEVEL` | default `INFO` |

`config/catalogue.yaml` is the chore catalogue, edited here.

## The Alexa skill

`skill-package/interaction-model.json` is pasted into the developer console's JSON editor. Its `KID_NAME`
values are invented placeholders: the girls' real names, nicknames and the spellings Alexa produces for them
are typed into the console only, never committed.

## Development

```
uv run pytest
uv run ruff check
uv run mypy app tests
./build_image.sh
```
