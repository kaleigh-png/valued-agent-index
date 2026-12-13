#!/usr/bin/env python3
"""Write the crawlable copy of the site.

The site itself is one page that draws from JSON, which search engines read
badly. This script writes plain HTML next to it, from the published data:

  site/p/<id>.html        one page per product on the list
  site/issue/<date>.html  one page per weekly issue
  site/sitemap.xml        every page above, plus the home page
  site/robots.txt         allow everything, name the sitemap
  site/index.html         the latest issue, written between the <!--static-->
                          markers so the home page has content before any
                          script runs (the script replaces it on load)

It also copies data/issues.json and data/site.json into site/, since those are
edited by a person and are not scraper output.

Run it after editing data/issues.json, and it runs in the daily Action after the
scraper. No network, no model, nothing random: the same inputs give the same files.
"""
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
DATA = ROOT / "data"

ORDER = ["pricing", "free", "docs", "customer", "result", "updated", "no_training",
         "security_page", "certification", "your_env", "audit_logs", "human_approval"]


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def e(v):
    return html.escape(str(v if v is not None else ""), quote=True)


def host(url):
    m = re.match(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1) if m else (url or "")


def nice(date):
    import datetime as dt
    d = dt.date.fromisoformat(date)
    return f"{d:%b} {d.day}, {d.year}"


CSS = """
:root{--bg:#FBFAF7;--soft:#F2F0EA;--ink:#17171A;--muted:#5C5E66;--faint:#9A9CA3;--line:#E3E0D8;--accent:#2A4B8D;--up:#1F7A4D;--serif:"Source Serif 4",Georgia,"Times New Roman",serif;color-scheme:light}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:720px;margin:0 auto;padding:0 20px}
header{border-bottom:1px solid var(--line)}header .wrap{display:flex;align-items:center;gap:20px;height:58px}
.mark{font-family:var(--serif);font-weight:600;color:var(--ink);font-size:19px}nav{margin-left:auto;display:flex;gap:18px}nav a{font-size:14px;color:var(--muted)}
main{padding:40px 0 100px}h1{font-family:var(--serif);font-size:clamp(30px,5vw,44px);line-height:1.1;font-weight:600;letter-spacing:-.012em;margin:10px 0 0}
h2{font-family:var(--serif);font-size:23px;font-weight:600;letter-spacing:-.01em;margin:44px 0 10px}.eyebrow{font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.lede{font-size:18px;color:var(--muted);margin:14px 0 0}.muted{color:var(--muted)}.small{font-size:13.5px}
.btn{display:inline-block;background:var(--ink);color:var(--bg);padding:10px 18px;border-radius:8px;font-weight:500;margin:22px 10px 0 0;border:1px solid var(--ink)}.btn.sec{background:var(--bg);color:var(--ink);border-color:var(--line)}
.btn:hover{text-decoration:none;background:var(--accent);border-color:var(--accent);color:#fff}.btn.sec:hover{background:var(--bg);color:var(--ink);border-color:var(--ink)}
table{width:100%;border-collapse:collapse;margin-top:14px}td{padding:12px 4px;border-bottom:1px solid var(--line);vertical-align:top}td:last-child{text-align:right;white-space:nowrap}
.yes{color:var(--up);font-weight:600}.no{color:var(--muted)}
.pick{display:grid;grid-template-columns:40px 1fr;gap:16px;padding:26px 0;border-bottom:1px solid var(--line)}.pick .n{font-family:var(--serif);font-size:26px;color:var(--faint);line-height:1.1}
.pick b{font-family:var(--serif);font-size:22px;font-weight:600}.pick .d{display:block;color:var(--muted);font-size:15px;margin-top:4px}.pick p{margin:10px 0 0;font-size:16.5px}.pick .m{display:block;font-size:13px;color:var(--muted);margin-top:10px}
.sub{margin-top:48px;padding:32px 24px;border:1px solid var(--line);border-radius:12px;text-align:center}.sub h2{margin:0;font-size:24px}.sub p{color:var(--muted);margin:8px auto 0;max-width:46ch}
footer{border-top:1px solid var(--line);font-size:12.5px;color:var(--muted)}footer .wrap{padding:22px 20px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
"""


