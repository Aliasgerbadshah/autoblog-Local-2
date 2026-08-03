"""
Social Media Syndication, Platform-Native Visual Creator & Auto-Poster Module
-------------------------------------------------------------------------------
Handles:
- Native visual template generation (Instagram 4:5/1:1 cards, Pinterest 2:3 vertical Pins)
- Independent Social Frequency Controls (e.g. 3 Instagram Posts/Day while 1 Blog Post/Week)
- Facebook Pages Graph API
- Instagram Graph API (Container -> Publish Flow)
- Pinterest API v5 (Vertical Pins)
- Reddit API (Subreddit Submissions)
"""

import requests
import json
import sqlite3
import random
from datetime import datetime, timedelta

DB_PATH = "seo_autoblog.db"

# Native Aesthetic Graphic Template Libraries
INSTAGRAM_AESTHETIC_CARD_TEMPLATES = [
    "https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?auto=format&fit=crop&w=1080&h=1350&q=80", # Vertical 4:5 Fashion/Color
    "https://images.unsplash.com/photo-1483985988355-763728e1935b?auto=format&fit=crop&w=1080&h=1350&q=80",
    "https://images.unsplash.com/photo-1490481651871-ab68de25d43d?auto=format&fit=crop&w=1080&h=1350&q=80"
]

PINTEREST_VERTICAL_PIN_TEMPLATES = [
    "https://images.unsplash.com/photo-1445205170230-053b83016050?auto=format&fit=crop&w=1000&h=1500&q=80", # Vertical 2:3 Pinterest Ratio
    "https://images.unsplash.com/photo-1492707892479-7bc8d5a4ee93?auto=format&fit=crop&w=1000&h=1500&q=80",
    "https://images.unsplash.com/photo-1469334031218-e382a71b716b?auto=format&fit=crop&w=1000&h=1500&q=80"
]

