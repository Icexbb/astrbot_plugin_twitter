"""链接解析“正在解析”表情回应的配置、服务与集成回归测试。"""

import asyncio
import json
import types
from pathlib import Path

import pytest
from support.fakes import Plain

ROOT = Path(__file__).resolve().parents[1]
ONEBOT_PLATFORM = "aiocqhttp"
LINK = "https://x.com/tester/status/123"
TWEET_UNAVAILABLE = "无法获取该推文，帖子可能已删除、受限或暂时不可用"
PARSE_FAILED = "解析推文链接失败，请稍后重试"


@pytest.fixture
def plugin_module(provider_plugin_module):
    return provider_plugin_module


class FakeBot:
    """记录 set_msg_emoji_like 调用，可模拟异常与慢响应。"""

    def __init__(self, *, error=None, delay=0.0, order=None):
        self.calls = []
        self.error = error
        self.delay = delay
        self.order = order

    async def set_msg_emoji_like(self, **kwargs):
        self.calls.append(kwargs)
        if self.order is not None:
            self.order.append("reaction")
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error


class ReactionEvent:
    def get_group_id(self):
        return ""

    """模拟 AstrBot 消息事件，默认来自 OneBot v11 平台。"""

    def __init__(
        self,
        bot,
        *,
        platform=ONEBOT_PLATFORM,
        message_id=12345,
        raw_message=None,
        message_str=LINK,
    ):
        self.bot = bot
        self.platform = platform
        self.unified_msg_origin = "bot:GroupMessage:1"
        self.message_str = message_str
        self.message_obj = types.SimpleNamespace(
            message_id=message_id,
            raw_message=raw_message,
        )
        self.react_calls = []
        self.stopped = False

    def get_platform_name(self):
        return self.platform

    async def react(self, *args, **kwargs):
        self.react_calls.append((args, kwargs))

    def stop_event(self):
        self.stopped = True

    @staticmethod
    def plain_result(text):
        return text

    @staticmethod
    def chain_result(chain):
        return chain


class BareEvent:
    """不提供 bot 与 get_platform_name 的兼容事件。"""

    unified_msg_origin = "bot:GroupMessage:1"

    def __init__(self, message_str=LINK):
        self.message_str = message_str
        self.stopped = False

    def stop_event(self):
        self.stopped = True

    @staticmethod
    def plain_result(text):
        return text

    @staticmethod
    def chain_result(chain):
        return chain


def make_service(plugin_module, **overrides):
    values = {"enabled": True, "emoji_id": 289}
    values.update(overrides)
    return plugin_module.TweetLinkReactionService(
        plugin_module.TweetLinkReactionSettings(**values)
    )


class RecordingAPI:
    """记录 get_tweet 调用，可返回指定结果或抛异常。"""

    def __init__(self, order, *, result=None, error=None):
        self.order = order
        self.error = error
        self.result = (
            {
                "status": True,
                "tweet_id": "123",
                "username": "tester",
                "screen_name": "Tester",
                "text": "tweet",
            }
            if result is None
            else result
        )

    async def get_tweet(self, _username, _tweet_id):
        self.order.append("get_tweet")
        if self.error is not None:
            raise self.error
        return self.result


class LinkMessages:
    async def maybe_translate(self, _tweet_info, _umo, cycle=None):
        return None, None

    async def build_message_chain(self, *_args, **_kwargs):
        return [Plain("tweet")]

    @staticmethod
    def build_author_display(_username, _screen_name):
        return "@tester (Tester)"


class LinkDelivery:
    def __init__(self):
        self.telegram_chains = []

    async def send_telegram_tweet(self, _umo, chain, _username, _tweet_info):
        self.telegram_chains.append(chain)
        return True

    def prepare_event_delivery(self, _chain, _nickname, **_kwargs):
        return types.SimpleNamespace(
            primary_chain=[Plain("prepared")],
            videos=[],
            translation_included=True,
        )

    async def send_prepared_videos(self, _umo, _videos):
        return None


def make_link_plugin(plugin_module, reaction_service, api):
    plugin = plugin_module.TwitterPlugin.__new__(plugin_module.TwitterPlugin)
    plugin._provider_ready = True
    plugin.telegram_video_max_size_mb = 50
    plugin.link_recognition_mode = plugin_module.LINK_RECOGNITION_MODE_AUTO
    plugin.twitter_api = api
    plugin.message_service = LinkMessages()
    plugin.delivery_service = LinkDelivery()
    plugin.link_reaction_service = reaction_service
    return plugin


async def collect(plugin, event, *, command=False):
    handler = plugin.parse_tweet_link if command else plugin.on_message
    return [result async for result in handler(event)]


# ---------------------------------------------------------------- 配置读取


