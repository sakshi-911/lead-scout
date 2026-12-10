# LeadScout

Describe what you want to find ("find me all pharmacies and grocery stores in Patna"). LeadScout writes a capped list
of search queries for you to review. A Selenium browser then runs each query on the sites you pick and saves the
results: one CSV per query, plus a merged, deduplicated `all_leads.csv`.

I built it to find retail shops for [StoreMitr](https://storemitr.com)'s sales outreach. On my machine it ran
532 searches across 34 cities, read 18,229 listings and kept **9,124 unique leads**.

**Live demo: [lead-scout-ig2v.onrender.com](https://lead-scout-ig2v.onrender.com)** (free server: the first visit after
15 idle minutes takes about a minute to wake up). It searches a fake shop directory that is built into the app, never real
websites, so the public link can't be used to scrape anyone. Try a request with the word `captcha` in it to watch the
block guard switch a site off.

## How it works

```
Dashboard (browser)  ->  Server (FastAPI)  ->  Worker process (Selenium)  ->  SQLite + CSV files
 request, review,         queries; run          one task = one query on        runs/<date>_<name>_<id>/
 approve, pause           control, queue        one site; paced, guarded       01_<query>.csv ... all_leads.csv
```

- **Task:** one query on one site. 20 queries on 3 sites is 60 tasks.
- **Crash or pause:** tasks are stored in SQLite, so Resume carries on where the run stopped. The worker runs as its
  own process, so a browser crash never takes the dashboard down.
- **Pacing:** each run waits a random gap between pages, has a daily page cap, and backs off after errors. This is
  rate limiting, not disguise.
- **Block page** ("verify you are human"): that site is switched off for the rest of the run, and the other sites
  carry on. The tool never solves or works around the check.
- **Dedupe:** if two queries or two sites find the same shop (matched by website domain, then phone number, then name and city),
  it counts as one lead in `all_leads.csv`. Each query's own CSV still lists everything that query found. Leads with
  no phone, website or email are dropped.
- **Queue and city map:** you can queue many runs, for example one per city from the built-in list of Indian cities
  with 100,000+ people. They run one after another.

## Deploy your own demo

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/walkingshadow911/lead-scout)

Render's free plan (0.1 CPU, 512 MB) is enough. Reading each page's listing cards in one WebDriver call, instead of
one call per field, brought a query on that CPU from about 20 s down to 3 s. Free services sleep after 15 minutes
idle, and the first visit after that takes about a minute.

## Run the demo with Docker

```bash
docker build -t lead-scout . && docker run -p 7860:7860 lead-scout
# open http://localhost:7860
```

The image includes headless Chromium and uses [`config.demo.yaml`](config.demo.yaml). It only searches the
built-in fake site and writes queries from a template instead of calling Claude. It allows at most 6 queries per run
and keeps only the newest 30 runs.

## Run it locally

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml

python -m leadscout.devtools.mock_site      # terminal 1: the fake shop site
python -m leadscout.server                  # terminal 2: then open http://127.0.0.1:5600
python -m unittest discover tests           # 30 tests (the end-to-end one needs Chrome)
```

Locally, queries come from the `claude` command, so you need to have run `claude login` first. The local dashboard
only answers to `localhost`, and every write needs a custom header, so other websites can't drive it.

## Adding a real site

Each site is a block under `sources:` in `config.yaml`: a URL template plus CSS selectors. Sites that need more get
their own Python file in `leadscout/sources/`. Set `verified: true` only after you have watched the site return
correct rows live. Unverified sites show a warning in the dashboard. Check the site's terms and robots.txt first.

## Not done yet

- The selector source reads listing cards only. It doesn't open each business's own page.
- `enrich.py` (finding an email on a business's own website) isn't wired into the dashboard.

Phone numbers and owner names of sole traders are personal data under India's DPDP Act, so keep only what you need.
