# ⚡ AutoBlog & Backlink Master Suite

A full-stack Python software platform for **Automated SEO Content Generation (Auto-Blogging)** and **Backlink Verification, Syndication & SEO Management**.

---

## 🌟 Key Features

### 1. 🤖 Auto-Blogging & Content Engine (`autoblog_engine.py`)
* **SEO Keyword Article Generator**: Creates fully structured, search-engine optimized articles complete with executive summaries, technical subsections, key takeaways, and FAQ sections.
* **RSS Feed Aggregator & Curation**: Continuously ingests external RSS news feeds and generates structured summary articles with source attribution.
* **Multi-Platform Direct Publishing**:
  * **Local Static Blog Generator**: Renders optimized HTML files with a dynamic index feed (`published_posts/index.html`).
  * **WordPress REST API v2**: Directly publishes drafts or live posts to external WordPress sites via WP Application Passwords.
  * **Webhook Integration**: Posts structured JSON payloads to Zapier, Make.com, or custom CMS endpoints.
* **Contextual Link Injection**: Automatically embeds contextual links and targeted anchor text inside generated articles.
* **Background Scheduler Thread**: Runs automated recurring content production and RSS curation pipelines in the background.

### 2. 🔗 Backlink Verification & Syndication Manager (`backlink_engine.py`)
* **Real-time Backlink Auditor**: Scrapes external target URLs to verify if your backlink exists, checking:
  * **HTTP Status Code** (e.g. 200 OK, 404 Not Found, 500 Server Error)
  * **Anchor Text** extraction
  * **Rel Tag Classification** (`dofollow` vs `nofollow` / `ugc` / `sponsored`)
* **Canonical Syndication Engine**: Generates cross-posting markup tags (`<link rel="canonical">` and RSS enclosures) to safely syndicate content across Medium, Substack, and Dev.to without duplicate content penalties.
* **Outreach Pitch Generator**: Builds personalized, high-converting guest post and link insertion outreach emails.

### 3. 🖥️ Interactive Web Dashboard (`app.py` & `templates/index.html`)
* Built with Flask and modern CSS UI.
* Visual metrics: Total Articles, Monitored Backlinks, Active Dofollow Ratio, and Feed Rules.
* Interactive execution forms for instant article generation, real-time backlink verification, background job rules, and outreach generation.

### 4. 💻 Command Line Utility (`cli.py`)
* Run headless operations for server environments, CRON jobs, or CI/CD scripts.

---

## 🚀 Quick Start Guide

### 1. Install Dependencies
```bash
pip install flask requests beautifulsoup4 feedparser
```

### 2. Launch Web Dashboard
Run the web application:
```bash
python3 app.py
```
Open your browser and navigate to: **`http://localhost:5000`**

### 3. CLI Commands

#### Generate & Publish an Article
```bash
# Publish locally:
python3 cli.py generate --keyword "AI Content Automation" --category "Technology" --platform local

# Publish directly to WordPress:
python3 cli.py generate --keyword "Cloud Security 2026" --category "Security" --platform wordpress \
  --wp-url "https://myblog.com" --wp-user "admin" --wp-pass "xxxx xxxx xxxx xxxx"
```

#### Verify a Backlink
```bash
python3 cli.py verify-link --page "https://example.com" --my-url "https://iana.org" --site-name "Partner Domain"
```

#### Re-audit All Backlinks
```bash
python3 cli.py audit-links
```

---

## 📂 Project Architecture

```
/home/user/
├── app.py                  # Main Flask Web Server & API Endpoints
├── autoblog_engine.py      # Content Generation, RSS Parsing, WordPress & Webhook Publishers
├── backlink_engine.py     # Backlink Verification Scraper, Outreach & Syndication Module
├── cli.py                  # Command-Line Utility for Headless Automation
├── seo_autoblog.db         # SQLite Database (Stores posts, backlinks, outreach, sources)
├── published_posts/        # Static HTML Blog Output & Index Page
│   └── index.html
├── templates/
│   └── index.html          # Web Dashboard UI Template
└── README.md               # Complete Documentation & Usage Guide
```

---

## 🔒 WordPress Integration Setup

To allow the AutoBlog engine to auto-publish directly to your WordPress site:
1. Log in to your WordPress Dashboard.
2. Go to **Users** -> **Profile**.
3. Scroll down to **Application Passwords**.
4. Type an Application Name (e.g., `AutoBlog Engine`) and click **Add New Application Password**.
5. Copy the generated 24-character password and enter it into the AutoBlog Dashboard or CLI settings.

---

## 📜 Ethical SEO & Content Syndication Guidelines
* **Canonical Attribution**: Always use the generated `<link rel="canonical" href="...">` markup when syndicating articles to external sites to preserve domain authority.
* **Outreach Compliance**: Utilize the Outreach Pitch Generator for organic link building through value-added content rather than spammy comment automation.
