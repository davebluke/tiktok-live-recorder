import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Optional

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import ChatIdInvalidError
from telethon.tl.types import DocumentAttributeFilename

from utils.logger_manager import logger
from utils.utils import read_telegram_config


FREE_USER_MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024
PREMIUM_USER_MAX_FILE_SIZE = 4 * 1024 * 1024 * 1024


class Telegram:
    def __init__(self):
        config = read_telegram_config()

        self.api_id = int(config["api_id"]) if str(config.get("api_id", "")).isdigit() else config.get("api_id")
        self.api_hash = config["api_hash"]
        self.bot_token = config.get("bot_token")
        self.session_string = config.get("session_string")

        raw_chat_id = config.get("chat_id")
        self.chat_id = self._parse_chat_id(raw_chat_id)

        # Fallback disk session path if session_string is absent
        session_name = "tiktok_live_recorder_session"
        script_dir = os.path.dirname(os.path.abspath(__file__))
        self.session_path = os.path.normpath(os.path.join(script_dir, "..", session_name))
        self.config_path = os.path.normpath(os.path.join(script_dir, "..", "telegram.json"))

    def _create_client(self) -> TelegramClient:
        """
        Creates a new TelegramClient bound to the current thread / event loop.
        Uses in-memory StringSession whenever possible to completely eliminate
        SQLite 'database is locked' errors when multiple recorder instances run concurrently.
        """
        session = StringSession(self.session_string) if self.session_string else self.session_path
        return TelegramClient(
            session,
            api_id=self.api_id,
            api_hash=self.api_hash,
        )

    def _persist_session_string(self, session_str: str):
        """Save the in-memory session string to telegram.json for multi-instance concurrency."""
        try:
            self.session_string = session_str
            with open(self.config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            cfg["session_string"] = session_str
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=4)
        except Exception as e:
            logger.warning(f"Failed to persist session_string to config: {e}")

    @staticmethod
    def _parse_chat_id(val):
        """Parse raw chat_id into integer or clean string."""
        if val is None:
            return None
        val_str = str(val).strip()
        try:
            return int(val_str)
        except ValueError:
            return val_str

    def is_authorized(self) -> bool:
        """Check if client session is already authorized without blocking."""
        async def _check():
            client = self._create_client()
            try:
                await client.connect()
                return await client.is_user_authorized()
            except Exception:
                return False
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

        return asyncio.run(_check())

    def ensure_authorized(self):
        """
        Ensure the Telegram session is authorized.
        Called once during program startup if -telegram is enabled.
        Automatically exports and persists StringSession to eliminate future SQLite locks.
        """
        async def _start():
            client = self._create_client()
            try:
                await client.connect()
                if not await client.is_user_authorized():
                    if self.bot_token:
                        await client.start(bot_token=self.bot_token)
                    else:
                        print("\n[*] [Telegram] Session authorization required:")
                        await client.start()

                # If session_string wasn't in config, export and save it now
                if not self.session_string and await client.is_user_authorized():
                    saved_str = StringSession.save(client.session)
                    self._persist_session_string(saved_str)

            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

        asyncio.run(_start())

    async def _resolve_entity(self, client: TelegramClient):
        """
        Resolves the chat_id into a Telegram entity using the active client.
        Handles missing -100 prefix for channels/supergroups automatically.
        """
        try:
            return await client.get_entity(self.chat_id)
        except (ChatIdInvalidError, ValueError) as err:
            if isinstance(self.chat_id, int):
                alt_id = None
                abs_val = abs(self.chat_id)
                if self.chat_id < 0 and not str(self.chat_id).startswith("-100"):
                    alt_id = int(f"-100{abs_val}")
                elif self.chat_id > 0:
                    alt_id = int(f"-100{abs_val}")

                if alt_id:
                    try:
                        entity = await client.get_entity(alt_id)
                        self.chat_id = alt_id
                        return entity
                    except Exception:
                        pass
            raise err

    def upload(self, file_path: str, screenshot_path: Optional[str] = None, progress_hook=None) -> bool:
        """
        Upload a file (and optional screenshot) to the configured Telegram chat/channel via Telethon.
        Wraps both the screenshot and video inside separators: '---------------------------'.
        Returns True on success, False on failure.
        Uses in-memory StringSession so multiple recorders never lock a shared SQLite database.
        """

        async def _upload() -> bool:
            client = self._create_client()
            try:
                await client.connect()

                if not await client.is_user_authorized():
                    if self.bot_token:
                        await client.start(bot_token=self.bot_token)
                    else:
                        print("[!] [Telegram] Not authorized! Run main.py interactively once to log in.")
                        return False

                me = await client.get_me()
                is_premium = getattr(me, "premium", False)
                max_size = (
                    PREMIUM_USER_MAX_FILE_SIZE
                    if is_premium
                    else FREE_USER_MAX_FILE_SIZE
                )

                file_path_obj = Path(file_path)
                file_size = file_path_obj.stat().st_size
                file_size_mb = file_size / (1024 * 1024)
                logger.info(
                    f"File to upload: {file_path_obj.name} "
                    f"({file_size_mb:.1f} MB)"
                )

                if file_size > max_size:
                    logger.warning(
                        "The file is too large to be uploaded "
                        "with this type of account."
                    )
                    return False

                target_entity = await self._resolve_entity(client)
                entity_title = getattr(target_entity, "title", getattr(target_entity, "first_name", str(self.chat_id)))

                logger.info(
                    f"Pre-uploading video to Telegram: {file_path_obj.name} ({file_size_mb:.1f} MB)..."
                )

                # Progress reporting tracker
                last_reported_pct = [-1]

                def progress_callback(current, total):
                    pct = int((current / total) * 100) if total > 0 else 0
                    if progress_hook:
                        try:
                            progress_hook(pct, current, total)
                        except Exception:
                            pass
                    if pct >= last_reported_pct[0] + 15 or pct == 100:
                        last_reported_pct[0] = pct
                        cur_mb = current / (1024 * 1024)
                        tot_mb = total / (1024 * 1024)
                        print(f"[*] [Telegram] Upload progress: {pct}% ({cur_mb:.1f}/{tot_mb:.1f} MB)...", flush=True)

                # 1. Pre-upload video bytes silently in background (no chat messages posted)
                uploaded_video = await client.upload_file(
                    file_path,
                    file_name=file_path_obj.name,
                    progress_callback=progress_callback
                )

                # 2. Pre-upload screenshot if available
                uploaded_screenshot = None
                if screenshot_path and os.path.exists(screenshot_path):
                    try:
                        logger.info(f"Pre-uploading video screenshot: {os.path.basename(screenshot_path)}...")
                        uploaded_screenshot = await client.upload_file(
                            screenshot_path,
                            file_name=os.path.basename(screenshot_path)
                        )
                    except Exception as shot_err:
                        logger.warning(f"Failed to pre-upload screenshot: {shot_err}")

                # 3. Post to chat in atomic sub-second burst (Separator -> Screenshot -> Video)
                SEPARATOR = "---------------------------"

                # 3a. Separator
                try:
                    await client.send_message(entity=target_entity, message=SEPARATOR)
                except Exception as sep_err:
                    logger.warning(f"Failed to send separator: {sep_err}")

                # 3b. Screenshot photo preview (instant)
                if uploaded_screenshot:
                    try:
                        await client.send_file(
                            entity=target_entity,
                            file=uploaded_screenshot,
                            force_document=False,  # Photo display
                        )
                    except Exception as shot_err:
                        logger.warning(f"Failed to send screenshot: {shot_err}")

                # 3c. Video document (instant, bytes already uploaded)
                await client.send_file(
                    entity=target_entity,
                    file=uploaded_video,
                    attributes=[DocumentAttributeFilename(file_name=file_path_obj.name)],
                    caption=(
                        f"🎥 <b>TikTok Live Recording</b>\n"
                        f"File: <code>{file_path_obj.name}</code>\n"
                        f"Size: {file_size_mb:.1f} MB"
                    ),
                    parse_mode="html",
                    force_document=True,
                )

                logger.info(f"File successfully uploaded to Telegram: {file_path_obj.name}\n")
                return True

            except Exception as e:
                logger.error(f"Error during Telegram upload: {e}\n")
                return False

            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

        return asyncio.run(_upload())
