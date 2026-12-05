# Roblox Asset Grabber — Discord bot

A Discord slash-command bot for Roblox asset information, Creator Store search, and authorized asset downloads.

## Commands

- /asset ID — download a Roblox asset or model.
- /plugin ID — retrieve plugin details and download a plugin file.
- /info ID — show asset details.
- /search words category — search Creator Store models or plugins.
- /help — show the command list.

## Roblox access rules

Roblox's Asset Delivery API now requires Open Cloud authentication. The bot uses Roblox's documented API and does not use unofficial proxies or bypass creator permissions. A key can only retrieve assets the Roblox account is allowed to access.

Create a Roblox Open Cloud API key at https://create.roblox.com/dashboard/credentials and grant the minimum required scopes:
- legacy-asset:manage for Asset Delivery downloads.
- creator-store-product:read for Creator Store search.

Roblox may still deny access to a private, restricted, or otherwise inaccessible asset. Documentation:
- https://create.roblox.com/docs/cloud/reference/features/assets
- https://create.roblox.com/docs/cloud/auth/api-keys

## Secrets

Set these environment variables on the bot host:

| Variable | Purpose |
|---|---|
| BOT_TOKEN | Discord bot token |
| ROBLOX_API_KEY | Roblox Open Cloud API key |

Never put either secret in source code, a GitHub commit, a Discord message, or a screenshot. Keep them in the host's secret/environment settings.

## Run locally

Python 3.11 or newer is recommended.

1. Install dependencies with: pip install -r requirements.txt
2. Copy .env.example to .env.
3. Put the two secrets in .env.
4. Start the bot with: python bot.py

The .env file is ignored by Git.

## Deploy from GitHub with Render

1. Sign in at https://render.com/.
2. Choose New, then Background Worker, and connect this GitHub repository.
3. Set Root Directory to discord-bot.
4. Set Build Command to pip install -r requirements.txt.
5. Set Start Command to python bot.py.
6. Add BOT_TOKEN and ROBLOX_API_KEY in the service's Environment settings. Do not add them to GitHub.
7. Deploy and check the logs for a slash-command sync message and a successful Discord connection.

A Discord Gateway bot needs a continuously running worker. Render lists Background Workers as paid compute; check the current price before deploying. A free web service is not an always-on Gateway worker.

## Discord permissions

The bot needs the bot and applications.commands install scopes, plus Send Messages, Embed Links, and Attach Files. It does not need Administrator or the privileged Message Content intent.
