"""
AutoBlog, Social & Brevo OTP Multi-Tenant SaaS Server
-----------------------------------------------------
"""

from flask import Flask, render_template, request, jsonify, send_from_directory, session, redirect, url_for
import os
import sqlite3
import requests
import json
import html as html_lib
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from autoblog_engine import init_autoblog_db, ContentGenerator, Publisher, Scheduler, DB_PATH, ResearchAgent, AntiAiSanitizer, DataForSEOClient, AIProviderClient
from backlink_engine import init_db as init_backlink_db, BacklinkChecker, OutreachGenerator
from social_engine import init_social_db, SocialPublisher
from auth import init_auth_db, SecurityVault, login_required, DEFAULT_BREVO_API_KEY, DEFAULT_BREVO_SENDER_EMAIL

app = Flask(__name__, template_folder='templates')
app.secret_key = os.urandom(24)
# For local testing, approval links work on the same computer. Replace this after deployment.
APP_BASE_URL = os.environ.get('APP_BASE_URL', 'http://127.0.0.1:5000').rstrip('/')
# Safe test package defaults to no paid/external API calls. Set SAFE_TEST_MODE=0 only after local workflow tests pass.
SAFE_TEST_MODE = os.environ.get('SAFE_TEST_MODE', '0') != '0'
DATAFORSEO_ENABLED = os.environ.get('DATAFORSEO_ENABLED', '0') == '1'
APPROVAL_WINDOW_MINUTES = int(os.environ.get('APPROVAL_WINDOW_MINUTES', '5' if SAFE_TEST_MODE else '10'))
REMINDER_INTERVAL_MINUTES = int(os.environ.get('REMINDER_INTERVAL_MINUTES', '15' if SAFE_TEST_MODE else '240'))
STATUS_DIGEST_MINUTES = int(os.environ.get('STATUS_DIGEST_MINUTES', '5' if SAFE_TEST_MODE else '10'))

# Initialize all system databases & security vault schemas
init_autoblog_db()
init_backlink_db()
init_social_db()
init_auth_db()

# Start background scheduler thread
scheduler = Scheduler(interval_seconds=60)
scheduler.start()

# Approval timer worker: finalizes provisional decisions and sends reminders.
def _send_approval_email(user_id, subject, html_content):
    try:
        conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); cur.execute('SELECT email FROM users WHERE id=?',(user_id,)); row=cur.fetchone(); conn.close()
        # Use the same current Brevo configuration that successfully sends OTPs.
        # An older invalid vault key must not override the current key.
        api_key=os.environ.get('BREVO_API_KEY') or DEFAULT_BREVO_API_KEY
        sender=os.environ.get('BREVO_SENDER_EMAIL') or DEFAULT_BREVO_SENDER_EMAIL
        if not row or not row[0]:
            print('[Approval Email Error] No recipient email found for user', user_id)
            return False
        r=requests.post('https://api.brevo.com/v3/smtp/email',headers={'api-key':api_key,'Content-Type':'application/json'},json={'sender':{'email':sender,'name':'AutoBlog Approval Desk'},'to':[{'email':row[0]}],'subject':subject,'htmlContent':html_content},timeout=15)
        if r.status_code not in [200,201]: print('[Approval Email Error]', r.status_code, r.text)
        else: print('[Approval Email Sent]', row[0], r.status_code)
        return r.status_code in [200,201]
    except Exception as exc:
        print('[Approval Email Error]', exc); return False

def process_html_approval_digest():
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor()
    cur.execute("SELECT id,user_id FROM campaign_items WHERE article_status='HTML Ready'")
    ready=cur.fetchall(); grouped={}
    for item in ready:
        cur.execute("SELECT token FROM approval_tokens WHERE campaign_item_id=? AND approval_type='html' AND decision='Pending' ORDER BY id DESC LIMIT 1",(item['id'],)); tok=cur.fetchone()
        if not tok:
            token=secrets.token_urlsafe(24); cur.execute("INSERT INTO approval_tokens (user_id,campaign_item_id,approval_type,token,created_at) SELECT user_id,id,'html',?,? FROM campaign_items WHERE id=?",(token,datetime.now().strftime('%Y-%m-%d %H:%M:%S'),item['id'])); tok={'token':token}
        cur.execute('SELECT * FROM campaign_items WHERE id=?',(item['id'],)); full=cur.fetchone(); grouped.setdefault(full['user_id'],[]).append((full,tok['token']))
    for uid,items in grouped.items():
        cur.execute("SELECT created_at FROM demo_emails WHERE user_id=? AND subject='HTML approval digest' ORDER BY id DESC LIMIT 1",(uid,)); last=cur.fetchone(); due=True
        if last:
            try: due=(datetime.now()-datetime.strptime(last[0],'%Y-%m-%d %H:%M:%S')).total_seconds()>=STATUS_DIGEST_MINUTES*60
            except Exception: pass
        if not due: continue
        base=APP_BASE_URL.rstrip('/'); html='<html><body style="font-family:Arial;padding:24px;background:#f4f6fa"><h1>HTML Article Approval</h1><p>Review each completed article preview.</p>'
        for item,token in items:
            html+=f'<section style="background:#fff;padding:20px;margin:16px 0;border-radius:12px"><h2>{item["title"]}</h2><p>Status: {item["article_status"]}</p><p><a href="{base}{item["html_path"]}">VIEW HTML PREVIEW</a></p><a href="{base}/api/demo/html-decision/{token}/approve" style="background:#10b981;color:white;padding:10px;text-decoration:none">APPROVE FINAL</a> <a href="{base}/api/demo/html-decision/{token}/reject" style="background:#ef4444;color:white;padding:10px;text-decoration:none">DISAPPROVE FINAL</a></section>'
        html+='</body></html>'; stamp=datetime.now().strftime('%Y-%m-%d %H:%M:%S'); cur.execute("INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)",(uid,'HTML approval digest',html,stamp)); conn.commit(); _send_approval_email(uid,'HTML article approval',html)
    conn.commit(); conn.close()

def process_approval_timers():
    while True:
        try:
            now=datetime.now(); conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor()
            cutoff=(now-timedelta(minutes=APPROVAL_WINDOW_MINUTES)).strftime('%Y-%m-%d %H:%M:%S')
            cur.execute("SELECT * FROM approval_tokens WHERE approval_type='roadmap' AND decision='Provisional' AND first_clicked_at <= ?",(cutoff,)); provisional=cur.fetchall()
            for tok in provisional:
                cur.execute('SELECT * FROM campaign_items WHERE id=?',(tok['campaign_item_id'],)); item=cur.fetchone()
                if not item: continue
                if tok['first_decision']=='approve':
                    cur.execute("UPDATE approval_tokens SET decision='Approved',click_count=2 WHERE id=?",(tok['id'],)); cur.execute("UPDATE campaign_items SET plan_status='Approved',article_status='Generating HTML' WHERE id=?",(item['id'],)); conn.commit()
                    try: generate_html_preview_for_item(item['id'], tok['user_id'])
                    except Exception as exc: print('[HTML Generation Error]', exc)
                else:
                    new_title=item['title']+' — Replacement Research'; new_kw=item['primary_keyword']+' alternatives'; new_token=secrets.token_urlsafe(24)
                    cur.execute("UPDATE approval_tokens SET decision='Rejected',click_count=2 WHERE id=?",(tok['id'],)); cur.execute("UPDATE campaign_items SET title=?,primary_keyword=?,plan_status='Replacement Pending',article_status='Not Created' WHERE id=?",(new_title,new_kw,item['id']))
                    cur.execute('INSERT INTO approval_tokens (user_id,campaign_item_id,approval_type,token,created_at) VALUES (?,?,?,?,?)',(tok['user_id'],item['id'],'roadmap',new_token,now.strftime('%Y-%m-%d %H:%M:%S')))
                    base=APP_BASE_URL.rstrip('/')
                    html=f'<html><body><h1>Replacement Blog Requires Approval</h1><h2>{new_title}</h2><p>Keyword: {new_kw}</p><a href="{base}/api/demo/decision/{new_token}/approve">APPROVE REPLACEMENT</a> &nbsp; <a href="{base}/api/demo/decision/{new_token}/reject">DISAPPROVE AGAIN</a></body></html>'
                    cur.execute('INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)',(tok['user_id'],'Replacement blog requires approval',html,now.strftime('%Y-%m-%d %H:%M:%S')))
                    conn.commit(); _send_approval_email(tok['user_id'],'Replacement blog requires approval',html)
            conn.commit()
            # Send one reminder digest at the configured interval while unfinished plans remain.
            cur.execute("SELECT id,user_id FROM campaigns WHERE status='Roadmap Review' ORDER BY id DESC LIMIT 1"); campaign=cur.fetchone()
            if campaign:
                cur.execute("SELECT * FROM campaign_items WHERE campaign_id=? AND plan_status!='Approved'",(campaign['id'],)); pending=cur.fetchall()
                cur.execute("SELECT created_at FROM demo_emails WHERE user_id=? AND subject LIKE 'Approval reminder%' ORDER BY id DESC LIMIT 1",(campaign['user_id'],)); last=cur.fetchone(); due=True
                if last:
                    try: due=(now-datetime.strptime(last[0],'%Y-%m-%d %H:%M:%S')).total_seconds() >= REMINDER_INTERVAL_MINUTES*60
                    except Exception: pass
                if pending and due:
                    base=(os.environ.get('APP_BASE_URL') or 'http://127.0.0.1:5000').rstrip('/'); html='''<!doctype html><html><head><meta charset="utf-8"><style>body{font-family:Arial;background:#f4f6fa;padding:24px}.card{background:#fff;border-radius:12px;padding:22px;margin:18px auto;max-width:760px}table{width:100%;border-collapse:collapse}td,th{border:1px solid #ddd;padding:8px;text-align:left}th{background:#eef2f7}.btn{display:inline-block;padding:11px 16px;border-radius:7px;color:#fff;text-decoration:none;font-weight:bold;margin:8px 6px 0 0}.yes{background:#10b981}.no{background:#ef4444}</style></head><body><h1>Approval Reminder</h1><p>These blog plans still need a decision. The full research plan is included again.</p>'''
                    for item in pending:
                        cur.execute("SELECT token FROM approval_tokens WHERE campaign_item_id=? AND approval_type='roadmap' AND decision IN ('Pending','Provisional') ORDER BY id DESC LIMIT 1",(item['id'],)); token=cur.fetchone()
                        if token:
                            kws=json.loads(item['keyword_data']); links=json.loads(item['internal_links']); ext=json.loads(item['external_links']); heads=json.loads(item['headings']); prompts=json.loads(item['image_prompts'])
                            rows=''.join(f"<tr><td>{x.get('keyword')}</td><td>{x.get('volume')}</td><td>{x.get('difficulty')}</td><td>{x.get('intent')}</td></tr>" for x in kws)
                            html+=f'<section class="card"><h2>{item["title"]}</h2><p><b>Primary keyword:</b> {item["primary_keyword"]}</p><table><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr>{rows}</table><h3>Internal links and anchor text</h3>'+''.join(f'<p><a href="{x["url"]}">{x["anchor_text"]}</a></p>' for x in links)+f'<h3>External references and anchor text</h3>'+''.join(f'<p><a href="{x["url"]}">{x["anchor_text"]}</a></p>' for x in ext)+f'<h3>Heading plan</h3><p><b>H1:</b> {heads.get("H1","")}</p><p><b>H2:</b> {" | ".join(heads.get("H2",[]))}</p><h3>Image prompts</h3><p>{"<br>".join(prompts)}</p><a class="btn yes" href="{base}/api/demo/decision/{token[0]}/approve">APPROVE</a><a class="btn no" href="{base}/api/demo/decision/{token[0]}/reject">DISAPPROVE</a></section>'
                    html+='</body></html>'; stamp=now.strftime('%Y-%m-%d %H:%M:%S'); cur.execute('INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)',(campaign['user_id'],'Approval reminder — pending blogs',html,stamp)); conn.commit(); _send_approval_email(campaign['user_id'],'Approval reminder — pending blogs',html)
            process_html_approval_digest()
            conn.close()
        except Exception as exc: print('[Approval Timer Error]', exc)
        time.sleep(30)

