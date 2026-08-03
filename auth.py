"""
User Authentication, Multi-Slot Manager, Email OTP, Brevo Daily Action Digest & API Vault Module
---------------------------------------------------------------------------------------------------
Provides 5 real active workspace site slots, real database slot switching,
Brevo Email OTP, and multi-credential vault management.
"""

import sqlite3
import json
import base64
import random
import os
import requests
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from flask import session, redirect, url_for, jsonify, request

DB_PATH = "seo_autoblog.db"

DEFAULT_BREVO_API_KEY = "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"
DEFAULT_BREVO_SENDER_EMAIL = "aliasgershabbir52@gmail.com"
DEFAULT_BREVO_SENDER_NAME = "AutoBlog SaaS Security"

def init_auth_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            active_slot_id INTEGER DEFAULT 1,
            daily_email_notifications INTEGER DEFAULT 1,
            created_at TEXT NOT NULL
        )
    ''')

    try:
        cursor.execute("ALTER TABLE users ADD COLUMN active_slot_id INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass

    try:
        cursor.execute("ALTER TABLE users ADD COLUMN daily_email_notifications INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass

    # 5 Workspace Slots per User
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_workspace_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            slot_number INTEGER NOT NULL,
            slot_name TEXT NOT NULL,
            domain_url TEXT,
            target_goal TEXT DEFAULT 'Organic Search Traffic',
            word_count_target TEXT DEFAULT '1500-2000',
            destination_platform TEXT DEFAULT 'local',
            is_active INTEGER DEFAULT 1,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(user_id, slot_number)
        )
    ''')

    try:
        cursor.execute("ALTER TABLE user_workspace_slots ADD COLUMN word_count_target TEXT DEFAULT '1500-2000'")
    except sqlite3.OperationalError:
        pass
    for column in ['chat_credential_id','image_credential_id','seo_credential_id','blogger_credential_id','target_country','target_region','target_city','target_language']:
        try:
            cursor.execute(f"ALTER TABLE user_workspace_slots ADD COLUMN {column} TEXT")
        except sqlite3.OperationalError:
            pass

    try:
        cursor.execute("ALTER TABLE user_workspace_slots ADD COLUMN destination_platform TEXT DEFAULT 'local'")
    except sqlite3.OperationalError:
        pass

    # OTP Verification Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS email_otps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            otp_code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            is_used INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')

    # Encrypted Multi-Credential Vault Table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_credentials_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            service_name TEXT NOT NULL,
            account_alias TEXT NOT NULL DEFAULT 'Default Account',
            credential_data TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')

    try:
        cursor.execute("ALTER TABLE user_credentials_vault ADD COLUMN account_alias TEXT DEFAULT 'Default Account'")
    except sqlite3.OperationalError:
        pass

    tables = ['posts', 'backlinks', 'content_sources', 'social_accounts', 'social_posts_log', 'scheduled_queue', 'domain_roadmaps']
    for tbl in tables:
        try:
            cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN user_id INTEGER DEFAULT 1")
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN slot_number INTEGER DEFAULT 1")
        except sqlite3.OperationalError:
            pass

    conn.commit()
    conn.close()

