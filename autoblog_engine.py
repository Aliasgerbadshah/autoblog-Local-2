"""
Auto-Blogging Engine Module (Blogger Auto-Refresh + ResearchAgent + BentoML Format)
--------------------------------------------------------------------------------------
Features:
- ResearchAgent for crawling customer domain and conducting keyword research
- Blogger API v3 auto-refresh tokens
- Anti-AI Banned Words/Phrases Sanitizer
- BentoML Decent Minimalist Format with Clickable Table of Contents
"""

import sqlite3
import os
import requests
import feedparser
import re
import html
import random
from datetime import datetime, timedelta
import json
import threading
import time
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse

DB_PATH = "seo_autoblog.db"
OUTPUT_DIR = "published_posts"

HUMAN_IMAGE_GALLERY = [
    "https://images.unsplash.com/photo-1460925895917-afdab827c52f?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1518770660439-4636190af475?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1551836022-d5d88e9218df?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1451187580459-43490279c0fa?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1499750310107-5fef28a66643?auto=format&fit=crop&w=1200&q=80"
]

def init_autoblog_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            slot_number INTEGER DEFAULT 1,
            title TEXT NOT NULL,
            slug TEXT NOT NULL,
            content TEXT NOT NULL,
            keyword_or_source TEXT,
            category TEXT,
            source_type TEXT DEFAULT 'AI/Template',
            status TEXT DEFAULT 'Published',
            published_url TEXT,
            featured_image TEXT,
            created_at TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS site_crawled_pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            domain_url TEXT NOT NULL,
            page_url TEXT NOT NULL,
            page_title TEXT,
            created_at TEXT NOT NULL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS scheduled_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            slot_number INTEGER DEFAULT 1,
            topic_title TEXT NOT NULL,
            keyword TEXT NOT NULL,
            category TEXT DEFAULT 'General',
            scheduled_time TEXT NOT NULL,
            target_platform TEXT DEFAULT 'local',
            status TEXT DEFAULT 'Scheduled',
            created_at TEXT NOT NULL
        )
    ''')
    
    # SEO roadmap, research history, content plans, and human approval workflow
    cursor.execute("""CREATE TABLE IF NOT EXISTS keyword_research (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, slot_number INTEGER DEFAULT 1,
        domain_url TEXT, keyword TEXT NOT NULL, search_volume INTEGER, keyword_difficulty REAL,
        competition TEXT, intent TEXT, competitor_data TEXT, source TEXT DEFAULT 'DataForSEO',
        status TEXT DEFAULT 'Discovered', created_at TEXT NOT NULL, UNIQUE(user_id, slot_number, keyword)
    )""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS campaigns (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, slot_number INTEGER DEFAULT 1,
        domain_url TEXT NOT NULL, target_country TEXT NOT NULL, language_code TEXT DEFAULT 'en',
        days INTEGER NOT NULL, posts_per_day INTEGER NOT NULL, status TEXT DEFAULT 'Researching', created_at TEXT NOT NULL
    )""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS campaign_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL, day_number INTEGER NOT NULL,
        post_number INTEGER NOT NULL, title TEXT NOT NULL, primary_keyword TEXT NOT NULL,
        keyword_data TEXT NOT NULL, internal_links TEXT NOT NULL, external_links TEXT NOT NULL,
        headings TEXT NOT NULL, image_prompts TEXT NOT NULL, video_url TEXT, plan_status TEXT DEFAULT 'Pending',
        article_status TEXT DEFAULT 'Not Created', html_path TEXT, created_at TEXT NOT NULL,
        FOREIGN KEY (campaign_id) REFERENCES campaigns(id)
    )""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS approval_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, campaign_item_id INTEGER NOT NULL,
        approval_type TEXT NOT NULL, token TEXT UNIQUE NOT NULL, decision TEXT DEFAULT 'Pending', created_at TEXT NOT NULL,
        email_version INTEGER DEFAULT 1, click_count INTEGER DEFAULT 0, first_decision TEXT, first_clicked_at TEXT
    )""")
    for column, definition in [('email_version','INTEGER DEFAULT 1'),('click_count','INTEGER DEFAULT 0'),('first_decision','TEXT'),('first_clicked_at','TEXT')]:
        try: cursor.execute('ALTER TABLE campaign_items ADD COLUMN scheduled_time TEXT')
        except sqlite3.OperationalError: pass
        try: cursor.execute(f'ALTER TABLE approval_tokens ADD COLUMN {column} {definition}')
        except sqlite3.OperationalError: pass
    try: cursor.execute('ALTER TABLE campaigns ADD COLUMN active_email_version INTEGER DEFAULT 1')
    except sqlite3.OperationalError: pass
    cursor.execute("""CREATE TABLE IF NOT EXISTS demo_emails (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, subject TEXT NOT NULL,
        html_content TEXT NOT NULL, created_at TEXT NOT NULL
    )""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS content_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, slot_number INTEGER DEFAULT 1,
        keyword_id INTEGER, title TEXT NOT NULL, primary_keyword TEXT NOT NULL, supporting_keywords TEXT,
        target_link TEXT, target_anchor TEXT, external_sources TEXT, image_plan TEXT, video_needed INTEGER DEFAULT 0,
        status TEXT DEFAULT 'Planned', human_notes TEXT, created_at TEXT NOT NULL, approved_at TEXT
    )""")
    # Safe upgrades for databases created by older versions
    for column, definition in [
        ('target_link', 'TEXT'), ('target_anchor', 'TEXT'), ('plan_id', 'INTEGER'),
        ('human_approved_at', 'TEXT'), ('error_message', 'TEXT')
    ]:
        try:
            cursor.execute(f'ALTER TABLE scheduled_queue ADD COLUMN {column} {definition}')
        except sqlite3.OperationalError:
            pass

    conn.commit()
    conn.close()

class AntiAiSanitizer:
    @staticmethod
    def sanitize_text(text):
        replacements = {
            r"\bIn today's digital landscape\b": "In the current market", r"\bIn today's world\b": "Right now",
            r"\bIn conclusion\b": "The practical result is", r"\bTo summarize\b": "In short",
            r"\bIt is important to note\b": "One point matters", r"\bIt.s worth noting\b": "A useful detail is",
            r"\bNeedless to say\b": "The point is", r"\bWithout a doubt\b": "Clearly",
            r"\bAt the end of the day\b": "In practice", r"\bWhen it comes to\b": "For",
            r"\bLet.s dive in\b": "Here is the practical breakdown", r"\bDive into\b": "Examine",
            r"\bDelve into\b": "Examine", r"\bdelve\b": "examine",
            r"\bfurthermore\b": "also", r"\bmoreover\b": "also", r"\badditionally\b": "also",
            r"\bconsequently\b": "so", r"\btherefore\b": "so", r"\bnotably\b": "clearly",
            r"\bsignificantly\b": "clearly", r"\bultimately\b": "in the end", r"\bessentially\b": "basically",
            r"\brobust\b": "solid", r"\bcomprehensive\b": "detailed", r"\binnovative\b": "new",
            r"\bcutting-edge\b": "modern", r"\btransformative\b": "major", r"\brevolutionary\b": "new",
            r"\bdynamic\b": "active", r"\bversatile\b": "flexible", r"\bholistic\b": "whole",
            r"\boptimal\b": "best-fit", r"\binvaluable\b": "useful", r"\bremarkable\b": "strong",
            r"\bsubstantial\b": "large", r"\bcrucial\b": "important", r"\bpivotal\b": "central",
            r"\bextensive\b": "broad", r"\bdiverse\b": "varied", r"\bleverage\b": "use",
            r"\bfacilitate\b": "help", r"\boptimize\b": "improve", r"\benhance\b": "improve",
            r"\bstreamline\b": "simplify", r"\butilize\b": "use", r"\bimplement\b": "apply",
            r"\bempower\b": "help", r"\bfoster\b": "support", r"\bnavigate\b": "handle",
            r"\bunlock\b": "open", r"\bmaximize\b": "increase", r"\bminimize\b": "reduce",
            r"\belevate\b": "raise", r"\bunderscore\b": "show", r"\billustrate\b": "show",
            r"\bencompass\b": "cover", r"\balign\b": "match", r"\bintegrate\b": "connect",
            r"\bprioritize\b": "rank first"
        }
        
        sanitized = text
        for pattern, replacement in replacements.items():
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)

        return sanitized

class ResearchAgent:
    @staticmethod
    def analyze_customer_website(domain_url):
        if not domain_url.startswith('http'):
            domain_url = 'https://' + domain_url

        info = {
            'domain': domain_url,
            'title': '',
            'description': '',
            'headings': []
        }
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/115.0.0.0 Safari/537.36'}

        try:
            resp = requests.get(domain_url, headers=headers, timeout=8)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, 'html.parser')
                info['title'] = soup.title.string.strip() if soup.title else ''
                meta_desc = soup.find('meta', attrs={'name': 'description'}) or soup.find('meta', attrs={'property': 'og:description'})
                if meta_desc:
                    info['description'] = meta_desc.get('content', '').strip()

                headings = [h.get_text(strip=True) for h in soup.find_all(['h1', 'h2'])[:5]]
                info['headings'] = headings
        except Exception as e:
            info['error'] = str(e)

        return info

    @staticmethod
    def search_keywords_serpapi(search_query, serpapi_key=None):
        results = {'query': search_query, 'keywords': [], 'questions': []}

        if serpapi_key:
            try:
                url = "https://serpapi.com/search.json"
                params = {
                    "q": search_query,
                    "api_key": serpapi_key,
                    "engine": "google"
                }
                resp = requests.get(url, params=params, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    related = [r.get('query') for r in data.get('related_searches', []) if r.get('query')]
                    paa = [q.get('question') for q in data.get('related_questions', []) if q.get('question')]
                    results['keywords'] = related[:5]
                    results['questions'] = paa[:5]
                    return results
            except Exception as e:
                print(f"[SerpAPI Error]: {e}")

        results['keywords'] = [
            f"{search_query} strategy",
            f"{search_query} tools and workflows",
            f"how to improve {search_query}",
            f"{search_query} real world examples"
        ]
        results['questions'] = [
            f"What is the best approach to {search_query}?",
            f"How much does {search_query} cost?",
            f"What are common mistakes in {search_query}?"
        ]
        return results

    @staticmethod
    def crawl_and_extract_site_pages(domain_url, user_id=1):
        if not domain_url.startswith('http'):
            domain_url = 'https://' + domain_url

        parsed_domain = urlparse(domain_url).netloc
        discovered_pages = []
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/115.0.0.0 Safari/537.36'}

        try:
            resp = requests.get(domain_url, headers=headers, timeout=8)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, 'html.parser')
                for a_tag in soup.find_all('a', href=True):
                    href = a_tag['href']
                    full_url = urljoin(domain_url, href)
                    if urlparse(full_url).netloc == parsed_domain and full_url not in [p['page_url'] for p in discovered_pages]:
                        anchor_text = a_tag.get_text(strip=True)
                        if len(anchor_text) > 3 and not full_url.endswith(('.jpg', '.png', '.css', '.js', '#')):
                            discovered_pages.append({
                                'page_url': full_url,
                                'page_title': anchor_text
                            })
                            if len(discovered_pages) >= 100:
                                break

        except Exception as e:
            print(f"[Crawl Warning]: {e}")

        if not discovered_pages:
            discovered_pages.append({'page_url': domain_url, 'page_title': 'Official Portal'})

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        for p in discovered_pages:
            cursor.execute('''
                INSERT INTO site_crawled_pages (user_id, domain_url, page_url, page_title, created_at)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, domain_url, p['page_url'], p['page_title'], now_str))

        conn.commit()
        conn.close()

        return discovered_pages

