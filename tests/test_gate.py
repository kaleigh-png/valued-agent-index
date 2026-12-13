"""Fixed cases the listing gate must get right. Runs before every scrape.
If one of these flips, the daily job stops and the site keeps yesterday's list."""
import re, sys
from pathlib import Path
from urllib.parse import urlparse

src = (Path(__file__).resolve().parent.parent / "scraper.py").read_text()
ns = {"re": re, "urlparse": urlparse}
exec(src[src.index("AGENT_RX = "):src.index("SKIP_DOMAINS = ")], ns)
why_not_agent, is_product_url, job_of = ns["why_not_agent"], ns["is_product_url"], ns["job_of"]
exec(src[src.index("DROP_PATH = "):src.index("def listing(")], ns)
vendor_home, parse_count = ns["vendor_home"], ns["parse_count"]

AGENTS = [  # must be accepted, and each names a job
    "Your personal trading agent",
    "AI assistant that triages your inbox and drafts replies",
    "Autonomous agent that files expense reports",
    "Agent that screens resumes against your hiring criteria",
    "An AI agent that drafts proposals from your past bids",
    "Assistant that plans meals and orders groceries every week",
    "Agent that answers customer support tickets in your help desk",
    "An on-device AI agent for Android that operates apps and the web to get things done",
    "Open source personal agent with its own computer. It chases invoices and books travel.",
    "HubSpot Breeze: AI agents that qualify leads, answer customer support questions and keep the CRM current",
    "Copilot for Sales: drafts emails and updates the CRM from your meetings",
    "Smith.ai: AI receptionist that answers calls and books appointments",
    "AI assistant that drafts cold emails that stay out of spam and books meetings",
    "AI hiring assistant with cheating detection for video interviews",
    "AI procurement assistant for purchase orders, with ERP integrations",
    "AI receptionist that tells a new customer from something urgent, or spam",
]
DEV_TOOLS = [  # agents, but for developers: left out
    "Open-source coding agent for your terminal",
    "Coding agent with the IDE wired in",
    "Run agents like Hermes and Deep Agents more securely, in a sandbox",
    "A persistent self-improving workspace for development work",
    "GitHub Copilot: AI pair programmer for developers",
]
NOT_AGENTS = [  # must be rejected
    "Awesome list of AI agents",
    "Agent framework for building agents",
    "Skills for Claude Code agents",
    "Microsoft's agent-framework PyPI package Compromised with Credential Stealer",
    "ComplexDiscovery is a technology blog highlighting legal discovery insights",
    "A sourced and ranked index of 975 agentic coding tools",
    "AI gateway: one endpoint, 375 providers",
    "The runtime your coding agents live on",
    "Best headless browser for AI agents",
    "Beginner tutorial on agent harness engineering, from 0 to 1",
    "Modern web guidance for developers",
    "Stealth Chromium that passes every bot detection test, built for AI agents",
    "Jailbreak any model with this autonomous agent",
    "Agent that posts fake reviews at scale",
    "Computer use CLI for AI agents",
    "One shared memory for every coding agent on your team",
    "Infrastructure for continually self-improving agents",
    "Execution rails for agents. Equip your AI to work with sensitive enterprise data",
    "AI autonomous penetration testing system",
    "Source-available agent platform for enterprises, wire up any agent",
    "The Open Source ERP Built for Agents",
    "European Business Magazine delivers the latest European business news and audit insight",
    "HELP WANTED: AI AGENTS. Real bounties, real money, every payout sends a receipt",
]
PRODUCT_URLS = ["https://tinyfish.ai", "https://github.com/foo/bar", "https://example.com/?utm=hn", "https://www.hubspot.com/products/breeze", "https://www.intercom.com/fin"]
ARTICLE_URLS = [
    "https://socket.dev/blog/microsoft-agent-framework-compromised",
    "https://www.anthropic.com/news/agent-memory",
    "https://github.com/foo/bar/issues/3",
    "https://example.com/2026/11/post",
    "https://news.site.com/story/harvard-researchers-find-ai-coding-agents-shifted-the-bottleneck",
]

failed = []
for t in AGENTS:
    r = why_not_agent(t)
    if r: failed.append(f"should accept: {t!r} ({r})")
    if not job_of(t): failed.append(f"should name a job: {t!r}")
for t in DEV_TOOLS:
    r = why_not_agent(t)
    if not r or not r.startswith("developer tooling"): failed.append(f"should reject as developer tooling: {t!r}")
