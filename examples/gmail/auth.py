#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One-time Gmail authorization for the triage agent. Writes state gmail/token.json.

Needs gmail/credentials.json in the agent's state folder first: an OAuth client of type
"Desktop app" from a Google Cloud project of your own with the Gmail API enabled.

Run it the way the agent runs, so the token belongs to the service user:

    nobby-run-agent gmail -- /usr/bin/python3 /usr/local/share/nobby-agents/gmail/auth.py

The service user has no screen. The script prints a Google link and waits: open the link in a
browser on the same machine, choose the account and approve. Google sends the browser back to a
localhost address this script listens on, which is why the browser must be on this machine.

Scopes: gmail.readonly to read the inbox and gmail.compose to save drafts. Gmail has no
drafts-only scope, so gmail.compose would also allow sending; the agent's code never does.
Run again only when token.json is lost, the grant is revoked, or the scopes change.
"""
import os
from google_auth_oauthlib.flow import InstalledAppFlow
from nobby_harness import paths

SCOPES = ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.compose']
CLIENT, TOKEN = paths.state('gmail/credentials.json'), paths.state('gmail/token.json')

creds = InstalledAppFlow.from_client_secrets_file(CLIENT, SCOPES).run_local_server(port=0, open_browser=False)
fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, 'w') as f: f.write(creds.to_json())
print('Authorized.')