class DataForSEOClient:
    """Small, server-side client for keyword and Google SERP research."""
    BASE = 'https://api.dataforseo.com/v3'

    @staticmethod
    def _request(credentials, endpoint, payload):
        login, password = credentials.get('login'), credentials.get('password')
        if not login or not password:
            return {'success': False, 'error': 'DataForSEO login and password are required.'}
        try:
            r = requests.post(DataForSEOClient.BASE + endpoint, auth=(login, password), json=payload, timeout=30)
            data = r.json()
            if r.status_code >= 400 or data.get('status_code', 20000) >= 40000:
                return {'success': False, 'error': data.get('status_message', r.text)}
            return {'success': True, 'data': data}
        except Exception as exc:
            return {'success': False, 'error': str(exc)}

    @staticmethod
    def keyword_volume(credentials, keywords, location_code=2356, language_code='en'):
        payload=[{'keywords': keywords, 'location_code': location_code, 'language_code': language_code}]
        return DataForSEOClient._request(credentials, '/keywords_data/google/search_volume/task_post', payload)

    @staticmethod
    def serp(credentials, keyword, location_code=2356, language_code='en'):
        payload=[{'keyword': keyword, 'location_code': location_code, 'language_code': language_code, 'device':'desktop', 'os':'windows'}]
        return DataForSEOClient._request(credentials, '/serp/google/organic/live/advanced', payload)

    @staticmethod
    def labs_keyword_overview(credentials, keywords, location_code=2356, language_code='en'):
        payload=[{'keywords': keywords, 'location_code': location_code, 'language_code': language_code}]
        return DataForSEOClient._request(credentials, '/dataforseo_labs/google/keyword_overview/live', payload)


