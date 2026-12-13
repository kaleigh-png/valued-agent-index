#!/usr/bin/env python3
"""
Agent Index scraper  (rubric v1.0)

Finds trending AI agents, collects public evidence about each one, and scores
them with 12 yes/no checks. Every rule is deterministic: the same pages always
give the same score. A check is Yes only when a quote on a public page proves
it; no evidence means No.

Usage:
    pip install requests
    export GITHUB_TOKEN=...            # optional, raises GitHub rate limits
    python scraper.py                  # writes data/agents.json + data/run.json
    python scraper.py --min-sources 2  # the production trending gate

Run it once a day (cron, GitHub Actions, etc.). Each run saves a snapshot in
data/snapshots/, so star momentum becomes exact after 7 days of history.
"""
import argparse, datetime as dt, hashlib, html as htmllib, json, os, re, sys, time
from pathlib import Path
from urllib.parse import urlparse

from jobmap import jobs_for

import requests

RUBRIC_VERSION = "1.1"  # 1.1: block-bounded quotes, evidence states, observation dates. Same 12 questions.
UA = "AgentIndexBot/1.0 (+public evidence only; respects robots.txt)"
TIMEOUT = 15
OUT = Path(__file__).parent / "data"

NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()

session = requests.Session()
session.headers["User-Agent"] = UA
GH_HEADERS = {"Accept": "application/vnd.github+json"}
if os.getenv("GITHUB_TOKEN"):
    GH_HEADERS["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"

source_status = {}  # source -> "ok" | "unreachable: ..."


def get(url, **kw):
    try:
        r = session.get(url, timeout=TIMEOUT, **kw)
        return r if r.status_code == 200 else None
    except requests.RequestException:
        return None


def days_ago(iso):
    if not iso:
        return None
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (NOW - t).total_seconds() / 86400


# ---------------------------------------------------------------- sources
GITHUB_QUERIES = [  # (query, minimum stars). Business jobs are rarer on GitHub, so their bar is lower.
    ("topic:ai-agents", 200), ("topic:ai-agent", 200), ("topic:agentic-ai", 200),
    ("topic:autonomous-agents", 200), ("agent in:name,description topic:llm", 200),
] + [(f'"{job}" agent in:name,description,readme', 40) for job in [
    "proposal", "rfp", "grant", "compliance", "audit", "contract", "legal", "recruiting", "resume screening",
    "hiring", "invoice", "bookkeeping", "accounting", "customer support", "help desk", "sales", "outreach",
    "lead generation", "crm", "marketing", "procurement", "inventory", "scheduling", "email", "insurance",
    "real estate", "patient", "executive assistant", "virtual assistant", "data entry",
]]


def src_github(window_days):
    """Agent repos active in the window, ranked by stars gained per day."""
    since = (NOW - dt.timedelta(days=window_days)).date().isoformat()
    created = (NOW - dt.timedelta(days=365)).date().isoformat()
    found = {}
    for q, min_stars in GITHUB_QUERIES:
        url = ("https://api.github.com/search/repositories?q="
               f"{q} pushed:>={since} created:>={created} stars:>={min_stars}"
               "&sort=stars&order=desc&per_page=50")
        r = get(url, headers=GH_HEADERS)
        if r is None:
            source_status["github"] = "unreachable or rate-limited"
            continue
        for it in r.json().get("items", []):
            found[it["full_name"].lower()] = it
        time.sleep(2.2)  # search API: 30 requests / minute
    if found:
        source_status["github"] = "ok"
    mentions = []
    for full, it in found.items():
        mentions.append({
            "source": "github", "key": f"gh:{full}", "date": it["pushed_at"],
            "title": it["full_name"], "url": it["html_url"], "repo": it,
        })
    return mentions


def src_hackernews(window_days):
    ts = int((NOW - dt.timedelta(days=window_days)).timestamp())
    out = []
    for q in ["AI agent", "agents", "agentic", "AI assistant", "automate", "Show HN agent",
              "AI for sales", "AI customer support", "AI recruiting", "AI accounting", "AI legal",
              "AI marketing", "AI procurement", "launches AI"]:
        r = get("https://hn.algolia.com/api/v1/search_by_date",
                params={"query": q, "tags": "(story,show_hn)",
                        "numericFilters": f"created_at_i>{ts},points>20",
                        "hitsPerPage": 100})
        if r is None:
            source_status["hackernews"] = "unreachable"
            return out
        for h in r.json().get("hits", []):
            if h.get("url"):
                out.append({"source": "hackernews", "url": h["url"],
                            "date": h["created_at"], "title": h["title"],
                            "points": h.get("points", 0)})
    source_status["hackernews"] = "ok"
    return out


def src_reddit(window_days):
    out = []
    for sub in ["AI_Agents", "artificial", "smallbusiness", "sales", "recruiting", "legaltech", "Entrepreneur", "Accounting",
                "msp", "hubspot", "CRM", "marketing", "humanresources", "SaaS", "CustomerSuccess", "procurement"]:
        r = get(f"https://www.reddit.com/r/{sub}/top.json",
                params={"t": "week" if window_days <= 7 else "month", "limit": 100})
        if r is None:
            source_status["reddit"] = "unreachable"
            return out
        for c in r.json()["data"]["children"]:
            d = c["data"]
            url = d.get("url_overridden_by_dest") or ""
            if url and "reddit.com" not in url:
                created = dt.datetime.fromtimestamp(d["created_utc"], dt.timezone.utc)
                if days_ago(created.isoformat()) <= window_days:
                    out.append({"source": "reddit", "url": url,
                                "date": created.isoformat(), "title": d["title"],
                                "points": d.get("score", 0)})
    source_status["reddit"] = "ok"
    return out


NEWS_FEEDS = [  # public RSS from trade press; an article counts only once it resolves to a vendor site
    "https://techcrunch.com/category/artificial-intelligence/feed/",
    "https://venturebeat.com/category/ai/feed/",
    "https://martech.org/feed/",
    "https://www.hrdive.com/feeds/news/",
    "https://www.customerexperiencedive.com/feeds/news/",
    "https://www.legaldive.com/feeds/news/",
    "https://www.cfodive.com/feeds/news/",
    "https://www.supplychaindive.com/feeds/news/",
]
NOISE_HOSTS = {"google.com", "apple.com", "facebook.com", "instagram.com", "wikipedia.org", "reddit.com",
               "t.co", "bit.ly", "wp.com", "wordpress.com", "cloudflare.com", "amazon.com", "amzn.to",
               "threads.net", "tiktok.com", "bsky.app", "mastodon.social", "flipboard.com", "pinterest.com",
               "sec.gov", "prnewswire.com", "businesswire.com", "globenewswire.com", "crunchbase.com",
               "techcrunch.com", "venturebeat.com", "martech.org", "industrydive.com", "hrdive.com",
               "customerexperiencedive.com", "legaldive.com", "cfodive.com", "supplychaindive.com",
               "nytimes.com", "wsj.com", "bloomberg.com", "reuters.com", "forbes.com", "theinformation.com",
               "axios.com", "cnbc.com", "theverge.com", "wired.com", "ft.com"}


def vendor_in_article(url, title=""):
    """The outside site an article links to at least twice and names in its title, or None."""
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if not robots_allows(base, p.path):
        return None
    r = get(url)
    if r is None:
        return None
    own = ".".join(p.netloc.lower().removeprefix("www.").split(".")[-2:])
    counts = {}
    for href in re.findall(r'href=["\'](https?://[^"\'#?]+)', r.text, re.I):
        h = urlparse(href).netloc.lower().removeprefix("www.")
        root2 = ".".join(h.split(".")[-2:])
        if not h or root2 == own or root2 in NOISE_HOSTS or root2 in SKIP_DOMAINS or h.endswith(".gov"):
            continue
        counts[root2] = counts.get(root2, 0) + 1
    words = set(re.findall(r"[a-z0-9]+", (title or "").lower()))
    named = [(n, h) for h, n in counts.items() if n >= 2 and h.split(".")[0] in words and len(h.split(".")[0]) > 2]
    if not named:
        return None
    n, host = max(named)
    return f"https://{host}"


def src_news(window_days, cap=40):
    """Trade-press articles whose title names an AI product doing a job. Each is
    resolved to the vendor site it links to; the article itself is never a candidate."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    items = []
    for feed in NEWS_FEEDS:
        r = get(feed)
        if r is None:
            continue
        try:
            root_el = ET.fromstring(r.content)
        except ET.ParseError:
            continue
        for it in root_el.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            pub = it.findtext("pubDate") or ""
            try:
                date = parsedate_to_datetime(pub).astimezone(dt.timezone.utc).isoformat()
            except Exception:
                date = NOW.isoformat()
            if not link or days_ago(date) > window_days:
                continue
            if AGENT_RX.search(title) and not NOT_AGENT_RX.search(title) and not DEV_RX.search(title):
                items.append({"title": title, "link": link, "date": date})
    if not items:
        source_status["news"] = "unreachable or nothing matched"
        return []
    out, seen = [], set()
    for it in items[:cap]:
        vendor = vendor_in_article(it["link"], it["title"])
        if not vendor or vendor in seen:
            continue
        seen.add(vendor)
        out.append({"source": "news", "url": vendor, "date": it["date"], "title": it["title"], "points": 0})
        time.sleep(0.5)
    source_status["news"] = "ok"
    return out


def src_producthunt(window_days):
    """Launches on Product Hunt. Needs PRODUCT_HUNT_TOKEN (a free developer token);
    without it the source is reported as 'no token' and skipped."""
    token = os.getenv("PRODUCT_HUNT_TOKEN")
    if not token:
        source_status["producthunt"] = "no token"
        return []
    since = (NOW - dt.timedelta(days=window_days)).isoformat()
    q = """query($after: DateTime!) { posts(postedAfter: $after, order: VOTES, first: 50) {
             edges { node { name tagline website url votesCount createdAt topics { edges { node { slug } } } } } } }"""
    try:
        r = session.post("https://api.producthunt.com/v2/api/graphql", timeout=TIMEOUT,
                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                         json={"query": q, "variables": {"after": since}})
        data = r.json()["data"]["posts"]["edges"] if r.status_code == 200 else []
    except Exception:
        source_status["producthunt"] = "unreachable"
        return []
    out = []
    for e in data:
        n = e["node"]
        if n.get("website"):
            out.append({"source": "producthunt", "url": n["website"], "date": n["createdAt"],
                        "title": f"{n['name']}: {n['tagline']}", "points": n.get("votesCount", 0)})
    source_status["producthunt"] = "ok"
    return out


def src_listings():
    """Claimed listings: makers and providers who submitted through the site and were
    approved by hand. data/listings.json: [{"url": ..., "title": ..., "repo": "owner/name" (optional)}]."""
    f = OUT / "listings.json"
    if not f.exists():
        source_status["listings"] = "none"
        return []
    out = []
    for it in json.loads(f.read_text()):
        m = {"source": "listed", "url": it["url"], "date": it.get("date", TODAY), "title": it.get("title", it["url"])}
        if ":" in m["title"]:
            m["name"], m["description"] = [x.strip() for x in m["title"].split(":", 1)]
        if it.get("repo"):
            r = get(f"https://api.github.com/repos/{it['repo']}", headers=GH_HEADERS)
            if r is not None:
                m["repo"], m["key"] = r.json(), f"gh:{it['repo'].lower()}"
        out.append(m)
    source_status["listings"] = "ok"
    return out


# ------------------------------------------------------- app marketplaces
# Public app directories where business software is listed under AI categories.
# A listing gives a name, a description, the maker's own website and, where the
# directory publishes one, a usage number (installs, users, reviews). The maker's
# site is what gets checked; the listing counts as a mention and is shown as
# "Listed on …" with the number. Only server-rendered pages are read, each
# directory's robots.txt is honoured, nothing is fetched behind a login, and the
# directories' own search endpoints are not used where robots.txt disallows them.
# Not read: HubSpot, Slack, Chrome Web Store, AppSource (script-only pages), and
# Atlassian (add-ons to Jira and Confluence, not standalone products).
ZAPIER_AI = ["ai-agents", "ai-assistants", "ai-chatbots", "ai-content-generation", "ai-document-extraction",
             "ai-meeting-assistants", "ai-sales-tools", "ai-web-scraping", "ai-mcp"]  # not ai-models (model vendors) or ai-safety
SHOPIFY_CATEGORIES = ["marketing-and-conversion", "store-management", "orders-and-shipping", "selling-products",
                      "finding-products", "store-design", "sales-channels"]
# Its search path is disallowed by robots.txt, so the category pages from its sitemap are read instead.
WORKSPACE_CATEGORIES = ["business-tools/accounting-and-finance", "business-tools/administration-and-management",
                        "business-tools/erp-and-logistics", "business-tools/hr-and-legal", "business-tools/marketing-and-analytics",
                        "business-tools/sales-and-crm", "productivity/office-applications", "productivity/task-management",
                        "productivity/creative-tools", "communication", "popular-apps", "top-rated"]
SLUG_AI = {"ai", "agent", "agents", "assistant", "copilot", "automation", "automate", "chatbot", "gpt", "notetaker"}
MARKETPLACE_HOSTS = {"zapier.com", "google.com", "shopify.com", "workspace.google.com", "apps.shopify.com"}
DROP_PATH = re.compile(r"/(sign[-_]?up|signup|register|login|signin|log-in|auth|app|dashboard|users?/sign_up)(/|$)", re.I)


def vendor_home(url):
    """The maker's site from a marketplace's outbound link: no tracking query, no sign-up path."""
    if not url or not url.startswith("http"):
        return None
    p = urlparse(url)
    path = "" if DROP_PATH.search(p.path or "") or len([x for x in p.path.split("/") if x]) > 2 else p.path.rstrip("/")
    return f"{p.scheme}://{p.netloc}{path}"


def parse_count(text):
    """'203K+' -> 203000, '18,000' -> 18000, '1.2M' -> 1200000. None if it is not a number."""
    m = re.match(r"\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([KkMm])?\+?\s*$", text or "")
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(n * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1))


def listing(source, label, listing_url, vendor_url, name, desc, usage=None):
    home = vendor_home(vendor_url)
    if not home or not name:
        return None
    name, desc = name.strip()[:80], re.sub(r"\s+", " ", desc or "").strip()[:240]
    return {"source": source, "marketplace": label, "listing_url": listing_url, "url": home, "date": TODAY,
            "title": f"{name}: {desc}" if desc else name, "name": name, "description": desc, "usage": usage}


def src_zapier():
    """Zapier's AI subcategories. The page carries its app list as JSON, with each app's own website."""
    out, seen = [], set()
    base = "https://zapier.com"
    for sub in ZAPIER_AI:
        path = f"/apps/categories/{sub}"
        if not robots_allows(base, path):
            continue
        r = get(base + path)
        if r is None:
            source_status["zapier"] = "unreachable"
            return out
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', r.text, re.S)
        if not m:
            continue
        try:
            apps = json.loads(m.group(1))["props"]["pageProps"].get("apps") or []
        except (ValueError, KeyError):
            continue
        for a in apps:
            if a.get("slug") in seen:
                continue
            seen.add(a.get("slug"))
            x = listing("zapier", "Zapier", f"{base}/apps/{a.get('slug')}/integrations", a.get("externalUrl"),
                        a.get("name"), a.get("description"))
            if x:
                out.append(x)
    source_status["zapier"] = "ok"
    return out


def src_google_workspace(cap=80):
    """Google Workspace Marketplace category pages, then each AI-named app's page for its
    description, developer site and install count ("203K+ users have installed this app")."""
    out, seen = [], set()
    base = "https://workspace.google.com"
    paths = []
    for cat in WORKSPACE_CATEGORIES:
        path = f"/marketplace/category/{cat}"
        if not robots_allows(base, path):
            continue
        r = get(base + path)
        if r is None:
            source_status["google-workspace"] = "unreachable"
            return out
        for pth in re.findall(r"/marketplace/app/[a-z0-9_]+/[0-9]+", r.text):
            slug = pth.split("/")[3]
            if pth not in seen and SLUG_AI & set(slug.split("_")):
                seen.add(pth); paths.append(pth)
    for pth in paths[:cap]:
        if not robots_allows(base, pth):
            continue
        r = get(base + pth)
        if r is None:
            continue
        h = r.text
        t = re.search(r"<title>([^<]*?)(?: - Google Workspace Marketplace)?</title>", h)
        d = re.search(r'<meta name="description" content="([^"]*)"', h)
        site = re.search(r'<a [^>]*href="(https?://(?!(?:[a-z]+\.)*google\.com|(?:[a-z]+\.)*gstatic\.com)[^"]+)"', h)
        usage = None
        u = re.search(r'aria-label="([0-9][0-9,.]*[KkMm]?\+?) users have installed this app', h)
        if u:
            exact = re.search(r'"' + re.escape(u.group(1)) + r'",(\d+)\]', h)
            n = int(exact.group(1)) if exact else parse_count(u.group(1))
            usage = {"metric": "users", "n": n, "text": f"{u.group(1)} users"}
        x = listing("google-workspace", "Google Workspace Marketplace", base + pth, site and htmllib.unescape(site.group(1)),
                    t and htmllib.unescape(t.group(1)), d and htmllib.unescape(d.group(1)), usage)
        if x:
            out.append(x)
    source_status["google-workspace"] = "ok"
    return out


def src_shopify(cap=60):
    """Shopify App Store category pages (server-rendered, allowed by robots.txt; its search is not).
    Only apps whose name reads as AI are opened; the app page gives the maker's site and review count."""
    out, cards, seen = [], [], set()
    base = "https://apps.shopify.com"
    for cat in SHOPIFY_CATEGORIES:
        for path in (f"/categories/{cat}/all", f"/categories/{cat}"):
            if not robots_allows(base, path):
                continue
            r = get(base + path)
            if r is None:
                continue
            for handle, name in re.findall(r'data-app-card-handle-value="([^"]+)"[^>]*data-app-card-name-value="([^"]+)"', r.text):
                name = htmllib.unescape(name)
                if handle not in seen and AGENT_RX.search(name):
                    seen.add(handle); cards.append((handle, name))
            break
        else:
            continue
    if not cards and not seen:
        source_status["shopify"] = "unreachable"
        return out
    for handle, name in cards[:cap]:
        path = f"/{handle}"
        if not robots_allows(base, path):
            continue
        r = get(base + path)
        if r is None:
            continue
        h = r.text
        d = re.search(r'<meta name="description" content="([^"]*)"', h)
        site = re.search(r'<a [^>]*href="(https?://(?!(?:[a-z]+\.)*shopify\.com)[^"]*utm_source=app_listing[^"]*)"', h) \
            or re.search(r'<a class="link-inline" href="(https?://(?!(?:[a-z]+\.)*shopify\.com)[^"]+)"', h)
        usage = None
        rv = re.search(r"([0-9][0-9,]*) total reviews", h)
        if rv:
            rating = re.search(r"([0-9.]+) out of 5 stars", h)
            usage = {"metric": "reviews", "n": int(rv.group(1).replace(",", "")),
                     "text": f"{rv.group(1)} reviews" + (f", {rating.group(1)} of 5" if rating else "")}
        x = listing("shopify", "Shopify App Store", base + path, site and htmllib.unescape(site.group(1)),
                    name, d and htmllib.unescape(d.group(1)), usage)
        if x:
            out.append(x)
    source_status["shopify"] = "ok"
    return out


def src_marketplaces():
    return src_zapier() + src_google_workspace() + src_shopify()


# ------------------------------------------------------- what counts
# An agent here is a worker: software that does a job on someone's behalf.
# Lists, frameworks, SDKs, courses, benchmarks and news articles are not.
AGENT_RX = re.compile(r"\b(agents?|agentic|assistant|copilot|autonomous|automates?|automation|ai|ai-(powered|native|driven)|notetaker|receptionist)\b", re.I)
NOT_AGENT_RX = re.compile(
    r"\b(awesome|curated|list of|collection|framework|sdk|library|toolkit|boilerplate|template|starter|"
    r"benchmark|leaderboard|dataset|eval(uation)?s?|paper|survey|course|tutorial|cheat ?sheet|guidance|guidelines|"
    r"skills?|prompts?|plugins? for|examples?|cookbook|workshop|roadmap|interview|study notes|"
    r"blog|newsletter|magazine|news (site|outlet)|journalism|index(es)? (of|the)|directory|catalog|marketplace|bount(y|ies)|job board|"
    r"gateway|router|proxy|runtime|harness|headless browser|mcp server|search engine|protocol|"
    r"orchestrat\w+|observability|tracing|memory layer|infrastructure|execution rails|rails for agents|"
    r"platform for (humans and )?agents|agent platform|built for agents|agent[- ]ready|org-?os|world model|design system|deployment platform|"
    r"\berp (system|software|suite)\b|\bcad (software|program)\b|webui|web ui|desktop companion|companion (app|for)|toolbox|agent brain|"
    r"penetration test\w*|pentest\w*|red[- ]team\w*|offensive security|"
    r"(cli|server|tool|tools|memory|sandbox|workspace|dashboard|ui|interface|model router) for (every |your |any |all |ai |coding |llm )*agents?)\b", re.I)
# The list is for people choosing a worker for their job or their life, so an agent
# has to name the job it does. Developer tooling has its own audience and is left out.
JOB_RX = re.compile(
    r"\b(proposals?|rfps?|rfis?|bids?|grants?|capture management|compliance|audits?|auditor|soc ?2|iso ?27001|hipaa|gdpr|"
    r"contracts?|legal|paralegal|litigation|due diligence|kyc|aml|fraud|insurance claims?|claims processing|underwriting|insurance|"
    r"recruit\w*|hiring|candidates?|resume (screening|parsing|review)|screen(s|ing)? (resumes|candidates|applicants)|onboarding|\bhr\b|payroll|"
    r"invoices?|invoicing|bookkeep\w*|accounting|accounts? (payable|receivable)|expenses?|receipts?|reconcil\w+|tax(es)?|"
    r"customer (support|service|success)|help ?desk|support tickets?|churn|"
    r"sales|outreach|lead (gen|generation)|leads|prospect\w*|cold email|crm|sales pipeline|quotes?|"
    r"marketing|campaigns?|seo|social media|newsletters?|content calendar|"
    r"procurement|purchase orders?|vendors?|suppliers?|inventory|order (processing|management|fulfil\w+)|fulfil\w+|logistics|shipping|supply chain|"
    r"scheduling|appointments?|calendar|meetings?|meeting notes|inbox|follow-?ups?|(reads?|triages?|answers?|drafts?|sends?|manages?|handles?) (your |my )?emails?|"
    r"reporting|data entry|spreadsheets?|intake|back office|"
    r"patients?|clinical|medical|billing|collections|public records|foia|translation|transcription|note-?taking|"
    r"executive assistant|virtual assistant|personal (assistant|agent)|executive team|office|receptionist|concierge|bookings?|"
    r"tenants?|property management|real estate|students?|tutoring|grading|homework|classroom|"
    r"travel|trips?|flights?|hotels?|itinerar\w+|shopping|grocer\w+|meal (plan\w*|prep)|recipes?|cooking|"
    r"fitness|workouts?|training plan|health|habits?|wellness|budget\w*|personal finance|bills|subscriptions|"
    r"investing|portfolio|trading|stock (analysis|monitoring)|job (search|hunt|applications?)|cover letters?|reminders?|to-?do|errands|chores|"
    r"family|kids|parent\w*|journal\w*|day planning|"
    r"gets? things done|does things|do things|everyday tasks|daily tasks|tasks for you|automates? the mundane|"
    r"presentations?|slides|decks?|documents?|paperwork)\b", re.I)
DEV_RX = re.compile(
    r"\b(coding agents?|code (review|generation|editor|assistant|completion)|developers?|programm(ers?|ing)|\bide\b|"
    r"terminal|\bcli\b|command[- ]line|pull requests?|devops|kubernetes|docker|repos?(itory|itories)?|github|"
    r"sdk|api (client|wrapper)|claude code|codex|cursor|windsurf|cline|github copilot|coding copilot|copilot for (code|developers)|vibe[- ]cod\w+|software engineer\w*|"
    r"debug\w*|compilers?|unit tests?|refactor\w*|codebases?|llm (gateway|router|proxy)|inference|"
    r"self-?improv\w+ (workspace|agent)|agent (harness|workspace|runtime)|virtual machine|sandbox)\b", re.I)


def job_of(text):
    """The business job an agent names, or None."""
    m = JOB_RX.search(text or "")
    return m.group(0).lower() if m else None


# Agents built to deceive, evade or abuse are never listed, whatever their score.
NEFARIOUS_RX = re.compile(
    r"\b(stealth|undetectable|anti-?detect(ion)?|evade|evasion|bypass(es|ing)? (bot|captcha|detection|paywall|2fa|mfa|rate limit)|"
    r"captcha (solver|solving|bypass)|passes? (every|all) bot detection|jailbreaks?|malware|ransomware|keylogger|"
    r"credential (stealer|harvest\w*|dump\w*)|phishing|spam(ming|mer)?|fake (reviews?|followers|engagement|accounts?)|"
    r"account (farming|creation bot)|sockpuppets?|botnet|ddos|exploit kit|carding|scalper|sniper bot|"
    r"mass (dm|messag\w+)|auto-?(like|follow|comment)r?s?|cheat(s|ing)?|aimbot|crack(ed|ing)?)\b", re.I)
DEFENSIVE = re.compile(r"\b(prevent\w*|detect\w*|avoid\w*|stop\w*|block\w*|protect\w*|anti|against|fight\w*|reduc\w*|"
                       r"flag\w*|catch\w*|filter\w*|combat\w*|identif\w*|screen\w*|no|zero|without|free (of|from)|"
                       r"fraud|secur\w*|compliant|compliance|risk\w*|monitor\w*|report\w*|mark\w* as|land\w* in|out of|not|never|or|whether|if)\b[^.|\n]{0,50}$", re.I)


DEFENSIVE_AFTER = re.compile(r"^[^.|\n]{0,24}\b(detect\w*|prevent\w*|protect\w*|filter\w*|monitor\w*|screen\w*|check\w*|free|complaints?|rate|score|folder|trap|triage\w*|mitigat\w*|fraud|and fraud|\+ fraud|response|alerts?|calls?)\b", re.I)


def nefarious_hit(text):
    """A match on NEFARIOUS_RX that is not in a defensive context ('prevents spam', 'cheating detection')."""
    for m in NEFARIOUS_RX.finditer(text or ""):
        before = text[max(0, m.start() - 60):m.start()]
        after = text[m.end():m.end() + 30]
        if not DEFENSIVE.search(before) and not DEFENSIVE_AFTER.search(after):
            return m
    return None


ARTICLE_RX = re.compile(r"/(blog|news|post|posts|p|article|articles|story|stories|changelog|releases?|docs?|"
                        r"research|press|newsroom|announc\w*|updates?|engineering|learn|guide|guides|"
                        r"\d{4})(/|$)", re.I)


REJECTS = []  # [{key, reason, text}] written to data/rejects.json after every run


def reject(key, reason, text=""):
    REJECTS.append({"key": key, "reason": reason, "text": (text or "")[:120]})


def why_not_agent(text):
    """None if the text describes an agent; otherwise the reason it does not."""
    text = text or ""
    n = nefarious_hit(text)
    if n:
        return f"safety: {n.group(0).lower()}"
    m = NOT_AGENT_RX.search(text)
    if m:
        return f"describes itself as a {m.group(0).lower()}, not a worker"
    d = DEV_RX.search(text)
    if d:
        return f"developer tooling ({d.group(0).lower()})"
    if not AGENT_RX.search(text):
        return "never calls itself an agent, assistant or copilot"
    return None


def looks_like_agent(text):
    return why_not_agent(text) is None


def is_product_url(url):
    """A homepage or a GitHub repo, not an article or a deep page."""
    p = urlparse(url)
    if p.netloc.lower().removeprefix("www.") == "github.com":
        return len([x for x in p.path.split("/") if x]) == 2
    parts = [x for x in p.path.split("/") if x]
    return len(parts) <= 2 and not ARTICLE_RX.search(p.path)


SKIP_DOMAINS = {"youtube.com", "twitter.com", "x.com", "medium.com", "arxiv.org",
                "substack.com", "linkedin.com", "techcrunch.com", "theverge.com",
                "news.ycombinator.com", "huggingface.co", "docs.google.com"}


def key_for_url(url):
    p = urlparse(url)
    host = p.netloc.lower().removeprefix("www.")
    if host == "github.com":
        parts = [x for x in p.path.split("/") if x]
        return f"gh:{parts[0].lower()}/{parts[1].lower()}" if len(parts) >= 2 else None
    if not host or any(host == d or host.endswith("." + d) for d in SKIP_DOMAINS):
        return None
    return "web:" + ".".join(host.split(".")[-2:])


def merge(mentions):
    agents, loose = {}, []
    for m in mentions:
        k = m.get("key") or key_for_url(m["url"])
        if not k:
            continue
        m["key"] = k
        if m.get("repo") is None:
            if not is_product_url(m["url"]):
                loose.append(m)      # an article: counts as a mention, never makes a candidate
                continue
            r = why_not_agent(m["title"])
            if r:
                loose.append(m); reject(k, r, m["title"])
                continue
        a = agents.setdefault(k, {"key": k, "mentions": [], "repo": None})
        a["mentions"].append(m)
        if m.get("repo"):
            a["repo"] = m["repo"]
    for m in loose:
        if m["key"] in agents:
            agents[m["key"]]["mentions"].append(m)
    # fold a website record into its GitHub record when the repo lists it as homepage
    for k, a in list(agents.items()):
        if a["repo"] and a["repo"].get("homepage"):
            wk = key_for_url(a["repo"]["homepage"])
            if wk and wk in agents and wk != k:
                a["mentions"] += agents.pop(wk)["mentions"]
    return agents


# ----------------------------------------------------------- evidence fetch
SITE_PATHS = ["", "/pricing", "/security", "/trust", "/privacy", "/docs",
              "/customers", "/case-studies", "/changelog", "/partners", "/affiliates"]


BLOCK_END = re.compile(r"(?i)</(p|li|h[1-6]|div|section|article|td|th|tr|dd|dt|blockquote|figcaption|summary)>|<br\s*/?>|<hr\s*/?>")


def strip_html(html):
    """Page text with navigation, footers and controls removed, and ' | ' where a block
    ends, so a quote never runs from one menu item into the next."""
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|aside|button|select|form|template).*?</\1>", " ", html)
    html = BLOCK_END.sub(" | ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = htmllib.unescape(text).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"(\s*\|\s*){2,}", " | ", text).strip(" |")


def robots_allows(base, path):
    r = get(base + "/robots.txt")
    if r is None:
        return True
    agent_all, disallowed = False, []
    for line in r.text.splitlines():
        line = line.split("#")[0].strip()
        if line.lower().startswith("user-agent:"):
            agent_all = line.split(":", 1)[1].strip() == "*"
        elif agent_all and line.lower().startswith("disallow:"):
            d = line.split(":", 1)[1].strip()
            if d:
                disallowed.append(d)
    return not any((path or "/").startswith(d) for d in disallowed)


def collect_pages(agent):
    """Return list of {url, text, kind} public pages for this agent."""
    pages = []
    repo = agent["repo"]
    if repo:
        full = repo["full_name"]
        branch = repo.get("default_branch", "main")
        for fname, kind in [("README.md", "readme"), ("SECURITY.md", "security")]:
            r = get(f"https://raw.githubusercontent.com/{full}/{branch}/{fname}")
            if r is not None:
                pages.append({"url": f"https://github.com/{full}/blob/{branch}/{fname}",
                              "text": r.text, "kind": kind})
    home = (repo or {}).get("homepage") or next(
        (m["url"] for m in agent["mentions"] if m["source"] != "github"), None)
    if home and "github.com" not in home:
        p = urlparse(home if home.startswith("http") else "https://" + home)
        base = f"{p.scheme}://{p.netloc}"
        if p.path.strip("/") and robots_allows(base, p.path):
            r = get(base + p.path)
            if r is not None:
                agent["_meta"] = page_meta(r.text)
                pages.append({"url": base + p.path, "text": strip_html(r.text), "kind": "product"})
        reachable = True
        for path in SITE_PATHS:
            if not reachable:
                break
            if not robots_allows(base, path):
                continue
            r = get(base + path)
            if r is None:
                if path == "":
                    reachable = False
                continue
            kind = path.strip("/") or "home"
            if kind == "home" and not (agent.get("_meta") or {}).get("description"):
                agent["_meta"] = page_meta(r.text)
            pages.append({"url": base + path, "text": strip_html(r.text), "kind": kind})
    return pages


def page_meta(html):
    """Site name and one-line description from a homepage, for agents without a repo."""
    def grab(rx):
        m = re.search(rx, html, re.I | re.S)
        return htmllib.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    name = grab(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']+)') \
        or grab(r"<title[^>]*>([^<|–—-]{2,60})")
    desc = grab(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)') \
        or grab(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)')
    return {"name": name.strip(), "description": desc[:200]}


