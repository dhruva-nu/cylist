# Cylist voice brain

Voice control for Cylist (goal CYLIST-G14). The plan is in the prod board's docs: Product / Goals / "Voice control plan".

- **Voqalize** handles the mic, speech-to-text, turn-taking and the spoken voice.
- **This brain** turns each finished sentence into a command.
- **The page** carries the command out as the person signed in.

The brain holds no Cylist credential and changes nothing in Cylist.

```
user speaks → Voqalize → brain (this) → action → page navigates / opens a card
                                      ← page_changed / command_failed ←
```

| File | What it is |
|---|---|
| `cylist_voice/core.py` | What voice can do, in Cylist terms. No Voqalize import. |
| `cylist_voice/commands.json` | The pages voice can open. The frontend test checks each one is a real route. There is no vault entry. |
| `cylist_voice/voqalize_adapter.py` | The only Voqalize import: actions, app events, the brain, `serve`. |
| `../backend/app/routers/voice.py` | `POST /api/v1/voice/session`: starts a session with the `sk_` key. |
| `../frontend/src/components/voice/` | The mic button, `useVoice.ts` (the only Voqalize import in the page) and the command checks. |

## Run it locally

```sh
cd voice
uv sync
cp .env.example .env   # then fill it in, see below
uv run cylist-voice
```

The brain dials out to Voqalize's Cortex relay, so no tunnel or open port is needed. It reads `voice/.env`:

| Variable | |
|---|---|
| `VOQALIZE_AGENT_SECRET` | The agent's `sk_` key, from `create_agent_credentials`. |
| `VOQALIZE_CORTEX_URL` | Exactly as that call returned it. |
| `VOICE_LLM_PROVIDER` | `openai` or `gemini`. |
| `VOICE_LLM_MODEL` | Required for openai. For gemini, defaults to the SDK's. |
| `VOICE_LLM_REASONING` | openai only. Empty means the model's default. |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` | Set the one for your provider. |

The backend needs `CYLIST_VOQALIZE_API_KEY` (the same `sk_`) and `CYLIST_VOQALIZE_AGENT_ID`. Without them the mic is hidden, and the route answers 404.

## Test

```sh
uv run pytest          # the desk, plus the brain over Voqalize's real wire with a scripted model
uv run ruff check . && uv run mypy cylist_voice tests
```

## Rules it keeps

- Navigation only, for now: pages, cards, goals, board search, "where am I". Changing cards is waves 2–3 (CYLIST-212, CYLIST-213).
- No vault, anywhere. Neither the brain nor the page will open it.
- Identity and projects come from the backend's `init`, never from the conversation.
- Recording is off on every session.
- Every tool answer starts `Done:` or `NOT DONE:`. When the model acts without speaking, the brain says the line itself.
