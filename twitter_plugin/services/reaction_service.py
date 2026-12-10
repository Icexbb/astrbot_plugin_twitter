"""链接解析开始时为触发消息添加“正在解析”表情回应。

AstrBot 的 ``AstrMessageEvent.react`` 在 OneBot v11 适配器下没有原生实现，
默认行为是再发送一条包含表情的消息，而不是给原消息贴表情。因此这里直接
调用 OneBot v11 的 ``set_msg_emoji_like`` 扩展接口（NapCat、Lagrange 等
实现均支持），由平台完成原生表情回应。
"""

import asyncio
from dataclasses import dataclass
from typing import Any

from astrbot.api import logger

ONEBOT_PLATFORM_NAME = "aiocqhttp"
DEFAULT_LINK_REACTION_EMOJI_ID = 289


@dataclass(frozen=True, slots=True)
class TweetLinkReactionSettings:
    """链接解析表情回应的配置。"""

    enabled: bool
    emoji_id: int
    timeout_seconds: float = 5.0


class TweetLinkReactionService:
    """为触发解析的消息添加表情回应，失败时不影响解析流程。"""

    def __init__(self, settings: TweetLinkReactionSettings) -> None:
        self.settings = settings

    async def add_parsing_reaction(self, event: Any) -> bool:
        """为事件对应的消息添加表情回应。

        返回是否成功添加；未启用、非 OneBot v11 平台或接口调用失败时
        返回 False，不抛出异常，以免影响后续推文解析。
        """
        if not self.settings.enabled:
            return False
        if not self._is_onebot_event(event):
            return False

        bot = getattr(event, "bot", None)
        message_id = self._message_id(event)
        if bot is None or message_id is None:
            return False

        try:
            await asyncio.wait_for(
                bot.set_msg_emoji_like(
                    message_id=message_id,
                    emoji_id=int(self.settings.emoji_id),
                    set=True,
                ),
                timeout=max(0.1, float(self.settings.timeout_seconds)),
            )
        except TimeoutError:
            logger.debug(
                f"为推文链接消息 {message_id} 添加表情回应超时"
            )
            return False
        except Exception as exc:
            logger.debug(
                f"为推文链接消息 {message_id} 添加表情回应失败: {exc}"
            )
            return False
        return True

    @staticmethod
    def _is_onebot_event(event: Any) -> bool:
        """判断事件是否来自 OneBot v11（aiocqhttp）适配器。"""
        platform_name = ""
        getter = getattr(event, "get_platform_name", None)
        if callable(getter):
            try:
                platform_name = str(getter() or "")
            except Exception:
                platform_name = ""
        if not platform_name:
            meta = getattr(event, "platform_meta", None)
            platform_name = str(getattr(meta, "name", "") or "")
        return platform_name == ONEBOT_PLATFORM_NAME

    @staticmethod
    def _message_id(event: Any) -> int | None:
        """从事件中取出数字消息 ID，兼容 OneBot 的原始消息结构。"""
        candidates = []
        message_obj = getattr(event, "message_obj", None)
        if message_obj is not None:
            candidates.append(getattr(message_obj, "message_id", None))
            raw_message = getattr(message_obj, "raw_message", None)
            if isinstance(raw_message, dict):
                candidates.append(raw_message.get("message_id"))

        for value in candidates:
            try:
                message_id = int(str(value).strip())
            except (TypeError, ValueError):
                continue
            if message_id > 0:
                return message_id
        return None