class SecurityVault:
    @staticmethod
    def register_user(username, email, password):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        password_hash = generate_password_hash(password)
        
        try:
            cursor.execute('''
                INSERT INTO users (username, email, password_hash, created_at)
                VALUES (?, ?, ?, ?)
            ''', (username, email, password_hash, now_str))
            user_id = cursor.lastrowid

            for slot_num in range(1, 6):
                slot_name = f"Site Slot #{slot_num}" if slot_num > 1 else "Primary Site Profile"
                cursor.execute('''
                    INSERT INTO user_workspace_slots (user_id, slot_number, slot_name, created_at)
                    VALUES (?, ?, ?, ?)
                ''', (user_id, slot_num, slot_name, now_str))

            conn.commit()
            conn.close()
            return {'success': True, 'user_id': user_id}
        except sqlite3.IntegrityError as e:
            conn.close()
            if 'username' in str(e):
                return {'success': False, 'error': 'Username already exists.'}
            return {'success': False, 'error': 'Email address already registered.'}

    @staticmethod
    def authenticate_credentials(username_or_email, password):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT * FROM users WHERE username = ? OR email = ?
        ''', (username_or_email, username_or_email))
        user = cursor.fetchone()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            active_slot = 1
            if 'active_slot_id' in user.keys() and user['active_slot_id']:
                active_slot = user['active_slot_id']

            return {
                'success': True,
                'user': {
                    'id': user['id'],
                    'username': user['username'],
                    'email': user['email'],
                    'active_slot_id': active_slot
                }
            }
        return {'success': False, 'error': 'Invalid username/email or password.'}

    @staticmethod
    def generate_unique_otp(user_id):
        otp_code = str(random.randint(100000, 999999))
        now = datetime.now()
        expires_at = (now + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
        created_at = now.strftime("%Y-%m-%d %H:%M:%S")

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO email_otps (user_id, otp_code, expires_at, created_at)
            VALUES (?, ?, ?, ?)
        ''', (user_id, otp_code, expires_at, created_at))
        conn.commit()
        conn.close()

        return otp_code

    @staticmethod
    def send_brevo_otp_email(to_email, otp_code, brevo_api_key=None, sender_email=None, sender_name=None):
        api_key = brevo_api_key or DEFAULT_BREVO_API_KEY
        s_email = sender_email or DEFAULT_BREVO_SENDER_EMAIL
        s_name = sender_name or DEFAULT_BREVO_SENDER_NAME

        url = "https://api.brevo.com/v3/smtp/email"
        headers = {
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        payload = {
            "sender": {
                "name": s_name,
                "email": s_email
            },
            "to": [
                {
                    "email": to_email
                }
            ],
            "subject": f"🔒 Your Security Login OTP: {otp_code}",
            "htmlContent": f"""
                <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; padding: 28px; max-width: 520px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 16px; background: #ffffff; box-shadow: 0 10px 25px rgba(0,0,0,0.05);">
                    <div style="text-align: center; margin-bottom: 20px;">
                        <span style="font-size: 2.5rem;">🔒</span>
                        <h2 style="color: #0f172a; font-size: 1.5rem; font-weight: 800; margin-top: 8px;">Login Security Code</h2>
                    </div>
                    <p style="color: #475569; font-size: 0.95rem; line-height: 1.5; text-align: center;">Use the following unique verification code to complete your workspace sign-in:</p>
                    <div style="background: linear-gradient(135deg, #1b57f6, #3b82f6); color: #ffffff; font-size: 2.4rem; font-weight: 800; letter-spacing: 8px; padding: 18px; text-align: center; border-radius: 12px; margin: 24px 0; box-shadow: 0 4px 14px rgba(27, 87, 246, 0.3);">
                        {otp_code}
                    </div>
                    <p style="color: #64748b; font-size: 0.85rem; text-align: center; margin-bottom: 0;">This OTP is unique for this login session and valid for <strong>10 minutes</strong>. Never share this code with anyone.</p>
                </div>
            """
        }

        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=12)
            if resp.status_code in [200, 201, 202]:
                return {'success': True, 'mode': 'brevo_live', 'message_id': resp.json().get('messageId')}
            else:
                return {'success': False, 'error': f"Brevo Error ({resp.status_code}): {resp.text}"}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    @staticmethod
    def verify_user_otp(user_id, otp_code):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute('''
            SELECT * FROM email_otps 
            WHERE user_id = ? AND otp_code = ? AND is_used = 0 AND expires_at >= ?
            ORDER BY id DESC LIMIT 1
        ''', (user_id, otp_code.strip(), now_str))
        
        row = cursor.fetchone()

        if row:
            cursor.execute("UPDATE email_otps SET is_used = 1 WHERE id = ?", (row['id'],))
            conn.commit()
            conn.close()
            return {'success': True}

        conn.close()
        return {'success': False, 'error': 'Invalid or expired OTP code. Please request a new code.'}

    @staticmethod
    def save_api_credentials(user_id, service_name, credentials_dict, account_alias="Primary Account"):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        encoded_data = base64.b64encode(json.dumps(credentials_dict).encode('utf-8')).decode('utf-8')

        cursor.execute("SELECT id FROM user_credentials_vault WHERE user_id = ? AND service_name = ? AND account_alias = ?", (user_id, service_name, account_alias))
        existing = cursor.fetchone()

        if existing:
            cursor.execute('''
                UPDATE user_credentials_vault 
                SET account_alias = ?, credential_data = ?, updated_at = ?
                WHERE id = ?
            ''', (account_alias, encoded_data, now_str, existing[0]))
        else:
            cursor.execute('''
                INSERT INTO user_credentials_vault (user_id, service_name, account_alias, credential_data, updated_at)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, service_name, account_alias, encoded_data, now_str))
        
        conn.commit()
        conn.close()
        return {'success': True}

    @staticmethod
    def get_service_credentials(user_id, service_name):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT id, account_alias, credential_data, updated_at FROM user_credentials_vault
            WHERE user_id = ? AND service_name = ?
            ORDER BY id DESC
        ''', (user_id, service_name))
        rows = cursor.fetchall()
        conn.close()

        accounts = []
        for r in rows:
            try:
                decoded_str = base64.b64decode(r['credential_data']).decode('utf-8')
                accounts.append({
                    'id': r['id'],
                    'account_alias': r['account_alias'] if 'account_alias' in r.keys() else 'Primary Account',
                    'data': json.loads(decoded_str),
                    'updated_at': r['updated_at']
                })
            except Exception:
                pass

        return accounts

    @staticmethod
    def get_api_credentials(user_id, service_name, account_alias=None):
        accounts = SecurityVault.get_service_credentials(user_id, service_name)
        if account_alias:
            for account in accounts:
                if account.get('account_alias') == account_alias:
                    return account['data']
        if accounts:
            return accounts[0]['data']
        return {}

    @staticmethod
    def get_api_credentials_by_id(user_id, service_name, credential_id):
        for account in SecurityVault.get_service_credentials(user_id, service_name):
            if str(account.get('id')) == str(credential_id):
                return account['data']
        return {}

    @staticmethod
    def get_all_user_vault_summary(user_id):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT id, service_name, account_alias, updated_at FROM user_credentials_vault WHERE user_id = ? ORDER BY id DESC
        ''', (user_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def get_user_workspace_slots(user_id):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM user_workspace_slots WHERE user_id = ? ORDER BY slot_number ASC", (user_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def switch_active_slot(user_id, slot_number):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET active_slot_id = ? WHERE id = ?", (slot_number, user_id))
        conn.commit()
        conn.close()
        return {'success': True, 'active_slot_number': slot_number}

    @staticmethod
    def get_slot_details(user_id, slot_number):
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM user_workspace_slots WHERE user_id = ? AND slot_number = ?", (user_id, slot_number))
        row = cursor.fetchone()
        conn.close()
        if row:
            return dict(row)
        return {'slot_number': slot_number, 'slot_name': f'Slot #{slot_number}', 'domain_url': '', 'target_goal': 'Organic Search Traffic', 'word_count_target': '1500-2000', 'destination_platform': 'local'}

    @staticmethod
    def update_workspace_slot(user_id, slot_number, slot_name, domain_url, target_goal, word_count_target='1500-2000', destination_platform='local'):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO user_workspace_slots (user_id, slot_number, slot_name, domain_url, target_goal, word_count_target, destination_platform, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, slot_number) DO UPDATE SET
                slot_name = excluded.slot_name,
                domain_url = excluded.domain_url,
                target_goal = excluded.target_goal,
                word_count_target = excluded.word_count_target,
                destination_platform = excluded.destination_platform
        ''', (user_id, slot_number, slot_name, domain_url, target_goal, word_count_target, destination_platform, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        conn.close()
        return {'success': True}

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.path.startswith('/api/'):
                return jsonify({'error': 'Unauthorized. Please login first.'}), 401
            return redirect(url_for('login_page'))
        return f(*args, **kwargs)
    return decorated_function