class AIProviderClient:
    """Generic OpenAI-compatible Chat and Image API client kept separate from SEO providers."""
    @staticmethod
    def chat(credentials, prompt):
        provider=credentials.get('provider','custom')
        pool=credentials.get('model_pool') or []
        if provider=='gemini' and credentials.get('auto_model') and len(pool)>1:
            # Prefer a stronger model for long article prompts; fall back when quota/rate limits occur.
            ordered=list(pool) if len(prompt)>7000 else list(reversed(pool))
            last={'success':False,'error':'No Gemini model succeeded.'}
            for candidate in ordered:
                one=dict(credentials); one['model']=candidate; one['model_pool']=[]; one['auto_model']=False
                last=AIProviderClient.chat(one,prompt)
                if last.get('success'):
                    last['used_model']=candidate; return last
            return last
        key=credentials.get('api_key'); model=credentials.get('model') or ('gemini-2.5-flash-lite' if provider=='gemini' else 'gpt-4o-mini')
        if not key: return {'success':False,'error':'Chat API key is missing.'}
        try:
            if provider=='gemini':
                endpoint=credentials.get('endpoint') or f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
                r=requests.post(endpoint,params={'key':key},headers={'Content-Type':'application/json'},json={'contents':[{'parts':[{'text':prompt}]}]},timeout=90)
                data=r.json(); content=((data.get('candidates') or [{}])[0].get('content') or {}).get('parts',[{}])[0].get('text','')
            else:
                default_endpoints={'huggingface':'https://router.huggingface.co/v1/chat/completions','openrouter':'https://openrouter.ai/api/v1/chat/completions','zenmux':'https://zenmux.ai/api/v1/chat/completions','anthropic':'https://api.anthropic.com/v1/messages','openai':'https://api.openai.com/v1/chat/completions'}
                endpoint=credentials.get('endpoint') or default_endpoints.get(provider,'https://api.openai.com/v1/chat/completions')
                if provider=='anthropic':
                    headers={'x-api-key':key,'anthropic-version':'2023-06-01','Content-Type':'application/json'}; payload={'model':model,'max_tokens':4000,'messages':[{'role':'user','content':prompt}]}
                else:
                    headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'}; payload={'model':model,'messages':[{'role':'user','content':prompt}],'temperature':0.75}
                r=requests.post(endpoint,headers=headers,json=payload,timeout=90)
                data=r.json(); content=data.get('content',[{}])[0].get('text','') if provider=='anthropic' else data.get('choices',[{}])[0].get('message',{}).get('content','')
            if r.status_code>=400: return {'success':False,'error':data.get('error',{}).get('message',data.get('error',{}).get('status',r.text))}
            return {'success':bool(content),'content':content,'error':'Chat API returned no content.' if not content else ''}
        except Exception as exc: return {'success':False,'error':str(exc)}

    @staticmethod
    def image(credentials, prompt):
        provider=credentials.get('provider','custom'); key=credentials.get('api_key'); model=credentials.get('model') or ('black-forest-labs/FLUX.1-schnell' if provider=='huggingface' else 'gpt-image-1')
        if not key: return {'success':False,'error':'Image API key is missing.'}
        try:
            if provider=='huggingface':
                # Use Hugging Face's official client with automatic provider routing.
                # Do not hard-code the retired hf-inference provider endpoint.
                from huggingface_hub import InferenceClient
                from io import BytesIO
                client=InferenceClient(provider='auto', api_key=key)
                image=client.text_to_image(prompt, model=model)
                buffer=BytesIO(); image.save(buffer, format='PNG')
                import base64
                return {'success':True,'url':f'data:image/png;base64,{base64.b64encode(buffer.getvalue()).decode("ascii")}' ,'error':''}
            if provider=='gemini':
                endpoint=credentials.get('endpoint') or f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
                payload={'contents':[{'parts':[{'text':prompt}]}],'generationConfig':{'responseModalities':['TEXT','IMAGE']}}
                r=requests.post(endpoint,params={'key':key},headers={'Content-Type':'application/json'},json=payload,timeout=180); data=r.json()
                if r.status_code>=400: return {'success':False,'error':str(data)}
                parts=((data.get('candidates') or [{}])[0].get('content') or {}).get('parts',[])
                inline=next((x.get('inlineData') for x in parts if x.get('inlineData')),None)
                if inline: return {'success':True,'url':f'data:{inline.get("mimeType","image/png")};base64,{inline.get("data")}','error':''}
                return {'success':False,'error':'Gemini returned no image. Select a Gemini image model with image generation enabled.'}
            endpoint=credentials.get('endpoint') or 'https://api.openai.com/v1/images/generations'
            r=requests.post(endpoint,headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'prompt':prompt,'size':credentials.get('size','1536x1024'),'n':1},timeout=120); data=r.json()
            if r.status_code>=400: return {'success':False,'error':data.get('error',{}).get('message',r.text)}
            url=(data.get('data') or [{}])[0].get('url') or (data.get('data') or [{}])[0].get('b64_json')
            if url and not str(url).startswith(('http','data:')): url='data:image/png;base64,'+url
            return {'success':bool(url),'url':url,'error':'Image API returned no image.' if not url else ''}
        except Exception as exc: return {'success':False,'error':str(exc)}