def ga(cfg):
    gid = (cfg or {}).get("ga_id", "")
    if not re.fullmatch(r"G-[A-Z0-9]{4,}", gid or ""):
        return ""
    return (f'<script async src="https://www.googletagmanager.com/gtag/js?id={e(gid)}"></script>'
            f"<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag('js',new Date());gtag('config','{e(gid)}',{{anonymize_ip:true}});</script>")


def shell(cfg, *, title, description, path, body, stamp):
    origin = cfg.get("origin", "https://valuedagentreseller.com").rstrip("/")
    url = origin + path
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(url)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="Valued Agent Reseller">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(description)}">
<meta property="og:url" content="{e(url)}">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap">
<style>{CSS}</style>
{ga(cfg)}
</head>
<body>
<header><div class="wrap"><a class="mark" href="/">Valued Agent Reseller</a><nav><a href="/">This week</a><a href="/#list">All products</a><a href="/#method">How it works</a></nav></div></header>
<main><div class="wrap">
{body}
</div></main>
<footer><div class="wrap"><span>{e(stamp)}</span><span>Independently run · <a href="/#method">How it works</a> · <a href="mailto:editor@valuedagentreseller.com">Contact</a></span></div></footer>
</body>
</html>
"""


def coverage_line(a):
    c = a.get("coverage") or {}
    bits = []
    if c.get("unreadable"):
        bits.append(f"{c['unreadable']} could not be read because the site did not answer our reader")
    if c.get("no_longer_found"):
        bits.append(f"{c['no_longer_found']} matched on an earlier run and no longer do")
    return (" " + "; ".join(bits) + ".") if bits else ""


def product_page(a, run, jobs_by_id, cfg, stamp, n_total):
    meta = {c["id"]: c for c in run["checks"]}
    rows = []
    for k in ORDER:
        v = (a.get("checks") or {}).get(k) or {}
        q = meta.get(k, {}).get("question", k)
        if v.get("answer"):
            rows.append(f'<tr><td>{e(q)}<div class="small muted">“{e((v.get("quote") or "")[:160])}” <a href="{e(v.get("url"))}" rel="nofollow noopener">{e(host(v.get("url")))}</a></div></td><td class="yes">Yes</td></tr>')
        else:
            rows.append(f'<tr><td>{e(q)}</td><td class="no">No</td></tr>')
    jobs = [jobs_by_id[j]["name"] for j in a.get("jobs") or [] if j in jobs_by_id]
    link = a.get("url") or a.get("repo_url") or ""
    title = f"{a['name']}: {a['description']}"
    desc = f"{a['name']}: {a['score']} of 12 public-evidence checks found. {a['description']}. Rank {a['rank']} on this week's list of {n_total} AI products."
    body = f"""
<div class="eyebrow">#{a['rank']} · {e(a.get('industry'))}</div>
<h1>{e(a['name'])}</h1>
<p class="lede">{e(a['description'])}</p>
{"<p class='muted small'>Jobs: " + e(", ".join(jobs)) + "</p>" if jobs else ""}
{"<p class='muted small'>Listed on " + " · ".join(f'<a href="{e(l["url"])}" rel="nofollow noopener">{e(l["marketplace"])}</a>' + (f' ({e(l["usage"]["text"])})' if l.get("usage") else "") for l in a.get("marketplace_listings") or []) + ". The numbers are what each directory publishes.</p>" if a.get("marketplace_listings") else ""}
<p><strong>{a['score']} of 12</strong> checks found. Found means a quote on a public page.{coverage_line(a)}</p>
<table>{''.join(rows)}</table>
<p>{f'<a class="btn" href="{e(link)}" rel="noopener">Get it from the maker ›</a>' if link else ''}<a class="btn sec" href="/#agent-{e(a['id'])}">Rank history, reviews and sources ›</a></p>
<h2>Why it is on the list</h2>
<ul>{''.join(f'<li><span class="muted small">{e(m.get("source"))} · {e(m.get("date"))}</span><br><a href="{e(m.get("url"))}" rel="nofollow noopener">{e(m.get("title"))}</a></li>' for m in (a.get("mention_links") or [])[:8])}</ul>
<p class="muted small">Make this product? Email <a href="mailto:editor@valuedagentreseller.com">editor@valuedagentreseller.com</a> with a public page we missed. Evidence can change an answer; nothing else can.</p>
"""
    return shell(cfg, title=title, description=desc[:300], path=f"/p/{a['id']}", body=body, stamp=stamp)


def picks_html(issue, by_id, link_prefix="/p/", suffix=""):
    out = []
    for i, p in enumerate(issue.get("picks") or [], 1):
        a = by_id.get(p.get("agent"))
        if not a:
            continue
        link = a.get("url") or a.get("repo_url") or ""
        out.append(f"""<a class="pick pickc" href="{link_prefix}{e(a['id'])}{suffix}"><div class="n">{i}</div><div><b>{e(a['name'])}</b><span class="d">{e(a['description'])}</span><p>{e(p.get('note'))}</p><span class="m meta">{e(a.get('industry'))}{' · ' + e(host(link)) if link else ''}</span></div></a>""")
    return "".join(out)


def issue_body(issue, by_id, n_total, link_prefix, suffix, latest=True):
    num = f"Issue {issue.get('number')} · " if issue.get("number") else ""
    return f"""