# ------------------------------------------------------------ the 12 checks
def clean_quote(t):
    t = re.sub(r"<[^>]*>?", " ", t)                     # html tags
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)    # markdown links/images
    t = htmllib.unescape(t).replace("\xa0", " ")
    t = re.sub(r"[*#`|>_]{1,}|-{3,}|={3,}", " ", t)
    return re.sub(r"\s+", " ", t).strip()


SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\|")


def menu_like(t):
    """True for a run of navigation labels: mostly Capitalised short words, or repeats."""
    words = re.findall(r"[A-Za-z][A-Za-z'’-]*", t)
    if len(words) < 8:
        return False
    caps = sum(1 for w in words if w[0].isupper())
    repeats = len(words) - len({w.lower() for w in words})
    return caps / len(words) > 0.6 or repeats / len(words) > 0.3


def quote_quality(q):
    """Higher is better: prose with a verb-ish length beats a label, labels beat menus."""
    score = 0
    if not menu_like(q):
        score += 3
    if re.search(r"[.!?]$", q.rstrip("…")):
        score += 1
    if 40 <= len(q) <= 300:
        score += 1
    if q.startswith("…") or q.endswith("…"):
        score -= 1
    return score


def quote_around(text, s, e, pad=90, reach=150, cap=320):
    """Cut a readable quote around text[s:e]: start at the beginning of the
    sentence (if one starts within reach), otherwise at a word boundary with
    an ellipsis; same at the end. Never cuts inside a word."""
    lo = max(0, s - pad - reach)
    ends = [m.end() for m in SENTENCE_END.finditer(text, lo, s)]
    if ends:
        start, lead = ends[-1], ""
    elif s - pad <= 0:
        start, lead = 0, ""
    else:
        start = text.rfind(" ", lo, s - pad)
        start, lead = (start + 1, "…") if start != -1 else (s - pad, "…")
    hi = min(len(text), e + pad + reach)
    m = SENTENCE_END.search(text, e, hi)
    if m:
        end, tail = m.end(), ""
    elif e + pad >= len(text):
        end, tail = len(text), ""
    else:
        end = text.find(" ", e + pad, hi)
        end, tail = (end, "…") if end != -1 else (e + pad, "…")
    sentence_edge = bool(ends) or bool(m)
    if end - start > 120 and menu_like(text[start:end]):   # a run of labels, not prose: keep it short
        sentence_edge = False
    if not sentence_edge and end - start > 120:          # menu or badge text with no sentences: keep it short
        start = text.rfind(" ", max(0, s - 45), s) + 1 or max(0, s - 45)
        end = text.find(" ", e, min(len(text), e + 45))
        end = end if end != -1 else min(len(text), e + 45)
    q = text[start:end].strip()
    if len(q) > cap:                                     # keep the match, trim the far side
        over = len(q) - cap
        if (s - start) > (end - e):
            cut = q.find(" ", over)
            q, lead = (q[cut + 1:] if cut != -1 else q[over:]), "…"
        else:
            cut = q.rfind(" ", 0, len(q) - over)
            q, tail = (q[:cut] if cut != -1 else q[:len(q) - over]), "…"
    return lead + q + tail