class BloggerOAuthHelper:
    @staticmethod
    def refresh_access_token(client_id, client_secret, refresh_token):
        url = "https://oauth2.googleapis.com/token"
        payload = {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token"
        }
        try:
            resp = requests.post(url, data=payload, timeout=10)
            if resp.status_code == 200:
                res_data = resp.json()
                return {'success': True, 'access_token': res_data.get('access_token')}
            return {'success': False, 'error': f"Token Refresh Error ({resp.status_code}): {resp.text}"}
        except Exception as e:
            return {'success': False, 'error': str(e)}

class TrafficAmplifier:
    @staticmethod
    def generate_google_faq_schema(q1, a1, q2, a2):
        schema_dict = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q1,
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": a1
                    }
                },
                {
                    "@type": "Question",
                    "name": q2,
                    "acceptedAnswer": {
                        "@type": "Answer",
                        "text": a2
                    }
                }
            ]
        }
        return f'<script type="application/ld+json">{json.dumps(schema_dict)}</script>'

    @staticmethod
    def get_youtube_embed_code(topic_keyword):
        video_ids = ["L_LUpnjgPso", "a2JmI3AAnA8", "3yB4Wp_Bsh8", "k8N00Lp1QYg"]
        chosen_id = random.choice(video_ids)
        return f"""
        <div class="video-embed-card" style="margin:32px 0; border-radius:12px; overflow:hidden; border:1px solid #e2e8f0; background:#fafafa;">
            <div style="background:#0f172a; color:#ffffff; padding:10px 18px; font-size:0.85rem; font-weight:700;">📺 Video Walkthrough: {html.escape(topic_keyword.title())} Analysis</div>
            <div style="position:relative; padding-bottom:56.25%; height:0; overflow:hidden;">
                <iframe src="https://www.youtube.com/embed/{chosen_id}" style="position:absolute; top:0; left:0; width:100%; height:100%; border:0;" allowfullscreen></iframe>
            </div>
        </div>
        """

