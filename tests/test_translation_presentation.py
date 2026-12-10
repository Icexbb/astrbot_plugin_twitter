"""译文单列模式的配置读取、消息构建与发送行为。"""

import json
import types
from pathlib import Path

import pytest

from support.fakes import (
    MediaImage as Image,
    MediaMessageChain as MessageChain,
    Nodes,
    Plain,
    _delivery_contract,
    _delivery_settings,
    _message_settings,
)


@pytest.fixture
def plugin_module(media_plugin_module):
    return media_plugin_module


ROOT = Path(__file__).resolve().parents[1]


def make_service(plugin_module, **overrides):
    values = {
        "text_render_mode": "text",
        "pre_download_media": False,
        "proxy": None,
    }
    values.update(overrides)
    return plugin_module.TweetMessageService(
        object(),
        object(),
        None,
        _message_settings(plugin_module, **values),
    )


@pytest.mark.asyncio
async def test_replace_mode_still_replaces_original_text(plugin_module):
    service = make_service(plugin_module)
    assert service.separate_translation_enabled is False

    tweet = {"text": "main original", "quote": {"text": "quoted body"}}
    chain = await service.build_message_chain(
        "author",
        tweet,
        translated_text="translated body",
        translate_model="model",
    )

    assert "translated body" in chain[0].text
    assert "main original" not in chain[0].text
    assert "quoted body" in chain[0].text
    assert service.build_translation_chain(tweet, "translated body", "model") == []


@pytest.mark.asyncio
async def test_separate_mode_keeps_original_and_builds_translation_message(
    plugin_module,
):
    service = make_service(
        plugin_module,
        translate_presentation="separate",
    )
    tweet = {
        "username": "author",
        "text": "original text",
        "quote": {
            "username": "quoted",
            "author": "Quoted",
            "text": "quote original",
            "translated_text": "引用译文",
        },
    }

    chain = await service.build_message_chain(
        "author",
        tweet,
        translated_text="正文译文",
        translate_model="model",
    )

    body = chain[0].text
    assert "original text" in body
    assert "quote original" in body
    assert "正文译文" not in body
    assert "引用译文" not in body
    assert "翻译自原文" not in body

    translation = service.build_translation_chain(tweet, "正文译文", "model")
    assert len(translation) == 1
    assert isinstance(translation[0], Plain)
    text = translation[0].text
    assert text.startswith("正文译文")
    assert "引用推文译文：\n引用译文" in text
    assert text.endswith("（由 model 翻译自原文）")


@pytest.mark.asyncio
async def test_separate_mode_quote_only_and_empty_translation(plugin_module):
    service = make_service(
        plugin_module,
        translate_presentation="separate",
    )
    tweet = {
        "text": "original",
        "quote": {"text": "quote original", "translated_text": "引用译文"},
    }

    translation = service.build_translation_chain(tweet, None, "model")
    assert len(translation) == 1
    assert translation[0].text.startswith("引用推文译文：\n引用译文")

    assert service.build_translation_chain({"text": "original"}, None, None) == []


@pytest.mark.asyncio
async def test_separate_mode_screenshot_renders_original_text(plugin_module):
    contexts = []

    async def html_render(_template, context, options):
        assert options
        contexts.append(context)
        return "https://example.com/card.png"

    service = plugin_module.TweetMessageService(
        object(),
        object(),
        html_render,
        _message_settings(
            plugin_module,
            text_render_mode="screenshot",
            translate_presentation="separate",
            pre_download_media=False,
            proxy=None,
        ),
    )
    tweet = {
        "username": "tester",
        "tweet_id": "1",
        "text": "original",
        "quote": {
            "username": "quoted",
            "text": "quote original",
            "translated_text": "引用译文",
        },
    }

    chain = await service.build_message_chain(
        "tester",
        tweet,
        translated_text="正文译文",
        translate_model="model",
    )

    assert len(chain) == 1
    assert isinstance(chain[0], Image)
    context = contexts[0]["tweet"]
    assert context["text"] == "original"
    assert context["translation_note"] == ""
    assert context["quote"]["text"] == "quote original"


