import asyncio
import io
import logging
import mimetypes
import os
import re
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("roblox_asset_bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ROBLOX_API_KEY = os.getenv("ROBLOX_API_KEY", "").strip()
ASSET_DELIVERY = "https://apis.roblox.com/asset-delivery-api/v1/assetId"
TOOLBOX = "https://apis.roblox.com/toolbox-service/v2"
TIMEOUT = aiohttp.ClientTimeout(total=75, connect=15)
MAX_DOWNLOAD = 40 * 1024 * 1024


class RobloxError(Exception):
    pass


class MissingKey(Exception):
    pass


class TooLarge(Exception):
    pass


def valid_id(value):
    value = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise ValueError("Asset ID must contain digits only.")
    return value


def display_name(data, fallback):
    if isinstance(data, dict):
        for key in ("name", "Name", "title", "Title"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return fallback


def creator_name(data):
    if not isinstance(data, dict):
        return "Not available"
    creator = data.get("creator") or data.get("Creator")
    if isinstance(creator, str):
        return creator
    if isinstance(creator, dict):
        return creator.get("name") or creator.get("Name") or creator.get("username") or "Not available"
    return data.get("creatorName") or data.get("CreatorName") or "Not available"


def make_embed(asset_id, info, plugin=False):
    kind = "Plugin" if plugin else "Roblox asset"
    description = info.get("description") or info.get("Description") or ""
    if not isinstance(description, str):
        description = ""
    embed = discord.Embed(
        title=display_name(info, f"{kind} {asset_id}")[:256],
        description=description.strip()[:900] or "No description provided.",
        url=f"https://create.roblox.com/store/asset/{asset_id}",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Asset ID", value=str(asset_id), inline=True)
    embed.add_field(name="Type", value=kind, inline=True)
    embed.add_field(name="Creator", value=str(creator_name(info))[:200], inline=True)
    embed.set_footer(text="Roblox Creator Store")
    return embed


class AssetBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.default())
        self.http = None

    async def setup_hook(self):
        self.http = aiohttp.ClientSession(
            timeout=TIMEOUT,
            headers={"User-Agent": "RobloxAssetGrabber/1.0"},
            auto_decompress=True,
        )
        synced = await self.tree.sync()
        log.info("Synced %s slash commands", len(synced))

    async def close(self):
        if self.http and not self.http.closed:
            await self.http.close()
        await super().close()

    async def get_json(self, url, params=None, headers=None):
        async with self.http.get(url, params=params, headers=headers) as response:
            body = await response.text()
            if response.status >= 400:
                raise RobloxError(f"Roblox HTTP {response.status}: {body[:250]}")
            try:
                return await response.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError) as exc:
                raise RobloxError("Roblox returned invalid JSON.") from exc

    async def asset_info(self, asset_id, plugin=False):
        if plugin:
            try:
                result = await self.get_json(
                    "https://develop.roblox.com/v1/plugins",
                    params={"pluginIds": asset_id},
                )
                items = result.get("data", []) if isinstance(result, dict) else []
                if items:
                    return items[0]
            except RobloxError:
                pass

        headers = {"x-api-key": ROBLOX_API_KEY} if ROBLOX_API_KEY else None
        try:
            return await self.get_json(f"{TOOLBOX}/assets/{asset_id}", headers=headers)
        except RobloxError:
            pass

        try:
            return await self.get_json(
                f"https://economy.roblox.com/v2/assets/{asset_id}/details"
            )
        except RobloxError as exc:
            raise RobloxError(
                "No public details were returned. The ID may be invalid, delisted, "
                "or inaccessible."
            ) from exc

    async def _read_download(self, response, limit):
        length = response.headers.get("Content-Length", "")
        if length.isdigit() and int(length) > limit:
            raise TooLarge(
                f"File exceeds this server's Discord upload limit of {limit // (1024 * 1024)} MB."
            )
        chunks = []
        total = 0
        async for chunk in response.content.iter_chunked(65536):
            total += len(chunk)
            if total > limit:
                raise TooLarge(
                    f"File exceeds this server's Discord upload limit of {limit // (1024 * 1024)} MB."
                )
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            raise RobloxError("Roblox returned an empty file.")
        disposition = response.headers.get("Content-Disposition", "")
        match = re.search(r'filename="?([^";]+)', disposition, re.IGNORECASE)
        filename = match.group(1).strip() if match else ""
        mime = response.headers.get("Content-Type", "application/octet-stream")
        return data, filename, mime

    async def download(self, asset_id, limit):
        if not ROBLOX_API_KEY:
            raise MissingKey(
                "Downloads need a Roblox Open Cloud API key. It must be saved as "
                "the ROBLOX_API_KEY secret in the bot host."
            )

        async with self.http.get(
            f"{ASSET_DELIVERY}/{asset_id}",
            headers={"x-api-key": ROBLOX_API_KEY, "Accept-Encoding": "gzip"},
        ) as response:
            if response.status >= 400:
                detail = (await response.text())[:250]
                if response.status in (401, 403):
                    raise RobloxError(
                        "Roblox denied the download. Check the API key's "
                        "legacy-asset:manage permission and your account's access "
                        "to this asset. Private assets cannot be downloaded without permission."
                    )
                raise RobloxError(f"Asset Delivery returned HTTP {response.status}: {detail}")

            mime = response.headers.get("Content-Type", "").lower()
            if "json" not in mime:
                return await self._read_download(response, limit)

            try:
                data = await response.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError) as exc:
                raise RobloxError("Roblox returned invalid download metadata.") from exc

            location = data.get("location") if isinstance(data, dict) else None
            if not location:
                raise RobloxError("Roblox did not provide a download location.")
            parsed = urlparse(location)
            host = (parsed.hostname or "").lower()
            allowed_host = (
                host == "roblox.com"
                or host.endswith(".roblox.com")
                or host.endswith(".rbxcdn.com")
            )
            if parsed.scheme != "https" or not allowed_host:
                raise RobloxError("Roblox returned an unexpected download URL.")

            async with self.http.get(
                location, headers={"Accept-Encoding": "gzip"}
            ) as file_response:
                if file_response.status >= 400:
                    raise RobloxError(
                        f"Roblox CDN returned HTTP {file_response.status}."
                    )
                return await self._read_download(file_response, limit)

    async def search(self, query, category):
        params = {
            "searchCategoryType": category,
            "query": query,
            "maxPageSize": 6,
            "searchView": "Core",
            "includeOnlyVerifiedCreators": "false",
        }
        headers = {"x-api-key": ROBLOX_API_KEY} if ROBLOX_API_KEY else None
        return await self.get_json(f"{TOOLBOX}/assets:search", params, headers)


