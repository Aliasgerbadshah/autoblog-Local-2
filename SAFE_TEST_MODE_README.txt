SAFE TEST MODE
==============
This package defaults to SAFE_TEST_MODE=1.

No paid DataForSEO, Chat, Image, or Brevo request is made by the test buttons or Demo Mode.
Use the dashboard's Demo Mode to test roadmap counts, approvals, replacements, HTML preview, and scheduling flow.

To enable live APIs only after local tests pass:
Windows Command Prompt:
  set SAFE_TEST_MODE=0
  python app.py
PowerShell:
  $env:SAFE_TEST_MODE="0"
  python app.py

Keep seo_autoblog.db when updating so credentials and workspace data are preserved.