NEGATION = re.compile(r"\b(not|no|without|never|lacks?|missing|isn'?t|doesn'?t|don'?t)\b[^.|\n]{0,40}$", re.I)


def find(pages, pattern, kinds=None, negation_guard=True, accept=None):
    """First match on a public page. negation_guard skips matches like
    'no audit log'. accept(match_text) can reject a match (e.g. off-domain)."""
    rx = re.compile(pattern, re.I)
    best = None
    for pg in pages:
        if kinds and pg["kind"] not in kinds:
            continue
        for n, m in enumerate(rx.finditer(pg["text"])):
            if n >= 8:                      # the first few matches on a page are enough to pick from
                break
            before = pg["text"][max(0, m.start() - 60):m.start()]
            if negation_guard and NEGATION.search(before):
                continue
            if accept and not accept(m.group(0)):
                continue
            quote = clean_quote(quote_around(pg["text"], m.start(), m.end()))
            q = quote_quality(quote)
            if best is None or q > best[0]:
                best = (q, {"answer": True, "url": pg["url"], "quote": quote})
            if q >= 5:                      # a clean sentence; stop looking
                return best[1]
    return best[1] if best else None


def root(host):
    return ".".join(host.lower().removeprefix("www.").split(".")[-2:])


def no():
    return {"answer": False, "url": None, "quote": None}