bot = AssetBot()


def safe_filename(value, fallback):
    value = os.path.basename(str(value).replace("\\", "/")).strip()
    value = re.sub(r"[^A-Za-z0-9._ -]", "_", value)
    return (value if value not in ("", ".", "..") else fallback)[:120]


async def deliver(interaction, asset_id, plugin=False):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        info = await bot.asset_info(asset_id, plugin)
        max_size = interaction.guild.filesize_limit if interaction.guild else 8 * 1024 * 1024
        max_size = min(int(max_size), MAX_DOWNLOAD)
        content, suggested_name, mime = await bot.download(asset_id, max_size)

        if suggested_name:
            filename = safe_filename(
                suggested_name,
                f"roblox_{'plugin' if plugin else 'asset'}_{asset_id}.rbxm",
            )
        else:
            extension = mimetypes.guess_extension(mime.split(";")[0].strip()) or ".rbxm"
            if extension in (".bin", ".jpe", ".jpeg"):
                extension = ".rbxm" if "model" in mime or "octet-stream" in mime else extension
            filename = f"roblox_{'plugin' if plugin else 'asset'}_{asset_id}{extension}"

        embed = make_embed(asset_id, info, plugin)
        embed.add_field(
            name="Download",
            value=f"Attached {filename} ({len(content) / (1024 * 1024):.2f} MB).",
            inline=False,
        )
        await interaction.followup.send(
            embed=embed,
            file=discord.File(io.BytesIO(content), filename=filename),
            ephemeral=True,
        )
    except (MissingKey, TooLarge, RobloxError, ValueError) as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
    except discord.HTTPException as exc:
        await interaction.followup.send(
            f"Discord rejected the attachment: {str(exc)[:250]}",
            ephemeral=True,
        )