def test_default_config_enables_link_reaction(plugin_module):
    plugin = plugin_module.TwitterPlugin(object(), {})

    assert plugin.link_reaction_enabled is True
    assert plugin.link_reaction_emoji_id == 289
    assert plugin.link_reaction_emoji_id == plugin_module.DEFAULT_LINK_REACTION_EMOJI_ID
    assert plugin.link_reaction_service.settings == (
        plugin_module.TweetLinkReactionSettings(enabled=True, emoji_id=289)
    )
    assert plugin.link_reaction_service.settings.timeout_seconds == 5.0


def test_grouped_config_can_disable_and_customize_reaction(plugin_module):
    plugin = plugin_module.TwitterPlugin(
        object(),
        {
            "content_filter": {
                "twitter_link_reaction_enabled": False,
                "twitter_link_reaction_emoji_id": 124,
            }
        },
    )

    assert plugin.link_reaction_enabled is False
    assert plugin.link_reaction_emoji_id == 124
    assert plugin.link_reaction_service.settings.enabled is False
    assert plugin.link_reaction_service.settings.emoji_id == 124


def test_flat_config_remains_compatible(plugin_module):
    plugin = plugin_module.TwitterPlugin(
        object(),
        {
            "twitter_link_reaction_enabled": False,
            "twitter_link_reaction_emoji_id": "124",
        },
    )

    assert plugin.link_reaction_enabled is False
    assert plugin.link_reaction_emoji_id == 124


@pytest.mark.parametrize("value", ["abc", None, 0, -5, "", "3.5"])
def test_invalid_emoji_id_falls_back_to_default(plugin_module, value):
    assert plugin_module._normalize_link_reaction_emoji_id(value) == 289

    plugin = plugin_module.TwitterPlugin(
        object(),
        {"content_filter": {"twitter_link_reaction_emoji_id": value}},
    )

    assert plugin.link_reaction_emoji_id == 289
    assert plugin.link_reaction_service.settings.emoji_id == 289


@pytest.mark.parametrize("value,expected", [("124", 124), (" 76 ", 76), ("289", 289)])
def test_string_emoji_id_is_converted_to_int(plugin_module, value, expected):
    assert plugin_module._normalize_link_reaction_emoji_id(value) == expected

    plugin = plugin_module.TwitterPlugin(
        object(),
        {"content_filter": {"twitter_link_reaction_emoji_id": value}},
    )

    assert plugin.link_reaction_emoji_id == expected
    assert isinstance(plugin.link_reaction_emoji_id, int)
    assert isinstance(plugin.link_reaction_service.settings.emoji_id, int)


def test_schema_places_link_reaction_settings_in_content_filter():
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    items = schema["content_filter"]["items"]

    enabled = items["twitter_link_reaction_enabled"]
    emoji = items["twitter_link_reaction_emoji_id"]

    assert enabled["type"] == "bool"
    assert enabled["default"] is True
    assert emoji["type"] == "int"
    assert emoji["default"] == 289


# ---------------------------------------------------------------- 表情服务


@pytest.mark.asyncio
@pytest.mark.parametrize("message_id", [12345, "12345", " 678 "])
async def test_onebot_event_receives_reaction_with_int_arguments(
    plugin_module, message_id
):
    bot = FakeBot()
    event = ReactionEvent(bot, message_id=message_id)
    service = make_service(plugin_module, emoji_id=66, timeout_seconds=1.0)

    assert await service.add_parsing_reaction(event) is True

    assert len(bot.calls) == 1
    call = bot.calls[0]
    assert call["message_id"] == int(str(message_id).strip())
    assert isinstance(call["message_id"], int)
    assert call["emoji_id"] == 66
    assert isinstance(call["emoji_id"], int)
    assert call["set"] is True
    # 原生表情回应绝不通过 event.react 发送消息。
    assert event.react_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_id", [None, "abc", 0, -1])
async def test_message_id_falls_back_to_raw_message(plugin_module, invalid_id):
    bot = FakeBot()
    event = ReactionEvent(
        bot,
        message_id=invalid_id,
        raw_message={"message_id": "98765"},
    )
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is True

    assert bot.calls == [{"message_id": 98765, "emoji_id": 289, "set": True}]


@pytest.mark.asyncio
async def test_platform_meta_name_is_used_without_platform_getter(plugin_module):
    bot = FakeBot()
    event = types.SimpleNamespace(
        bot=bot,
        platform_meta=types.SimpleNamespace(name=ONEBOT_PLATFORM),
        message_obj=types.SimpleNamespace(message_id=321, raw_message=None),
    )
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is True

    assert bot.calls == [{"message_id": 321, "emoji_id": 289, "set": True}]


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["telegram", "qq_official", ""])
async def test_non_onebot_platform_skips_reaction_and_never_reacts(
    plugin_module, platform
):
    bot = FakeBot()
    event = ReactionEvent(bot, platform=platform)
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is False

    assert bot.calls == []
    assert event.react_calls == []