@pytest.mark.asyncio
async def test_separate_mode_node_delivery_embeds_translation_node(
    plugin_module,
):
    sent = []

    async def send_message(_umo, message_chain):
        sent.append(message_chain.chain)

    class Messages:
        separate_translation_enabled = True

        @staticmethod
        def build_nickname(username, screen_name):
            return f"@{username}"

        build_author_display = build_nickname

        async def maybe_translate(self, _tweet_info, _umo, cycle=None):
            return None, None

        async def build_message_chain(self, *_args, **_kwargs):
            return [
                Plain("original"),
                Image.fromURL("https://example.com/photo.jpg"),
            ]

        @staticmethod
        def build_translation_chain(_tweet_info, _translated, _model):
            return [Plain("译文")]

    delivery = plugin_module.TweetDeliveryService(
        types.SimpleNamespace(send_message=send_message),
        object(),
        Messages(),
        _delivery_settings(plugin_module, use_node=True),
    )

    assert await delivery.send_to_subscriber(
        "session",
        "author",
        {"tweet_id": "1", "text": "original"},
        {"status": True},
        "@author",
        translated_text="译文",
        translate_model="model",
    ) is True

    # 译文不再单独发送，而是作为合并转发里的独立节点紧跟正文。
    assert len(sent) == 1
    assert isinstance(sent[0][0], Nodes)
    node_contents = [node.content[0] for node in sent[0][0].nodes]
    assert [type(part) for part in node_contents] == [Plain, Plain, Image]
    assert node_contents[0].text == "original"
    assert node_contents[1].text == "译文"


@pytest.mark.asyncio
async def test_separate_mode_delivery_sends_translation_after_body(plugin_module):
    sent = []
    recorded = []

    async def send_message(_umo, message_chain):
        sent.append(message_chain.chain)

    class Subscriptions:
        async def record_delivery(self, umo, username, tweet_info):
            recorded.append((umo, username, tweet_info["tweet_id"]))

    class Messages:
        separate_translation_enabled = True

        @staticmethod
        def build_nickname(username, screen_name):
            return f"@{username}"

        build_author_display = build_nickname

        async def maybe_translate(self, _tweet_info, _umo, cycle=None):
            return None, None

        async def build_message_chain(self, *_args, **_kwargs):
            return [Plain("original")]

        @staticmethod
        def build_translation_chain(_tweet_info, _translated, _model):
            return [Plain("译文")]

    delivery = plugin_module.TweetDeliveryService(
        types.SimpleNamespace(send_message=send_message),
        Subscriptions(),
        Messages(),
        _delivery_settings(plugin_module),
    )

    sent_ok = await delivery.send_to_subscriber(
        "session",
        "author",
        {"tweet_id": "1", "text": "original"},
        {"status": True},
        "@author",
        translated_text="译文",
        translate_model="model",
    )

    assert sent_ok is True
    assert [part.text for chain in sent for part in chain] == [
        "original",
        "译文",
    ]
    assert recorded == [("session", "author", "1")]


@pytest.mark.asyncio
async def test_translation_send_failure_does_not_fail_delivery(plugin_module):
    attempts = []

    async def send_message(_umo, message_chain):
        attempts.append(message_chain.chain)
        if message_chain.chain[0].text == "译文":
            raise RuntimeError("adapter unavailable")

    class Messages:
        separate_translation_enabled = True

        @staticmethod
        def build_nickname(username, screen_name):
            return f"@{username}"

        build_author_display = build_nickname

        async def maybe_translate(self, _tweet_info, _umo, cycle=None):
            return None, None

        async def build_message_chain(self, *_args, **_kwargs):
            return [Plain("original")]

        @staticmethod
        def build_translation_chain(_tweet_info, _translated, _model):
            return [Plain("译文")]

    delivery = plugin_module.TweetDeliveryService(
        types.SimpleNamespace(send_message=send_message),
        object(),
        Messages(),
        _delivery_settings(plugin_module),
    )

    assert await delivery.send_to_subscriber(
        "session",
        "author",
        {"tweet_id": "1", "text": "original"},
        {"status": True},
        "@author",
        translated_text="译文",
        translate_model="model",
    ) is True
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_collective_flush_embeds_translation_node(plugin_module):
    subscriptions_data = {
        "tester": {
            "screen_name": "Tester",
            "subscribers": {
                "session": {"status": True, "r18": True, "media": False}
            },
        }
    }

    class Subscriptions:
        async def get_all(self):
            return subscriptions_data

        async def get_retweet_seen(self):
            return {}

        async def save_retweet_seen(self, _data):
            return None

        async def record_delivery(self, _umo, _username, _tweet_info):
            return None

    class Messages:
        separate_translation_enabled = True

        @staticmethod
        def build_nickname(username, screen_name):
            return f"@{username}"

        build_author_display = build_nickname

        @staticmethod
        def tweet_has_media(_tweet_info):
            return False

        async def maybe_translate(self, _tweet_info, _umo, cycle=None):
            return "译文", "model"

        async def build_message_chain(self, *_args, **_kwargs):
            return [Plain("original")]

        @staticmethod
        def build_translation_chain(_tweet_info, translated, model):
            return [Plain(f"{translated}:{model}")]

    sent = []

    async def send_message(_umo, message_chain):
        sent.append(message_chain.chain)

    delivery = plugin_module.TweetDeliveryService(
        types.SimpleNamespace(send_message=send_message),
        Subscriptions(),
        Messages(),
        _delivery_settings(
            plugin_module,
            use_node=True,
            collective_forward=True,
        ),
    )

    queued = await delivery.push_to_subscribers(
        "tester",
        {
            "tweet_id": "1",
            "username": "tester",
            "screen_name": "Tester",
            "text": "original",
        },
    )
    contract = _delivery_contract(plugin_module)
    assert queued.state is contract.DeliveryState.QUEUED

    flushed = await delivery.flush_collected()

    assert flushed.successful_authors == frozenset({"tester"})
    assert len(sent) == 1
    assert isinstance(sent[0][0], Nodes)
    node_texts = [node.content[0].text for node in sent[0][0].nodes]
    assert node_texts == ["original", "译文:model"]