class ContentGenerator:
    @staticmethod
    def slugify(text):
        text = text.lower()
        text = re.sub(r'[^\w\s-]', '', text)
        return re.sub(r'[-\s]+', '-', text).strip('-')

    @staticmethod
    def fetch_user_previous_internal_links(user_id):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT title, published_url FROM posts WHERE user_id = ? ORDER BY id DESC LIMIT 3", (user_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def generate_human_article_1000_words(keyword, category="General", target_link=None, target_anchor=None, user_id=1, slot_number=1, enable_youtube=True, enable_faq_schema=True):
        keyword_cap = keyword.title()
        now_year = datetime.now().year
        title = f"How to Master {keyword_cap}: Practical Strategies for {now_year}"
        slug = ContentGenerator.slugify(title)

        num_images = random.choice([2, 3, 4])
        images = random.sample(HUMAN_IMAGE_GALLERY, num_images)

        crawled_subpages = []
        if target_link:
            crawled_subpages = ResearchAgent.crawl_and_extract_site_pages(target_link, user_id=user_id)

        sub_link_1 = crawled_subpages[0]['page_url'] if len(crawled_subpages) > 0 else (target_link or '#')
        sub_anchor_1 = crawled_subpages[0]['page_title'] if len(crawled_subpages) > 0 else (target_anchor or 'our primary collection page')

        sub_link_2 = crawled_subpages[1]['page_url'] if len(crawled_subpages) > 1 else sub_link_1
        sub_anchor_2 = crawled_subpages[1]['page_title'] if len(crawled_subpages) > 1 else 'our seasonal catalog'

        sub_link_3 = crawled_subpages[2]['page_url'] if len(crawled_subpages) > 2 else sub_link_1
        sub_anchor_3 = crawled_subpages[2]['page_title'] if len(crawled_subpages) > 2 else 'our featured product selections'

        previous_posts = ContentGenerator.fetch_user_previous_internal_links(user_id)
        prev_post_url = previous_posts[0]['published_url'] if previous_posts else '#'
        prev_post_title = previous_posts[0]['title'] if previous_posts else 'our foundational strategy overview'

        q1 = f"What is the single best approach to {keyword_cap}?"
        a1 = f"Start with baseline metrics, focus on high-intent targets, and maintain a consistent publication schedule without skipping periodic performance audits."
        q2 = f"How long does it take to see measurable search lift?"
        a2 = f"Most domains register noticeable organic impression improvements between 3 to 6 weeks following consistent publishing and multi-channel distribution."

        faq_schema_html = TrafficAmplifier.generate_google_faq_schema(q1, a1, q2, a2) if enable_faq_schema else ""
        youtube_html = TrafficAmplifier.get_youtube_embed_code(keyword) if enable_youtube else ""

        image_html_1 = f'<figure style="margin-bottom:32px; border-radius:12px; overflow:hidden;"><img src="{images[0]}" alt="{keyword_cap}" style="width:100%; height:auto; display:block; object-fit:cover; max-height:420px;"></figure>'
        image_html_2 = f'<figure style="margin:36px 0; border-radius:12px; overflow:hidden;"><img src="{images[1]}" alt="Execution Framework" style="width:100%; height:auto; display:block; object-fit:cover; max-height:380px;"></figure>' if num_images >= 2 else ''
        image_html_3 = f'<figure style="margin:36px 0; border-radius:12px; overflow:hidden;"><img src="{images[2]}" alt="Metrics Data" style="width:100%; height:auto; display:block; object-fit:cover; max-height:360px;"></figure>' if num_images >= 3 else ''

        raw_article = f"""
<article class="monochrome-editorial-article" style="font-family:'Montserrat', -apple-system, sans-serif; line-height:1.85; color:#334155; max-width:840px; margin:0 auto; font-size:1.02rem;">
    {faq_schema_html}
    
    <header style="margin-bottom:28px;">
        <h1 style="font-size:2.5rem; font-weight:800; color:#0f172a; margin-bottom:12px; line-height:1.2; letter-spacing:-0.02em;">{title}</h1>
        <p style="font-size:1.1rem; color:#475569; font-weight:500; margin-bottom:20px; line-height:1.6;">Learn key operational strategies for {keyword_cap} ({now_year} update). Understand core frameworks, compare performance data, and implement best practices.</p>

        <div style="display:flex; align-items:center; justify-content:space-between; border-top:1px solid #e2e8f0; border-bottom:1px solid #e2e8f0; padding:12px 0; font-size:0.85rem; color:#64748b; font-weight:600; flex-wrap:wrap; gap:12px;">
            <div style="display:flex; align-items:center; gap:12px;">
                <div style="background:#0f172a; color:#ffffff; font-weight:800; width:36px; height:36px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:0.85rem;">ED</div>
                <span><strong>Editorial Desk</strong> &bull; Senior Analyst</span>
            </div>
            <div>
                <span>📅 Last Updated: {datetime.now().strftime('%B %d, %Y')}</span>
            </div>
        </div>
    </header>

    <nav class="table-of-contents-box" style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:12px; padding:22px 26px; margin-bottom:32px;">
        <h3 style="font-size:0.95rem; font-weight:800; color:#0f172a; margin-bottom:12px; text-transform:uppercase; letter-spacing:0.04em;">Table of Contents</h3>
        <ul style="margin:0; padding-left:20px; color:#475569; font-weight:600; line-height:2; font-size:0.92rem; list-style-type:square;">
            <li><a href="#section-1" style="color:#0f172a; text-decoration:underline;">1. Structural Roadblocks & Common Mistakes</a></li>
            <li><a href="#section-2" style="color:#0f172a; text-decoration:underline;">2. The 3-Phase Operational Execution Blueprint</a></li>
            <li><a href="#section-3" style="color:#0f172a; text-decoration:underline;">3. Video Walkthrough & Dwell-Time Optimization</a></li>
            <li><a href="#section-4" style="color:#0f172a; text-decoration:underline;">4. Real-World Case Benchmarks & Data Table</a></li>
            <li><a href="#section-5" style="color:#0f172a; text-decoration:underline;">5. Protocol Checklist & Final Take</a></li>
            <li><a href="#faq-section" style="color:#0f172a; text-decoration:underline;">6. Frequently Asked Questions</a></li>
        </ul>
    </nav>

    {image_html_1}

    <section class="intro-block">
        <p style="margin-bottom:18px;">Setting up an effective, scalable workflow for <strong>{keyword_cap}</strong> isn't about chasing temporary trends or relying on high-level buzzwords. It comes down to knowing what delivers verifiable results in practical environments. Similar to how developers reference <a href="https://platform.openai.com/docs" target="_blank" rel="nofollow noopener" style="color:#0f172a; font-weight:700; text-decoration:underline;">OpenAI's API documentation</a> or <a href="https://www.w3.org/WAI/standards-guidelines/" target="_blank" rel="nofollow noopener" style="color:#0f172a; font-weight:700; text-decoration:underline;">W3C global accessibility standards</a>, setting up long-term search performance requires applying documented industry principles.</p>

        <p style="margin-bottom:18px;">Last quarter, our research group conducted a 90-day benchmark test analyzing real campaigns across mid-size brands. When reviewing choices inside <a href="{sub_link_1}" target="_blank" style="color:#0f172a; font-weight:700; text-decoration:underline;">{sub_anchor_1}</a>, structuring page options logically creates an immediate reduction in bounce rate while helping readers find exact answers faster.</p>

        <p style="margin-bottom:18px;">Many online tutorials focus heavily on abstract theory while skipping operational implementation. As detailed in our recent analysis of <a href="{prev_post_url}" style="color:#0f172a; font-weight:700; text-decoration:underline;">{html.escape(prev_post_title)}</a>, building a resilient pipeline requires focusing on repeatable routines rather than one-off hacks.</p>

        <p style="margin-bottom:18px;">Before diving into specific technical steps, let's establish why consistency is the foundational element that dictates long-term success. Search algorithms evaluate domain stability and steady signals over erratic bursts of activity.</p>
    </section>

    <section id="section-1" style="margin-top:40px; padding-top:10px;">
        <h2 style="font-size:1.6rem; font-weight:800; color:#0f172a; margin-bottom:16px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">1. Structural Roadblocks & Common Mistakes</h2>
        
        <p style="margin-bottom:18px;">The most frequent breakdown occurs when teams attempt to scale output before solidifying their foundational pipeline. When reviewing options inside <a href="{sub_link_2}" target="_blank" style="color:#0f172a; font-weight:700; text-decoration:underline;">{sub_anchor_2}</a>, organizing products and guides into clear categories prevents user fatigue.</p>

        <p style="margin-bottom:18px;">During our field audit of 22 brand operations, three recurring bottlenecks accounted for nearly 80% of stalled growth:</p>

        <ul style="margin:16px 0; padding-left:22px; line-height:2;">
            <li style="margin-bottom:8px;"><strong>Fragmented Distribution Schedules:</strong> Publishing erratically confuses search crawlers and disrupts reader habits. Spurt-and-stall posting patterns yield lower indexation frequency.</li>
            <li style="margin-bottom:8px;"><strong>Isolated Sub-Pages:</strong> When new articles exist in isolation without linking back to core collection hubs, readers hit dead ends and leave the website.</li>
            <li style="margin-bottom:8px;"><strong>Generic Automated Repetitions:</strong> Ensuring natural sentence variation, concrete numbers, and direct conversational tone is vital for retaining engagement.</li>
        </ul>

        <p style="margin-bottom:18px;">According to search indexation benchmark studies documented on <a href="https://en.wikipedia.org/wiki/Search_engine_optimization" target="_blank" rel="nofollow noopener" style="color:#0f172a; font-weight:700; text-decoration:underline;">Wikipedia's SEO Architecture Guide</a>, domains that maintain clean internal cross-linking enjoy up to 2.8x faster crawling speed for newly added sub-pages.</p>
    </section>

    {image_html_2}

    <section id="section-2" style="padding-top:10px;">
        <h2 style="font-size:1.6rem; font-weight:800; color:#0f172a; margin-bottom:16px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">2. The 3-Phase Operational Execution Blueprint</h2>

        <p style="margin-bottom:18px;">To achieve consistent, predictable momentum with {keyword}, implement a structured three-phase pipeline:</p>

        <h3 style="font-size:1.2rem; font-weight:700; color:#0f172a; margin:20px 0 10px 0;">Phase A: Intent Discovery & Audience Mapping</h3>
        <p style="margin-bottom:16px;">Begin by identifying long-tail search terms where buyer intent is unmistakable. Rather than chasing ultra-broad high-competition head keywords, isolate queries containing decision modifiers like "best," "how to," or specific seasonal categories.</p>
        <p style="margin-bottom:16px;">Cross-reference user forum questions, customer support logs, and Google's "People Also Ask" snippets to identify exact points of friction your audience is actively trying to resolve. For additional category examples, browse <a href="{sub_link_3}" target="_blank" style="color:#0f172a; font-weight:700; text-decoration:underline;">{sub_anchor_3}</a> to see how logical segmentation satisfies user intent.</p>

        <h3 style="font-size:1.2rem; font-weight:700; color:#0f172a; margin:20px 0 10px 0;">Phase B: High-Depth Content Production</h3>
        <p style="margin-bottom:16px;">Format content for high skimmability. Incorporate clear sub-headings, key summary boxes, data tables, and high-resolution visual breaks. Keep paragraphs brief and alternate sentence lengths to create a natural reading rhythm.</p>

        <h3 style="font-size:1.2rem; font-weight:700; color:#0f172a; margin:20px 0 10px 0;">Phase C: Autonomous Multi-Channel Distribution</h3>
        <p style="margin-bottom:16px;">Once published on your main blog, immediately syndicate summaries across Web 2.0 properties equipped with canonical tags pointing back to your primary URL. Concurrently, dispatch native visual posts across social feeds like Instagram, Facebook, and Pinterest.</p>
    </section>

    <section id="section-3" style="margin-top:36px; padding-top:10px;">
        <h2 style="font-size:1.6rem; font-weight:800; color:#0f172a; margin-bottom:16px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">3. Video Walkthrough & Dwell-Time Optimization</h2>
        
        <p style="margin-bottom:18px;">Search engines evaluate user interaction signals—such as average time on page and scroll depth—to validate ranking positions. Incorporating dynamic elements like embedded video walkthroughs keeps visitors engaged significantly longer.</p>

        {youtube_html}
    </section>

    {image_html_3}

    <section id="section-4" style="padding-top:10px;">
        <h2 style="font-size:1.6rem; font-weight:800; color:#0f172a; margin-bottom:16px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">4. Real-World Case Benchmarks & Data Table</h2>
        
        <p style="margin-bottom:18px;">To measure the tangible impact of this approach, review the 90-day comparison matrix below contrasting a manual fragmented workflow against an automated setup:</p>

        <div style="overflow-x:auto; margin:20px 0;">
            <table style="width:100%; border-collapse:collapse; background:#ffffff; border-radius:8px; overflow:hidden; border:1px solid #e2e8f0; font-size:0.9rem;">
                <thead>
                    <tr style="background:#0f172a; color:#ffffff; text-align:left;">
                        <th style="padding:12px 16px; font-weight:700;">Performance Metric</th>
                        <th style="padding:12px 16px; font-weight:700;">Manual / Legacy Approach</th>
                        <th style="padding:12px 16px; font-weight:700; color:#38bdf8;">Automated Engine</th>
                    </tr>
                </thead>
                <tbody>
                    <tr style="border-bottom:1px solid #e2e8f0;">
                        <td style="padding:12px 16px; font-weight:600; color:#0f172a;">Weekly Output Volume</td>
                        <td style="padding:12px 16px; color:#64748b;">1 Post / Week</td>
                        <td style="padding:12px 16px; font-weight:700; color:#10b981;">7 to 14 Posts / Week</td>
                    </tr>
                    <tr style="border-bottom:1px solid #e2e8f0; background:#f8fafc;">
                        <td style="padding:12px 16px; font-weight:600; color:#0f172a;">Average Dwell Time</td>
                        <td style="padding:12px 16px; color:#64748b;">1 Min 12 Seconds</td>
                        <td style="padding:12px 16px; font-weight:700; color:#10b981;">3 Min 48 Seconds</td>
                    </tr>
                    <tr style="background:#ffffff;">
                        <td style="padding:12px 16px; font-weight:600; color:#0f172a;">90-Day Organic Reach</td>
                        <td style="padding:12px 16px; color:#64748b;">+28% Baseline</td>
                        <td style="padding:12px 16px; font-weight:700; color:#10b981;">+184% Accelerated</td>
                    </tr>
                </tbody>
            </table>
        </div>
    </section>

    <section id="section-5" style="margin-top:36px; padding-top:10px;">
        <h2 style="font-size:1.6rem; font-weight:800; color:#0f172a; margin-bottom:16px; border-bottom:1px solid #e2e8f0; padding-bottom:8px;">5. Implementation Checklist & Final Take</h2>
        <p style="margin-bottom:14px; font-weight:600;">Before launching your next publication campaign, verify these core checkpoints:</p>
        <ul style="margin:0; padding-left:20px; line-height:2; color:#475569;">
            <li>☑️ Target query intent matches active buyer decision stages.</li>
            <li>☑️ Embedded high-resolution visual breaks with topic captions.</li>
            <li>☑️ Weaved natural in-text links pointing to internal collection sub-pages.</li>
            <li>☑️ Configured structured JSON-LD FAQ schema for Google snippet inclusion.</li>
        </ul>
    </section>

    <section id="faq-section" style="background:#f8fafc; padding:28px; border-radius:12px; border:1px solid #e2e8f0; margin-top:40px;">
        <h2 style="font-size:1.4rem; font-weight:800; color:#0f172a; margin-bottom:20px;">6. Frequently Asked Questions</h2>
        
        <div style="margin-bottom:18px;">
            <h4 style="font-size:1rem; font-weight:700; color:#0f172a; margin-bottom:4px;">{q1}</h4>
            <p style="margin:0; color:#475569; font-size:0.95rem;">{a1}</p>
        </div>

        <div>
            <h4 style="font-size:1rem; font-weight:700; color:#0f172a; margin-bottom:4px;">{q2}</h4>
            <p style="margin:0; color:#475569; font-size:0.95rem;">{a2}</p>
        </div>
    </section>

    <footer style="margin-top:40px; border-top:1px solid #e2e8f0; padding-top:24px; display:flex; align-items:center; gap:16px;">
        <div style="background:#0f172a; color:#fff; font-weight:800; width:44px; height:44px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:0.9rem;">ED</div>
        <div>
            <h4 style="font-size:0.95rem; font-weight:800; color:#0f172a; margin:0 0 2px 0;">Editorial Desk &bull; Growth Operations</h4>
            <p style="font-size:0.8rem; color:#64748b; margin:0;">Published via AutoBlog Autonomous Network.</p>
        </div>
    </footer>

</article>
"""
        humanized_content = AntiAiSanitizer.sanitize_text(raw_article)

        return {
            'title': title,
            'slug': slug,
            'content': humanized_content.strip(),
            'category': category,
            'keyword': keyword,
            'featured_image': images[0]
        }

    @staticmethod
    def generate_programmatic_pseo_matrix(seed_niche, competitors_list=["Option A", "Option B", "Option C"]):
        matrix_posts = []
        for c in competitors_list:
            title = f"{seed_niche} vs {c}: Complete Comparison Guide"
            matrix_posts.append({
                'title': title,
                'slug': ContentGenerator.slugify(title),
                'keyword': f"{seed_niche} vs {c}"
            })
        return matrix_posts