OSI = {"mit", "apache-2.0", "bsd-3-clause", "bsd-2-clause", "gpl-3.0", "agpl-3.0",
       "lgpl-3.0", "mpl-2.0", "gpl-2.0", "unlicense", "isc"}

CHECKS = [
    ("pricing", "Transparency", "Is pricing published?"),
    ("free", "Transparency", "Is there a free trial or free tier?"),
    ("docs", "Transparency", "Are the docs public?"),
    ("customer", "Proof", "Is there a named customer or case study?"),
    ("result", "Proof", "Is a measured result published?"),
    ("updated", "Proof", "Updated in the last 30 days?"),
    ("no_training", "Data & trust", "States it doesn't train on customer data?"),
    ("security_page", "Data & trust", "Is there a security page?"),
    ("certification", "Data & trust", "Third-party certification (SOC 2 Type II / ISO 27001)?"),
    ("your_env", "Data & trust", "Can it run in your environment?"),
    ("audit_logs", "Control", "Audit logs or activity history?"),
    ("human_approval", "Control", "Human approval step before it acts?"),
]


CONDITIONAL = re.compile(r"\b(enterprise|business|team|pro|premium|scale) (plan|tier|edition|customers?)\b|\badd-on\b|\bon request\b|\bcontact (us|sales)\b|\bupon request\b", re.I)