@pytest.mark.asyncio
@pytest.mark.parametrize("use_node", [False, True])
async def test_event_path_places_translation_by_transport(plugin_module, use_node):
    plugin = plugin_module.TwitterPlugin.__new__(plugin_module.TwitterPlugin)
    plugin._provider_ready = True
    plugin.include_retweets = True
    plugin.link_recognition_mode = plugin_module.LINK_RECOGNITION_MODE_AUTO

    class API:
        async def get_user_timeline_items(self, _username):
            return [
                {
                    "tweet_id": "123",
                    "username": "tester",
                    "is_retweet": False,
                }
            ]

        async def get_tweet(self, _username, _tweet_id):
            return {
                "status": True,
                "tweet_id": "123",
                "username": "tester",
                "screen_name": "Tester",
                "text": "original",
            }

    class Event:
        unified_msg_origin = "session"
        message_str = "/推特测试 tester"

        @staticmethod
        def plain_result(text):
            return text

        @staticmethod
        def chain_result(chain):
            return MessageChain(chain=chain)

    service = make_service(
        plugin_module,
        translate_presentation="separate",
    )

    async def maybe_translate(_tweet_info, _umo, cycle=None):
        return "正文译文", "model"

    service.maybe_translate = maybe_translate
    plugin.twitter_api = API()
    plugin.message_service = service
    plugin.delivery_service = plugin_module.TweetDeliveryService(
        object(),
        object(),
        service,
        _delivery_settings(plugin_module, use_node=use_node),
    )

    results = [
        result
        async for result in plugin.test_tweet(Event(), "tester")
    ]
    chains = [result for result in results if isinstance(result, MessageChain)]

    if use_node:
        # 合并转发模式：译文是转发消息中的一个节点，不再单独成消息。
        assert len(chains) == 1
        nodes = chains[0].chain[0].nodes
        assert "original" in nodes[0].content[0].text
        assert nodes[1].content[0].text.startswith("正文译文")
    else:
        assert len(chains) == 2
        assert "original" in chains[0].chain[0].text
        assert "正文译文" not in chains[0].chain[0].text
        assert chains[1].chain[0].text.startswith("正文译文")


@pytest.mark.parametrize("grouped", [False, True])
def test_translate_presentation_config_supports_flat_and_grouped(
    plugin_module, monkeypatch, grouped
):
    monkeypatch.setattr(plugin_module, "TwitterAPI", lambda **kwargs: object())
    config = {"twitter_translate_presentation": "separate"}
    if grouped:
        config = {"translation": config}

    plugin = plugin_module.TwitterPlugin(object(), config)

    assert plugin.translate_presentation == "separate"
    assert (
        plugin.message_service.settings.translate_presentation == "separate"
    )


@pytest.mark.parametrize("value", [None, "", "invalid"])
def test_translate_presentation_defaults_to_replace(
    plugin_module, monkeypatch, value
):
    monkeypatch.setattr(plugin_module, "TwitterAPI", lambda **kwargs: object())
    config = {} if value is None else {"twitter_translate_presentation": value}

    plugin = plugin_module.TwitterPlugin(object(), config)

    assert plugin.translate_presentation == "replace"
    assert (
        plugin.message_service.settings.translate_presentation == "replace"
    )


def test_translate_presentation_schema():
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    item = schema["translation"]["items"]["twitter_translate_presentation"]
    assert item["type"] == "string"
    assert item["default"] == "replace"
    assert item["options"] == ["replace", "separate"]
    assert len(item["labels"]) == len(item["options"])