threading.Thread(target=process_approval_timers, daemon=True).start()

# --- AUTHENTICATION & BREVO OTP ROUTES ---

@app.route('/login')
def login_page():
    if 'user_id' in session:
        return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/register')
def register_page():
    if 'user_id' in session:
        return redirect(url_for('index'))
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login_page'))

@app.route('/api/auth/register', methods=['POST'])
def api_register():
    data = request.get_json() or {}
    username = data.get('username')
    email = data.get('email')
    password = data.get('password')

    if not username or not email or not password:
        return jsonify({'error': 'Username, email, and password are required.'}), 400

    res = SecurityVault.register_user(username, email, password)
    if res['success']:
        return jsonify({'success': True, 'message': 'Registration successful. Please log in.'})
    return jsonify({'error': res['error']}), 400

@app.route('/api/auth/login-request-otp', methods=['POST'])
def api_login_request_otp():
    data = request.get_json() or {}
    username = data.get('username')
    password = data.get('password')

    if not username or not password:
        return jsonify({'error': 'Username/Email and password are required.'}), 400

    auth_res = SecurityVault.authenticate_credentials(username, password)
    if not auth_res['success']:
        return jsonify({'error': auth_res['error']}), 401

    user = auth_res['user']
    user_id = user['id']
    user_email = user['email']

    otp_code = SecurityVault.generate_unique_otp(user_id)

    brevo_vault = SecurityVault.get_api_credentials(user_id, 'brevo_api') or {}
    # Use the current configured default key for login OTP, even if an old vault record remains.
    brevo_key = os.environ.get('BREVO_API_KEY') or DEFAULT_BREVO_API_KEY
    sender_email = os.environ.get('BREVO_SENDER_EMAIL') or DEFAULT_BREVO_SENDER_EMAIL
    otp_result = SecurityVault.send_brevo_otp_email(user_email, otp_code, brevo_key, sender_email)
    print('[OTP Email]', otp_result)

    session['pending_otp_user_id'] = user_id
    session['pending_otp_email'] = user_email

    return jsonify({
        'success': True,
        'otp_required': True,
        'user_id': user_id,
        'masked_email': f"{user_email[:2]}***@{user_email.split('@')[-1]}",
        'message': f'Security OTP code sent to {user_email}'
    })

@app.route('/api/auth/verify-otp', methods=['POST'])
def api_verify_otp():
    data = request.get_json() or {}
    user_id = data.get('user_id') or session.get('pending_otp_user_id')
    otp_code = data.get('otp_code')

    if not user_id or not otp_code:
        return jsonify({'error': 'User ID and OTP code are required.'}), 400

    verify_res = SecurityVault.verify_user_otp(user_id, otp_code)
    if verify_res['success']:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        user = cursor.fetchone()
        conn.close()

        session.pop('pending_otp_user_id', None)
        session.pop('pending_otp_email', None)

        session['user_id'] = user['id']
        session['username'] = user['username']
        session['email'] = user['email']
        session['active_slot_id'] = user['active_slot_id'] if 'active_slot_id' in user.keys() else 1

        return jsonify({'success': True, 'message': 'OTP Verified successfully!', 'user': dict(user)})

    return jsonify({'error': verify_res['error']}), 400

# --- 5 WORKSPACE SLOT MANAGEMENT ROUTES ---

@app.route('/api/auth/switch-slot', methods=['POST'])
@login_required
def switch_workspace_slot():
    user_id = session['user_id']
    data = request.get_json() or {}
    slot_number = int(data.get('slot_number', 1))

    if slot_number < 1 or slot_number > 5:
        return jsonify({'error': 'Slot number must be between 1 and 5'}), 400

    SecurityVault.switch_active_slot(user_id, slot_number)
    session['active_slot_id'] = slot_number

    slot_details = SecurityVault.get_slot_details(user_id, slot_number)
    return jsonify({'status': 'slot switched', 'active_slot': slot_details})

@app.route('/api/auth/slot-settings', methods=['GET', 'POST'])
@login_required
def handle_slot_settings():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)

    if request.method == 'POST':
        data = request.get_json() or {}
        slot_name = data.get('slot_name', f'Slot #{active_slot}')
        domain_url = data.get('domain_url', '')
        target_goal = data.get('target_goal', 'Organic Search Traffic')
        word_count_target = data.get('word_count_target', '1500-2000')
        destination_platform = data.get('destination_platform', 'local')

        SecurityVault.update_workspace_slot(user_id, active_slot, slot_name, domain_url, target_goal, word_count_target, destination_platform)
        return jsonify({'status': 'slot settings saved successfully'})

    details = SecurityVault.get_slot_details(user_id, active_slot)
    return jsonify(details)

# --- WORKSPACE DASHBOARD ROUTES ---

@app.route('/')
@login_required
def index():
    return render_template('index.html', user={'username': session.get('username'), 'email': session.get('email')})

@app.route('/published_posts/<path:filename>')
def serve_published_post(filename):
    return send_from_directory('published_posts', filename)

@app.route('/api/vault/credentials', methods=['GET', 'POST'])
@login_required
def handle_vault_credentials():
    user_id = session['user_id']
    
    if request.method == 'POST':
        data = request.get_json() or {}
        service_name = data.get('service_name')
        account_alias = data.get('account_alias', 'Primary Account')
        credentials = data.get('credentials', {})

        if not service_name:
            return jsonify({'error': 'service_name is required'}), 400

        SecurityVault.save_api_credentials(user_id, service_name, credentials, account_alias=account_alias)
        return jsonify({'status': 'credentials securely saved in workspace vault'})

    summary = SecurityVault.get_all_user_vault_summary(user_id)
    services = {}
    for s in ['blogger_api', 'brevo_api', 'wordpress_api', 'dataforseo_api', 'chat_api', 'image_api']:
        services[s] = SecurityVault.get_api_credentials(user_id, s)

    return jsonify({'summary': summary, 'services': services})

@app.route('/api/projects/settings', methods=['GET','POST'])
@login_required
def project_ai_settings():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor()
    if request.method=='POST':
        d=request.get_json() or {}
        fields=['domain_url','destination_platform','chat_credential_id','image_credential_id','seo_credential_id','blogger_credential_id','target_country','target_region','target_city','target_language']
        values=[d.get(f) for f in fields]
        cur.execute(f"UPDATE user_workspace_slots SET {', '.join(x+'=?' for x in fields)} WHERE user_id=? AND slot_number=?",values+[user_id,slot]); conn.commit(); conn.close(); return jsonify({'success':True,'message':'Project research and model selections saved.'})
    cur.execute('SELECT * FROM user_workspace_slots WHERE user_id=? AND slot_number=?',(user_id,slot)); row=cur.fetchone(); conn.close(); return jsonify(dict(row) if row else {})

@app.route('/api/vault/accounts/<service_name>', methods=['GET'])
@login_required
def vault_accounts(service_name):
    user_id=session['user_id']; allowed=['chat_api','image_api','dataforseo_api','blogger_api','wordpress_api']
    if service_name not in allowed: return jsonify({'error':'Unsupported service.'}),400
    return jsonify([{'id':x['id'],'account_alias':x['account_alias'],'provider':x['data'].get('provider'),'model':x['data'].get('model'),'updated_at':x['updated_at']} for x in SecurityVault.get_service_credentials(user_id,service_name)])

@app.route('/api/vault/delete-credential/<int:cred_id>', methods=['DELETE', 'POST'])
@login_required
def delete_vault_credential(cred_id):
    user_id = session['user_id']
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM user_credentials_vault WHERE id = ? AND user_id = ?", (cred_id, user_id))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'message': 'Vault credential removed.'})

@app.route('/api/vault/test-ai', methods=['POST'])
@login_required
def test_ai_provider():
    user_id=session['user_id']; d=request.get_json() or {}; service=d.get('service_name','chat_api')
    if SAFE_TEST_MODE:
        return jsonify({'success':True,'test_mode':True,'message':'Safe Test Mode: no Chat or Image API request was made. Provider workflow is ready.'})
    creds=SecurityVault.get_api_credentials(user_id,service) or {}
    # Test the values currently in the form even before the customer presses Save.
    if d.get('api_key'):
        creds.update({k:d[k] for k in ['provider','api_key','model','endpoint'] if d.get(k) is not None})
    if service=='image_api': result=AIProviderClient.image(creds,'A simple neutral test image for API connectivity')
    else: result=AIProviderClient.chat(creds,'Reply with exactly: API connection successful')
    return jsonify(result), (200 if result.get('success') else 400)

@app.route('/api/vault/test-blogger', methods=['POST'])
@login_required
def test_blogger_connection():
    user_id = session['user_id']
    data = request.get_json() or {}
    blog_id = data.get('blogger_blog_id')
    access_token = data.get('access_token')

    if not blog_id or not access_token:
        blogger_vault = SecurityVault.get_api_credentials(user_id, 'blogger_api')
        blog_id = blog_id or blogger_vault.get('blogger_blog_id')
        access_token = access_token or blogger_vault.get('access_token')

    if not blog_id or not access_token:
        return jsonify({'success': False, 'error': 'Blogger Blog ID and Access Token are required.'}), 400

    url = f"https://www.googleapis.com/blogger/v3/blogs/{blog_id.strip()}"
    headers = {"Authorization": f"Bearer {access_token.strip()}"}

    try:
        resp = requests.get(url, headers=headers, timeout=10)
        res_data = resp.json()
        if resp.status_code == 200:
            return jsonify({'success': True, 'blog_name': res_data.get('name'), 'url': res_data.get('url')})
        else:
            error_msg = res_data.get('error', {}).get('message', resp.text)
            return jsonify({'success': False, 'error': f"Blogger API Error ({resp.status_code}): {error_msg}"})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/stats', methods=['GET'])
@login_required
def get_stats():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM posts WHERE user_id = ? AND slot_number = ?", (user_id, active_slot))
    total_posts = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM backlinks WHERE user_id = ? AND slot_number = ?", (user_id, active_slot))
    total_backlinks = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM backlinks WHERE user_id = ? AND slot_number = ? AND is_found = 1 AND is_dofollow = 1", (user_id, active_slot))
    active_dofollow = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM scheduled_queue WHERE user_id = ? AND slot_number = ? AND status = 'Scheduled'", (user_id, active_slot))
    scheduled_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM social_posts_log WHERE user_id = ? AND slot_number = ? AND status = 'Success'", (user_id, active_slot))
    social_shares = cursor.fetchone()[0]
    
    conn.close()
    return jsonify({
        'active_slot': active_slot,
        'total_posts': total_posts,
        'total_backlinks': total_backlinks,
        'active_dofollow': active_dofollow,
        'scheduled_count': scheduled_count,
        'social_shares': social_shares
    })