# Evidence states. The score counts "found" (and "conditional", which is found with a plan
# restriction in the quote). The others are not failures and the pages say so:
#   found           a quote on a public page
#   conditional     found, and the quote names a plan, tier or add-on
#   not_found       the site was read and nothing matched
#   no_longer_found it matched on an earlier run; the site was read and it does not now
#   unreadable      nothing on the site could be read this run (blocked, down or empty)


def with_states(checks, pages, prev):
    readable = bool(pages)
    out = {}
    for k, v in checks.items():
        old = (prev or {}).get(k) or {}
        if v.get("answer"):
            state = "conditional" if CONDITIONAL.search(v.get("quote") or "") else "found"
            first = old.get("first_seen") if old.get("answer") else None
            rec = {**v, "state": state, "first_seen": first or TODAY, "last_verified": TODAY}
            if old.get("answer") and old.get("quote") and old.get("quote") != v.get("quote"):
                rec["previous_quote"] = old["quote"]
        else:
            state = "not_found" if readable else "unreadable"
            if readable and old.get("answer"):
                state = "no_longer_found"
            rec = {"answer": False, "url": old.get("url") if state == "no_longer_found" else None,
                   "quote": old.get("quote") if state == "no_longer_found" else None, "state": state,
                   "first_seen": old.get("first_seen"), "last_verified": old.get("last_verified")}
        rec["last_attempted"] = TODAY
        rec["rule"] = RUBRIC_VERSION
        rec["hash"] = hashlib.sha1((rec.get("quote") or "").encode()).hexdigest()[:12] if rec.get("quote") else None
        out[k] = rec
    return out