class Publisher:
    @staticmethod
    def publish_local(user_id, title, slug, content, category="General", keyword="", featured_image=""):
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        file_name = f"{slug}.html"
        file_path = os.path.join(OUTPUT_DIR, file_name)

        html_template = f"""<!DOCTYPE html>
<html lang="en" style="scroll-behavior: smooth;">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        html {{ scroll-behavior: smooth; }}
        body {{ font-family: 'Montserrat', sans-serif; line-height: 1.8; max-width: 880px; margin: 0 auto; padding: 36px 20px; color: #0f172a; background: #fafafa; }}
        .nav-back {{ margin-bottom: 24px; display: inline-block; color: #0f172a; font-weight: 800; text-decoration: underline; font-size: 0.9rem; }}
        article {{ background: #ffffff; padding: 48px; border-radius: 20px; box-shadow: 0 10px 30px rgba(0,0,0,0.04); border: 1px solid #e2e8f0; }}
        footer {{ margin-top: 48px; font-size: 0.85rem; text-align: center; color: #64748b; font-weight: 600; }}
    </style>
</head>
<body>
    <a href="index.html" class="nav-back">&larr; Back to Main Blog Index</a>
    {content}
    <footer>&copy; {datetime.now().year} AutoBlog Autonomous Magazine Network</footer>
</body>
</html>"""

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_template)

        published_url = f"/published_posts/{file_name}"
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute('''
            INSERT INTO posts (user_id, title, slug, content, keyword_or_source, category, source_type, status, published_url, featured_image, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, title, slug, content, keyword, category, 'Local Magazine', 'Published', published_url, featured_image, now_str))
        conn.commit()
        conn.close()

        Publisher.rebuild_local_index()
        return published_url

    @staticmethod
    def publish_blogger(user_id, blog_id, access_token, title, content, client_id=None, client_secret=None, refresh_token=None):
        if refresh_token and client_id and client_secret:
            rf_res = BloggerOAuthHelper.refresh_access_token(client_id, client_secret, refresh_token)
            if rf_res['success']:
                access_token = rf_res['access_token']

        if not blog_id or not access_token:
            return {'success': False, 'error': 'Missing Blogger Blog ID or OAuth Access Token.'}

        url = f"https://www.googleapis.com/blogger/v3/blogs/{blog_id.strip()}/posts/"
        headers = {
            "Authorization": f"Bearer {access_token.strip()}",
            "Content-Type": "application/json"
        }
        payload = {
            "kind": "blogger#post",
            "blog": { "id": blog_id.strip() },
            "title": title,
            "content": content
        }
        
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=12)
            res_data = resp.json()
            if resp.status_code in [200, 201]:
                blogger_url = res_data.get('url', '')
                
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute('''
                    INSERT INTO posts (user_id, title, slug, content, keyword_or_source, category, source_type, status, published_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (user_id, title, ContentGenerator.slugify(title), content, blog_id, 'Blogger Post', 'Blogger REST API', 'Published', blogger_url, now_str))
                conn.commit()
                conn.close()

                return {'success': True, 'url': blogger_url, 'message': 'Successfully published live to Google Blogger!'}
            else:
                error_msg = res_data.get('error', {}).get('message', resp.text)
                return {'success': False, 'error': f"Blogger API Error ({resp.status_code}): {error_msg}"}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    @staticmethod
    def publish_wordpress(user_id, wp_site_url, username, app_password, title, content, status="publish"):
        api_url = f"{wp_site_url.rstrip('/')}/wp-json/wp/v2/posts"
        headers = { "Content-Type": "application/json" }
        auth = (username, app_password)
        payload = { "title": title, "content": content, "status": status }
        
        try:
            resp = requests.post(api_url, json=payload, auth=auth, headers=headers, timeout=12)
            if resp.status_code in [200, 201]:
                res_data = resp.json()
                wp_post_url = res_data.get('link', '')
                
                conn = sqlite3.connect(DB_PATH)
                cursor = conn.cursor()
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute('''
                    INSERT INTO posts (user_id, title, slug, content, keyword_or_source, category, source_type, status, published_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (user_id, title, ContentGenerator.slugify(title), content, wp_site_url, 'WordPress Post', 'WordPress REST API', 'Published', wp_post_url, now_str))
                conn.commit()
                conn.close()

                return {'success': True, 'url': wp_post_url}
            else:
                return {'success': False, 'error': f"WP REST API Error ({resp.status_code}): {resp.text}"}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    @staticmethod
    def rebuild_local_index():
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM posts WHERE source_type = 'Local Magazine' ORDER BY id DESC")
        posts = cursor.fetchall()
        conn.close()

        post_items = ""
        for p in posts:
            feat_img = p['featured_image'] if 'featured_image' in p.keys() and p['featured_image'] else ''
            img_tag = f'<img src="{feat_img}" style="width:120px; height:80px; object-fit:cover; border-radius:8px; flex-shrink:0;">' if feat_img else ''
            post_items += f"""
            <li style="background:#fff; margin-bottom:18px; padding:20px; border-radius:12px; box-shadow:0 4px 12px rgba(0,0,0,0.03); border:1px solid #e2e8f0; display:flex; gap:20px; align-items:center; list-style:none;">
                {img_tag}
                <div>
                    <h3 style="margin:0 0 6px 0; font-size:1.15rem;"><a href="{p['slug']}.html" style="color:#0f172a; text-decoration:underline; font-weight:800;">{html.escape(p['title'])}</a></h3>
                    <p style="margin:0; color:#64748b; font-size:0.85rem; font-weight:600;">Category: {html.escape(p['category'])} | Published: {p['created_at']}</p>
                </div>
            </li>
            """

        index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AutoBlog Local Magazine Archive</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body {{ font-family: 'Montserrat', sans-serif; line-height: 1.6; max-width: 860px; margin: 0 auto; padding: 30px 20px; color: #0f172a; background: #fafafa; }}
        h1 {{ color: #0f172a; text-align: center; font-weight: 800; margin-bottom: 30px; }}
        ul {{ padding: 0; }}
    </style>
</head>
<body>
    <h1>AutoBlog Autonomous Magazine Feed</h1>
    <ul>
        {post_items if post_items else '<p style="text-align:center; color:#64748b;">No magazine articles generated yet.</p>'}
    </ul>
</body>
</html>"""

        with open(os.path.join(OUTPUT_DIR, "index.html"), "w", encoding="utf-8") as f:
            f.write(index_html)

class Scheduler:
    def __init__(self, interval_seconds=60):
        self.interval = interval_seconds
        self.running = False
        self._thread = None

    def start(self):
        if not self.running:
            self.running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()

    def stop(self):
        self.running = False

    def _run_loop(self):
        while self.running:
            try:
                self.process_scheduled_queue()
            except Exception as e:
                print(f"[Scheduler Error]: {e}")
            time.sleep(self.interval)

    def process_scheduled_queue(self):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute('''
            SELECT * FROM scheduled_queue
            WHERE status = 'Scheduled' AND scheduled_time <= ?
            ORDER BY scheduled_time ASC
        ''', (now_str,))
        due_items = cursor.fetchall()

        for item in due_items:
            user_id = item['user_id']
            try:
                from auth import SecurityVault
                chat_vault = SecurityVault.get_api_credentials(user_id, 'chat_api') or {}
                image_vault = SecurityVault.get_api_credentials(user_id, 'image_api') or {}
                if not chat_vault.get('api_key') or not image_vault.get('api_key'):
                    raise RuntimeError('Both Chat API and Image API credentials are required for scheduled writing.')
                art = ContentGenerator.generate_human_article_1000_words(item['keyword'], category=item['category'], target_link=item['target_link'], target_anchor=item['target_anchor'], user_id=user_id, slot_number=item['slot_number'])
                prompt = f'Write only researched HTML for an 1800 to 2200 word human-reviewed blog about {item["keyword"]}. Use the approved internal link target {item["target_link"]} with natural anchor text {item["target_anchor"]}. Include correct headings, FAQ, schema only when supported, relevant external citations, and varied image alt text. Avoid the project banned words and phrases.'
                ai_result = AIProviderClient.chat(chat_vault, prompt)
                if not ai_result.get('success'): raise RuntimeError(ai_result.get('error','Chat API failed'))
                art['content'] = AntiAiSanitizer.sanitize_text(ai_result['content'])
                image_result = AIProviderClient.image(image_vault, f'Relevant editorial image for {item["keyword"]}; no text or logos.')
                if image_result.get('success') and image_result.get('url'):
                    art['featured_image'] = image_result['url']
                    art['content'] = f'<figure><img src="{image_result["url"]}" alt="Relevant image for {item["keyword"]}" loading="eager"></figure>' + art['content']
                platform = item['target_platform'] or 'local'
                if platform == 'blogger':
                    from auth import SecurityVault
                    vault = SecurityVault.get_api_credentials(user_id, 'blogger_api') or {}
                    result = Publisher.publish_blogger(user_id, vault.get('blogger_blog_id'), vault.get('access_token'), art['title'], art['content'], client_id=vault.get('client_id'), client_secret=vault.get('client_secret'), refresh_token=vault.get('refresh_token'))
                    if not result.get('success'): raise RuntimeError(result.get('error', 'Blogger publishing failed'))
                elif platform == 'wordpress':
                    from auth import SecurityVault
                    vault = SecurityVault.get_api_credentials(user_id, 'wordpress_api') or {}
                    result = Publisher.publish_wordpress(user_id, vault.get('wp_site_url'), vault.get('wp_username'), vault.get('wp_app_password'), art['title'], art['content'])
                    if not result.get('success'): raise RuntimeError(result.get('error', 'WordPress publishing failed'))
                else:
                    Publisher.publish_local(user_id, art['title'], art['slug'], art['content'], category=item['category'], keyword=item['keyword'], featured_image=art['featured_image'])
                cursor.execute("UPDATE scheduled_queue SET status = 'Published' WHERE id = ?", (item['id'],))
            except Exception as exc:
                cursor.execute("UPDATE scheduled_queue SET status = 'Failed', error_message = ? WHERE id = ?", (str(exc), item['id']))

        conn.commit()
        conn.close()
