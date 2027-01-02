# chore-tracker

The girls report the chores they did to an Alexa custom skill; this service records them. Plan:
`docs/plans/chore-tracker.md` in the `personal-orchestrator/.github` repository.

## Endpoints

- `POST /alexa` — the skill endpoint, the only one on the public Funnel ingress. Every request is checked
  before anything else (`app/alexa_verification.py`): the skill id, a timestamp within 150 seconds, and
  Amazon's signature over the body with a certificate chain from `s3.amazonaws.com/echo.api/` that is valid
  for `echo-api.amazon.com` and chains to a root in `certifi`. Anything else gets 400.
- `GET /standings` — bearer `API_TOKEN`, cluster-internal: each girl's points this week against her goal, the
  family's month, last week's and last month's verdicts, who's next with a suggested chore, the entries of the
  last 48 hours, and the verdict and "Next up" sentences exactly as Alexa says them (`verdict`, `next_up`) (`app/standings.py`). Weeks run Sunday to Saturday, Europe/Warsaw time.
- `POST /entries/{id}/reject` — bearer `API_TOKEN`, cluster-internal: a parent's Reject. 204, or 404 when no
  entry that counts has that id. Home Assistant's Reject button calls it.
- `POST /entries/{id}/adjust` — bearer `API_TOKEN`, cluster-internal: a parent's new size for an entry, either
  `{"level": "<a level name of its chore>"}` or `{"points": 2.5}` (0–10, rounded to 0.1; a key sent as null is
  absent). A level scores from the catalogue as it is now, split between the girls who did the chore together
  (`shared_by`); points clear the level. The entry is marked `adjusted_at`, and the change is logged. 204; 404 as
  Reject; 422 for anything else, including a level on an entry recorded before this route (its share is unknown:
  set the points). Until Home Assistant has a control: `kubectl port-forward deploy/chore-tracker 8000` and `curl`.

A report ("Zosia made scrambled eggs") goes through `app/conversation.py`, which knows nothing about Alexa
(`app/alexa.py` is the adapter): the girls' names are swapped for "Girl A/B/C" (`app/kids.py`), one Groq call
extracts the chores (`app/extraction.py`), code applies the level rules and the catalogue's points, and the
entries go into SQLite (`app/store.py`, table `entries`). "I" is the speaker: her name is asked for (twice at most)
unless the conversation already knows it. A name that is not one of the girls drops the report and asks her to say it
again with the names. A missing meal detail, or the size of a cleanup or an unlisted chore, is asked once, and after the last answer a second Groq call
reads the report again with the answers. "that's wrong" marks the last report `undone`. Conversation state is in memory, per Alexa session.
Opening the skill, or asking "who's next", says each girl's points against her goal, the family's month and who's
next (`app/standings_speech.py`); on Sundays it starts with last week's verdict, and last month's when the month
ended that week. The session stays open for a report. On a device with a screen, every answer that keeps the session open
and is not a question renders the standings screen (`app/apl/standings.json`, `app/standings_screen.py`): a progress bar per girl and for
the family's month, last week's and last month's verdicts, the last three entries (the report just made
highlighted) and "Next up". The developer console's APL interface must be on. An entry for `other` or worth more than 5 points is
`flagged` for the parent.

Amazon's `ask-sdk-webservice-support` verifier was the first choice; it does not import on current OpenSSL
(its `oscrypto` dependency fails to detect the libcrypto version), so the checks are written with
`cryptography` as the plan's fallback.

## Configuration

Environment variables (or `.env`, gitignored):

| Variable | |
|---|---|
| `ALEXA_SKILL_ID` | required; requests for any other skill are rejected |
| `GROQ_API_KEY` | required |
| `API_TOKEN` | required; Home Assistant's bearer token for `/standings` and Reject |
| `HA_WEBHOOK_URL` | Home Assistant's webhook (`http://192.168.50.242:8123/api/webhook/<id>`); each unusual entry is POSTed there after Alexa's answer, and again as `undone` after "that's wrong". Unset: nothing is sent |
| `GROQ_MODEL` | default `openai/gpt-oss-120b`, called with low reasoning effort |
| `KIDS_PATH` | default `/secrets/kids.yaml`, from the Secret |
| `CATALOGUE_PATH` | default `config/catalogue.yaml` |
| `DATA_DIR` | default `/data`; holds `chores.db` |
| `LOG_LEVEL` | default `INFO`, which logs names that were not recognised, so a parent can add the spelling; `DEBUG` also logs every report Alexa heard, for the Story 1 session |

`kids.yaml` (gitignored; the girls' real names never go into git):

```yaml
- name: Zosia            # invented example
  born: 2014-05-02       # "Girl A" is the oldest
  aliases: [Zosienka, Sosia]   # nicknames, and the spellings Alexa produces; keep in step with KID_NAME
  weekly_goals: {2026-12-13: 40}   # points a week from that Sunday; add a dated line to change it
```

`config/catalogue.yaml` is the chore catalogue, edited here.

## The Alexa skill

`skill-package/interaction-model.json` is pasted into the developer console's JSON editor. Its `KID_NAME`
values are invented placeholders: the girls' real names, nicknames and the spellings Alexa produces for them
are typed into the console only, never committed. The same goes for the samples of `GirlAReportIntent` (the oldest),
`GirlBReportIntent` and `GirlCReportIntent`, which catch "Zosia made breakfast": replace the invented names with each
girl's name, nicknames and spellings. Alexa allows no name slot next to free text, hence an intent per girl.

## Transcripts

Every request from Alexa is kept for 90 days in the table `turns` of `chores.db`: the request type and the intent Alexa chose, the words it
heard by slot, why it ended the session, and our reply. The nightly backups hold them up to 14 days longer. For words that matched no intent
(`AMAZON.FallbackIntent`) Alexa sends no text; look in the Alexa app's voice history at that time.

```sql
SELECT created_at, request_type, intent, heard, ended_because, reply FROM turns ORDER BY id DESC LIMIT 50;
```

## Time spent

A girl may say how long a chore took ("I unloaded the dishwasher in ten minutes"). It is stored in `entries.minutes`; she is never
asked for it, Alexa does not repeat it, and it does not change her points. It is there to see where the catalogue's points
need adjusting. For a chore done together, each girl's entry has the whole time but only her share of the points.

```sql
SELECT chore, level, kid, COUNT(*) AS times, AVG(minutes), AVG(points) FROM entries
WHERE status = 'ok' AND minutes IS NOT NULL GROUP BY chore, level, kid;
```

## Backup

`python -m app.backup /data/chores.db /data/backup` writes `chores-<date>.db` with `VACUUM INTO` and keeps the
last 14. Run it nightly at 03:00 (a CronJob on the same hostPath), before the house backup copies that folder.
The CronJob is in the `k3s-manifests` app (`apps/chore-tracker`, branch `chore-tracker`).

## Development

```
uv run pytest
uv run ruff check
uv run mypy
GROQ_API_KEY=... uv run pytest -m eval   # 49 reports against real Groq; costs API calls
./build_image.sh
```
