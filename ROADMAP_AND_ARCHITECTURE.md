# 🗺️ Upgraded Product Roadmap, Wireframes & System Architecture
## Autonomous Multi-CMS Auto-Blogging, Social Media Auto-Poster & Backlink Suite

---

## 📋 1. Simple Overview of New Upgrades

We upgraded the architecture to include **Automated Social Media Syndication** for **Instagram, Facebook Pages, and Pinterest Pins**.

When an article is published to your blog or WordPress, the software automatically:
1. **Facebook Pages**: Posts the article teaser and direct blog link to your Facebook Page.
2. **Instagram**: Formats an article card image with hashtags and publishes it to your Instagram Business account via Instagram Graph API.
3. **Pinterest**: Creates a visual Pin pointing directly back to your blog article URL on your chosen Pinterest Board.

---

## 🏗️ 2. Core Upgraded Technical Architecture

```
                                  CONTENT CREATION
                                         │
                                         ▼
                          ┌─────────────────────────────┐
                          │    HYBRID CONTENT ENGINE    │
                          │   (AI LLM + RSS Curation)   │
                          └──────────────┬──────────────┘
                                         │
                                         ▼
                          ┌─────────────────────────────┐
                          │   MULTI-CMS PUBLISHER NET   │
                          │ (WordPress / Webhooks / SSG)│
                          └──────────────┬──────────────┘
                                         │
                  ┌──────────────────────┴──────────────────────┐
                  ▼                                             ▼
     ┌─────────────────────────────┐               ┌─────────────────────────────┐
     │   BACKLINK & AUDIT ENGINE   │               │   SOCIAL MEDIA AUTO-POSTER  │
     │  - DOM Link Verification    │               │  - Facebook Pages Feed API  │
     │  - Rel & Anchor Parsing     │               │  - Instagram Container API  │
     │  - Canonical Tag Generation │               │  - Pinterest Pins API v5    │
     └─────────────────────────────┘               └─────────────────────────────┘
```

---

## 🗓️ 3. Upgraded Phase-by-Phase Roadmap

```
  Phase 1: Core Modular Engine & DB Setup
  │  ├── Config & SQLite Database Schema (`seo_autoblog.db`)
  │  └── Static Site Generator Export (`published_posts/index.html`)
  │
  ▼
  Phase 2: Hybrid AI & RSS Content Generation
  │  ├── AI Keyword Article Writer (Structured H2/H3, Key Takeaways, FAQ)
  │  ├── RSS Feed Parsing & Summary Generator
  │  └── Contextual Anchor / Backlink Auto-Injector
  │
  ▼
  Phase 3: Multi-CMS Publishing Network
  │  ├── WordPress REST API v2 Dispatcher
  │  ├── Webhook Dispatcher (Zapier, Make, Ghost, Strapi)
  │  └── Static SSG Markdown Exporter (Hugo / Next.js / Jekyll)
  │
  ▼
  Phase 4: Social Media Auto-Poster (NEW)
  │  ├── Facebook Page Graph API Auto-Poster (`social_engine.py`)
  │  ├── Instagram Container & Publishing Graph API
  │  ├── Pinterest Pin Creator API v5
  │  └── Social Broadcast Logging & Retry Engine
  │
  ▼
  Phase 5: Backlink Suite & Retention Auditor
  │  ├── Real-time DOM Scraper (Verifies Status 200, rel="dofollow", Anchor Text)
  │  ├── Canonical Cross-Posting Markup Generator (Medium, Dev.to)
  │  └── Outreach Email Pitch Drafter
  │
  ▼
  Phase 6: Headless Execution & Deployment
     ├── CLI Control Tool (`cli.py`)
     ├── CRON Scheduler Setup (`crontab.sample`)
     └── Production Logs (`logs/autoblog.log`)
```

---

## 📲 4. How Social Auto-Posting Works Under the Hood

### 1. Facebook Pages API
* Sends HTTP POST to `https://graph.facebook.com/v18.0/{page_id}/feed`
* Transmits post caption, article URL preview card, and access token.

### 2. Instagram Graph API
* **Step 1 (Create Container)**: Posts image URL, caption, and hashtags to `https://graph.facebook.com/v18.0/{ig_user_id}/media`.
* **Step 2 (Publish Container)**: Dispatches `creation_id` to `https://graph.facebook.com/v18.0/{ig_user_id}/media_publish` to make the post live immediately.

### 3. Pinterest API v5
* Sends HTTP POST to `https://api.pinterest.com/v5/pins`
* Transmits target `board_id`, pin title, description, article destination link, and featured image URL.

---

## 🖥️ 5. Social Media Control Panel Wireframe

```text
===================================================================================
                        SOCIAL MEDIA AUTO-POSTER DASHBOARD
===================================================================================
  Connected Accounts:
  [ Facebook Page ]  Brand Page #1         Status: ACTIVE  (ID: 104829104)
  [ Instagram BG  ]  @OfficialBrand        Status: ACTIVE  (ID: 981028301)
  [ Pinterest Pin ]  Tech Tips Board       Status: ACTIVE  (ID: 391028401)

  Social Auto-Broadcast Log:
  [INSTAGRAM] "AI Automation Trends 2026" -> Success (Post ID: ig_9201)
  [FACEBOOK]  "AI Automation Trends 2026" -> Success (Post ID: fb_8103)
  [PINTEREST] "AI Automation Trends 2026" -> Success (Pin ID: pin_7301)
===================================================================================
```