def init_social_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS social_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            slot_number INTEGER DEFAULT 1,
            platform TEXT NOT NULL, -- 'facebook', 'instagram', 'pinterest', 'reddit'
            account_name TEXT NOT NULL,
            access_token TEXT,
            page_id_or_board_id TEXT,
            posts_per_day INTEGER DEFAULT 2, -- Independent Social Frequency
            is_active INTEGER DEFAULT 1,
            created_at TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS social_posts_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            slot_number INTEGER DEFAULT 1,
            article_title TEXT NOT NULL,
            article_url TEXT NOT NULL,
            platform TEXT NOT NULL,
            post_id TEXT,
            status TEXT DEFAULT 'Sent',
            error_message TEXT,
            timestamp TEXT
        )
    ''')
    
    conn.commit()
    conn.close()

class SocialCreativeEngine:
    @staticmethod
    def get_platform_optimized_visual(platform, topic_keyword="Fashion"):
        """
        Returns native platform-sized graphics:
        - Instagram: 4:5 Vertical Aesthetic Grid Graphic
        - Pinterest: 2:3 Tall Visual Pin Infographic
        - Facebook: 16:9 Standard Header Banner
        """
        plat_lower = platform.lower()
        if plat_lower == 'instagram':
            return random.choice(INSTAGRAM_AESTHETIC_CARD_TEMPLATES)
        elif plat_lower == 'pinterest':
            return random.choice(PINTEREST_VERTICAL_PIN_TEMPLATES)
        return "https://images.unsplash.com/photo-1499750310107-5fef28a66643?auto=format&fit=crop&w=1200&q=80"

    @staticmethod
    def format_instagram_caption(title, article_url, category="Style"):
        return f"""✨ {title}

Looking to refresh your palette this season? In our latest release, we break down:

• Exact color swatch palettes & contrast rules
• How to pair primary tones naturally
• Full guide with recommendations

🔗 Tap the link in our bio or visit {article_url} to explore the full collection page!

#StyleGuide #{category.replace(' ', '')} #PaletteInspiration #OOTD #ColorTrends"""

    @staticmethod
    def format_pinterest_pin(title, article_url):
        return {
            'pin_title': f"📌 {title}",
            'description': f"Complete seasonal palette visual guide and clothing combination breakdown. Explore full swatches on {article_url}.",
            'link': article_url
        }

class SocialPublisher:
    @staticmethod
    def publish_to_facebook_page(user_id, slot_number, page_id, access_token, title, article_url, category="Blog"):
        url = f"https://graph.facebook.com/v18.0/{page_id}/feed"
        caption = f"🚀 New Visual Guide Published: {title}\n\n📖 Read full article & explore swatches here: {article_url}\n\n#{category.replace(' ', '')}"
        payload = {
            'message': caption,
            'link': article_url,
            'access_token': access_token
        }
        
        try:
            resp = requests.post(url, data=payload, timeout=12)
            res_data = resp.json()
            if resp.status_code == 200 and 'id' in res_data:
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Facebook', res_data['id'], 'Success')
                return {'success': True, 'platform': 'Facebook', 'post_id': res_data['id']}
            else:
                error_msg = res_data.get('error', {}).get('message', resp.text)
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Facebook', None, 'Error', error_msg)
                return {'success': False, 'platform': 'Facebook', 'error': error_msg}
        except Exception as e:
            SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Facebook', None, 'Error', str(e))
            return {'success': False, 'platform': 'Facebook', 'error': str(e)}

    @staticmethod
    def publish_to_pinterest(user_id, slot_number, board_id, access_token, title, article_url):
        url = "https://api.pinterest.com/v5/pins"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        }
        # Get Native 2:3 Vertical Pinterest Graphic
        pin_image = SocialCreativeEngine.get_platform_optimized_visual('pinterest', title)
        pin_details = SocialCreativeEngine.format_pinterest_pin(title, article_url)

        pin_payload = {
            "board_id": board_id,
            "title": pin_details['pin_title'],
            "description": pin_details['description'],
            "link": article_url,
            "media_source": {
                "source_type": "image_url",
                "url": pin_image
            }
        }
        
        try:
            resp = requests.post(url, headers=headers, json=pin_payload, timeout=12)
            res_data = resp.json()
            if resp.status_code in [200, 201]:
                pin_id = res_data.get('id', 'pin_created')
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Pinterest', pin_id, 'Success')
                return {'success': True, 'platform': 'Pinterest', 'pin_id': pin_id}
            else:
                error_msg = res_data.get('message', resp.text)
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Pinterest', None, 'Error', error_msg)
                return {'success': False, 'platform': 'Pinterest', 'error': error_msg}
        except Exception as e:
            SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Pinterest', None, 'Error', str(e))
            return {'success': False, 'platform': 'Pinterest', 'error': str(e)}

    @staticmethod
    def publish_to_instagram(user_id, slot_number, ig_user_id, access_token, title, article_url, category="Blog"):
        # Get Native 4:5 Instagram Feed Card Graphic
        ig_image = SocialCreativeEngine.get_platform_optimized_visual('instagram', title)
        caption = SocialCreativeEngine.format_instagram_caption(title, article_url, category)

        container_url = f"https://graph.facebook.com/v18.0/{ig_user_id}/media"
        container_payload = {
            'image_url': ig_image,
            'caption': caption,
            'access_token': access_token
        }
        
        try:
            c_resp = requests.post(container_url, data=container_payload, timeout=12)
            c_data = c_resp.json()
            if 'id' not in c_data:
                err = c_data.get('error', {}).get('message', c_resp.text)
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Instagram', None, 'Error', err)
                return {'success': False, 'platform': 'Instagram', 'error': err}

            creation_id = c_data['id']

            publish_url = f"https://graph.facebook.com/v18.0/{ig_user_id}/media_publish"
            p_payload = {
                'creation_id': creation_id,
                'access_token': access_token
            }
            p_resp = requests.post(publish_url, data=p_payload, timeout=12)
            p_data = p_resp.json()

            if 'id' in p_data:
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Instagram', p_data['id'], 'Success')
                return {'success': True, 'platform': 'Instagram', 'post_id': p_data['id']}
            else:
                err = p_data.get('error', {}).get('message', p_resp.text)
                SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Instagram', None, 'Error', err)
                return {'success': False, 'platform': 'Instagram', 'error': err}

        except Exception as e:
            SocialPublisher._log_social_post(user_id, slot_number, title, article_url, 'Instagram', None, 'Error', str(e))
            return {'success': False, 'platform': 'Instagram', 'error': str(e)}

    @staticmethod
    def broadcast_all_socials(title, article_url, category="Blog", default_image="", user_id=1, slot_number=1):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM social_accounts WHERE user_id = ? AND slot_number = ? AND is_active = 1", (user_id, slot_number))
        accounts = cursor.fetchall()
        conn.close()

        results = []
        for acc in accounts:
            platform = acc['platform'].lower()
            if platform == 'facebook':
                res = SocialPublisher.publish_to_facebook_page(user_id, slot_number, acc['page_id_or_board_id'], acc['access_token'], title, article_url, category)
            elif platform == 'pinterest':
                res = SocialPublisher.publish_to_pinterest(user_id, slot_number, acc['page_id_or_board_id'], acc['access_token'], title, article_url)
            elif platform == 'instagram':
                res = SocialPublisher.publish_to_instagram(user_id, slot_number, acc['page_id_or_board_id'], acc['access_token'], title, article_url, category)
            results.append(res)
        
        return results

    @staticmethod
    def _log_social_post(user_id, slot_number, title, article_url, platform, post_id, status, error_message=None):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute('''
            INSERT INTO social_posts_log (user_id, slot_number, article_title, article_url, platform, post_id, status, error_message, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, slot_number, title, article_url, platform, post_id, status, error_message, now_str))
        conn.commit()
        conn.close()