def load_previous():
    """The published list's records by id, so first-seen dates and lost claims carry
    forward. Records from before 1.1 have no dates; that run's date stands in."""
    site = Path(__file__).parent / "site"
    try:
        prev = {a["id"]: a for a in json.loads((site / "agents.json").read_text())}
        run_day = json.loads((site / "run.json").read_text()).get("run_at", "")[:10] or None
    except (OSError, ValueError):
        return {}
    for a in prev.values():
        for c in (a.get("checks") or {}).values():
            if c.get("answer") and not c.get("first_seen"):
                c["first_seen"] = run_day
    return prev


def run_checks(agent, pages):
    repo = agent["repo"] or {}
    r = {}
    r["pricing"] = find(pages, r"\$\s?\d[\d,.]*\s*(/|per\s)\s*(mo\b|month|user|seat|yr\b|year|run|task)") or no()

    lic = ((repo.get("license") or {}).get("spdx_id") or "").lower()
    if lic in OSI:
        r["free"] = {"answer": True, "url": repo["html_url"],
                     "quote": f"Open-source license: {lic.upper()} (free to use)"}
    else:
        r["free"] = find(pages, r"free (tier|plan|trial)|start(ed)? for free|try (it )?for free|\bfree forever") or no()

    home_root = root(urlparse(repo.get("homepage") or "").netloc or "none.invalid")
    full = (repo.get("full_name") or "").lower()
    own = lambda u: ("raw.githubusercontent" not in u
                     and not re.search(r"\.(png|jpe?g|gif|svg|webp)$", u, re.I)
                     and (root(urlparse(u).netloc) == home_root
                          or f"github.com/{full}/" in u.lower()))
    r["docs"] = find(pages, r"https?://[^\s)\]\"'<>]*docs?[./][^\s)\]\"'<>]*|https?://[^\s)\]\"'<>]*/docs\b", accept=own) \
        or next(({"answer": True, "url": p["url"], "quote": "Public documentation page"}
                  for p in pages if p["kind"] == "docs"), None) or no()

    r["customer"] = find(pages, r"case stud(y|ies)|customer stor(y|ies)|trusted by (\d[\d,+k]*|teams|companies|engineers|developers) (at|from|like|including)|used in production (by|at)|used by (teams|companies) (at|like)") or no()

    r["result"] = find(pages, r"\b\d+(\.\d+)?\s?(%|x|×)\s+(faster|cheaper|less|fewer|more accurate|reduction|improvement|savings|cost reduction|higher)|(reduc|cut|sav)\w*\s[\w\s]{0,30}\bby\s\d+(\.\d+)?\s?(%|x)") or no()

    pushed = repo.get("pushed_at")
    if pushed and days_ago(pushed) <= 30:
        r["updated"] = {"answer": True, "url": repo["html_url"],
                        "quote": f"Last code push {pushed[:10]}"}
    else:
        r["updated"] = find(pages, rf"\b({NOW.strftime('%B')}|{(NOW - dt.timedelta(days=30)).strftime('%B')})\s\d{{1,2}},?\s{NOW.year}\b", kinds={"changelog"}) or no()

    r["no_training"] = find(pages, r"(do not|don'?t|never|will not|won'?t|does not|doesn'?t)\s+(use|train)[^.]{0,60}(train|your data|customer data|model)|zero data retention", negation_guard=False) or no()

    r["security_page"] = next(({"answer": True, "url": p["url"], "quote": "Public security page / policy"}
                               for p in pages if p["kind"] in {"security", "trust"}), None) or no()

    r["certification"] = find(pages, r"SOC\s?2\s?Type\s?(II|2)|ISO(/IEC)?\s?27001") or no()

    r["your_env"] = find(pages, r"self[- ]host|on[- ]prem|run (it )?locally|docker (run|compose)|helm (install|chart)|your own (cloud|infrastructure|vpc|servers)|\bin your (vpc|cloud)") or no()

    r["audit_logs"] = find(pages, r"audit (log|trail)s?|activity (log|history)|execution (log|history)|run history|observability (dashboard|for every)") or no()

    r["human_approval"] = find(pages, r"human[- ]in[- ]the[- ]loop|human (approval|review|confirmation)|requires? (your |user )?approval|approve (each|before|the)|confirm before") or no()
    return r


