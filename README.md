# Freebie Scout — Ugly Sweater Edition 🎄

A personal agent that lives on a [Fly.io Sprite](https://fly.io/hackmas/) and
hunts free stuff that is **actually claimable**.

Most "free tier" lists are traps: card required, KYC required, payout
impossible from where you live, or the offer expired last year. Freebie Scout
runs every candidate through four gates before reporting it:

1. **Card gate** — does it demand a credit card?
2. **KYC gate** — does it demand identity verification?
3. **Payout gate** — can a person actually collect / use the value?
4. **Expiry gate** — is it still alive, or already rotting?

## How it works

- Runs as the `http` service on a Sprite (`freebie-scout`), stdlib-only
  Python, no dependencies.
- Calls the GitHub API through a **Sprites connector**: the GitHub token is
  held by the organization and attached by the gateway. **No token ever
  enters the Sprite** — `GET /api/scout` reports `token_on_sprite: false`
  and who the connector authenticated as.
- Searches GitHub for fresh free-tier / free-API / free-credits projects,
  scores them against the four gates, and serves a gloriously tacky
  ugly-sweater dashboard plus a JSON API for other agents.

## Run it

```bash
fly sprites create freebie-scout --label hackmas:2026 --service http:8080
# add the GitHub connector in the dashboard and grant it to freebie-scout
fly sprites exec -s freebie-scout -- python3 app.py   # or register a service
```

Endpoints: `/` dashboard · `/api/scout` JSON · `/healthz`

Built during Fly.io Hack-mas 2026 (Dec 26 – Jan 1) on the $1 no-card
welcome credit.
