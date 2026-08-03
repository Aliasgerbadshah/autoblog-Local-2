"""
Backlink & Syndication Manager Module
-------------------------------------
Handles backlink monitoring, SEO link audits, outreach template generation,
and canonical content syndication.
"""

import sqlite3
import requests
from bs4 import BeautifulSoup
import re
from datetime import datetime
import json
import urllib.parse

DB_PATH = "seo_autoblog.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Backlinks tracking table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS backlinks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_site TEXT NOT NULL,
            backlink_url TEXT NOT NULL,
            my_url TEXT NOT NULL,
            anchor_text TEXT,
            is_dofollow INTEGER DEFAULT 0,
            status_code INTEGER,
            is_found INTEGER DEFAULT 0,
            last_checked TEXT,
            notes TEXT
        )
    ''')

    # Outreach contacts / directory submissions table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS outreach (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            contact_email TEXT,
            status TEXT DEFAULT 'Pending',
            pitch_template TEXT,
            date_added TEXT
        )
    ''')
    
    conn.commit()
    conn.close()

class BacklinkChecker:
    @staticmethod
    def verify_backlink(page_url, target_my_url):
        """
        Scrapes `page_url` to see if it contains an href pointing to `target_my_url`.
        Extracts anchor text, rel attribute (dofollow/nofollow), and HTTP status.
        """
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
        }
        result = {
            'page_url': page_url,
            'target_my_url': target_my_url,
            'status_code': 0,
            'is_found': False,
            'anchor_text': '',
            'is_dofollow': True,
            'error': None
        }

        try:
            resp = requests.get(page_url, headers=headers, timeout=10)
            result['status_code'] = resp.status_code
            if resp.status_code != 200:
                result['error'] = f"HTTP {resp.status_code}"
                return result

            soup = BeautifulSoup(resp.text, 'html.parser')
            links = soup.find_all('a', href=True)

            # Standardize URLs for comparison
            normalized_target = target_my_url.rstrip('/').lower()

            for link in links:
                href = link['href'].rstrip('/').lower()
                # Check for exact match or relative/absolute variations
                if normalized_target in href or (href.startswith('/') and normalized_target.endswith(href)):
                    result['is_found'] = True
                    result['anchor_text'] = link.get_text(strip=True) or '[Image/Empty]'
                    
                    rel = link.get('rel', [])
                    if isinstance(rel, list):
                        rel = ' '.join(rel).lower()
                    else:
                        rel = str(rel).lower()

                    if 'nofollow' in rel or 'ugc' in rel or 'sponsored' in rel:
                        result['is_dofollow'] = False
                    else:
                        result['is_dofollow'] = True
                    break

        except Exception as e:
            result['error'] = str(e)

        return result

    @staticmethod
    def add_and_check_backlink(target_site, backlink_url, my_url, notes=""):
        check_res = BacklinkChecker.verify_backlink(backlink_url, my_url)
        
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        cursor.execute('''
            INSERT INTO backlinks (target_site, backlink_url, my_url, anchor_text, is_dofollow, status_code, is_found, last_checked, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            target_site,
            backlink_url,
            my_url,
            check_res['anchor_text'],
            1 if check_res['is_dofollow'] else 0,
            check_res['status_code'],
            1 if check_res['is_found'] else 0,
            now,
            notes
        ))
        conn.commit()
        conn.close()
        return check_res

    @staticmethod
    def get_all_backlinks():
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backlinks ORDER BY id DESC")
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def audit_all():
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backlinks")
        rows = cursor.fetchall()
        
        updated_results = []
        for row in rows:
            res = BacklinkChecker.verify_backlink(row['backlink_url'], row['my_url'])
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute('''
                UPDATE backlinks
                SET anchor_text=?, is_dofollow=?, status_code=?, is_found=?, last_checked=?
                WHERE id=?
            ''', (
                res['anchor_text'],
                1 if res['is_dofollow'] else 0,
                res['status_code'],
                1 if res['is_found'] else 0,
                now,
                row['id']
            ))
            updated_results.append(res)
        
        conn.commit()
        conn.close()
        return updated_results

class OutreachGenerator:
    @staticmethod
    def generate_pitch(domain, contact_name, my_website, topic_niche, article_title):
        """
        Generates ethical SEO outreach emails for guest blogging and link exchange suggestions.
        """
        pitch = f"""Subject: Contribution / Collaboration Inquiry regarding {topic_niche} on {domain}

Hi {contact_name or 'Team'},

I hope this email finds you well!

I've been following {domain} for a while and loved your recent articles on {topic_niche}. 

I am currently editing an in-depth piece titled "{article_title}" on {my_website}, which covers valuable insights, data points, and practical tips that your readers would find highly relevant.

Would you be open to:
1. Publishing a original high-quality guest article tailored specifically for {domain}?
2. Mentioning or linking to our comprehensive resource on {article_title} where it fits naturally in your existing content?

In return, I'd be happy to feature {domain} in our upcoming content syndication network or share your content across our channels.

Looking forward to hearing your thoughts!

Best regards,
Content Operations Team
{my_website}
"""
        return pitch

    @staticmethod
    def generate_syndication_tag(canonical_url, content_title):
        """
        Generates canonical cross-posting markup to safely syndicate content without SEO duplicate content penalties.
        """
        return {
            'html_head_tag': f'<link rel="canonical" href="{canonical_url}" />',
            'footer_attribution': f'<p><em>Originally published on <a href="{canonical_url}" rel="canonical">{content_title}</a>.</em></p>',
            'rss_enclosure': f'<source url="{canonical_url}">{content_title}</source>'
        }