# ------------------------------------------------- how to get it (not scored)
# These answer "who resells it / referral only / hosted on / bring it to my
# platform". They are shown on each agent page but NEVER change the score, so
# a reseller relationship can't buy rank.
MARKETPLACES = ["AWS Marketplace", "Azure Marketplace", "Google Cloud Marketplace",
                "Salesforce AppExchange", "Microsoft AppSource", "Hugging Face Spaces",
                "Slack Marketplace", "Zapier", "Google Workspace Marketplace", "Shopify App Store"]
ECOSYSTEMS = [("MCP server", r"\bMCP server|model context protocol"),
              ("Claude Code", r"claude code"), ("Cursor", r"\bcursor\b"),
              ("Codex", r"\bcodex\b"), ("OpenAI Agents SDK", r"openai agents sdk"),
              ("LangChain / LangGraph", r"langchain|langgraph"), ("n8n", r"\bn8n\b"),
              ("Docker", r"\bdocker\b"), ("REST API", r"\b(rest|http) api\b|api reference"),
              ("Python package", r"pip install"), ("npm package", r"npm (i|install)\b|npx ")]


def get_it(pages, checks, repo, listings=()):
    g = {}
    g["reseller_program"] = find(pages, r"\b(reseller|resell|partner program|channel partner|become a partner)\b") or no()
    g["referral_program"] = find(pages, r"referral program|affiliate program|refer a (friend|customer)|earn \d+% (commission|referral)") or no()
    g["hosted_by_maker"] = find(pages, r"(cloud|hosted|managed) (version|service|offering|plan)|sign up (for free|free)|get started (for )?free|start free trial") or no()
    g["marketplaces"] = sorted({mk for mk in MARKETPLACES if find(pages, re.escape(mk))} | {l["marketplace"] for l in listings})
    g["bring_your_own"] = [name for name, rx in ECOSYSTEMS if find(pages, rx)]
    g["self_host"] = checks["your_env"]["answer"]
    g["open_source"] = ((repo.get("license") or {}).get("spdx_id") or "").lower() in OSI
    g["listed_managers"] = []   # providers who run it for customers; from claimed listings
    g["listed_resellers"] = []  # filled from claimed listings, never scraped
    return g


# --------------------------------------------------------- classification
INDUSTRIES = [  # first match wins, checked in this order
    ("Security", r"\b(security|pentest|vulnerab|threat|soc analyst|red team|malware)"),
    ("Healthcare", r"\b(health|clinical|medical|patient|ehr)\b"),
    ("Finance", r"\b(financ|trading|stock|accounting|invoice|bookkeep|crypto)"),
    ("Legal", r"\b(legal|contract|law firm|compliance)"),
    ("Education", r"\b(education|teacher|student|tutor|classroom|course)\b"),
    ("HR & recruiting", r"\b(recruit|hiring|candidate|onboarding|payroll|\bhr\b)"),
    ("E-commerce", r"\b(e-?commerce|shopify|storefront|product catalog|retail)"),
    ("Real estate", r"\b(real estate|property manag|tenant|landlord)"),
    ("Manufacturing & logistics", r"\b(manufactur|supply chain|logistics|warehouse|fleet)"),
    ("Sales & marketing", r"\b(sales|marketing|seo|lead|outreach|crm|ads?\b)"),
    ("Customer support", r"\b(customer support|helpdesk|support ticket|customer service)"),
    ("Software engineering", r"\b(cod(e|ing)|developer|ide\b|terminal|pull request|software engineer|devops|github)"),
    ("Research & data", r"\b(research|data analys|analytics|sql|scrap|search)"),
    ("Browser & computer use", r"\b(browser|computer use|desktop|web automation)"),
    ("Operations & IT", r"\b(sysadmin|kubernetes|incident|on-call|it operations|itsm)"),
    ("Personal & everyday", r"\b(personal|travel|trips?|grocer\w+|meals?|recipes?|fitness|workouts?|habits?|budget\w*|chores|household|home|family|parent\w*|reminders?|to-?do)\b"),
]
FRAMEWORK_RX = r"\b(framework|sdk|library|toolkit|platform for building|build(ing)? (ai )?agents)\b"


def classify(text):
    for name, rx in INDUSTRIES:
        if re.search(rx, text, re.I):
            return name
    return "General purpose"


# -------------------------------------------------------------- momentum
def load_snapshot(days_back):
    p = OUT / "snapshots" / f"{(NOW - dt.timedelta(days=days_back)).date().isoformat()}.json"
    return json.loads(p.read_text()) if p.exists() else None


