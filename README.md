# Valued Agent Reseller

An independent weekly list of five AI products worth a look, picked by a person from a
longer list that nobody can pay onto. A scraper finds what is new in AI software, checks
every product against twelve public-evidence questions, and publishes the list once a week.
The front page and the weekly email are the same five.

This is the smallest test of the idea (Dec 2026): does a curated weekly five from a neutral
list earn signups and attention? The reseller layer built for the larger idea (buy buttons,
quotes, partners, agreements, provider pages, claims, help requests, stories) is still in
the code behind `FEATURES.var` in `site/index.html`, off. Its routes redirect home.

## What's on it
- **This week** (`/`). The latest issue from `data/issues.json`: title, intro, five picks
  with one line each on why, and a signup box. Past issues at `#issue-<date>`.
- **All products** (`#list`). Every product that passed the gate this week, ordered by
  checks passed, with the archive of past weeks.
- **By job** (`#jobs`). The job box over a fixed map of jobs grouped by function
  (`data/jobs.json`). Each product is tagged with the jobs its own description names
  (`jobmap.py`). Pressing "Find an agent" records the job, anonymously, as a demand signal.
- **Product pages** (`#agent-<id>`). Twelve yes/no checks with a public quote for every
  Yes, rank history, sources, user reviews, how to get it.
- **How it works** (`#method`). Rules, checks, how the five are picked, the public reject
  log and the corrections log.
- **Crawlable copies.** `render.py` writes plain HTML for every product (`/p/<id>`) and
  issue (`/issue/<date>`), a sitemap, robots.txt, and the latest issue into the home page's
  static block, so search engines see content without running the script.

## The weekly five
Edit `data/issues.json`: add an issue with `date`, `number`, `title`, `intro` and five
`picks`, each an `agent` id from `site/agents.json` and a `note`. Then:
```
python render.py
git add data site && git commit -m "Issue N" && git push
```
Pushing deploys. The daily Action runs `render.py` too, so the pages stay in step with the
list. Signups land in Redis (`subscribe:emails`) and are listed, copyable and downloadable
on `/admin`. Sending the email is done outside this repo; no sender is wired up.

## How the list is built
1. **Sources.** GitHub (agent topics plus job-themed searches), Hacker News, Reddit (including
   business subreddits), trade-press RSS (TechCrunch, VentureBeat, MarTech and the Industry
   Dive titles; an article counts only when it links to a vendor it names), Product Hunt
   (needs `PRODUCT_HUNT_TOKEN`), three public app directories read under their AI categories
   (Zapier's AI subcategories, Google Workspace Marketplace's business and productivity
   categories via its sitemap, and the Shopify App Store's category pages; each listing
   gives the maker's own site, which is what gets checked, and the usage number the
   directory publishes, shown as "Listed in app directories" and never scored), and
   `data/listings.json` (products listed by hand: the seed of resellable AI products such
   as HubSpot Breeze, Agentforce and Fin, plus approved claims), over the last 14 days.
   Every directory's robots.txt is honoured: Google's forbids its search path, so category
   pages are read; Shopify's forbids search, so category pages are read. HubSpot, Slack,
   Chrome Web Store and AppSource render only with scripts and are not read; Atlassian lists
   Jira and Confluence add-ons, not standalone products, and is left out.
2. **Gate.** Fixed rules, no model anywhere: a product calls itself an agent, assistant, AI or
   automation and names a job it does for someone (`JOB_RX`); developer tooling (`DEV_RX`), lists, frameworks, courses and infrastructure
   (`NOT_AGENT_RX`) are dropped; anything built to deceive or evade is blocked
   (`NEFARIOUS_RX`); articles count only as mentions. `tests/test_gate.py` runs 51 fixed
   cases before every scrape and stops the job if one flips. Every rejection goes to
   `data/rejects.json` with its reason and is published.
3. **Evidence.** README, SECURITY.md and the agent's own site pages, respecting robots.txt.
   Only agent and company data is stored, never people's names or handles.
4. **Checks and order.** Twelve yes/no checks; score, then mentions, then stars gained, then
   name. The same data always gives the same order.
5. **Weekly publish.** The scraper runs daily and writes a preview to `site/next/`; `/admin`
   shows what Monday would add or drop. Monday's run (or a manual run with "publish"
   ticked) copies the data into `site/`. `data/blocklist.json` pulls a listing with a
   published reason.

## Run it
```
pip install requests
export GITHUB_TOKEN=ghp_...        # free personal token; raises rate limits
python tests/test_gate.py
python scraper.py --min-sources 1  # writes data/agents.json, run.json, rejects.json, snapshots
python tag_jobs.py                 # re-tag a published list after editing data/jobs.json
```

## Storage, analytics and admin
Signups, reviews, stories, job-box answers, help requests, claims, reports and corrections
live in an Upstash Redis store attached to the Vercel project, behind the functions in
`api/`. `/admin` (admin key = `ADMIN_KEY` on Vercel) lists subscribers, approves stories,
posts replies, publishes corrections and shows every submission. See `SETUP.md`.

Google Analytics loads only when `data/site.json` has a `ga_id`. Nothing else runs on
visitors. No visitor-identification script is installed.

## Rules the code enforces
- No rank, placement or listing preference for anyone. The weekly five are a person's
  picks with a written reason, never a sale.
- Listing never depends on an agreement. With the reseller layer on, a buy button appears
  only where one exists, with the rate on it and the maker's direct link beside it.
- The weekly email goes only to people who signed up for it. Other emails on `/admin`
  (job-box, help, claims) may not be mailed the five.
- Help requests reach only the providers the person ticked.
- The job box keeps an email only when the person asks to be told when an agent exists.
- Stories and reviews never change a score and are labelled by who wrote them.
- Scraped text is escaped on the page; no model reads it; the scraper runs in GitHub
  Actions with a read-only GitHub token and no access to anything else.