<div class="eyebrow">{num}{e(nice(issue['date']))}{'' if latest else ' · <a href="/">Latest ›</a>'}</div>
<h1>{e(issue.get('title'))}</h1>
<p class="lede">{e(issue.get('intro'))}</p>
<section class="picks">{picks_html(issue, by_id, link_prefix, suffix)}</section>
<section class="sub subbox"><h2>Get the next five</h2><p>One email a week. Five products, one line on why each is in, nothing else. <a href="/#index">Sign up on the home page ›</a></p></section>
<p class="muted small" style="margin-top:32px;text-align:center">These five come from <a href="/#list">a list of {n_total}</a> that passed the gate this week. <a href="/#method">How the list is made and how the five are picked ›</a></p>
"""


def main():
    agents = load(SITE / "agents.json", [])
    run = load(SITE / "run.json", {"checks": [], "agents": []})
    jobs = load(SITE / "jobs.json", {"jobs": []})
    hist = load(SITE / "history.json", {})
    issues = load(DATA / "issues.json", {"issues": []})
    cfg = load(DATA / "site.json", {}) or {}
    if not agents:
        print("render: no site/agents.json, nothing to do", file=sys.stderr)
        return 1

    shutil.copy(DATA / "issues.json", SITE / "issues.json")
    shutil.copy(DATA / "site.json", SITE / "site.json")

    by_id = {a["id"]: a for a in agents}
    jobs_by_id = {j["id"]: j for j in jobs.get("jobs", [])}
    stamp = f"List published {nice(hist['latest'])}" if hist.get("latest") else ""
    origin = cfg.get("origin", "https://valuedagentreseller.com").rstrip("/")
    urls = [f"{origin}/"]

    pdir = SITE / "p"
    pdir.mkdir(exist_ok=True)
    keep = set()
    for a in agents:
        (pdir / f"{a['id']}.html").write_text(product_page(a, run, jobs_by_id, cfg, stamp, len(agents)))
        keep.add(f"{a['id']}.html")
        urls.append(f"{origin}/p/{a['id']}")
    for f in pdir.glob("*.html"):
        if f.name not in keep:
            f.unlink()

    idir = SITE / "issue"
    idir.mkdir(exist_ok=True)
    ordered = sorted(issues.get("issues", []), key=lambda x: x["date"], reverse=True)
    for i, it in enumerate(ordered):
        title = f"{it.get('title')} · {nice(it['date'])}"
        desc = (it.get("intro") or "")[:300]
        body = issue_body(it, by_id, len(agents), "/p/", "", latest=(i == 0))
        (idir / f"{it['date']}.html").write_text(shell(cfg, title=title, description=desc, path=f"/issue/{it['date']}", body=body, stamp=stamp))
        urls.append(f"{origin}/issue/{it['date']}")

    # the home page's static copy of the latest issue
    index = SITE / "index.html"
    html_ = index.read_text()
    if ordered and "<!--static-->" in html_ and "<!--/static-->" in html_:
        static = issue_body(ordered[0], by_id, len(agents), "/#agent-", "", latest=True)
        html_ = re.sub(r"<!--static-->.*?<!--/static-->", lambda m: "<!--static-->" + static + "<!--/static-->", html_, flags=re.S)
        index.write_text(html_)

    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{e(u)}</loc></url>\n" for u in urls) + "</urlset>\n")
    (SITE / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nDisallow: /next/\n\nSitemap: {origin}/sitemap.xml\n")
    print(f"render: {len(agents)} product pages, {len(ordered)} issue pages, sitemap with {len(urls)} urls")
    return 0


if __name__ == "__main__":
    sys.exit(main())
