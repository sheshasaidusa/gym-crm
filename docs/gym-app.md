# The gym app

Members use the gym app (the `gym-app` repo); the CRM is for staff. The app keeps its own accounts and data in Supabase, and the CRM decides who may use it.

**A code is the only way in.** Staff make one per member on the **App access** page. It works once, for 7 days, and ties that member to the app account that used it. Turning a member off, or the app account being deleted, breaks that tie and they need a new code.

**The app stays open until 7 days after the member's last membership ends**, then locks until they renew. Members who have never had a membership can't be given a code.

## Connecting a gym

1. Set two values on the API:
   - `APP_SUPABASE_URL`: the app's Supabase project, e.g. `https://your-project.supabase.co`. The project must use [asymmetric JWT signing keys](https://supabase.com/docs/guides/auth/signing-keys); tokens signed with the older shared secret are refused.
   - `APP_SERVER_KEY`: a random secret of 32 or more characters, also given to the app's server functions. It must never be in the app itself.
2. Tell the CRM which app the gym has:

   ```bash
   python scripts/connect_app.py                             # list gyms
   python scripts/connect_app.py <crm gym id> <app gym id>   # app gym id = gymId in the app's brand file
   ```

App access stays hidden, and its API answers 404, until step 2 is done. Do it only once the gym's released app accepts codes.

## What the app calls

| Call | Who | What it does |
|---|---|---|
| `POST /api/app-server/link` | The app's server functions, with `X-App-Server-Key` | Uses a code. Safe to repeat with the same account. Returns `open_until`, the last day the app stays open. |
| `POST /api/app-server/unlink` | The app's server functions | Forgets a deleted app account at every gym. |
| `GET /api/m/me`, `/attendance`, `/checkups` | The app, with the member's Supabase token as a bearer token and `X-App-Gym: <app gym id>` | The member's own data. `401`: sign in again. `403`: needs a code or, except on `/me`, the membership ended. `503`: try later. |