@app.route('/api/research/ai-roadmap', methods=['POST'])
@login_required
def ai_research_roadmap():
    if SAFE_TEST_MODE:
        return jsonify({'error':'Safe Test Mode is active. Set SAFE_TEST_MODE=0 before using live Chat research.'}),400
    user_id=session['user_id']; slot=session.get('active_slot_id',1); d=request.get_json() or {}; domain=(d.get('domain_url') or '').strip(); country=d.get('country') or 'India'; language=d.get('language_code') or 'en'
    try: days=int(d.get('days',7)); posts_per_day=int(d.get('posts_per_day',1))
    except Exception: return jsonify({'error':'Campaign days and articles per day must be numbers.'}),400
    if days < 1 or days > 30 or posts_per_day not in [1,2,3]: return jsonify({'error':'Choose 1-30 days and 1-3 articles per day.'}),400
    if not domain: return jsonify({'error':'Website URL is required.'}),400
    pages=ResearchAgent.crawl_and_extract_site_pages(domain,user_id=user_id); info=ResearchAgent.analyze_customer_website(domain); chat=SecurityVault.get_api_credentials(user_id,'chat_api') or {}
    if not chat.get('api_key'): return jsonify({'error':'Save and select a Chat API before live research.'}),400
    page_context='\n'.join(f"URL: {p.get('page_url')} | Page topic: {p.get('page_title')}" for p in pages[:100])
    prompt=f'''You are an SEO research strategist. Research the current web for the business website {domain} in target country {country}, language {language}. Do not use the website page names as keywords automatically. Find current trends, recent news, competitor topics, search questions, and useful long-tail opportunities. Then match each selected topic back to the most relevant pages from this crawled page list. Create exactly {days * posts_per_day} article plans for a {days}-day campaign with {posts_per_day} article(s) per day. Return ONLY valid JSON with this shape: {{"articles":[{{"title":"...","primary_keyword":"...","keywords":[{{"keyword":"...","volume":"AI estimate or unavailable","difficulty":"Low/Medium/High/AI estimate","intent":"..."}}],"internal_links":[{{"url":"...","anchor_text":"...","reason":"..."}}],"external_links":[{{"url":"...","anchor_text":"...","reason":"..."}}],"headings":{{"H1":"...","H2":["..."],"H3":["..."],"H4":[]}},"image_prompts":["..."],"video_url":"","video_reason":"...","research_notes":"..."}}]}}. Each article needs 6 to 10 related keywords, multiple relevant internal links when useful, at least 2 trustworthy external sources when available, natural titles without forcing the brand name, and topic-specific image prompts. Never invent exact search volume; label unavailable values as AI estimates. Crawled pages:\n{page_context}'''
    result=AIProviderClient.chat(chat,prompt)
    if not result.get('success'): return jsonify({'error':'Chat research failed: '+result.get('error','Unknown error')}),400
    raw=result.get('content','').strip(); raw=raw.replace('```json','').replace('```','').strip()
    try: plans=json.loads(raw).get('articles',[])
    except Exception: return jsonify({'error':'Chat API did not return valid JSON roadmap.','raw_preview':raw[:1000]}),400
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); now=datetime.now().strftime('%Y-%m-%d %H:%M:%S'); cur.execute("UPDATE campaigns SET status='Archived' WHERE user_id=? AND status='Roadmap Review'",(user_id,)); cur.execute("UPDATE approval_tokens SET decision='Expired' WHERE user_id=? AND decision IN ('Pending','Provisional')",(user_id,)); cur.execute('INSERT INTO campaigns (user_id,slot_number,domain_url,target_country,language_code,days,posts_per_day,status,created_at) VALUES (?,?,?,?,?,?,?,?,?)',(user_id,slot,domain,country,language,days,posts_per_day,'Roadmap Review',now)); campaign_id=cur.lastrowid
    for i,plan in enumerate(plans[:days * posts_per_day]):
        kws=plan.get('keywords',[]); links=plan.get('internal_links',[]); ext=plan.get('external_links',[]); heads=plan.get('headings',{}); prompts=plan.get('image_prompts',[]); cur.execute('''INSERT INTO campaign_items (campaign_id,day_number,post_number,title,primary_keyword,keyword_data,internal_links,external_links,headings,image_prompts,video_url,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(campaign_id,(i // posts_per_day)+1,(i % posts_per_day)+1,plan.get('title','Untitled researched article'),plan.get('primary_keyword',''),json.dumps(kws),json.dumps(links),json.dumps(ext),json.dumps(heads),json.dumps(prompts),plan.get('video_url',''),now)); item_id=cur.lastrowid; cur.execute('INSERT INTO approval_tokens (user_id,campaign_item_id,approval_type,token,created_at) VALUES (?,?,?,?,?)',(user_id,item_id,'roadmap',secrets.token_urlsafe(24),now))
    conn.commit()
    cur.execute('SELECT * FROM campaign_items WHERE campaign_id=? ORDER BY day_number,post_number',(campaign_id,)); email='<html><head><meta charset="utf-8"><style>body{font-family:Arial;padding:24px;background:#f4f6fa}.card{background:#fff;padding:20px;margin:16px auto;max-width:760px;border-radius:12px}table{width:100%;border-collapse:collapse}td,th{border:1px solid #ddd;padding:7px;text-align:left}th{background:#eef2f7}a{display:inline-block;padding:10px 14px;background:#10b981;color:#fff;text-decoration:none;border-radius:6px;margin:6px 6px 0 0}.no{background:#ef4444}</style></head><body><h1>Roadmap Approval</h1><p>Live Chat research completed. DataForSEO was not used.</p>'
    base=(os.environ.get('APP_BASE_URL') or 'http://127.0.0.1:5000').rstrip('/')
    rows=list(cur.fetchall())
    for row in rows:
        cur.execute("SELECT token FROM approval_tokens WHERE campaign_item_id=? ORDER BY id DESC LIMIT 1",(row['id'],)); token=cur.fetchone()[0]; kws=json.loads(row['keyword_data'] or '[]'); links=json.loads(row['internal_links'] or '[]'); ext=json.loads(row['external_links'] or '[]'); heads=json.loads(row['headings'] or '{}'); prompts=json.loads(row['image_prompts'] or '[]'); keyword_rows=''.join(f"<tr><td>{x.get('keyword')}</td><td>{x.get('volume')}</td><td>{x.get('difficulty')}</td><td>{x.get('intent')}</td></tr>" for x in kws); internal=''.join(f"<li><a href='{x.get('url','')}'>{x.get('anchor_text','relevant internal page')}</a> — {x.get('reason','')}</li>" for x in links); external=''.join(f"<li><a href='{x.get('url','')}'>{x.get('anchor_text','trusted source')}</a> — {x.get('reason','')}</li>" for x in ext); email+=f'<section class="card"><h2>Day {row["day_number"]} / Blog {row["post_number"]}: {row["title"]}</h2><p><b>Primary keyword:</b> {row["primary_keyword"]}</p><table><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr>{keyword_rows}</table><h3>Internal links and anchor text</h3><ul>{internal}</ul><h3>External references and anchor text</h3><ul>{external}</ul><h3>Heading plan</h3><p><b>H1:</b> {heads.get("H1",row["title"])}</p><p><b>H2:</b> {" | ".join(heads.get("H2",[]))}</p><p><b>H3:</b> {" | ".join(heads.get("H3",[]))}</p><h3>Image prompts</h3><p>{"<br>".join(prompts)}</p><a href="{base}/api/demo/decision/{token}/approve">APPROVE</a><a class="no" href="{base}/api/demo/decision/{token}/reject">DISAPPROVE</a></section>'
    roadmap_rows=[]; cur.execute('SELECT id,day_number,post_number,title,primary_keyword FROM campaign_items WHERE campaign_id=? ORDER BY day_number,post_number',(campaign_id,)); roadmap_rows=[{'plan_id':r['id'],'day':r['day_number'],'topic':r['title'],'keyword':r['primary_keyword'],'competition':'AI researched','target_link':'','target_anchor':'See approved research in email'} for r in cur.fetchall()]
    email+='</body></html>'; now2=datetime.now().strftime('%Y-%m-%d %H:%M:%S'); cur.execute('INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)',(user_id,'Live Chat roadmap approval',email,now2)); email_id=cur.lastrowid; conn.commit(); conn.close(); sent=_send_approval_email(user_id,'Live Chat roadmap approval',email)
    return jsonify({'success':True,'campaign_id':campaign_id,'email_id':email_id,'articles':min(len(plans),days*posts_per_day),'email_sent':sent,'suggested_roadmap':roadmap_rows,'message':'Live Chat research roadmap created and approval email sent when Brevo is configured.'})

@app.route('/api/auditor/analyze-domain', methods=['POST'])
@login_required
def analyze_domain():
    user_id = session['user_id']; slot = session.get('active_slot_id', 1)
    data = request.get_json() or {}; domain = (data.get('domain_url') or '').strip()
    if not domain: return jsonify({'error': 'Website URL is required.'}), 400
    # Customers choose names; numeric DataForSEO location codes stay internal.
    country = (data.get('country') or 'India').strip(); region = (data.get('region') or '').strip(); city = (data.get('city') or '').strip(); language_code = data.get('language_code') or 'en'
    location_code = {'india': 2356, 'united states': 2840, 'usa': 2840, 'united kingdom': 2826, 'canada': 2124, 'australia': 2036, 'uae': 2784}.get(country.lower(), 2356)
    info = ResearchAgent.analyze_customer_website(domain)
    pages = ResearchAgent.crawl_and_extract_site_pages(domain, user_id=user_id)
    seed_parts = info.get('headings', []) + [info.get('title',''), info.get('description','')]
    seed = next((x for x in seed_parts if x), 'business services')
    ideas = ResearchAgent.search_keywords_serpapi(seed)
    keywords = list(dict.fromkeys([k for k in ([seed] + ideas.get('keywords', []) + ideas.get('questions', [])) if k]))[:10]
    conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row; cur = conn.cursor()
    cur.execute('SELECT seo_credential_id FROM user_workspace_slots WHERE user_id=? AND slot_number=?',(user_id,slot)); seo_row=cur.fetchone(); seo_creds=SecurityVault.get_api_credentials_by_id(user_id,'dataforseo_api',seo_row[0]) if seo_row and seo_row[0] else (SecurityVault.get_api_credentials(user_id,'dataforseo_api') or {})
    labs_result=DataForSEOClient.labs_keyword_overview(seo_creds,keywords,location_code,language_code) if seo_creds.get('login') and seo_creds.get('password') else {'success':False,'data':{}}
    metric_map={}
    try:
        for item in (((labs_result.get('data') or {}).get('tasks') or [{}])[0].get('result') or [{}])[0].get('items') or []:
            metric_map[item.get('keyword', '')]=item.get('keyword_info',{})
    except Exception: pass
    now = __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    roadmap=[]
    for i, kw in enumerate(dict.fromkeys([k for k in keywords if k])):
        page = pages[i % len(pages)] if pages else {'page_url': domain, 'page_title': 'main service'}
        metrics=metric_map.get(kw,{})
        volume=metrics.get('search_volume'); competition=str(metrics.get('competition_level') or 'Research required'); difficulty=metrics.get('keyword_difficulty')
        cur.execute('''INSERT OR IGNORE INTO keyword_research
            (user_id,slot_number,domain_url,keyword,search_volume,keyword_difficulty,competition,intent,source,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)''', (user_id,slot,domain,kw,volume,difficulty,competition,'Informational / commercial','DataForSEO Labs' if labs_result.get('success') else 'Website + Google',now))
        cur.execute("SELECT id FROM content_plans WHERE user_id=? AND slot_number=? AND primary_keyword=? AND status IN ('Planned','Approved') ORDER BY id DESC LIMIT 1",(user_id,slot,kw)); existing_plan=cur.fetchone()
        if existing_plan: plan_id=existing_plan[0]
        else:
            cur.execute('''INSERT INTO content_plans (user_id,slot_number,title,primary_keyword,supporting_keywords,target_link,target_anchor,external_sources,image_plan,video_needed,status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(user_id,slot,kw.title(),kw,'[]',page['page_url'],page['page_title'],'[]','{"count":"2-4 relevant images","alt_text":true}',0,'Planned',now)); plan_id=cur.lastrowid
        roadmap.append({'day': i+1, 'topic': kw.title(), 'keyword': kw, 'search_volume':volume, 'difficulty':difficulty, 'competition':competition, 'target_link': page['page_url'], 'target_anchor': page['page_title'], 'plan_id':plan_id})
    conn.commit(); conn.close()
    return jsonify({'status':'success','domain_info':info,'pages':pages,'location':{'country':country,'region':region,'city':city,'language_code':language_code,'location_code':location_code},'suggested_roadmap':roadmap,'message':'Roadmap saved for the selected location. DataForSEO will use the location code internally for volume, difficulty, and live competitor results.'})

@app.route('/api/seo/research', methods=['POST'])
@login_required
def run_seo_research():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); data=request.get_json() or {}
    keywords=[k.strip() for k in data.get('keywords',[]) if k and k.strip()]
    if not DATAFORSEO_ENABLED:
        return jsonify({'success':False,'disabled':True,'error':'DataForSEO is disabled. The current project uses Chat API research only.'}),400
    if SAFE_TEST_MODE:
        return jsonify({'success':True,'test_mode':True,'message':'Safe Test Mode: no DataForSEO request was made.','volume':{'success':True,'test_mode':True,'items':[{'keyword':k,'search_volume':'TEST DATA','difficulty':'TEST DATA'} for k in keywords]},'serp':{}})
    if not keywords: return jsonify({'error':'Provide at least one keyword.'}),400
    creds=SecurityVault.get_api_credentials(user_id,'dataforseo_api') or {}
    # The Test button may send unsaved form values; use them immediately and do not require a prior save click.
    if data.get('login') and data.get('password'):
        creds={'login':data.get('login'),'password':data.get('password')}
    volume=DataForSEOClient.keyword_volume(creds, keywords, data.get('location_code',2356), data.get('language_code','en'))
    serp={k:DataForSEOClient.serp(creds,k,data.get('location_code',2356),data.get('language_code','en')) for k in keywords[:10]}
    conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); now=__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for k in keywords:
        cur.execute("UPDATE keyword_research SET source='DataForSEO', status='Researched' WHERE user_id=? AND slot_number=? AND keyword=?",(user_id,slot,k))
    conn.commit(); conn.close()
    return jsonify({'success': volume.get('success',False), 'volume':volume, 'serp':serp, 'message':'DataForSEO research completed or returned a provider error.'})