@pytest.mark.asyncio
async def test_event_without_platform_information_returns_false(plugin_module):
    bot = FakeBot()
    event = types.SimpleNamespace(
        bot=bot,
        message_obj=types.SimpleNamespace(message_id=123, raw_message=None),
    )
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is False

    assert bot.calls == []


@pytest.mark.asyncio
async def test_disabled_service_skips_reaction(plugin_module):
    bot = FakeBot()
    event = ReactionEvent(bot)
    service = make_service(plugin_module, enabled=False)

    assert await service.add_parsing_reaction(event) is False

    assert bot.calls == []


@pytest.mark.asyncio
async def test_missing_bot_returns_false_without_raising(plugin_module):
    event = ReactionEvent(None)
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is False


@pytest.mark.asyncio
async def test_reaction_call_failure_returns_false_without_raising(plugin_module):
    bot = FakeBot(error=RuntimeError("set_msg_emoji_like unsupported"))
    event = ReactionEvent(bot)
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is False

    assert len(bot.calls) == 1
    assert event.react_calls == []


@pytest.mark.asyncio
async def test_reaction_timeout_returns_false(plugin_module):
    bot = FakeBot(delay=1.0)
    event = ReactionEvent(bot)
    service = make_service(plugin_module, timeout_seconds=0.1)

    assert await service.add_parsing_reaction(event) is False

    assert len(bot.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message_id,raw_message",
    [
        (None, None),
        ("abc", {"message_id": "xyz"}),
        (None, {}),
        (0, {"message_id": -7}),
    ],
)
async def test_missing_numeric_message_id_returns_false(
    plugin_module, message_id, raw_message
):
    bot = FakeBot()
    event = ReactionEvent(bot, message_id=message_id, raw_message=raw_message)
    service = make_service(plugin_module)

    assert await service.add_parsing_reaction(event) is False

    assert bot.calls == []


# ---------------------------------------------------------------- 集成路径


@pytest.mark.asyncio
async def test_handle_tweet_link_reacts_before_fetching_tweet(plugin_module):
    order = []
    bot = FakeBot(order=order)
    api = RecordingAPI(order)
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)
    event = ReactionEvent(bot)

    results = await collect(plugin, event)

    assert order == ["reaction", "get_tweet"]
    assert bot.calls == [{"message_id": 12345, "emoji_id": 289, "set": True}]
    assert event.react_calls == []
    assert len(results) == 1
    assert results[0][0].text == "prepared"


@pytest.mark.asyncio
async def test_handle_tweet_link_reacts_before_failed_status_response(plugin_module):
    order = []
    bot = FakeBot(order=order)
    api = RecordingAPI(
        order,
        result={"status": False, "tweet_id": "123", "username": "tester"},
    )
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)

    results = await collect(plugin, ReactionEvent(bot))

    assert order == ["reaction", "get_tweet"]
    assert results == [TWEET_UNAVAILABLE]
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_handle_tweet_link_reacts_before_get_tweet_exception(plugin_module):
    order = []
    bot = FakeBot(order=order)
    api = RecordingAPI(order, error=RuntimeError("network down"))
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)
    event = ReactionEvent(bot, message_str=f"/推特解析 {LINK}")

    results = await collect(plugin, event, command=True)

    assert order == ["reaction", "get_tweet"]
    assert results == [PARSE_FAILED]
    assert event.stopped is True
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_reaction_failure_does_not_block_parsing(plugin_module):
    order = []
    bot = FakeBot(error=RuntimeError("boom"), order=order)
    api = RecordingAPI(order)
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)

    results = await collect(plugin, ReactionEvent(bot))

    assert order == ["reaction", "get_tweet"]
    assert results[0][0].text == "prepared"


@pytest.mark.asyncio
async def test_non_onebot_platform_link_still_parses(plugin_module):
    order = []
    bot = FakeBot(order=order)
    api = RecordingAPI(order)
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)
    event = ReactionEvent(bot, platform="telegram")

    results = await collect(plugin, event)

    assert order == ["get_tweet"]
    assert bot.calls == []
    assert event.react_calls == []
    assert results == []
    assert plugin.delivery_service.telegram_chains[0][0].text == "prepared"


@pytest.mark.asyncio
@pytest.mark.parametrize("event_kind", ["missing-bot", "bare-event"])
async def test_link_parsing_tolerates_missing_reaction_context(
    plugin_module, event_kind
):
    order = []
    api = RecordingAPI(order)
    plugin = make_link_plugin(plugin_module, make_service(plugin_module), api)
    event = ReactionEvent(None) if event_kind == "missing-bot" else BareEvent()

    results = await collect(plugin, event)

    assert order == ["get_tweet"]
    assert results[0][0].text == "prepared"
