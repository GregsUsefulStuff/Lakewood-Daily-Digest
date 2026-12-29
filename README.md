# Lakewood Daily

A daily check-in page: weather, sunrise/sunset, moon, a rule-of-thumb fishing score,
nearby public-access lakes, Minnesota pro + Gopher scores and schedules, a seasonal watch list, and
every species logged nearby recently (the old Wing Watch idea, now as a plain list).
No API keys needed except the optional eBird one. A GitHub Action refreshes it every 3 hours.

## Setting it up (the eBird key is optional, see below)

A. **Create the repo.** github.com, click the **+** at top right, **New repository**. Name it (for example `lakewood-daily`), set it to **Public**, tick **Add a README**, click **Create repository**.

B. **Upload the files.** On the repo's main page click **Add file**, then **Upload files**. Unzip this package on your computer first, then drag the *contents* in (config.json, scripts, docs, state, README). Click **Commit changes**.
   - GitHub often skips hidden folders. If `.github` didn't upload, do step C.

C. **Only if `.github` is missing.** **Add file**, **Create new file**. In the name box type `.github/workflows/update.yml` (typing the slashes makes the folders). Paste in the contents of `SETUP-workflow-update.yml` from this package. Click **Commit changes**.

D. **Let the workflow save its results.** Repo **Settings** (top tab), **Actions** in the left list, **General**, scroll to **Workflow permissions**, choose **Read and write permissions**, click **Save**.

E. **Turn on the website.** **Settings**, **Pages** in the left list. Under **Build and deployment**, Source: **Deploy from a branch**. Branch: **main**, folder: **/docs**. Click **Save**.

F. **Run it the first time.** Top tab **Actions**. In the left list click **Update daily page**. Click the **Run workflow** button on the right, then the green **Run workflow**. Wait for a green check (about a minute). Reload the Pages site (the address is at the top of Settings, Pages).

If the run fails, click the failed run, then the red step, and send me the text.

## Optional: add eBird for birds
Without this the birds list comes from iNaturalist only. Everything else works.

G. Get a free key: sign in at ebird.org, then go to ebird.org/api/keygen, accept the terms, and copy the key.

H. In your repo: **Settings**, **Secrets and variables** (left list), **Actions**, **New repository secret**. Name: `EBIRD_API_KEY`. Secret: paste the key, with no extra spaces or Enter after it. Click **Add secret**.

I. **Actions**, **Update daily page**, **Run workflow** again.

## Song of the day
Each day the page picks a song from the list near the bottom of `docs/index.html` (look for `SONGS`), then searches the Internet Archive's Live Music Archive from your browser for a Tedeschi Trucks Band or Derek Trucks Band recording of it. A skip button tries the next recording. If nothing is found it shows a YouTube search link. No key needed. To add a song, add a line like `['Song title','Who it's by','One-line mood']`.

## Hunting seasons: update once a year
The "Hunting seasons" card works out what is open and what's coming from the season table under `hunting` in `config.json`. Those dates are for the 2026-27 season. After the last one ends (June 2027) the card shows a red "out of date" notice. Each summer the DNR posts new dates at dnr.wisconsin.gov/topic/hunt/dates. Send me the new list and I'll update the table.

## Changing things
- Place, teams, lakes, the monthly "look for this" list and links: edit `config.json` (the pencil icon on GitHub).
- Page look: `docs/index.html`. The greeting name is `greeting_name` under `place` in `config.json`.
- Data logic: `scripts/fetch.py`.

## Honest notes
- The fishing score is a tally of weather (wind, light, temperature trend, pressure), not a catch forecast. The moon rating is Almanac folklore.
- Water temperature is guessed from air temperature, never measured.
- Ice thickness is never estimated. Check it yourself.
- Lake fish data is copied from Wisconsin DNR survey reports of other lakes and can be years old. Binder Lake has no public data and is not scored.
- Weather: Open-Meteo.com (CC BY 4.0, non-commercial). Scores: ESPN's unofficial public JSON, which can change without notice. A sports card that can't load shows "Could not load" and the rest of the page keeps working.