# --------------------------------------------------------------- archive
def write_history(rows):
    """Save today's ranking and rebuild data/history.json from every saved day.
    The site uses it for movement (rank up/down/new) and the archive views.
    Only real runs are stored; nothing is back-filled or estimated."""
    hdir = OUT / "history"
    hdir.mkdir(parents=True, exist_ok=True)
    (hdir / f"{TODAY}.json").write_text(json.dumps(
        [{"id": x["id"], "name": x["name"], "rank": x["rank"], "score": x["score"],
          "stars": x["stars"], "industry": x["industry"]} for x in rows], separators=(",", ":")))
    days = {}
    for f in sorted(hdir.glob("*.json")):
        days[f.stem] = json.loads(f.read_text())
    (OUT / "history.json").write_text(json.dumps(
        {"first": min(days), "latest": max(days), "days": days}, separators=(",", ":")))


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=int, default=14)
    ap.add_argument("--min-sources", type=int, default=2)
    ap.add_argument("--board-size", type=int, default=50)
    a = ap.parse_args()

    mentions = src_github(a.window) + src_hackernews(a.window) + src_reddit(a.window) + src_producthunt(a.window) + src_news(a.window) + src_marketplaces() + src_listings()
    agents = merge(mentions)
    live_sources = [s for s, v in source_status.items() if v == "ok"]
    # Never demand more sources than are reachable on this run.
    min_sources = min(a.min_sources, max(1, len(live_sources)))

    snap7 = load_snapshot(7) or {}
    previous = load_previous()
    rows = []
    for k, ag in agents.items():
        srcs = sorted({m["source"] for m in ag["mentions"]})
        if len(srcs) < min_sources:
            continue
        repo = ag["repo"] or {}
        if repo:
            blob = " ".join([repo.get("name") or "", repo.get("description") or "", " ".join(repo.get("topics", []))])
            r = why_not_agent(blob) or (re.search(FRAMEWORK_RX, blob, re.I) and "describes itself as a framework")
            if r:
                reject(k, r, blob); continue
            if (repo.get("stargazers_count") or 0) < 40 and not repo.get("homepage"):
                reject(k, "under 40 stars and no homepage", blob); continue
            ag["_why"] = {"kind": "GitHub repo", "matched": AGENT_RX.search(blob).group(0).lower(),
                          "topics": [t for t in repo.get("topics", []) if "agent" in t][:3]}
        else:
            title = next((m["title"] for m in ag["mentions"]), "")
            ag["_why"] = {"kind": "product site", "matched": (AGENT_RX.search(title) or AGENT_RX.search("agent")).group(0).lower(), "topics": []}
        stars = repo.get("stargazers_count")
        age = max(1.0, days_ago(repo["created_at"])) if repo.get("created_at") else None
        if stars is not None and k in snap7:
            star_gain_7d, momentum_basis = stars - snap7[k], "measured"
        elif stars is not None and age:
            star_gain_7d, momentum_basis = round(stars / age * 7), "estimated"
        else:
            star_gain_7d, momentum_basis = None, None
        ag["_stars"], ag["_gain"], ag["_basis"] = stars, star_gain_7d, momentum_basis
        ag["_srcs"] = srcs
        ag["_buzz"] = sum(1 for m in ag["mentions"] if m["source"] != "github") + len(srcs)
        rows.append(ag)

    # Read pages for the top candidates by (buzz, star gain), then keep the board. Deterministic.
    rows.sort(key=lambda x: (-x["_buzz"], -(x["_gain"] or 0), x["key"]))
    rows = rows[: a.board_size * 3]

    out = []
    for i, ag in enumerate(rows, 1):
        print(f"[{i}/{len(rows)}] {ag['key']}", file=sys.stderr)
        repo = ag["repo"] or {}
        pages = collect_pages(ag)
        hit = next((h for h in (nefarious_hit(pg["text"][:6000]) for pg in pages if pg["kind"] in ("readme", "home", "product")) if h), None)
        if hit:
            # The matched words stay out of the public log: a rule matching is not a finding
            # about the maker. The rule is public in this file; makers can write to correct it.
            reject(ag["key"], "a safety rule matched wording on its own page; makers can write to editor@valuedagentreseller.com to correct it"); continue
        meta = ag.get("_meta") or {}
        own = " ".join([repo.get("name") or "", repo.get("description") or "", " ".join(repo.get("topics", [])),
                        meta.get("name", ""), meta.get("description", "")] +
                       [m["title"] for m in ag["mentions"] if m["source"] != "github"][:3])
        d = DEV_RX.search(" ".join([repo.get("description") or "", meta.get("description", "")]))
        if d:
            reject(ag["key"], f"developer tooling ({d.group(0).lower()})"); continue
        job = job_of(own)
        if not job:
            reject(ag["key"], "names no job it does for someone", own); continue
        ag["_why"]["job"] = job
        agent_id = re.sub(r"[^a-z0-9]+", "-", ag["key"].split(":", 1)[1].lower()).strip("-")
        checks = with_states(run_checks(ag, pages), pages, (previous.get(agent_id) or {}).get("checks"))
        coverage = {"read": len(pages), "unreadable": sum(1 for c in checks.values() if c["state"] == "unreadable"),
                    "not_found": sum(1 for c in checks.values() if c["state"] == "not_found"),
                    "no_longer_found": sum(1 for c in checks.values() if c["state"] == "no_longer_found")}
        # A named mention (a hand-written listing first, then a marketplace entry) supplies the
        # name and description when the maker's own page is unreadable or says nothing useful.
        named = next((m for m in ag["mentions"] if m["source"] == "listed" and m.get("name")), None) \
            or next((m for m in ag["mentions"] if m.get("marketplace") and m.get("name")), None)
        desc = repo.get("description") or (named or {}).get("description") or meta.get("description") or next((m["title"] for m in ag["mentions"]), "")
        name = repo.get("name") or (named or {}).get("name") or meta.get("name") or ag["key"].split(":", 1)[1]
        if not repo and not pages and not named:
            reject(ag["key"], "homepage could not be read"); continue
        listings = []
        for m in ag["mentions"]:
            if m.get("marketplace") and m["marketplace"] not in [l["marketplace"] for l in listings]:
                listings.append({"marketplace": m["marketplace"], "url": m["listing_url"], "usage": m.get("usage")})
        top_usage = max((l["usage"] for l in listings if l.get("usage") and l["usage"].get("metric") == "users"),
                        key=lambda u: u["n"] or 0, default=None)
        if not repo and meta.get("description"):
            r = why_not_agent(" ".join([meta.get("name", ""), meta["description"], next((m["title"] for m in ag["mentions"]), "")]))
            if r and NOT_AGENT_RX.search(meta["description"]):
                reject(ag["key"], "its own homepage " + r, meta["description"]); continue
        blob = " ".join([desc, " ".join(repo.get("topics", []))])
        out.append({
            "id": agent_id,
            "name": name, "owner": repo.get("owner", {}).get("login"),
            "description": desc, "url": repo.get("homepage") or repo.get("html_url")
            or ag["mentions"][0]["url"],
            "repo_url": repo.get("html_url"), "license": (repo.get("license") or {}).get("spdx_id"),
            "industry": classify(blob),
            "jobs": jobs_for(own),
            "type": "Agent",
            "stars": ag["_stars"], "star_gain_7d": ag["_gain"], "momentum_basis": ag["_basis"],
            "sources": ag["_srcs"], "mentions_14d": ag["_buzz"],
            "mention_links": [{"source": m["source"], "title": m["title"], "url": m["url"],
                               "date": m["date"][:10]} for m in ag["mentions"]][:8],
            "pages_checked": [p["url"] for p in pages],
            "page_hashes": {p["url"]: hashlib.sha1(p["text"].encode()).hexdigest()[:12] for p in pages},
            "coverage": coverage,
            # Where the app directories list it, with the number each one publishes. Not scored.
            "marketplace_listings": listings,
            "users": top_usage,
            "why": ag.get("_why"),
            "checks": checks, "score": sum(1 for c in checks.values() if c["answer"]),
            "get_it": get_it(pages, checks, repo, listings),
            # Not scored, not shown to buyers: a public partner, affiliate, referral or
            # reseller program, for the editor's list of makers to approach.
            "partner_program": find(pages, r"(partner|affiliate|referral|reseller|resale|channel)\s+program|become an? (partner|reseller|affiliate)|partner with us|refer (a|your) (friend|team|colleague|client)", negation_guard=False) or no(),
        })

    # Editor's blocklist: data/blocklist.json, [{"id": "...", "reason": "..."}].
    # A listing removed here shows in the public reject log with the reason.
    bl_path = Path("data/blocklist.json")
    blocked = {b["id"]: b.get("reason", "") for b in json.loads(bl_path.read_text())} if bl_path.exists() else {}
    kept = []
    for x in out:
        if x["id"] in blocked:
            reject(x["id"], "removed by the editor: " + (blocked[x["id"]] or "no reason given"), x["description"])
        else:
            kept.append(x)
    out = kept

    # Final order: score, then buzz, then star gain, then name.
    out.sort(key=lambda x: (-x["score"], -x["mentions_14d"], -(x["star_gain_7d"] or 0), x["name"].lower()))
    out = out[: a.board_size]
    for i, x in enumerate(out, 1):
        x["rank"] = i

    OUT.mkdir(exist_ok=True)
    (OUT / "snapshots").mkdir(exist_ok=True)
    (OUT / "agents.json").write_text(json.dumps(out, indent=1))
    (OUT / "snapshots" / f"{TODAY}.json").write_text(json.dumps(
        {f"gh:{x['owner']}/{x['name']}".lower(): x["stars"] for x in out if x["stars"] is not None}))
    write_history(out)
    (OUT / "rejects.json").write_text(json.dumps(
        {"run_at": NOW.isoformat(timespec="minutes"), "rejected": REJECTS}, indent=1))
    (OUT / "run.json").write_text(json.dumps({
        "rubric_version": RUBRIC_VERSION, "run_at": NOW.isoformat(timespec="minutes"),
        "window_days": a.window, "min_sources_requested": a.min_sources,
        "min_sources_applied": min_sources, "sources": source_status,
        "industries": [n for n, _ in INDUSTRIES] + ["General purpose"],
        "checks": [{"id": c, "group": g, "question": q} for c, g, q in CHECKS],
        "agents": len(out)}, indent=1))
    print(json.dumps(source_status), file=sys.stderr)


if __name__ == "__main__":
    main()
