"""
AutoBlog & Backlink Master Suite CLI Tool
-----------------------------------------
Command line interface for headless execution, CRON schedules, or script automation.
"""

import argparse
import json
import sys
from autoblog_engine import ContentGenerator, Publisher, Scheduler, init_autoblog_db
from backlink_engine import BacklinkChecker, OutreachGenerator, init_db as init_backlink_db

def main():
    parser = argparse.ArgumentParser(description="AutoBlog & Backlink Master Suite CLI")
    subparsers = parser.add_subparsers(dest="command")

    # Generate command
    gen_parser = subparsers.add_parser("generate", help="Generate and publish a blog post")
    gen_parser.add_argument("--keyword", type=str, help="Target keyword or topic")
    gen_parser.add_argument("--category", type=str, default="General", help="Article category")
    gen_parser.add_argument("--rss", type=str, help="RSS Feed URL to summarize")
    gen_parser.add_argument("--platform", type=str, choices=["local", "wordpress", "webhook"], default="local")
    gen_parser.add_argument("--wp-url", type=str, help="WordPress site URL")
    gen_parser.add_argument("--wp-user", type=str, help="WordPress username")
    gen_parser.add_argument("--wp-pass", type=str, help="WordPress application password")
    gen_parser.add_argument("--webhook", type=str, help="Webhook URL")
    gen_parser.add_argument("--target-link", type=str, help="Target backlink URL")
    gen_parser.add_argument("--target-anchor", type=str, help="Target backlink anchor text")

    # Verify backlink command
    verify_parser = subparsers.add_parser("verify-link", help="Verify a backlink on a target page")
    verify_parser.add_argument("--page", type=str, required=True, help="Page URL containing the backlink")
    verify_parser.add_argument("--my-url", type=str, required=True, help="Your website URL being linked to")
    verify_parser.add_argument("--site-name", type=str, default="Target Site", help="Partner site name")

    # Audit all backlinks command
    audit_parser = subparsers.add_parser("audit-links", help="Re-audit all saved backlinks")

    args = parser.parse_args()

    init_autoblog_db()
    init_backlink_db()

    if args.command == "generate":
        if args.rss:
            posts = ContentGenerator.fetch_rss_and_summarize(args.rss, category=args.category)
            for p in posts:
                if args.platform == "wordpress":
                    res = Publisher.publish_wordpress(args.wp_url, args.wp_user, args.wp_pass, p['title'], p['content'])
                    print(f"WP Publish Result: {res}")
                elif args.platform == "webhook":
                    res = Publisher.publish_webhook(args.webhook, p['title'], p['content'], args.category)
                    print(f"Webhook Result: {res}")
                else:
                    url = Publisher.publish_local(p['title'], p['slug'], p['content'], category=args.category, keyword=args.rss)
                    print(f"Local Published URL: {url}")
        elif args.keyword:
            art = ContentGenerator.generate_seo_article(args.keyword, category=args.category, target_link=args.target_link, target_anchor=args.target_anchor)
            if args.platform == "wordpress":
                res = Publisher.publish_wordpress(args.wp_url, args.wp_user, args.wp_pass, art['title'], art['content'])
                print(f"WP Publish Result: {res}")
            elif args.platform == "webhook":
                res = Publisher.publish_webhook(args.webhook, art['title'], art['content'], args.category)
                print(f"Webhook Result: {res}")
            else:
                url = Publisher.publish_local(art['title'], art['slug'], art['content'], category=args.category, keyword=args.keyword)
                print(f"Local Published URL: {url}")
        else:
            print("Error: Specify --keyword or --rss")

    elif args.command == "verify-link":
        res = BacklinkChecker.add_and_check_backlink(args.site_name, args.page, args.my_url)
        print(json.dumps(res, indent=2))

    elif args.command == "audit-links":
        res = BacklinkChecker.audit_all()
        print(f"Audited {len(res)} backlinks.")
        print(json.dumps(res, indent=2))

    else:
        parser.print_help()

if __name__ == "__main__":
    main()