@app.route('/api/demo/campaign', methods=['POST'])
@login_required
def create_demo_campaign():
    global APP_BASE_URL
    if 'APP_BASE_URL' not in os.environ:
        APP_BASE_URL=request.host_url.rstrip('/')
    user_id=session['user_id']; slot=session.get('active_slot_id',1); d=request.get_json() or {}
    domain=(d.get('domain_url') or '').strip(); country=d.get('country') or 'India'; language=d.get('language_code') or 'en'
    try: days=int(d.get('days',7)); per_day=int(d.get('posts_per_day',2))
    except Exception: return jsonify({'error':'Days and posts per day must be numbers.'}),400
    if days<1 or days>30 or per_day not in [1,2,3]: return jsonify({'error':'Demo mode supports 1-30 days and 1-3 posts per day.'}),400
    if not domain: return jsonify({'error':'Website URL is required.'}),400
    info=ResearchAgent.analyze_customer_website(domain); pages=ResearchAgent.crawl_and_extract_site_pages(domain,user_id=user_id)
    page_topics=[(p.get('page_title') or '').strip() for p in pages if (p.get('page_title') or '').strip()]
    seed=(page_topics[0] if page_topics else info.get('title') or 'Customer business').strip()
    # Local test research derives topics from crawled page labels instead of repeating the brand title.
    base=[]
    for topic in page_topics[:12]:
        clean=' '.join(topic.split())
        if len(clean)>4 and clean.lower() not in [x.lower() for x in base]: base.append(clean)
    if not base: base=[seed]
    base += [f'{seed} seasonal ideas', f'best {seed} combinations', f'{seed} buying guide', f'{seed} common mistakes']
    now=datetime.now().strftime('%Y-%m-%d %H:%M:%S'); conn=sqlite3.connect(DB_PATH); cur=conn.cursor()
    # A new test campaign supersedes all earlier demo campaigns and invalidates their email buttons.
    cur.execute("UPDATE campaigns SET status='Archived' WHERE user_id=? AND status='Roadmap Review'",(user_id,))
    cur.execute("UPDATE approval_tokens SET decision='Expired' WHERE user_id=? AND decision IN ('Pending','Provisional')",(user_id,))
    cur.execute("INSERT INTO campaigns (user_id,slot_number,domain_url,target_country,language_code,days,posts_per_day,status,created_at) VALUES (?,?,?,?,?,?,?,?,?)",(user_id,slot,domain,country,language,days,per_day,'Roadmap Review',now)); campaign_id=cur.lastrowid
    for day in range(1,days+1):
        for post in range(1,per_day+1):
            idx=(day-1)*per_day+(post-1); kw=base[idx%len(base)]; page=pages[idx%len(pages)] if pages else {'page_url':domain,'page_title':'relevant service page'}
            article_keywords=(base[idx%len(base):]+base[:idx%len(base)])[:8]
            kws=[]
            for j,k in enumerate(article_keywords): kws.append({'keyword':k,'volume':'Demo estimate: '+str(max(90,1200-j*130)),'difficulty':['Low','Medium','High'][j%3],'intent':'Informational' if j%2 else 'Commercial'})
            headings={'H1':kw.title(),'H2':['Overview and practical use','What competitors miss','How to choose the right option','Frequently Asked Questions'],'H3':['Costs and examples','Common mistakes','Implementation steps'],'H4':['Checklist','Useful references'],'H5':[],'H6':[]}
            related_pages=[]
            for offset in range(min(3,len(pages))):
                candidate=pages[(idx+offset)%len(pages)]
                if candidate.get('page_url') not in [x.get('page_url') for x in related_pages]: related_pages.append(candidate)
            internal=[{'url':x['page_url'],'anchor_text':x.get('page_title') or 'related website page'} for x in related_pages] or [{'url':domain,'anchor_text':'customer website'}]
            external=[{'url':'https://developers.google.com/search/docs','anchor_text':'Google Search documentation'},{'url':'https://www.nngroup.com/articles/','anchor_text':'user experience research'}]
            prompts=[f'Editorial photograph illustrating {kw}, natural lighting, no text, no logos, professional magazine style.',f'Practical real-world scene related to {kw}, authentic people and setting, no text or logos.']
            cur.execute('''INSERT INTO campaign_items (campaign_id,day_number,post_number,title,primary_keyword,keyword_data,internal_links,external_links,headings,image_prompts,video_url,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(campaign_id,day,post,kw.title(),kw,json.dumps(kws),json.dumps(internal),json.dumps(external),json.dumps(headings),json.dumps(prompts),'',''+now))
            item_id=cur.lastrowid; token=secrets.token_urlsafe(24)
            cur.execute('INSERT INTO approval_tokens (user_id,campaign_item_id,approval_type,token,created_at) VALUES (?,?,?,?,?)',(user_id,item_id,'roadmap',token,now))
    conn.commit(); cur.execute('SELECT * FROM campaign_items WHERE campaign_id=? ORDER BY day_number,post_number',(campaign_id,)); items=cur.fetchall()
    base_url = (os.environ.get('APP_BASE_URL') or request.host_url.rstrip('/')).rstrip('/')
    email='''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>body{font-family:Arial,sans-serif;background:#f4f6fa;color:#172033;margin:0;padding:24px}.wrap{max-width:760px;margin:auto}.card{background:#fff;border:1px solid #e3e8f0;border-radius:14px;padding:22px;margin:18px 0;box-shadow:0 3px 12px rgba(15,23,42,.06)}h1{color:#111827}h2{color:#334155;border-bottom:1px solid #e5e7eb;padding-bottom:10px}table{width:100%;border-collapse:collapse;margin-top:12px}td,th{border:1px solid #e5e7eb;padding:9px;text-align:left;font-size:13px}th{background:#f1f5f9}.btn{display:inline-block;padding:12px 18px;border-radius:8px;color:white!important;text-decoration:none;font-weight:700;margin:6px 6px 0 0}.yes{background:#10b981}.no{background:#ef4444}.muted{color:#64748b;font-size:13px}</style></head><body><div class="wrap"><h1>AutoBlog Roadmap Approval</h1><p class="muted">Demo mode: keyword metrics are estimates and no paid research API was used.</p>'''

    for row in items:
        data=json.loads(row[6]); internal=json.loads(row[7]); external=json.loads(row[8]); headings=json.loads(row[9]); prompts=json.loads(row[10]);
        cur.execute('SELECT token FROM approval_tokens WHERE campaign_item_id=? AND approval_type="roadmap"',(row[0],)); tok=cur.fetchone()[0]
        email+=f'<section class="card"><h2>Day {row[2]} / Blog {row[3]}: {row[4]}</h2><p><b>Primary keyword:</b> {row[5]}</p><table><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr>'+''.join(f"<tr><td>{x['keyword']}</td><td>{x['volume']}</td><td>{x['difficulty']}</td><td>{x['intent']}</td></tr>" for x in data)+'</table><h3>Internal links</h3>'+''.join(f"<p><a href='{x['url']}'>{x['anchor_text']}</a></p>" for x in internal)+'<h3>External references</h3>'+''.join(f"<p><a href='{x['url']}'>{x['anchor_text']}</a></p>" for x in external)+f'<h3>Heading plan</h3><p><b>H1:</b> {headings["H1"]}</p><p><b>H2:</b> '+ ' | '.join(headings['H2']) +'</p><p><b>H3:</b> '+ ' | '.join(headings['H3']) +'</p><h3>Image prompts</h3><p>'+ '<br>'.join(prompts) + f'</p><p><a class="btn yes" href="{base_url}/api/demo/decision/{tok}/approve">APPROVE BLOG PLAN</a><a class="btn no" href="{base_url}/api/demo/decision/{tok}/reject">DISAPPROVE BLOG PLAN</a></p></section>'
    email+='</div></body></html>'
    cur.execute('INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)',(user_id,'Demo roadmap approval — no API used',email,now)); email_id=cur.lastrowid; conn.commit(); conn.close()
    sent=_send_approval_email(user_id,'Your AutoBlog roadmap is ready for approval',email)
    msg='Roadmap created. Live Brevo approval email sent to your email.' if sent else 'Roadmap created locally. Brevo email was not sent; open the local preview.'
    return jsonify({'success':True,'campaign_id':campaign_id,'email_id':email_id,'items':len(items),'email_sent':sent,'base_url':APP_BASE_URL,'message':msg})

@app.route('/api/demo/review/<int:campaign_id>', methods=['GET'])
@login_required
def demo_review_page(campaign_id):
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT * FROM campaigns WHERE id=? AND user_id=?',(campaign_id,session['user_id'])); campaign=cur.fetchone()
    if not campaign: conn.close(); return '<h2>Campaign not found.</h2>',404
    cur.execute('SELECT * FROM campaign_items WHERE campaign_id=? ORDER BY day_number,post_number',(campaign_id,)); items=cur.fetchall(); conn.close()
    cards=[]
    for item in items:
        kws=json.loads(item['keyword_data'] or '[]'); links=json.loads(item['internal_links'] or '[]'); ext=json.loads(item['external_links'] or '[]'); heads=json.loads(item['headings'] or '{}'); prompts=json.loads(item['image_prompts'] or '[]')
        conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute("SELECT token FROM approval_tokens WHERE campaign_item_id=? AND approval_type='roadmap' AND decision IN ('Pending','Provisional') ORDER BY id DESC LIMIT 1",(item['id'],)); tok=cur.fetchone(); conn.close(); token=tok['token'] if tok else ''
        rows=''.join('<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>'.format(html_lib.escape(str(x.get('keyword',''))),html_lib.escape(str(x.get('volume',''))),html_lib.escape(str(x.get('difficulty',''))),html_lib.escape(str(x.get('intent',''))) ) for x in kws)
        internal=''.join('<li><a href="{}">{}</a> — {}</li>'.format(html_lib.escape(str(x.get('url',''))),html_lib.escape(str(x.get('anchor_text',''))),html_lib.escape(str(x.get('reason','Relevant page'))) ) for x in links)
        external=''.join('<li><a href="{}">{}</a> — {}</li>'.format(html_lib.escape(str(x.get('url',''))),html_lib.escape(str(x.get('anchor_text',''))),html_lib.escape(str(x.get('reason','Relevant source'))) ) for x in ext)
        cards.append('''<section class="card" id="item-{id}"><div class="meta">Day {day} · Blog {post} · <span class="status">{status}</span></div><h2>{title}</h2><p><b>Primary keyword:</b> {keyword}</p><table><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr>{rows}</table><h3>Internal links and anchor text</h3><ul>{internal}</ul><h3>External references and anchor text</h3><ul>{external}</ul><h3>Heading plan</h3><p><b>H1:</b> {h1}</p><p><b>H2:</b> {h2}</p><p><b>H3:</b> {h3}</p><h3>Image prompts</h3><ol>{prompts}</ol><p><button class="yes" onclick="decide('{token}','approve',this)">APPROVE</button><button class="no" onclick="decide('{token}','reject',this)">DISAPPROVE</button></p></section>'''.format(id=item['id'],day=item['day_number'],post=item['post_number'],status=html_lib.escape(item['plan_status']),title=html_lib.escape(item['title']),keyword=html_lib.escape(item['primary_keyword']),rows=rows,internal=internal or '<li>No internal link recorded.</li>',external=external or '<li>No external source recorded.</li>',h1=html_lib.escape(heads.get('H1',item['title'])),h2=html_lib.escape(' | '.join(heads.get('H2',[]))),h3=html_lib.escape(' | '.join(heads.get('H3',[]))),prompts=''.join('<li>{}</li>'.format(html_lib.escape(str(x))) for x in prompts) or '<li>No image prompt recorded.</li>',token=token))
    page='''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Roadmap Review</title><style>body{{font-family:Arial;background:#f4f6fa;color:#172033;padding:24px}}.wrap{{max-width:1000px;margin:auto}}.card{{background:#fff;padding:24px;margin:20px 0;border-radius:14px;box-shadow:0 3px 15px #dbe2ec}}.meta{{color:#64748b;font-weight:bold}}table{{width:100%;border-collapse:collapse}}td,th{{border:1px solid #dbe2ec;padding:8px;text-align:left}}th{{background:#eef2f7}}a{{color:#0f172a;font-weight:bold}}.yes,.no{{border:0;border-radius:7px;color:#fff;padding:12px 18px;font-weight:bold;margin-right:8px;cursor:pointer}}.yes{{background:#10b981}}.no{{background:#ef4444}}.done{{opacity:.55}}</style><script>async function decide(token,decision,button){{if(!token){{alert('This item has no active approval token.');return;}}button.disabled=true;const r=await fetch('/api/demo/decision/'+token+'/'+decision,{{method:'POST'}});if(r.ok){{button.closest('.card').classList.add('done');button.closest('.card').querySelector('.status').innerText=decision==='approve'?'Approved':'Replacement Pending';}}else{{button.disabled=false;alert('This approval link is expired or already finalized.');}}}} </script></head><body><div class="wrap"><h1>Roadmap Review</h1><p>Approve or disapprove each draft below. This local page does not send email.</p>{cards}</div></body></html>'''.format(cards=''.join(cards))
    return page

@app.route('/api/demo/emails', methods=['GET'])
@login_required
def demo_emails():
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT id,subject,created_at FROM demo_emails WHERE user_id=? ORDER BY id DESC',(session['user_id'],)); rows=[dict(x) for x in cur.fetchall()]; conn.close(); return jsonify(rows)

@app.route('/api/demo/email/<int:email_id>', methods=['GET'])
@login_required
def demo_email(email_id):
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT html_content FROM demo_emails WHERE id=? AND user_id=?',(email_id,session['user_id'])); row=cur.fetchone(); conn.close(); return (row['html_content'],200,{'Content-Type':'text/html'}) if row else (jsonify({'error':'Email not found'}),404)

def generate_html_preview_for_item(item_id, user_id):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute('SELECT * FROM campaign_items WHERE id=?', (item_id,))
    item = cur.fetchone()
    if not item:
        conn.close()
        return None
    headings = json.loads(item['headings'] or '{}')
    links = json.loads(item['internal_links'] or '[]')
    external = json.loads(item['external_links'] or '[]')
    prompts = json.loads(item['image_prompts'] or '[]')
    os.makedirs('published_posts/demo', exist_ok=True)
    slug = ContentGenerator.slugify(item['title']) + '-' + str(item['id'])
    path = 'published_posts/demo/' + slug + '.html'
    h2s = headings.get('H2') or ['Overview and practical context', 'How to apply the advice', 'Common mistakes', 'Frequently Asked Questions']
    live_article = ''
    live_images = []
    image_errors = []
    if not SAFE_TEST_MODE:
        cur.execute('SELECT slot_number FROM campaigns WHERE id=?',(item['campaign_id'],)); campaign_row=cur.fetchone(); slot=campaign_row[0] if campaign_row else 1
        cur.execute('SELECT chat_credential_id,image_credential_id FROM user_workspace_slots WHERE user_id=? AND slot_number=?',(user_id,slot)); selection=cur.fetchone() or (None,None)
        chat=SecurityVault.get_api_credentials_by_id(user_id,'chat_api',selection[0]) if selection[0] else (SecurityVault.get_api_credentials(user_id,'chat_api') or {})
        image_api=SecurityVault.get_api_credentials_by_id(user_id,'image_api',selection[1]) if selection[1] else (SecurityVault.get_api_credentials(user_id,'image_api') or {})
        research_context=json.dumps({'keywords':json.loads(item['keyword_data'] or '[]'),'internal_links':links,'external_links':external,'headings':headings,'video_url':item['video_url'] or ''})
        ai=AIProviderClient.chat(chat, f'Write the final 1200-1800 word HTML blog for {item["title"]}. Use this approved research exactly: {research_context}. Include natural links and anchors, FAQ, schema, H1-H6 where useful, and return only article HTML. Use one featured image prompt only; do not create additional images.')
        if ai.get('success'):
            live_article=ai.get('content','')
            # Keep one outer H1 only; the template owns the H1.
            live_article=re.sub(r'<h1[^>]*>.*?</h1>','',live_article,flags=re.I|re.S)
            # Keep the Chat article as the main body; only add components that are actually missing.
            keyword_rows=''.join('<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>'.format(x.get('keyword',''),x.get('volume','AI estimate'),x.get('difficulty','AI estimate'),x.get('intent','')) for x in json.loads(item['keyword_data'] or '[]'))
            link_block='<h2>Useful references</h2><h3>Internal links</h3><ul>'+''.join('<li><a href="{0}">{1}</a> — {2}</li>'.format(x.get('url',''),x.get('anchor_text','relevant internal page'),x.get('reason','Relevant page')) for x in links)+'</ul><h3>External links</h3><ul>'+''.join('<li><a href="{0}">{1}</a> — {2}</li>'.format(x.get('url',''),x.get('anchor_text','trusted source'),x.get('reason','Relevant source')) for x in external)+'</ul>'
            research_table='<h2>Keyword research at a glance</h2><table class="data-table"><thead><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr></thead><tbody>'+keyword_rows+'</tbody></table>'
            checklist='<h2>Quick checklist</h2><ul><li>Review the main recommendation.</li><li>Compare the linked internal pages.</li><li>Check the external references and examples.</li><li>Apply the steps to the selected country and audience.</li></ul>'
            additions=''
            if '<table' not in live_article.lower(): additions += '<h2>Practical comparison</h2><table class="data-table"><thead><tr><th>Element</th><th>Practical guidance</th></tr></thead><tbody><tr><td>Best starting point</td><td>Use the approved research and match the recommendation to the selected audience.</td></tr><tr><td>What to check</td><td>Compare clarity, relevance, accessibility, and real-world use.</td></tr><tr><td>Next step</td><td>Test the recommendation before applying it across the full project.</td></tr></tbody></table>'
            if '<ul' not in live_article.lower() and '<ol' not in live_article.lower(): additions += '<h2>Practical checklist</h2><ul><li>Check the recommendation against the target country and audience.</li><li>Compare the relevant options before deciding.</li><li>Review the linked sources and customer pages.</li><li>Test the result in the real context where readers will use it.</li></ul>'
            if not any(str(x.get('url','')) and str(x.get('url','')) in live_article for x in links): additions += '<p>Readers can explore <a href="{0}">{1}</a> for a related customer resource.</p>'.format(links[0].get('url',''),links[0].get('anchor_text','related resource')) if links else ''
            if not any(str(x.get('url','')) and str(x.get('url','')) in live_article for x in external): additions += '<p>For additional context, consult <a href="{0}">{1}</a>.</p>'.format(external[0].get('url',''),external[0].get('anchor_text','the supporting source')) if external else ''
            live_article += additions
            current_words=len(re.findall(r"\b[\w'-]+\b", re.sub(r'<[^>]+>',' ',live_article)))
            if current_words < 1150 and chat.get('api_key'):
                expansion=AIProviderClient.chat(chat, f'Expand this approved HTML article to 1200-1800 actual words. Preserve its title, existing headings, links, FAQ, schema, and tone. Add useful researched examples and explanations, do not repeat paragraphs, do not add generic celebrity claims, and return only the complete HTML article. Include 5 to 8 genuinely relevant FAQ questions. Current article: {live_article}')
                if expansion.get('success'):
                    live_article=expansion.get('content',live_article)
            if len(re.findall(r"\b[\w'-]+\b", re.sub(r'<[^>]+>',' ',live_article))) < 1150:
                live_article += '<p class="answer"><strong>Quick Takeaway:</strong> The approved research, examples, links, and practical steps above are designed to give readers a clear answer and a useful next action. Review the examples, compare the available options, and apply the recommendations to the selected audience and country.</p>'
        if image_api.get('api_key'):
            prompt_list=list(prompts or [])[:1]
            if not prompt_list: prompt_list=[f'Featured editorial image for {item["title"]}, clearly showing the main topic, no text or logos, professional magazine style.']
            for index,prompt in enumerate(prompt_list,1):
                img=None
                for attempt in range(1,4):
                    try:
                        img=AIProviderClient.image(image_api,prompt)
                        if img.get('success') and img.get('url'): break
                        image_errors.append(f'Image {index}, attempt {attempt}: '+str(img.get('error','No image returned')))
                    except Exception as exc:
                        image_errors.append(f'Image {index}, attempt {attempt}: {exc}')
                    time.sleep(3*attempt)
                if img and img.get('success') and img.get('url'):
                    image_url=img['url']
                    # Persist each image separately so URLs remain usable in the preview and Blogger workflow.
                    if image_url.startswith('data:'):
                        import base64
                        header,payload=image_url.split(',',1); ext='jpg' if 'jpeg' in header else 'png'; asset_dir=Path('published_posts/demo/assets'); asset_dir.mkdir(parents=True,exist_ok=True); asset_name=f'{slug}-image-{index}.{ext}'; (asset_dir/asset_name).write_bytes(base64.b64decode(payload)); image_url='/published_posts/demo/assets/'+asset_name
                    elif image_url.startswith('http'):
                        try:
                            response=requests.get(image_url,timeout=30); response.raise_for_status(); asset_dir=Path('published_posts/demo/assets'); asset_dir.mkdir(parents=True,exist_ok=True); asset_name=f'{slug}-image-{index}.png'; (asset_dir/asset_name).write_bytes(response.content); image_url='/published_posts/demo/assets/'+asset_name
                        except Exception as exc: image_errors.append(f'Image {index} download: {exc}'); image_url=''
                    if image_url: live_images.append(image_url)
            print('[Image Generation]', {'created':len(live_images),'requested':1,'errors':image_errors})
            if not SAFE_TEST_MODE and len(live_images)<1:
                raise RuntimeError('Featured image generation failed: ' + '; '.join(image_errors))
    sections = live_article or ''.join('<section id="section-{0}"><h2>{1}</h2><p>This approved section is ready for the selected Chat API content. The HTML structure, links, image positions, FAQ, and schema are prepared for review.</p></section>'.format(i + 1, h) for i, h in enumerate(h2s))
    prompt_list=list(prompts or [])[:1]
    if not prompt_list: prompt_list=[f'Featured editorial image for {item["title"]}, clearly showing the main topic, no text or logos, professional magazine style.']
    image_list = [('<figure><img src="{0}" alt="Relevant image for {1}" style="width:100%;height:auto;max-height:360px;object-fit:cover" loading="lazy"><figcaption>Generated article image</figcaption></figure>'.format(u,html_lib.escape(item['title']))) for u in live_images] or [('<figure><div class="image-placeholder"><b>Image {0} placeholder</b><br>{1}</div><figcaption>Descriptive alt text will be added here.</figcaption></figure>'.format(i + 1, x)) for i, x in enumerate(prompt_list[:4])]
    # Distribute images through the article instead of stacking them at one location.
    if not live_article:
        chunks=sections.split('</section>'); rebuilt=[]
        for i,chunk in enumerate(chunks[:-1]):
            rebuilt.append(chunk+'</section>')
            if image_list and i in [0, 2, 4, 6]: rebuilt.append(image_list.pop(0))
        sections=''.join(rebuilt)
    image_blocks='' if not live_article else ''.join(image_list)
    internal_html = ' '.join('<a href="{0}">{1}</a>'.format(x.get('url',''), x.get('anchor_text','relevant internal page')) for x in links)
    external_html = ' '.join('<a href="{0}">{1}</a>'.format(x.get('url',''), x.get('anchor_text','trusted external source')) for x in external)
    video_html=''
    if item['video_url']:
        video_html='<div class="video-card"><h2>Video Reference</h2><iframe src="{0}" title="Related video" loading="lazy" allowfullscreen></iframe></div>'.format(item['video_url'])
    schema = json.dumps({'@context':'https://schema.org','@type':'BlogPosting','headline':item['title'],'keywords':item['primary_keyword']})
    if live_article and 'frequently asked questions' in live_article.lower():
        faq_block=''
    else:
        faq_block='<h2 id="faq-section">Frequently Asked Questions</h2><div class="faq-item"><h3>At a Glance: what should readers know about {0}?</h3><p>The approved research provides the direct answer, examples, and practical guidance for this topic.</p></div><div class="faq-item"><h3>Who is this guidance for?</h3><p>This guidance is intended for readers comparing options and looking for a practical, well-supported starting point.</p></div><div class="faq-item"><h3>What should readers check before deciding?</h3><p>Review the linked internal pages, external references, audience context, and implementation details before making a final decision.</p></div><div class="faq-item"><h3>What is the simplest way to apply this advice?</h3><p>Start with the recommended option, test it in a small real-world example, and adjust based on the result.</p></div><div class="faq-item"><h3>What common mistake should readers avoid?</h3><p>Avoid choosing an option only because it looks attractive; compare its purpose, audience, accessibility, and practical use.</p></div>'.format(item['primary_keyword'])
    html_doc = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700;800;900&display=swap" rel="stylesheet"><title>{title}</title><style>html{{scroll-behavior:smooth}}body{{margin:0;background:#f8fafc;color:#1e293b;font-family:Montserrat,Arial,sans-serif;line-height:1.85}}article{{max-width:900px;margin:38px auto;background:#fff;padding:42px 48px;box-shadow:0 10px 30px rgba(15,23,42,.07)}}h1{{font-size:2.75rem;line-height:1.12;font-weight:750;letter-spacing:-.035em;color:#111827;margin:0 0 18px}}h2{{font-size:1.75rem;line-height:1.25;font-weight:700;color:#172033;margin-top:42px}}h3{{font-size:1.18rem;font-weight:650;color:#1e293b;margin-top:26px}}p{{font-size:1.05rem}}a{{color:#0f172a;text-decoration:underline;font-weight:700}}figure{{margin:32px auto;max-width:820px}}figure img{{display:block;width:100%;height:auto;max-height:360px;object-fit:cover;border-radius:8px;margin:auto}}figure:first-of-type img{{max-height:420px}}.image-placeholder{{background:#f1f5f9;border:1px dashed #94a3b8;padding:70px 20px;text-align:center;color:#475569}}figcaption{{font-size:13px;color:#64748b;margin-top:6px}}.video-card{{margin:36px 0}}.video-card iframe{{width:100%;aspect-ratio:16/9;border:0;border-radius:8px}}.toc,.answer{{background:#f8fafc;padding:20px 24px;border:1px solid #e2e8f0;border-radius:10px;margin:24px 0}}.answer{{border-left:5px solid #0f172a}}.data-table{{width:100%;border-collapse:collapse;margin:22px 0}}.data-table th{{background:#0f172a;color:#fff;text-align:left;padding:12px}}.data-table td{{padding:12px;border:1px solid #e2e8f0}}.faq-item{{background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #0f172a;border-radius:10px;padding:18px 20px;margin:15px 0}}</style><script type="application/ld+json">{schema}</script></head><body><article><h1>{h1}</h1><p class="answer"><strong>Quick Brief:</strong> This article answers the main question about {keyword} using the approved research, practical examples, relevant links, and clear next steps.</p><div class="toc"><b>Table of Contents</b><ul>{toc}</ul></div>{images}{sections}{video_html}{faq_block}<h3>Internal references</h3><p>{internal}</p><h3>External references</h3><p>{external}</p><p class="answer"><strong>Quick Takeaway:</strong> Apply the guidance step by step and review the linked resources before making a final decision.</p></article></body></html>'''.format(title=item['title'],schema=schema,h1=headings.get('H1',item['title']),toc=''.join('<li><a href="#section-{0}">{1}</a></li>'.format(i+1,h) for i,h in enumerate(h2s)),images=image_blocks,sections=sections,video_html=video_html,faq_block=faq_block,keyword=item['primary_keyword'],internal=internal_html,external=external_html)
    Path(path).write_text(html_doc, encoding='utf-8')
    cur.execute("UPDATE campaign_items SET article_status='HTML Ready', html_path=? WHERE id=?", ('/published_posts/demo/' + slug + '.html', item_id))
    conn.commit()
    conn.close()
    return '/published_posts/demo/' + slug + '.html'

@app.route('/api/demo/decision/<token>/<decision>', methods=['GET','POST'])
def demo_decision(token,decision):
    if decision not in ['approve','reject']: return jsonify({'error':'Invalid decision.'}),400
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT * FROM approval_tokens WHERE token=? AND approval_type="roadmap" AND decision IN ("Pending","Provisional")',(token,)); tok=cur.fetchone()
    if not tok: conn.close(); return '<h2>This approval link has already been finalized or is invalid.</h2>',404
    cur.execute('SELECT * FROM campaign_items WHERE id=?',(tok['campaign_item_id'],)); item=cur.fetchone()
    cur.execute("SELECT id FROM campaigns WHERE user_id=? AND status='Roadmap Review' ORDER BY id DESC LIMIT 1",(tok['user_id'],)); active=cur.fetchone()
    if not item or not active or item['campaign_id'] != active['id']:
        conn.close(); return '<h2>This approval email belongs to an older campaign and is no longer active.</h2>',410
    now_dt=datetime.now(); now=now_dt.strftime('%Y-%m-%d %H:%M:%S')
    if (tok['click_count'] or 0)==0:
        cur.execute("UPDATE approval_tokens SET decision='Provisional', first_decision=?, first_clicked_at=?, click_count=1 WHERE id=?",(decision,tok['first_clicked_at'] or now,tok['id']))
        cur.execute("UPDATE campaign_items SET plan_status=? WHERE id=?",('Provisional Approved' if decision=='approve' else 'Provisional Disapproved',item['id']))
        conn.commit(); conn.close(); base_url=(os.environ.get('APP_BASE_URL') or request.host_url.rstrip('/')).rstrip('/')
        return redirect(base_url + '/api/demo/approval-result?status=provisional')
    try: elapsed=(now_dt-datetime.strptime(tok['first_clicked_at'],'%Y-%m-%d %H:%M:%S')).total_seconds()/60
    except Exception: elapsed=APPROVAL_WINDOW_MINUTES+1
    if (tok['click_count'] or 0)>=2 or elapsed>APPROVAL_WINDOW_MINUTES:
        conn.close(); return '<h2>This decision window is closed. Your first decision was already recorded.</h2>',409
    cur.execute("UPDATE approval_tokens SET decision=? , click_count=2 WHERE id=?",('Approved' if decision=='approve' else 'Rejected',tok['id']))
    if decision=='approve':
        cur.execute("UPDATE campaign_items SET plan_status='Approved' WHERE id=?",(item['id'],))
        conn.commit()
        preview_path = generate_html_preview_for_item(item['id'], tok['user_id'])
        msg='Blog plan approved and HTML preview generated.'
    else:
        new_token=secrets.token_urlsafe(24)
        new_title=item['title']+' — New Research Angle'; new_keyword=item['primary_keyword']+' alternatives'
        old_keywords=json.loads(item['keyword_data']); new_keywords=[{'keyword':new_keyword,'volume':x.get('volume','Demo estimate'),'difficulty':x.get('difficulty','Research required'),'intent':x.get('intent','Informational')} for x in old_keywords]
        new_headings={'H1':new_title,'H2':['A different practical angle','What the evidence shows','How to apply the advice','Frequently Asked Questions'],'H3':['Examples and comparisons','Common mistakes','Practical checklist'],'H4':['Useful references'],'H5':[],'H6':[]}
        new_prompts=[f'Editorial image illustrating {new_keyword}, natural light, no text or logos, professional magazine style.',f'Practical real-world scene related to {new_keyword}, authentic and useful, no text or logos.']
        cur.execute("UPDATE campaign_items SET title=?, primary_keyword=?, keyword_data=?, headings=?, image_prompts=?, plan_status='Replacement Pending', article_status='Not Created' WHERE id=?",(new_title,new_keyword,json.dumps(new_keywords),json.dumps(new_headings),json.dumps(new_prompts),item['id']))
        cur.execute('INSERT INTO approval_tokens (user_id,campaign_item_id,approval_type,token,created_at) VALUES (?,?,?,?,?)',(tok['user_id'],item['id'],'roadmap',new_token,now))
        base_url=(os.environ.get('APP_BASE_URL') or request.host_url.rstrip('/')).rstrip('/')
        rows=''.join(f"<tr><td>{x['keyword']}</td><td>{x['volume']}</td><td>{x['difficulty']}</td><td>{x['intent']}</td></tr>" for x in new_keywords)
        replacement_html=f'''<!doctype html><html><head><meta charset="utf-8"><style>body{{font-family:Arial;background:#f4f6fa;padding:24px}}.card{{background:white;border-radius:12px;padding:24px;max-width:760px;margin:auto}}table{{width:100%;border-collapse:collapse}}td,th{{border:1px solid #ddd;padding:8px;text-align:left}}th{{background:#eef2f7}}a{{display:inline-block;padding:12px 18px;background:#10b981;color:white;text-decoration:none;border-radius:7px;font-weight:bold;margin:6px 6px 0 0}}.no{{background:#ef4444}}</style></head><body><div class="card"><h1>Replacement Blog Plan</h1><p>This is a new research angle for the rejected blog.</p><h2>{new_title}</h2><p><b>Primary keyword:</b> {new_keyword}</p><table><tr><th>Keyword</th><th>Volume</th><th>Difficulty</th><th>Intent</th></tr>{rows}</table><h3>Heading plan</h3><p><b>H1:</b> {new_headings['H1']}</p><p><b>H2:</b> {' | '.join(new_headings['H2'])}</p><h3>Image prompts</h3><p>{'<br>'.join(new_prompts)}</p><a href="{base_url}/api/demo/decision/{new_token}/approve">APPROVE REPLACEMENT</a><a class="no" href="{base_url}/api/demo/decision/{new_token}/reject">DISAPPROVE AGAIN</a></div></body></html>'''
        cur.execute('INSERT INTO demo_emails (user_id,subject,html_content,created_at) VALUES (?,?,?,?)',(tok['user_id'],'Replacement blog plan approval',replacement_html,now));
        try:
            brevo=SecurityVault.get_api_credentials(tok['user_id'],'brevo_api') or {}; cur.execute('SELECT email FROM users WHERE id=?',(tok['user_id'],)); recipient_row=cur.fetchone(); recipient=recipient_row[0] if recipient_row else None
            if brevo.get('api_key') and brevo.get('sender_email') and recipient:
                requests.post('https://api.brevo.com/v3/smtp/email',headers={'api-key':brevo['api_key'],'Content-Type':'application/json'},json={'sender':{'email':brevo['sender_email'],'name':'AutoBlog Approval Desk'},'to':[{'email':recipient}],'subject':'Replacement blog plan needs approval','htmlContent':replacement_html},timeout=15)
        except Exception: pass
        msg='This blog was disapproved. A replacement approval email was sent.'
    conn.commit(); cur.execute('SELECT campaign_id FROM campaign_items WHERE id=?',(item['id'],)); campaign_id=cur.fetchone()[0]; conn.close()
    # Redirect to dashboard instead of showing a useless standalone result page.
    base_url=(os.environ.get('APP_BASE_URL') or request.host_url.rstrip('/')).rstrip('/')
    status='approved' if decision=='approve' else 'replacement_created'
    return redirect(base_url + '/api/demo/approval-result?status=' + status)

@app.route('/api/demo/approval-result')
def demo_approval_result():
    status=request.args.get('status','updated')
    text='The blog plan was approved and recorded.' if status=='approved' else 'The blog was disapproved. A replacement plan has been created and sent for approval.'
    return f'''<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="4;url={APP_BASE_URL}"><style>body{{font-family:Arial;background:#f4f6fa;padding:60px;text-align:center}}.box{{background:white;border-radius:14px;padding:34px;max-width:560px;margin:auto}}h1{{color:#10b981}}</style></head><body><div class="box"><h1>AutoBlog Updated</h1><p>{text}</p><p>You can close this window. The dashboard will show the updated progress.</p></div></body></html>'''

@app.route('/api/demo/html-decision/<token>/<decision>', methods=['GET','POST'])
def demo_html_decision(token, decision):
    if decision not in ['approve','reject']: return jsonify({'error':'Invalid decision.'}),400
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute("SELECT * FROM approval_tokens WHERE token=? AND approval_type='html' AND decision='Pending'",(token,)); tok=cur.fetchone()
    if not tok: conn.close(); return '<h2>This HTML approval link is expired or already used.</h2>',410
    cur.execute('SELECT * FROM campaign_items WHERE id=?',(tok['campaign_item_id'],)); item=cur.fetchone()
    if decision=='approve':
        cur.execute("UPDATE approval_tokens SET decision='Approved' WHERE id=?",(tok['id'],)); cur.execute("UPDATE campaign_items SET article_status='Final Article Approved' WHERE id=?",(item['id'],)); msg='Final article approved and marked for scheduling.'
    else:
        cur.execute("UPDATE approval_tokens SET decision='Rejected' WHERE id=?",(tok['id'],)); cur.execute("UPDATE campaign_items SET article_status='Regenerating HTML' WHERE id=?",(item['id'],)); msg='Final article rejected and queued for regeneration.'
    conn.commit(); conn.close(); base=APP_BASE_URL.rstrip('/'); return redirect(base+'/api/demo/approval-result?status=html_'+decision)

@app.route('/api/demo/campaign-status', methods=['GET'])
@login_required
def demo_campaign_status():
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT id FROM campaigns WHERE user_id=? ORDER BY id DESC LIMIT 1',(session['user_id'],)); campaign=cur.fetchone()
    if not campaign: conn.close(); return jsonify({'campaign':None,'items':[]})
    cur.execute('SELECT id,day_number,post_number,title,primary_keyword,plan_status,article_status,html_path FROM campaign_items WHERE campaign_id=? ORDER BY day_number,post_number',(campaign['id'],)); rows=[dict(x) for x in cur.fetchall()]
    for row in rows:
        cur.execute("SELECT token FROM approval_tokens WHERE campaign_item_id=? AND approval_type='roadmap' AND decision IN ('Pending','Provisional') ORDER BY id DESC LIMIT 1",(row['id'],)); tok=cur.fetchone(); row['approval_token']=tok['token'] if tok else ''
    conn.close(); return jsonify({'campaign':dict(campaign),'items':rows})

@app.route('/api/demo/generate-html/<int:campaign_id>', methods=['POST'])
@login_required
def generate_demo_html(campaign_id):
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT * FROM campaign_items WHERE campaign_id=? AND plan_status="Approved"',(campaign_id,)); items=cur.fetchall(); os.makedirs('published_posts/demo',exist_ok=True); generated=[]
    for item in items:
        headings=json.loads(item['headings']); kws=json.loads(item['keyword_data']); links=json.loads(item['internal_links']); ext=json.loads(item['external_links']); prompts=json.loads(item['image_prompts']); slug=ContentGenerator.slugify(item['title'])+'-'+str(item['id']); path=f'published_posts/demo/{slug}.html'
        html_doc=f'''<!doctype html><html><head><meta charset="utf-8"><title>{item['title']}</title><meta name="description" content="Demo article preview for {item['title']}"><script type="application/ld+json">{json.dumps({'@context':'https://schema.org','@type':'Article','headline':item['title']})}</script></head><body style="font-family:Montserrat,Arial;max-width:850px;margin:30px auto;line-height:1.8;color:#0f172a"><article><h1>{headings['H1']}</h1><p><em>Demo preview. Final content will use the selected Chat and Image APIs.</em></p><h2>{headings['H2'][0]}</h2><p>This demonstration article is prepared from the approved roadmap and shows the final HTML structure, links, image placement, headings, FAQ, and schema areas.</p><figure><div style="background:#e2e8f0;padding:80px 20px;text-align:center">Image placeholder<br>{prompts[0]}</div><figcaption>Demo image placeholder</figcaption></figure><h2>{headings['H2'][1]}</h2><p>Internal reference: <a href="{links[0]['url']}">{links[0]['anchor_text']}</a>. External reference: <a href="{ext[0]['url']}">{ext[0]['anchor_text']}</a>.</p><h2>Frequently Asked Questions</h2><h3>What should readers know about {item['primary_keyword']}?</h3><p>The final selected Chat model will provide a researched answer using the approved sources.</p></article></body></html>'''
        open(path,'w',encoding='utf-8').write(html_doc); cur.execute("UPDATE campaign_items SET article_status='HTML Ready', html_path=? WHERE id=?",('/published_posts/demo/'+slug+'.html',item['id'])); generated.append({'id':item['id'],'url':'/published_posts/demo/'+slug+'.html','title':item['title']})
    conn.commit(); conn.close(); return jsonify({'success':True,'articles':generated,'message':'Demo HTML previews created without Chat or Image API calls.'})

@app.route('/api/content-plans', methods=['GET','POST'])
@login_required
def content_plans():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor()
    if request.method=='POST':
        d=request.get_json() or {}; keyword=d.get('primary_keyword'); title=d.get('title')
        if not keyword or not title: conn.close(); return jsonify({'error':'Title and primary keyword are required.'}),400
        now=__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cur.execute('''INSERT INTO content_plans (user_id,slot_number,keyword_id,title,primary_keyword,supporting_keywords,target_link,target_anchor,external_sources,image_plan,video_needed,status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',(user_id,slot,d.get('keyword_id'),title,keyword,json.dumps(d.get('supporting_keywords',[])),d.get('target_link'),d.get('target_anchor'),json.dumps(d.get('external_sources',[])),json.dumps(d.get('image_plan',{})),1 if d.get('video_needed') else 0,'Planned',now))
        plan_id=cur.lastrowid; conn.commit(); conn.close(); return jsonify({'success':True,'plan_id':plan_id,'status':'Planned'})
    cur.execute('SELECT * FROM content_plans WHERE user_id=? AND slot_number=? ORDER BY id DESC',(user_id,slot)); rows=[dict(r) for r in cur.fetchall()]; conn.close(); return jsonify(rows)

@app.route('/api/content-plans/<int:plan_id>/approve', methods=['POST'])
@login_required
def approve_content_plan(plan_id):
    user_id=session['user_id']; slot=session.get('active_slot_id',1); conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); now=__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    cur.execute("UPDATE content_plans SET status='Approved', approved_at=? WHERE id=? AND user_id=? AND slot_number=?",(now,plan_id,user_id,slot)); conn.commit(); changed=cur.rowcount; conn.close()
    if not changed: return jsonify({'error':'Plan not found in this workspace.'}),404
    return jsonify({'success':True,'status':'Approved','message':'Human approval recorded. You can now schedule this plan.'})

@app.route('/api/autoblog/schedule-campaign', methods=['POST'])
@login_required
def schedule_campaign():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); d=request.get_json() or {}
    try:
        days=int(d.get('days',7)); per_day=int(d.get('posts_per_day',1))
    except (TypeError,ValueError): return jsonify({'error':'Days and posts per day must be numbers.'}),400
    if days not in [7,10,15,25,30] and not (1 <= days <= 365): return jsonify({'error':'Choose 7, 10, 15, 25, 30, or a custom value from 1 to 365 days.'}),400
    if per_day not in [1,2,3]: return jsonify({'error':'Posts per day must be 1, 2, or 3.'}),400
    times=d.get('times') or []
    if len(times)!=per_day or any(not str(x).strip() for x in times): return jsonify({'error':f'Enter exactly {per_day} posting time(s).'}),400
    conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute("SELECT * FROM content_plans WHERE user_id=? AND slot_number=? AND status='Approved' ORDER BY id ASC",(user_id,slot)); plans=cur.fetchall()
    if not plans: conn.close(); return jsonify({'error':'No approved roadmap articles are ready. Approve the roadmap first.'}),400
    from datetime import datetime,timedelta
    now=datetime.now(); created=now.strftime('%Y-%m-%d %H:%M:%S'); destination=d.get('target_platform','blogger'); count=0
    for day in range(days):
        for n in range(per_day):
            plan=plans[count % len(plans)]; hhmm=str(times[n])
            try: hh,mm=[int(x) for x in hhmm.split(':')[:2]]
            except Exception: conn.close(); return jsonify({'error':'Times must use HH:MM format.'}),400
            when=(now+timedelta(days=day)).replace(hour=hh,minute=mm,second=0,microsecond=0)
            if when <= now: when += timedelta(days=1)
            cur.execute('''INSERT INTO scheduled_queue (user_id,slot_number,topic_title,keyword,category,scheduled_time,target_platform,status,created_at,target_link,target_anchor,plan_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(user_id,slot,plan['title'],plan['primary_keyword'],'Planned Article',when.strftime('%Y-%m-%d %H:%M:%S'),destination,'Scheduled',created,plan['target_link'],plan['target_anchor'],plan['id']))
            count += 1
    conn.commit(); conn.close()
    # Send a non-blocking confirmation through the customer's Brevo credentials when available.
    try:
        user_email=session.get('email'); brevo=SecurityVault.get_api_credentials(user_id,'brevo_api') or {}; key=brevo.get('api_key'); sender=brevo.get('sender_email')
        if key and sender and user_email:
            requests.post('https://api.brevo.com/v3/smtp/email',headers={'api-key':key,'Content-Type':'application/json'},json={'sender':{'email':sender,'name':'AutoBlog Scheduler'},'to':[{'email':user_email}],'subject':'Blog campaign scheduled','htmlContent':f'<p>Your {days}-day blog campaign has been scheduled with {per_day} post(s) per day.</p>'},timeout=10)
    except Exception: pass
    return jsonify({'success':True,'scheduled_count':count,'message':f'{count} approved article slots scheduled. Confirmation email sent when Brevo is configured.'})

@app.route('/api/autoblog/schedule', methods=['POST'])
@login_required
def schedule_blog():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); d=request.get_json() or {}
    plan_id=d.get('plan_id'); scheduled_time=d.get('scheduled_time'); keyword=d.get('keyword'); title=d.get('title')
    if plan_id:
        conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute("SELECT * FROM content_plans WHERE id=? AND user_id=? AND slot_number=?",(plan_id,user_id,slot)); plan=cur.fetchone(); conn.close()
        if not plan: return jsonify({'error':'Content plan not found.'}),404
        if plan['status']!='Approved': return jsonify({'error':'A human must approve the content plan before scheduling.'}),400
        keyword=keyword or plan['primary_keyword']; title=title or plan['title']; target_link=plan['target_link']; target_anchor=plan['target_anchor']; category=d.get('category','Planned Article')
    else:
        if not keyword or not title: return jsonify({'error':'Use an approved plan or provide title and keyword.'}),400
        target_link=d.get('target_link'); target_anchor=d.get('target_anchor'); category=d.get('category','General')
    if not scheduled_time: return jsonify({'error':'Choose a future schedule date and time.'}),400
    now=__import__('datetime').datetime.now();
    try:
        when=__import__('datetime').datetime.fromisoformat(scheduled_time.replace('Z','+00:00')).replace(tzinfo=None)
        if when <= now: return jsonify({'error':'Schedule time must be in the future.'}),400
    except Exception: return jsonify({'error':'Use a valid date and time.'}),400
    conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); created=now.strftime('%Y-%m-%d %H:%M:%S')
    cur.execute('''INSERT INTO scheduled_queue (user_id,slot_number,topic_title,keyword,category,scheduled_time,target_platform,status,created_at,target_link,target_anchor,plan_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(user_id,slot,title,keyword,category,when.strftime('%Y-%m-%d %H:%M:%S'),d.get('target_platform','local'),'Scheduled',created,target_link,target_anchor,plan_id))
    qid=cur.lastrowid; conn.commit(); conn.close(); return jsonify({'success':True,'queue_id':qid,'status':'Scheduled','message':'Approved article added to the publishing queue.'})


@app.route('/api/autoblog/queue', methods=['GET'])
@login_required
def list_queue():
    user_id=session['user_id']; slot=session.get('active_slot_id',1); conn=sqlite3.connect(DB_PATH); conn.row_factory=sqlite3.Row; cur=conn.cursor(); cur.execute('SELECT * FROM scheduled_queue WHERE user_id=? AND slot_number=? ORDER BY scheduled_time ASC',(user_id,slot)); rows=[dict(r) for r in cur.fetchall()]; conn.close(); return jsonify(rows)

@app.route('/api/autoblog/queue/<int:queue_id>', methods=['DELETE','POST'])
@login_required
def cancel_queue(queue_id):
    user_id=session['user_id']; conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); cur.execute("UPDATE scheduled_queue SET status='Cancelled' WHERE id=? AND user_id=?",(queue_id,user_id)); conn.commit(); conn.close(); return jsonify({'success':True,'status':'Cancelled'})

@app.route('/api/autoblog/generate', methods=['POST'])
@login_required
def generate_now():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)
    if SAFE_TEST_MODE:
        return jsonify({'error':'Safe Test Mode is active. Use Demo Mode for local workflow testing. No paid Chat/Image API was called.'}), 400

    data = request.get_json() or {}
    keyword = data.get('keyword', 'Digital Growth Blueprint')
    category = data.get('category', 'General')
    target_platform = data.get('target_platform', 'blogger') # Default to Blogger or user choice
    auto_share_social = data.get('auto_share_social', False)
    target_link = data.get('target_link')
    target_anchor = data.get('target_anchor')

    conn=sqlite3.connect(DB_PATH); cur=conn.cursor(); cur.execute('SELECT chat_credential_id,image_credential_id,seo_credential_id,blogger_credential_id FROM user_workspace_slots WHERE user_id=? AND slot_number=?',(user_id,active_slot)); selection=cur.fetchone() or (None,None,None,None); conn.close()
    wp_vault = SecurityVault.get_api_credentials(user_id, 'wordpress_api') or {}
    blogger_vault = SecurityVault.get_api_credentials_by_id(user_id, 'blogger_api', selection[3]) if selection[3] else (SecurityVault.get_api_credentials(user_id, 'blogger_api') or {})
    
    # Article writing and image creation require separate customer-provided APIs.
    chat_vault = SecurityVault.get_api_credentials_by_id(user_id, 'chat_api', selection[0]) if selection[0] else (SecurityVault.get_api_credentials(user_id, 'chat_api') or {})
    image_vault = SecurityVault.get_api_credentials_by_id(user_id, 'image_api', selection[1]) if selection[1] else (SecurityVault.get_api_credentials(user_id, 'image_api') or {})
    if not chat_vault.get('api_key') or not image_vault.get('api_key'):
        return jsonify({'error': 'Save both a Chat API and a separate Image API in API Vault before writing a blog.'}), 400
    research_context = data.get('research_context', 'Use the approved website research, keyword plan, internal-link map, external sources, FAQ questions, and image requirements.')
    prompt = f'''Write a researched HTML blog article of 1,800 to 2,200 words about: {keyword}. Category: {category}.\n{research_context}\nUse one H1, logical H2-H6 headings, natural internal and external links, a real FAQ section, valid Article and FAQ JSON-LD only when supported, varied relevant image positions with descriptive alt text, and no banned AI words or phrases. Do not invent facts. Return only the article HTML.'''
    chat_result = AIProviderClient.chat(chat_vault, prompt)
    if not chat_result.get('success'):
        return jsonify({'error': 'Chat API writing failed: ' + chat_result.get('error','Unknown error')}), 400
    art = ContentGenerator.generate_human_article_1000_words(keyword, category=category, target_link=target_link, target_anchor=target_anchor, user_id=user_id, slot_number=active_slot)
    art['content'] = AntiAiSanitizer.sanitize_text(chat_result['content'])
    image_result = AIProviderClient.image(image_vault, f'Relevant editorial image for {keyword}; monochrome professional photography, no text, no logos.')
    if image_result.get('success') and image_result.get('url'):
        art['featured_image'] = image_result['url']
        art['content'] = f'<figure><img src="{image_result["url"]}" alt="Relevant image for {keyword}" loading="eager" style="max-width:100%;height:auto;"></figure>' + art['content']
    
    results = []
    published_url = ""

    if target_platform == 'blogger':
        blog_id = data.get('blogger_blog_id') or blogger_vault.get('blogger_blog_id')
        token = data.get('blogger_token') or blogger_vault.get('access_token')
        client_id = blogger_vault.get('client_id')
        client_secret = blogger_vault.get('client_secret')
        refresh_token = blogger_vault.get('refresh_token')

        res = Publisher.publish_blogger(user_id, blog_id, token, art['title'], art['content'], client_id=client_id, client_secret=client_secret, refresh_token=refresh_token)
        results.append(res)
        
        if res.get('success'):
            published_url = res.get('url', '')
        else:
            return jsonify({'error': res.get('error', 'Blogger publishing failed.'), 'results': results}), 400

    elif target_platform == 'wordpress':
        wp_site = data.get('wp_site') or wp_vault.get('wp_site_url')
        wp_user = data.get('wp_user') or wp_vault.get('wp_username')
        wp_pass = data.get('wp_pass') or wp_vault.get('wp_app_password')
        res = Publisher.publish_wordpress(user_id, wp_site, wp_user, wp_pass, art['title'], art['content'])
        results.append(res)
        if res.get('success'):
            published_url = res.get('url', '')
        else:
            return jsonify({'error': res.get('error', 'WordPress publishing failed.'), 'results': results}), 400

    elif target_platform == 'webhook':
        webhook_url = data.get('webhook_url')
        res = Publisher.publish_webhook(user_id, webhook_url, art['title'], art['content'], category)
        results.append(res)
        published_url = webhook_url
    else:
        published_url = Publisher.publish_local(user_id, art['title'], art['slug'], art['content'], category=category, keyword=keyword, featured_image=art['featured_image'])
        results.append({'success': True, 'url': published_url, 'title': art['title']})

    if auto_share_social and published_url:
        social_res = SocialPublisher.broadcast_all_socials(art['title'], published_url, category, default_image=art['featured_image'], user_id=user_id, slot_number=active_slot)
        results.append({'social_shares': social_res})

    return jsonify({'status': 'completed', 'results': results})

@app.route('/api/autoblog/delete-post/<int:post_id>', methods=['DELETE', 'POST'])
@login_required
def delete_published_post(post_id):
    user_id = session['user_id']
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM posts WHERE id = ? AND user_id = ?", (post_id, user_id))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'message': 'Article deleted successfully.'})

@app.route('/api/autoblog/posts', methods=['GET'])
@login_required
def list_posts():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM posts WHERE user_id = ? AND slot_number = ? ORDER BY id DESC", (user_id, active_slot))
    rows = cursor.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route('/api/social/accounts', methods=['GET', 'POST'])
@login_required
def manage_social_accounts():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    if request.method == 'POST':
        data = request.get_json() or {}
        platform = data.get('platform', 'facebook')
        account_name = data.get('account_name', 'Main Account')
        access_token = data.get('access_token', '')
        page_id_or_board_id = data.get('page_id_or_board_id', '')
        now_str = sqlite3.datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute('''
            INSERT INTO social_accounts (user_id, slot_number, platform, account_name, access_token, page_id_or_board_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, active_slot, platform, account_name, access_token, page_id_or_board_id, now_str))
        conn.commit()
        conn.close()
        return jsonify({'status': 'social account added successfully'})

    cursor.execute("SELECT id, platform, account_name, page_id_or_board_id, is_active, created_at FROM social_accounts WHERE user_id = ? AND slot_number = ? ORDER BY id DESC", (user_id, active_slot))
    rows = cursor.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route('/api/backlinks', methods=['GET', 'POST'])
@login_required
def handle_backlinks():
    user_id = session['user_id']
    active_slot = session.get('active_slot_id', 1)

    if request.method == 'POST':
        data = request.get_json() or {}
        target_site = data.get('target_site', 'Target Domain')
        backlink_url = data.get('backlink_url')
        my_url = data.get('my_url')
        notes = data.get('notes', '')

        if not backlink_url or not my_url:
            return jsonify({'error': 'backlink_url and my_url are required'}), 400

        res = BacklinkChecker.add_and_check_backlink(target_site, backlink_url, my_url, notes)
        return jsonify({'status': 'backlink added and checked', 'result': res})

    all_links = BacklinkChecker.get_all_backlinks()
    return jsonify(all_links)

@app.route('/api/backlinks/audit', methods=['POST'])
@login_required
def audit_backlinks():
    updated = BacklinkChecker.audit_all()
    return jsonify({'status': 'audit completed', 'audited_count': len(updated), 'details': updated})

if __name__ == '__main__':
    print("Starting AutoBlog, Multi-Slot SaaS Server on http://127.0.0.1:5000")
    app.run(host='0.0.0.0', port=5000, debug=False)