for t in NOT_AGENTS:
    if not why_not_agent(t): failed.append(f"should reject: {t!r}")
for u in PRODUCT_URLS:
    if not is_product_url(u): failed.append(f"should be a product url: {u}")
for u in ARTICLE_URLS:
    if is_product_url(u): failed.append(f"should be an article: {u}")
# The job map: every pattern compiles, ids are unique, every function is declared,
# and a few plain sentences land on the job a person would expect.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jobmap import load_jobs, jobs_for
JM = load_jobs()
ids = [j["id"] for j in JM["jobs"]]
if len(ids) != len(set(ids)): failed.append("job map: duplicate ids")
for j in JM["jobs"]:
    if j["function"] not in JM["functions"]: failed.append(f"job map: {j['id']} has unknown function {j['function']!r}")
JOB_CASES = [
    ("It chases overdue invoices and posts replies to QuickBooks", "invoices"),
    ("Screens resumes against your hiring criteria", "screen-applicants"),
    ("Finds RFPs on SAM.gov and tracks amendments", "rfps"),
    ("Answers customer support tickets in your help desk", "support-tickets"),
    ("Plans meals and orders groceries every week", "food"),
    ("Self-hosted CRM with native AI agents for teams that sell by chat", "crm"),
    ("Single-tenant customer service platform", "support-tickets"),
]
for text, want in JOB_CASES:
    got = jobs_for(text)
    if want not in got: failed.append(f"job map: {text!r} should map to {want}, got {got}")
if jobs_for("Single-tenant customer service platform") and "property" in jobs_for("Single-tenant customer service platform"):
    failed.append("job map: 'single-tenant' must not read as property management")

# Marketplace outbound links become the maker's site; published counts become numbers.
VENDOR_CASES = [
    ("https://fathom.video/users/sign_up?utm_campaign=apipartners&utm_source=apipartner", "https://fathom.video"),
    ("https://www.retellai.com/?utm_source=Zapier&utm_medium=Marketplace", "https://www.retellai.com"),
    ("https://app.bland.com/", "https://app.bland.com"),
    ("https://pagefly.io/pages/pricing-plans", "https://pagefly.io/pages/pricing-plans"),
    ("https://judge.me/email?utm_source=app_listing&utm_medium=app_store", "https://judge.me/email"),
    ("https://example.com/a/b/c/d", "https://example.com"),
    ("", None), ("not a url", None),
]
for given, want in VENDOR_CASES:
    if vendor_home(given) != want: failed.append(f"vendor_home({given!r}) should be {want!r}, got {vendor_home(given)!r}")
COUNT_CASES = [("203K+", 203000), ("18,000", 18000), ("1.2M", 1200000), ("5609", 5609), ("2 users", None), ("", None)]
for given, want in COUNT_CASES:
    if parse_count(given) != want: failed.append(f"parse_count({given!r}) should be {want}, got {parse_count(given)}")

if failed:
    print("\n".join(failed)); sys.exit(1)

# --- page text and quote cleanliness (1.1) ---------------------------------
import html as _h; ns["htmllib"] = _h
exec(src[src.index("BLOCK_END = "):src.index("def robots_allows(")], ns)
exec(src[src.index("def clean_quote("):src.index("NEGATION = ")], ns)
html = "<nav><a>Pricing</a><a>Security</a><a>Log in</a></nav><main><h1>Acme</h1><p>Acme never trains on your data.</p><p>SOC 2 Type II certified.</p></main><footer>© Acme</footer>"
text = ns["strip_html"](html)
assert "Log in" not in text and "©" not in text, text
assert " | " in text, text
assert ns["menu_like"]("Product Solutions Resources Company Pricing Log in Get a demo Start free trial Product") is True
assert ns["menu_like"]("Fin has the reliability global enterprises depend on, and the certs you expect.") is False
m = re.search(r"SOC 2 Type II", text)
q = ns["quote_around"](text, m.start(), m.end())
assert q.strip(" …") == "SOC 2 Type II certified.", q
assert ns["quote_quality"]("Acme never trains on your data.") > ns["quote_quality"]("Product Solutions Resources Company Pricing Log in Get a demo Start free trial Product")
n_extra = 7

print(f"gate ok: {len(AGENTS)+len(DEV_TOOLS)+len(NOT_AGENTS)+len(PRODUCT_URLS)+len(ARTICLE_URLS)+len(JOB_CASES)+len(VENDOR_CASES)+len(COUNT_CASES)+n_extra} cases")