@bot.tree.command(name="asset", description="Download a Roblox asset or model by ID")
@app_commands.describe(asset_id="The numeric Roblox asset ID")
async def asset_command(interaction: discord.Interaction, asset_id: str):
    try:
        asset_id = valid_id(asset_id)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await deliver(interaction, asset_id)


@bot.tree.command(name="plugin", description="Get details and download a Roblox plugin by ID")
@app_commands.describe(plugin_id="The numeric Roblox plugin ID")
async def plugin_command(interaction: discord.Interaction, plugin_id: str):
    try:
        plugin_id = valid_id(plugin_id)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await deliver(interaction, plugin_id, plugin=True)


@bot.tree.command(name="info", description="Show details about a Roblox asset ID")
@app_commands.describe(asset_id="The numeric Roblox asset ID")
async def info_command(interaction: discord.Interaction, asset_id: str):
    try:
        asset_id = valid_id(asset_id)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        info = await bot.asset_info(asset_id)
        await interaction.followup.send(embed=make_embed(asset_id, info), ephemeral=True)
    except RobloxError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)


@bot.tree.command(name="search", description="Search Creator Store models or plugins")
@app_commands.describe(query="Search terms", category="Choose Models or Plugins")
@app_commands.choices(category=[
    app_commands.Choice(name="Models", value="Model"),
    app_commands.Choice(name="Plugins", value="Plugin"),
])
async def search_command(
    interaction: discord.Interaction,
    query: str,
    category: app_commands.Choice[str],
):
    query = query.strip()
    if not query or len(query) > 100:
        await interaction.response.send_message(
            "Search terms must be between 1 and 100 characters.",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        data = await bot.search(query, category.value)
        results = data.get("creatorStoreAssets") or []
        if not results:
            await interaction.followup.send("No matching Creator Store results.", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"Creator Store: {category.name}",
            description=f"Results for {discord.utils.escape_markdown(query)}",
            color=discord.Color.blurple(),
        )
        for item in results[:6]:
            item = item if isinstance(item, dict) else {}
            asset = item.get("asset") if isinstance(item.get("asset"), dict) else item
            asset_id = (
                asset.get("id") or asset.get("assetId")
                or item.get("assetId") or item.get("id")
            )
            title = display_name(asset, f"Asset {asset_id or 'unknown'}")
            creator = creator_name(asset)
            if asset_id:
                value = (
                    f"ID: {asset_id} | Creator: {creator}\n"
                    f"[Open in Creator Store](https://create.roblox.com/store/asset/{asset_id})"
                )
            else:
                value = f"Creator: {creator}"
            embed.add_field(name=title[:240], value=value[:900], inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)
    except RobloxError as exc:
        await interaction.followup.send(f"Search failed: {exc}", ephemeral=True)


@bot.tree.command(name="help", description="Show bot commands and access requirements")
async def help_command(interaction: discord.Interaction):
    embed = discord.Embed(
        title="Roblox Asset Grabber",
        description=(
            "/asset ID — download an asset or model\n"
            "/plugin ID — download a plugin\n"
            "/info ID — show asset details\n"
            "/search words category — search models or plugins"
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Download access",
        value=(
            "Downloads require a Roblox Open Cloud API key with "
            "legacy-asset:manage permission. The key can only access assets "
            "your Roblox account is allowed to retrieve."
        ),
        inline=False,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.event
async def on_ready():
    log.info("Connected as %s", bot.user)


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it as a host secret; never commit it.")
    async with bot:
        await bot.start(BOT_TOKEN)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Bot stopped.")
