import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from model_price.caching import CacheStore, CachedPriceSource
from model_price.core import PriceSource
from model_price.delta import scan_provider, scan_providers
from model_price.deepseek_updates import (
    DEEPSEEK_UPDATES_URL,
    is_updates_page,
    latest_published_at,
    read_updates,
    update_entries,
)
from model_price.diffing import (
    BASELINE_CREATED,
    BASELINE_NOT_FOUND,
    CHANGED,
    UNCHANGED,
    compare_snapshots,
)
from model_price.errors import SourceError
from model_price.models import (
    display_model_name,
    model_matches,
    normalize_model,
    strip_footnote_markers,
    trailing_parenthetical,
    without_trailing_parenthetical,
)
from model_price.parsing import (
    TextTableParser,
    dated_rate_terms,
    document_update_stamp,
    headed_document_tables,
    markdown_tables,
    models_named_in,
    promotion_notes,
    split_markdown_row,
    time_bands_for,
    price_kind,
)
from model_price.pricing import (
    is_free_amount,
    is_free_statement,
    is_standard_offer,
    make_record,
    per_million_tokens,
    price_item,
    tokens_per_price_unit,
)
from model_price.providers import ALL_PROVIDERS
from model_price.providers.aliyun import (
    ALIYUN_API_URL,
    CATALOG_PAGE_SIZE,
    AliyunAdapter,
    qianwen_lifecycle,
    qianwen_model_url,
    time_band_label,
)
from model_price.providers.baidu import (
    BAIDU_PAGE_URL,
    BaiduAdapter,
    activity_card,
    cell_lines,
    labelled_amounts,
    price_data_url,
    same_activity,
)
from model_price.providers.anthropic import ANTHROPIC_MARKDOWN_URL, AnthropicAdapter
from model_price.providers.deepseek import DEEPSEEK_URL, DeepSeekAdapter
from model_price.providers.google import (
    GEMINI_MARKDOWN_URL,
    GEMINI_URL,
    GeminiAdapter,
)
from model_price.providers.kimi import KIMI_INDEX_URL, KimiAdapter
from model_price.providers.minimax import MINIMAX_URL, MiniMaxAdapter
from model_price.providers.azure import (
    ANTHROPIC_FOUNDRY_MARKDOWN_URL,
    ANTHROPIC_MARKDOWN_URL,
    AZURE_FOUNDRY_MODELS_URL,
    AZURE_FOUNDRY_TABS_URL,
    AZURE_OPENAI_URL,
    AzureAdapter,
)
from model_price.providers.aws_bedrock import (
    BEDROCK_MARKETPLACE_URL,
    BEDROCK_MODELS_URL,
    AWSBedrockAdapter,
)
from model_price.providers.google_cloud import (
    GOOGLE_CLOUD_PRICING_URL,
    GoogleCloudAdapter,
    google_cloud_document,
)
from model_price.providers.kling import (
    KLING_IMAGE_URL,
    KLING_VIDEO_URL,
    KlingAdapter,
)
from model_price.providers.openai import OPENAI_MARKDOWN_URL, OpenAIAdapter
from model_price.providers.openrouter import (
    OPENROUTER_MODELS_URL,
    OPENROUTER_VIDEOS_URL,
    OpenRouterAdapter,
    openrouter_entries,
)
from model_price.providers.tencent import (
    TENCENT_ARTICLE_API,
    TENCENT_PRICE_URL,
    TencentAdapter,
    article_slate,
    expand_slate_table,
    extract_tencent_article,
    tencent_delivery_mode,
)
from model_price.providers.volcengine import (
    VOLCENGINE_DOC_API,
    VOLCENGINE_LIST_URL,
    VOLCENGINE_PAGE_URL,
    VolcengineAdapter,
)
from model_price.providers.xai import XAI_MARKDOWN_URL, XAI_URL, XAIAdapter
from model_price.providers.xiaomi import XIAOMI_URL, XiaomiAdapter
from model_price.providers.zhipu import ZHIPU_MARKDOWN_URL, ZHIPU_URL, ZhipuAdapter
from model_price.registry import (
    DOMESTIC_PROVIDER_IDS,
    OVERSEAS_PROVIDER_IDS,
    inferred_overseas_providers,
    query_adapters,
    select_compare_providers,
)
from model_price.budget import DEFAULT_MAX_CHARS, overage
from model_price.descriptions.core import (
    SUMMARY_MAX_CHARS,
    description_record,
)
from model_price.messages import (
    band_lines, compared_baseline_lines, comparison_message, price_text,
    scan_message, scan_notes,
)
from model_price.reporting import (
    conditions_text,
    discount_folds,
    format_moment,
    format_price,
    model_digest,
    offer_condition_text,
    offering_text,
    price_terms_text,
    price_lookup,
    shared_conditions,
)
from model_price.snapshots import (
    SnapshotStore,
    build_snapshot,
    offer_identity,
    parse_baseline_selection,
)
from model_price.text import clean_zero_width_text
from model_price.updating import GitSkillUpdater, git_network_environment

import query_model_prices
import model_price.snapshots as snapshots_module


VOLC_MARKDOWN = """# 大语言模型

## 在线推理（常规）

|模型名称 |条件<br><br>输入长度：千 token |输入(非音频)<br><br>元/百万token |缓存存储<br><br>元/百万token/小时 |缓存命中(非音频)<br><br>元/百万token |输出<br><br>元/百万token |
|---|---|---|---|---|---|
|doubao\\-seed\\-2.0\\-pro |输入长度 [0, 32] |3.2 |0.017 |0.64 |16.0 |
||输入长度 (32, 128] |4.8 |0.017 |0.96 |24.0 |
|deepseek\\-v4\\-1\\-flash |空闲时段 |1.00 |0.017 |0.02 |4.00 |
||高峰时段 |2.00 |0.017 |0.04 |8.00 |
|deepseek\\-v4\\-flash正式版 |\\- |3.00 |0.017 |0.10 |9.00 |
|deepseek\\-v4\\-flash正式版<br><br>> 调整前价格，2026\\-08\\-21 起不适用 |\\- |1.00 |0.017 |0.20 |2.00 |
|deepseek\\-v4\\-pro预览版 |\\- |9.00 |0.017 |0.30 |27.00 |

## 批量推理

|模型名称 |输入(非音频)<br><br>元/百万token |输出<br><br>元/百万token |
|---|---|---|
|deepseek\\-v4\\-flash正式版 |1.50 |4.50 |

## 价格示例

|分辨率 |宽高比 |输入视频时长（秒） |输出视频时长（秒） |doubao\\-seedance 视频价格（元/个） |
|---|---|---|---|---|
|480p |16:9 |2~30 |5 |3.63 |

# 图片生成模型

|模型名称 |输入图单价（元/张） |输出图单价（元/张） |
|---|---|---|
|doubao\\-seedream\\-5\\-0\\-flash |免费 |0.12 |
"""


VOLC_LIST_MARKDOWN = """# 文本生成能力

|模型 ID (Model ID) |能力支持 |长度限制（token） |限流 |
|---|---|---|---|
|[doubao-seed-2-0-pro-260215](https://ark.volcengine.com/region:cn-beijing/model/detail?Id=doubao-seed-2-0-pro) |深度思考 |上下文窗口: 256K |最大 RPM: 500 |
|[deepseek-v4-1-flash-1214-261214](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-1-flash-1214) |深度思考 |上下文窗口: 1024K |最大 RPM: 3000 |
|[deepseek-v4-flash-ga-260731](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-flash-ga) |深度思考 |上下文窗口: 1024K |最大 RPM: 500 |
|[deepseek-v4-pro-preview-260101](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-pro-preview) |深度思考 |上下文窗口: 1024K |最大 RPM: 500 |
|[doubao-seed-2-2-turbo-261215](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seed-2-2-turbo) |深度思考 |上下文窗口: 1024K |最大 RPM: 30000 |

# 图片生成能力

|模型 ID (Model ID) |能力支持 |
|---|---|
|[doubao-seedream-5-0-flash-260915](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seedream-5-0-flash) |图片生成 |
|[doubao-seed-2-2-turbo-261215](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seed-2-2-turbo) |深度思考 |
"""

VOLC_REAL_PRICING = """# 大语言模型

## 在线推理（常规）

|模型名称 |条件<br><br>K token |输入<br><br>元/M token |输出<br><br>元/M token |
|---|---|---|---|
|DeepSeek\\-V4.1\\-Flash |空闲时段 |1.00 |4.00 |
||高峰时段 |2.00 |8.00 |
|DeepSeek\\-V4.1\\-Flash经济版 |空闲时段 |0.80 |3.20 |
||高峰时段 |1.60 |6.40 |
|Doubao\\-Seed\\-2.1\\-pro |\\- |3.00 |15.00 |
|Doubao\\-Seed\\-World\\-1.0 |\\- |2.00 |10.00 |

# 图片生成模型

|模型名称 |输出图单价（元/张） |
|---|---|
|Doubao\\-Seedream\\-5.0\\-flash |0.12 |
"""

VOLC_REAL_LIST = """# 文本生成能力

|模型 ID (Model ID) |能力支持 |
|---|---|
|[deepseek-v4-1-flash-1214-261214](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-1-flash-1214) |深度思考 |
|[deepseek-v4-1-flash-260910](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-1-flash) |深度思考 |
|[deepseek-v4-1-flash-1214-economy-261214](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-1-flash-1214-economy) |深度思考 |
|[deepseek-v4-1-flash-economy-261017](https://ark.volcengine.com/region:cn-beijing/model/detail?name=deepseek-v4-1-flash-economy) |深度思考 |
|[doubao-seed-2-1-pro-260628](https://ark.volcengine.com/region:cn-beijing/model/detail?Id=doubao-seed-2-1-pro) |深度思考 |
|[doubao-seed-2-1-pro-260915](https://ark.volcengine.com/region:cn-beijing/model/detail?Id=doubao-seed-2-1-pro) |深度思考 |
|[doubao-seed-world-1-0-preview-261215](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seed-world-1-0-preview) |创建世界 |
|[doubao-seed-unpriced-261215](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seed-unpriced) |深度思考 |

# 图片生成能力

|模型 ID (Model ID) |能力支持 |
|---|---|
|[doubao-seedream-5-0-flash-260915](https://ark.volcengine.com/region:cn-beijing/model/detail?name=doubao-seedream-5-0-flash) |图片生成 |
"""


def volc_client(pricing=VOLC_MARKDOWN, model_list=VOLC_LIST_MARKDOWN, updated_at="2026-09-14T03:03:07Z"):
    payload = volc_payload(pricing)
    payload["Result"]["UpdatedTime"] = updated_at
    return MappingClient(
        {
            VOLCENGINE_DOC_API: json.dumps(payload),
            VOLCENGINE_LIST_URL: model_list,
        }
    )


def volc_payload(markdown=VOLC_MARKDOWN):
    return {
        "Result": {
            "ContentType": "json",
            "Content": json.dumps({"version": "test", "data": {}}),
            "MDContent": markdown,
            "UpdatedTime": "2026-09-14T03:03:07Z",
        }
    }


class MappingClient:
    def __init__(self, values):
        self.values = values
        self.requests = []

    def get_text(self, url):
        self.requests.append(url)
        if url not in self.values:
            raise SourceError(f"unmapped test URL: {url}")
        value = self.values[url]
        if isinstance(value, Exception):
            raise value
        return value

    def request(self, url, **arguments):
        return self.get_text(url)


class CountingSource(PriceSource):
    provider_id = "counting"
    provider_name = "Counting"
    source_url = "https://example.test/pricing"
    source_kind = "test"

    def __init__(self):
        self.calls = 0

    def list_models(self, prefix=""):
        self.calls += 1
        return ["model-a"]

    def query(self, model):
        self.calls += 1
        return [{"model_id": model}]


class FailingSource(CountingSource):
    def query(self, model):
        raise SourceError("offline")


class FakeGitRunner:
    def __init__(self, responses):
        self.responses = responses
        self.commands = []

    def __call__(self, command, **kwargs):
        arguments = tuple(command[1:])
        self.commands.append(arguments)
        returncode, stdout, stderr = self.responses[arguments]
        return SimpleNamespace(
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )


# This is a single-skill repository, so it is cloned straight into a skills
# directory and the skill directory *is* the repository root. Its pathspec is
# therefore the whole tree, not a subdirectory.
SKILL_ROOT = Path("/repo")


def git_update_responses(status_output=""):
    before = "a" * 40
    after = "b" * 40
    return {
        ("rev-parse", "--show-toplevel"): (0, f"{SKILL_ROOT}\n", ""),
        (
            "rev-parse",
            "--abbrev-ref",
            "--symbolic-full-name",
            "@{upstream}",
        ): (0, "origin/main\n", ""),
        ("fetch", "--quiet"): (0, "", ""),
        ("rev-parse", "HEAD"): (0, f"{before}\n", ""),
        ("rev-parse", "@{upstream}"): (0, f"{after}\n", ""),
        (
            "diff",
            "--quiet",
            f"{before}..{after}",
            "--",
            ".",
        ): (1, "", ""),
        ("merge-base", "--is-ancestor", before, after): (0, "", ""),
        ("status", "--porcelain"): (0, status_output, ""),
        ("merge", "--ff-only", "origin/main"): (0, "", ""),
    }


class MarkdownTableReaderTests(unittest.TestCase):
    def test_an_empty_leading_cell_survives_so_rows_stay_aligned(self):
        self.assertEqual(split_markdown_row("||输入长度 (32, 128] |4.8 |"), [
            "",
            "输入长度 (32, 128]",
            "4.8",
        ])
        self.assertEqual(split_markdown_row("| a | b |"), ["a", "b"])

    def test_vendor_escapes_are_removed_from_cells_and_headings(self):
        markdown = """## deepseek\\-v4系列价格调整

|模型名称 |输入<br><br>元/百万token |
|---|---|
|x |9.0 元 |
"""
        path, rows = markdown_tables(markdown)[0]
        self.assertEqual(path, ["deepseek-v4系列价格调整"])
        self.assertEqual(rows[0][0], "模型名称")

    def test_a_table_keeps_the_whole_heading_path(self):
        markdown = """# 大语言模型

## 在线推理（常规）

| a | b |
|---|---|
| 1 | 2 |
"""
        self.assertEqual(markdown_tables(markdown)[0][0], ["大语言模型", "在线推理（常规）"])


class HtmlTableReaderTests(unittest.TestCase):
    """The grid a vendor's cells have to be laid onto before any row is read."""

    def grid(self, table):
        return headed_document_tables(table)[0][1]

    def test_a_cell_spanning_rows_is_repeated_down_every_row_it_covers(self):
        self.assertEqual(
            self.grid(
                "<table>"
                "<tr><th>模型</th><th>峰谷</th><th>价格</th></tr>"
                '<tr><td rowspan="2">model-a</td><td>空闲</td><td>1</td></tr>'
                "<tr><td>高峰</td><td>2</td></tr>"
                "</table>"
            ),
            [
                ["模型", "峰谷", "价格"],
                ["model-a", "空闲", "1"],
                ["model-a", "高峰", "2"],
            ],
        )

    def test_a_heading_spanning_columns_is_not_repeated_into_them(self):
        # A colspan is how a vendor lays a row heading across the columns beside
        # it. Repeating it would fill the header row — the row that says which
        # columns are prices — with copies of the heading.
        self.assertEqual(
            self.grid(
                "<table>"
                '<tr><td colspan="2">模型</td><td>价格</td></tr>'
                "<tr><td>model-a</td><td>1</td></tr>"
                "</table>"
            ),
            [["模型", "价格"], ["model-a", "1"]],
        )

    def test_a_row_whose_tr_is_missing_is_still_read(self):
        # Baidu's own table drops the opening tag of one row; the cells below it
        # belong to that row, not to the one above.
        self.assertEqual(
            self.grid(
                "<table>"
                "<tr><th>模型</th><th>价格</th></tr>"
                "<tr><td>model-a</td><td>1</td></tr>"
                "<td>model-a</td><td>2</td></tr>"
                "</table>"
            ),
            [["模型", "价格"], ["model-a", "1"], ["model-a", "2"]],
        )

    def test_a_span_attribute_carrying_a_stray_quote_is_still_read(self):
        self.assertEqual(
            self.grid(
                "<table>"
                "<tr><th>模型</th><th>价格</th></tr>"
                '<tr><td rowspan=2">model-a</td><td>1</td></tr>'
                "<tr><td>2</td></tr>"
                "</table>"
            ),
            [["模型", "价格"], ["model-a", "1"], ["model-a", "2"]],
        )

    def test_a_cell_break_is_kept_so_stacked_values_stay_separable(self):
        self.assertEqual(
            self.grid(
                "<table>"
                "<tr><th>模型</th><th>价格</th></tr>"
                "<tr><td>model-a<br>model-a-air</td><td>1</td></tr>"
                "</table>"
            )[1][0],
            "model-a<br>model-a-air",
        )


class ModelMatchingTests(unittest.TestCase):
    def test_family_match_includes_versions_and_labels(self):
        self.assertTrue(model_matches("deepseek-v4-pro", "deepseek-v4-pro-0813"))
        self.assertTrue(model_matches("deepseek-v4-pro", "deepseek-v4-pro正式版"))
        self.assertTrue(model_matches("deepseek-v4-pro", "vanchin/deepseek-v4-pro"))
        self.assertFalse(model_matches("deepseek-v4-pro", "deepseek-v4-flash"))

    def test_exact_match_does_not_expand_family(self):
        self.assertFalse(
            model_matches("deepseek-v4-pro", "deepseek-v4-pro-0813", exact=True)
        )

    def test_a_live_model_is_found_under_every_vendor_label(self):
        # DeepSeek serves the model as `deepseek-flash`; Aliyun and Ark file it
        # under their own spelling of the same V4.1-Flash generation.
        self.assertTrue(model_matches("deepseek-flash", "deepseek-v4.1-flash"))
        self.assertTrue(model_matches("deepseek-flash", "deepseek-v4-1-flash"))
        self.assertTrue(model_matches("deepseek-v4.1-flash", "deepseek-flash"))
        self.assertFalse(
            model_matches("deepseek-flash", "deepseek-v4.1-flash", exact=True)
        )

    def test_a_superseded_generation_is_not_pulled_into_a_live_comparison(self):
        # `deepseek-v4-flash` is the retired name of the live model, so asking for
        # it must still reach `deepseek-flash`; the reverse must not claim the
        # older generation's price rows belong to the live model.
        self.assertTrue(model_matches("deepseek-v4-flash", "deepseek-flash"))
        self.assertFalse(model_matches("deepseek-flash", "deepseek-v4-flash"))
        self.assertFalse(model_matches("deepseek-flash", "deepseek-v4-flash-0731"))

    def test_tencent_delivery_modes_are_distinct(self):
        self.assertEqual(
            tencent_delivery_mode("DeepSeek-V4-Pro 原厂直供"),
            "upstream_direct",
        )
        self.assertEqual(tencent_delivery_mode("DeepSeek-V4-Pro"), "self_deployed")

    def test_a_trailing_annotation_never_reaches_the_model_id(self):
        # OpenAI and Anthropic file a status note in the name's parenthetical, so
        # the API id is the name without it. Reading the two halves apart is one
        # implementation shared by every adapter that meets such a label.
        self.assertEqual(without_trailing_parenthetical("gpt-5 (deprecated)"), "gpt-5")
        self.assertEqual(without_trailing_parenthetical("gpt-5"), "gpt-5")
        self.assertEqual(trailing_parenthetical("gpt-5"), "")

    def test_a_trailing_annotation_reads_back_as_the_note_it_carries(self):
        # Baidu states the settlement date there, and it is the only thing telling
        # two otherwise identical price sets apart.
        self.assertEqual(
            trailing_parenthetical("命中缓存（高峰时段：8:00-22:00，9月9日起生效）"),
            "高峰时段：8:00-22:00，9月9日起生效",
        )


class OfficialUpdateStampTests(unittest.TestCase):
    def test_an_english_update_label_keeps_its_visible_date_precision(self):
        document = (
            '<div>Last updated on<!-- --> <time datetime="2026-09-23T14:00:53.000Z">'
            'September 23, 2026</time></div>'
        )
        self.assertEqual(document_update_stamp(document), "2026-09-23")
        self.assertIsNone(document_update_stamp(
            '<script>Last updated on September 23, 2026</script>'
        ))
        self.assertIsNone(document_update_stamp("Published September 23, 2026"))

    def test_rendered_html_dates_share_one_parser(self):
        self.assertEqual(
            document_update_stamp(
                "<div>最近更新时间：2026-09-18 22:04:00</div>",
                utc_offset="+08:00",
            ),
            "2026-09-18T22:04:00+08:00",
        )
        self.assertEqual(
            document_update_stamp(
                "<div>更新时间<!-- -->：<!-- -->2026-09-16</div>",
                utc_offset="+08:00",
            ),
            "2026-09-16",
        )
        self.assertEqual(
            document_update_stamp(
                "<div>更新时间 2026 年 08 月 06 日</div>",
                utc_offset="+08:00",
            ),
            "2026-08-06",
        )

    def test_tencent_article_keeps_its_recent_release_time(self):
        slate = [{"type": "paragraph", "children": [{"text": "价格"}]}]
        response = json.dumps({
            "code": 0,
            "data": {
                "categoryId": 1823,
                "content": {
                    "slate": json.dumps(slate),
                    "recentReleaseTime": "2026-09-18 22:04:00",
                },
            },
        })
        article = extract_tencent_article(response)
        self.assertEqual(article["recentReleaseTime"], "2026-09-18 22:04:00")
        self.assertEqual(article_slate(article), slate)
        adapter = TencentAdapter(
            MappingClient(
                {
                    TENCENT_ARTICLE_API: response
                }
            )
        )
        self.assertEqual(
            adapter.source_updated_at(),
            "2026-09-18T22:04:00+08:00",
        )


class StructuredDocumentTests(unittest.TestCase):
    def adapter(self):
        return VolcengineAdapter(volc_client())

    def test_volcengine_reads_its_official_markdown(self):
        record = self.adapter().query("deepseek-v4-flash正式版")[0]
        self.assertEqual(record["display_name"], "deepseek-v4-flash正式版")
        self.assertEqual(record["source"]["url"], VOLCENGINE_PAGE_URL)
        self.assertEqual(record["source_api"], VOLCENGINE_DOC_API)
        self.assertEqual(record["source_updated_at"], "2026-09-14T03:03:07Z")
        self.assertEqual(record["delivery_mode"], "platform_hosted")
        self.assertEqual(record["currency"], "CNY")
        self.assertEqual(price_lookup(record["offers"][0], "input")["amount"], "3.00")

    def test_cache_storage_is_billed_per_hour(self):
        offer = self.adapter().query("deepseek-v4-flash正式版")[0]["offers"][0]
        self.assertEqual(
            price_lookup(offer, "cache_storage")["unit"],
            "CNY_per_million_tokens_per_hour",
        )

    def test_a_model_is_carried_across_its_context_tier_rows(self):
        record = self.adapter().query("doubao-seed-2.0-pro")[0]
        self.assertEqual(
            [offer["conditions"]["context_tier"] for offer in record["offers"]],
            ["输入长度 [0, 32]", "输入长度 (32, 128]"],
        )
        self.assertEqual(price_lookup(record["offers"][1], "input")["amount"], "4.8")

    def test_a_time_band_cell_keeps_the_two_bands_apart(self):
        offers = self.adapter().query("deepseek-v4-1-flash")[0]["offers"]
        self.assertEqual(
            [
                (offer["conditions"]["time_band"], price_lookup(offer, "input")["amount"])
                for offer in offers
            ],
            [("空闲时段", "1.00"), ("高峰时段", "2.00")],
        )
        self.assertEqual(price_lookup(offers[1], "output")["amount"], "8.00")

    def test_a_superseded_price_keeps_its_note(self):
        offers = self.adapter().query("deepseek-v4-flash正式版")[0]["offers"]
        self.assertEqual(offers[0]["conditions"].get("model_note"), None)
        self.assertEqual(
            offers[1]["conditions"]["model_note"], "调整前价格，2026-08-21 起不适用"
        )

    def test_a_batch_table_becomes_its_own_offer(self):
        record = self.adapter().query("deepseek-v4-flash正式版")[0]
        self.assertEqual([offer["name"] for offer in record["offers"]],
                         ["online_standard", "online_standard", "batch"])

    def test_a_preview_model_is_marked_as_such(self):
        offer = self.adapter().query("deepseek-v4-pro预览版")[0]["offers"][0]
        self.assertEqual(offer["conditions"]["release_stage"], "preview")

    def test_a_table_without_a_model_column_is_not_a_catalogue(self):
        self.assertNotIn("480p", self.adapter().list_models())
        self.assertEqual(self.adapter().query("480p"), [])

    def test_image_prices_are_billed_per_image_rather_than_per_token(self):
        offer = self.adapter().query("doubao-seedream-5-0-flash")[0]["offers"][0]
        self.assertEqual(price_lookup(offer, "input")["amount"], "0")
        output = price_lookup(offer, "output")
        self.assertEqual(output["amount"], "0.12")
        self.assertEqual(output["unit"], "CNY_per_image")

    def test_tencent_rowspan_placeholders_keep_columns_aligned(self):
        def cell(value, row_span=None, col_span=None):
            node = {
                "type": "cell",
                "children": [{"type": "p", "children": [{"text": value}]}],
            }
            if row_span is not None:
                node["rowSpan"] = row_span
            if col_span is not None:
                node["colSpan"] = col_span
            return node

        table = {
            "children": [
                {"type": "row", "children": [cell("模型"), cell("峰谷"), cell("输入")]},
                {
                    "type": "row",
                    "children": [cell("model-a", 2), cell("空闲"), cell("1")],
                },
                {"type": "row", "children": [cell("", 0, 0), cell("高峰"), cell("2")]},
            ]
        }
        self.assertEqual(
            expand_slate_table(table),
            [
                ["模型", "峰谷", "输入"],
                ["model-a", "空闲", "1"],
                ["model-a", "高峰", "2"],
            ],
        )

    def test_tencent_catalogue_keeps_a_model_missing_from_the_price_page(self):
        adapter = TencentAdapter(MappingClient({}))
        listed = [{
            "model_id": "future-preview",
            "display_name": "Future Preview",
            "delivery_mode": "platform_hosted",
        }]
        with mock.patch.object(adapter, "_catalog", return_value=listed), \
             mock.patch.object(adapter, "_price_offers", return_value=({}, {})), \
             mock.patch.object(adapter, "source_updated_at", return_value=None), \
             mock.patch.object(adapter, "_band_document", return_value=""):
            self.assertEqual(adapter.catalog_records()[0]["offers"], [])


class VolcengineModelListTests(unittest.TestCase):
    """Ark's price page names a model family; the model-list page owns its IDs."""

    def adapter(self, pricing=VOLC_REAL_PRICING, model_list=VOLC_REAL_LIST):
        return VolcengineAdapter(volc_client(pricing, model_list))

    def records(self):
        return {record["model_id"]: record for record in self.adapter().catalog_records()}

    def test_a_literal_id_only_the_model_list_publishes_is_in_the_catalogue(self):
        record = self.records()["deepseek-v4-1-flash-1214-261214"]
        self.assertEqual(record["display_name"], "DeepSeek-V4.1-Flash")
        bands = {
            offer["conditions"]["time_band"]: offer for offer in record["offers"]
        }
        self.assertEqual(set(bands), {"空闲时段", "高峰时段"})
        self.assertEqual(price_lookup(bands["空闲时段"], "input")["amount"], "1.00")
        self.assertEqual(price_lookup(bands["高峰时段"], "output")["amount"], "8.00")
        self.assertEqual(record["source"]["url"], VOLCENGINE_PAGE_URL)

    def test_a_family_price_row_expands_to_every_listed_version(self):
        records = self.records()
        for model_id in (
            "deepseek-v4-1-flash-1214-261214",
            "deepseek-v4-1-flash-260910",
        ):
            offer = records[model_id]["offers"][0]
            self.assertEqual(price_lookup(offer, "input")["amount"], "1.00")
        for model_id in (
            "deepseek-v4-1-flash-1214-economy-261214",
            "deepseek-v4-1-flash-economy-261017",
        ):
            offers = {
                offer["conditions"]["time_band"]: offer
                for offer in records[model_id]["offers"]
            }
            self.assertEqual(price_lookup(offers["空闲时段"], "input")["amount"], "0.80")
            self.assertEqual(price_lookup(offers["高峰时段"], "input")["amount"], "1.60")

    def test_lifecycle_suffixes_and_shared_display_names_match_their_list_ids(self):
        records = self.records()
        for model_id in ("doubao-seed-2-1-pro-260628", "doubao-seed-2-1-pro-260915"):
            self.assertEqual(
                price_lookup(records[model_id]["offers"][0], "input")["amount"], "3.00"
            )
        world = records["doubao-seed-world-1-0-preview-261215"]
        self.assertEqual(price_lookup(world["offers"][0], "input")["amount"], "2.00")
        image = records["doubao-seedream-5-0-flash-260915"]
        self.assertEqual(price_lookup(image["offers"][0], "output")["amount"], "0.12")

    def test_a_listed_model_without_a_price_row_stays_in_the_catalogue(self):
        record = self.records()["doubao-seed-unpriced-261215"]
        self.assertEqual(record["offers"], [])
        self.assertEqual(record["source"]["url"], VOLCENGINE_LIST_URL)

    def test_querying_the_price_display_name_reaches_only_that_variant(self):
        adapter = self.adapter()
        normal = adapter.query("DeepSeek-V4.1-Flash")
        self.assertEqual(
            {record["model_id"] for record in normal},
            {"deepseek-v4-1-flash-1214-261214", "deepseek-v4-1-flash-260910"},
        )
        economy = adapter.query("DeepSeek-V4.1-Flash经济版")
        self.assertEqual(
            {record["model_id"] for record in economy},
            {
                "deepseek-v4-1-flash-1214-economy-261214",
                "deepseek-v4-1-flash-economy-261017",
            },
        )
        self.assertEqual(
            {record["model_id"] for record in adapter.search("DeepSeek-V4.1-Flash")},
            {"deepseek-v4-1-flash-1214-261214", "deepseek-v4-1-flash-260910"},
        )

    def test_a_missing_or_empty_model_list_is_a_source_error(self):
        missing = VolcengineAdapter(
            MappingClient({VOLCENGINE_DOC_API: json.dumps(volc_payload(VOLC_REAL_PRICING))})
        )
        with self.assertRaises(SourceError):
            missing.catalog_records()
        empty = self.adapter(model_list="# 模型列表\n\n暂无表格。\n")
        with self.assertRaises(SourceError):
            empty.catalog_records()


class CacheTests(unittest.TestCase):
    def test_cache_is_provider_scoped_and_expires_after_three_hours(self):
        current = [datetime(2026, 9, 9, 0, 0, tzinfo=timezone.utc)]
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheStore(Path(directory), clock=lambda: current[0])
            source = CountingSource()
            adapter = CachedPriceSource(source, cache)

            self.assertEqual(adapter.list_models(), ["model-a"])
            self.assertEqual(adapter.cache_status, "miss")
            self.assertEqual(adapter.list_models(), ["model-a"])
            self.assertEqual(adapter.cache_status, "memory_hit")
            self.assertEqual(source.calls, 1)

            other_source = CountingSource()
            other_source.provider_id = "other"
            other = CachedPriceSource(other_source, cache)
            self.assertEqual(other.list_models(), ["model-a"])
            self.assertEqual(other.cache_status, "miss")
            self.assertEqual(other_source.calls, 1)

            current[0] += timedelta(hours=3, seconds=1)
            self.assertEqual(adapter.list_models(), ["model-a"])
            self.assertEqual(adapter.cache_status, "miss")
            self.assertEqual(source.calls, 2)

    def test_refresh_bypasses_a_fresh_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheStore(Path(directory))
            source = CountingSource()
            CachedPriceSource(source, cache).query("model-a")
            refreshed = CachedPriceSource(source, cache, refresh=True)
            refreshed.query("model-a")
            self.assertEqual(refreshed.cache_status, "refreshed")
            self.assertEqual(source.calls, 2)

    def test_refresh_reuses_the_same_operation_inside_one_process(self):
        with tempfile.TemporaryDirectory() as directory:
            source = CountingSource()
            adapter = CachedPriceSource(
                source, CacheStore(Path(directory)), refresh=True
            )
            self.assertEqual(adapter.query("model-a")[0]["model_id"], "model-a")
            self.assertEqual(adapter.query("model-a")[0]["model_id"], "model-a")
            self.assertEqual(adapter.cache_status, "memory_hit")
            self.assertEqual(source.calls, 1)

    def test_expired_cache_does_not_hide_a_refresh_failure(self):
        current = [datetime(2026, 9, 9, 0, 0, tzinfo=timezone.utc)]
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheStore(Path(directory), clock=lambda: current[0])
            CachedPriceSource(CountingSource(), cache).query("model-a")
            current[0] += timedelta(hours=3, seconds=1)
            adapter = CachedPriceSource(FailingSource(), cache)
            with self.assertRaises(SourceError):
                adapter.query("model-a")
            self.assertEqual(adapter.cache_status, "refresh_failed")


class SkillUpdateTests(unittest.TestCase):
    def test_git_inherits_system_proxies_and_browser_identity_without_persisting_settings(self):
        from model_price.core import DEFAULT_USER_AGENT

        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "model_price.updating.getproxies",
            return_value={"https": "http://127.0.0.1:6152", "no": "localhost"},
        ):
            environment = git_network_environment()
            self.assertEqual(environment["GIT_HTTP_USER_AGENT"], DEFAULT_USER_AGENT)
            self.assertEqual(environment["https_proxy"], "http://127.0.0.1:6152")
            self.assertEqual(environment["no_proxy"], "localhost")
            values = {
                environment[f"GIT_CONFIG_VALUE_{index}"]
                for index in range(int(environment["GIT_CONFIG_COUNT"]))
            }
            self.assertIn('sec-ch-ua-platform: "macOS"', values)
            self.assertIn("accept-language: en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7", values)
            self.assertEqual(dict(os.environ), {})

    def test_git_preserves_explicit_proxy_preferences_and_existing_process_config(self):
        existing = {
            "HTTPS_PROXY": "http://explicit.test:8000",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.lowSpeedTime",
            "GIT_CONFIG_VALUE_0": "15",
        }
        with mock.patch.dict(os.environ, existing, clear=True), mock.patch(
            "model_price.updating.getproxies",
            return_value={"https": "http://system.test:8000"},
        ):
            environment = git_network_environment()
        self.assertNotIn("https_proxy", environment)
        self.assertEqual(environment["HTTPS_PROXY"], existing["HTTPS_PROXY"])
        self.assertEqual(environment["GIT_CONFIG_KEY_0"], "http.lowSpeedTime")
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], "15")
        self.assertGreater(int(environment["GIT_CONFIG_COUNT"]), 1)

    def test_remote_skill_change_is_fetched_then_fast_forwarded(self):
        runner = FakeGitRunner(git_update_responses())

        result = GitSkillUpdater(SKILL_ROOT, runner=runner).update()

        self.assertEqual(result["status"], "updated")
        self.assertLess(
            runner.commands.index(("fetch", "--quiet")),
            runner.commands.index(("merge", "--ff-only", "origin/main")),
        )

    def test_local_changes_prevent_automatic_update(self):
        runner = FakeGitRunner(git_update_responses(" M local.txt\n"))

        result = GitSkillUpdater(SKILL_ROOT, runner=runner).update()

        self.assertEqual(result["status"], "update_skipped")
        self.assertNotIn(("merge", "--ff-only", "origin/main"), runner.commands)

    def test_fetch_failure_is_reported_without_attempting_a_merge(self):
        responses = git_update_responses()
        responses[("fetch", "--quiet")] = (1, "", "network unavailable")
        runner = FakeGitRunner(responses)

        delays = []
        result = GitSkillUpdater(
            SKILL_ROOT, runner=runner, sleeper=delays.append, uniform=lambda low, high: high
        ).update()

        self.assertEqual(delays, [2.0, 4.0])
        self.assertEqual(runner.commands.count(("fetch", "--quiet")), 3)
        self.assertEqual(result["status"], "check_failed")
        self.assertIn("network unavailable", result["reason"])
        self.assertNotIn(("merge", "--ff-only", "origin/main"), runner.commands)

    def test_transient_fetch_recovers_before_a_single_fast_forward(self):
        runner = FakeGitRunner(git_update_responses())

        def flaky(command, **options):
            result = runner(command, **options)
            if command[1] == "fetch" and runner.commands.count(("fetch", "--quiet")) < 3:
                result.returncode = 1
                result.stderr = "The requested URL returned error: 503"
            return result

        delays = []
        result = GitSkillUpdater(
            SKILL_ROOT, runner=flaky, sleeper=delays.append, uniform=lambda low, high: high
        ).update()
        self.assertEqual(result["status"], "updated")
        self.assertEqual(delays, [2.0, 4.0])
        self.assertEqual(runner.commands.count(("merge", "--ff-only", "origin/main")), 1)

    def test_a_permanent_fetch_failure_is_not_retried(self):
        responses = git_update_responses()
        responses[("fetch", "--quiet")] = (1, "", "authentication failed")
        runner = FakeGitRunner(responses)
        delays = []
        result = GitSkillUpdater(SKILL_ROOT, runner=runner, sleeper=delays.append).update()
        self.assertEqual(result["status"], "check_failed")
        self.assertEqual(runner.commands.count(("fetch", "--quiet")), 1)
        self.assertEqual(delays, [])


class OverseasRoutingTests(unittest.TestCase):
    def test_domestic_query_does_not_select_overseas_sources(self):
        adapters = {
            provider: object()
            for provider in (*DOMESTIC_PROVIDER_IDS, *OVERSEAS_PROVIDER_IDS)
        }
        selected = select_compare_providers(adapters, "deepseek-v4-pro")
        self.assertEqual(len(selected), len(DOMESTIC_PROVIDER_IDS))
        self.assertNotIn(adapters["openai"], selected)

    def test_model_name_selects_only_its_relevant_overseas_provider(self):
        self.assertEqual(inferred_overseas_providers("gpt-5"), ("openai",))
        self.assertEqual(inferred_overseas_providers("claude-sonnet-5"), ("anthropic",))
        self.assertEqual(inferred_overseas_providers("gemini-2.5-pro"), ("google",))
        self.assertEqual(inferred_overseas_providers("grok-4"), ("xai",))

    def test_unavailable_overseas_source_is_reported_as_source_error(self):
        adapter = OpenAIAdapter(
            MappingClient({OPENAI_MARKDOWN_URL: SourceError("blocked")})
        )
        payload = query_adapters([adapter], "gpt-5")
        self.assertEqual(payload["source_checks"][0]["status"], "source_error")


class OverseasParserTests(unittest.TestCase):
    def test_openai_markdown_parser(self):
        markdown = """### Standard pricing data
| Model | Short context input | Short context cached input | Short context cache writes | Short context output | Long context input | Long context cached input | Long context cache writes | Long context output |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-test | $1.00 | $0.10 | - | $4.00 | $2.00 | $0.20 | - | $6.00 |
"""
        adapter = OpenAIAdapter(MappingClient({OPENAI_MARKDOWN_URL: markdown}))
        record = adapter.query("gpt-test")[0]
        self.assertEqual(record["currency"], "USD")
        self.assertEqual(len(record["offers"]), 2)
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "1.00")

    def test_anthropic_markdown_parser(self):
        markdown = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| --- | --- | --- | --- | --- | --- |
| Claude Test 1 | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.20 / MTok<sup>2</sup> | $10 / MTok |
"""
        adapter = AnthropicAdapter(MappingClient({ANTHROPIC_MARKDOWN_URL: markdown}))
        record = adapter.query("claude-test-1")[0]
        self.assertEqual(record["offers"][0]["prices"][-1]["amount"], "10")
        self.assertEqual(
            price_lookup(record["offers"][0], "cache_hit")["display"],
            "$0.20 / MTok",
        )

    def test_anthropic_lists_a_model_before_publishing_its_rates(self):
        markdown = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| --- | --- | --- | --- | --- | --- |
| Claude Preview | - | - | - | - | - |
"""
        adapter = AnthropicAdapter(MappingClient({ANTHROPIC_MARKDOWN_URL: markdown}))
        self.assertEqual(adapter.query("claude-preview")[0]["offers"], [])

    def test_gemini_markdown_parser_uses_paid_tier(self):
        adapter = GeminiAdapter(MappingClient({GEMINI_MARKDOWN_URL: GEMINI_MARKDOWN}))
        record = adapter.query("gemini-test")[0]
        self.assertEqual(record["offers"][0]["conditions"]["billing_tier"], "paid")
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "0.50")


class PromotionNoteTests(unittest.TestCase):
    """A promotion a vendor announces in prose is kept in the vendor's own words.

    Nothing here reduces a sentence to a field: "at least through November 21, 2026"
    is not an end date. The amount it explains is still read from the price table.
    """

    def test_a_sentence_naming_the_model_is_kept_verbatim(self):
        document = (
            "Priority processing was renamed Fast mode on July 30, 2026. "
            "GPT-5.6 Sol\u2019s promotional pricing is available at least through "
            "November 21, 2026."
        )
        self.assertEqual(
            promotion_notes(document, names={"gpt-5.6-sol"}),
            {
                "gpt-5.6-sol": [
                    "GPT-5.6 Sol\u2019s promotional pricing is available at least "
                    "through November 21, 2026."
                ]
            },
        )

    def test_a_promotion_sentence_keeps_its_soft_wrapped_date(self):
        document = (
            "    Priority processing was renamed Fast mode on July 30,\n"
            "    2026. GPT-5.6 Sol’s promotional pricing is available at least through\n"
            "    November 21, 2026.\n"
        )
        self.assertEqual(promotion_notes(document, names={"gpt-5.6-sol"}), {
            "gpt-5.6-sol": [
                "GPT-5.6 Sol’s promotional pricing is available at least through "
                "November 21, 2026."
            ]
        })

    def test_promotion_paragraphs_and_list_items_keep_their_own_scope(self):
        for document in (
            "Model-A is available\n\nModel-B has promotional pricing",
            "- Model-A is available\n- Model-B has promotional pricing",
            "<p>Model-A is available</p><p>Model-B has promotional pricing</p>",
        ):
            with self.subTest(document=document):
                self.assertEqual(promotion_notes(document, names={"Model-A", "Model-B"}), {
                    "Model-B": ["Model-B has promotional pricing"]
                })

    def test_table_rows_and_code_examples_cannot_extend_a_promotion_sentence(self):
        document = (
            "Model-A is available\n"
            "| Model | Notes |\n| --- | --- |\n| Model-B | promotional pricing |\n"
            "\n```text\nModel-A has promotional pricing\n```\n"
        )
        self.assertEqual(promotion_notes(document, names={"Model-A"}), {})

    def test_a_model_the_document_explains_nothing_about_gets_no_note(self):
        document = (
            "GPT-5.6 Sol\u2019s promotional pricing is available at least through "
            "November 21, 2026."
        )
        self.assertEqual(
            promotion_notes(
                document, names={"gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6"}
            ),
            {
                "gpt-5.6-sol": [
                    "GPT-5.6 Sol\u2019s promotional pricing is available at least "
                    "through November 21, 2026."
                ]
            },
        )

    def test_a_sentence_naming_a_longer_id_is_not_read_as_its_prefix(self):
        names = {"grok-4.20", "grok-4.20-0309-reasoning"}
        self.assertEqual(
            models_named_in("grok-4.20-0309-reasoning gets 20% off", names),
            {"grok-4.20-0309-reasoning"},
        )
        self.assertEqual(
            models_named_in("grok-4.20 gets 20% off", names), {"grok-4.20"}
        )

    def test_a_decimal_point_does_not_end_the_sentence_around_a_name(self):
        # Cutting at every dot would leave ``5.6`` and ``2.0`` in halves that name
        # nothing, and the note would go to no model at all.
        for model_id, document in (
            ("gpt-5.6-sol", "GPT-5.6 Sol\u2019s promotional pricing is still running."),
            ("seedance-2.0-mini", "Seedance 2.0 mini 现已开启限时优惠活动。"),
        ):
            self.assertEqual(
                len(promotion_notes(document, names={model_id}).get(model_id, [])),
                1,
                model_id,
            )

    def test_a_sentence_about_no_particular_price_is_not_a_note(self):
        for sentence in (
            "Inference discounts are available if you enable data sharing.",
            "Your invoice is in the billing console.",
            "Models not listed above have no batch discount.",
        ):
            self.assertEqual(
                promotion_notes(sentence, names={"gpt-5.6-sol"}), {}, sentence
            )

    def test_one_sentence_reaches_every_model_it_names(self):
        document = "Seedance 2.0 mini 与 Seedance 2.0 fast 开启限时优惠活动。"
        self.assertEqual(
            promotion_notes(
                document, names={"seedance-2.0-mini", "seedance-2.0-fast"}
            ),
            {
                "seedance-2.0-mini": [document],
                "seedance-2.0-fast": [document],
            },
        )

    def test_the_note_reaches_the_record_and_leaves_the_untouched_model_alone(self):
        markdown = """### Standard pricing data
| Model | Short context input | Short context cached input | Short context cache writes | Short context output | Long context input | Long context cached input | Long context cache writes | Long context output |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-5.6-sol | $4.00 | $0.40 | $5.00 | $20.00 | $8.00 | $0.80 | $10.00 | $30.00 |
| gpt-5.6-terra | $2.00 | $0.20 | $2.50 | $12.00 | $4.00 | $0.40 | $5.00 | $18.00 |

GPT-5.6 Sol\u2019s promotional pricing is available at least through November 21, 2026.
"""
        adapter = OpenAIAdapter(MappingClient({OPENAI_MARKDOWN_URL: markdown}))
        priced = adapter.query("gpt-5.6-sol")[0]
        self.assertEqual(
            priced["pricing_notes"],
            [
                "GPT-5.6 Sol\u2019s promotional pricing is available at least "
                "through November 21, 2026."
            ],
        )
        self.assertNotIn("pricing_notes", adapter.query("gpt-5.6-terra")[0])
        # The sentence explains the price; it does not replace it.
        self.assertEqual(
            price_lookup(priced["offers"][0], "input")["amount"], "4.00"
        )


class PromotionNoteScanTests(unittest.TestCase):
    """The note reaches the report, and on its own it is not a change."""

    NOTE = (
        "GPT-5.6 Sol\u2019s promotional pricing is available at least through "
        "November 21, 2026."
    )

    def record(self, amount, *, notes=None):
        return make_record(
            "fake",
            "假渠道",
            "gpt-5.6-sol",
            "GPT-5.6 Sol",
            "全球",
            [
                {
                    "name": "standard",
                    "conditions": {},
                    "prices": [
                        price_item("input", "输入", amount, "USD_per_million_tokens")
                    ],
                }
            ],
            "https://example.test/fake",
            "test",
            "2026-09-16T00:00:00+08:00",
            **({"pricing_notes": notes} if notes else {}),
        )

    def scan(self, before, after):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider(before)], store, captured_at="2026-09-15T10:00:00+08:00"
            )
            return scan_message(
                scan_providers(
                    [ScannedProvider(after)],
                    store,
                    captured_at="2026-09-16T10:00:00+08:00",
                )
            )

    def test_a_changed_model_carries_the_vendors_own_sentence(self):
        message = self.scan(
            [self.record("4.00", notes=[self.NOTE])],
            [self.record("6.00", notes=[self.NOTE])],
        )
        self.assertIn("价格说明：", message)
        self.assertIn("promotional pricing is available at least through", message)

    def test_the_note_is_not_itself_a_change(self):
        # The same catalogue with one model's note reworded is still the same
        # catalogue: a note explains a price, it does not move one.
        report = compare_snapshots(
            snapshot_of([self.record("4.00", notes=[self.NOTE])]),
            snapshot_of([self.record("4.00", notes=["A reworded sentence."])]),
        )
        self.assertEqual(report["status"], UNCHANGED)
        self.assertEqual(report["changes"]["total"], 0)

    def test_the_note_reaches_the_baseline(self):
        snapshot = snapshot_of([self.record("4.00", notes=[self.NOTE])])
        self.assertEqual(
            snapshot["models"]["gpt-5.6-sol"]["pricing_notes"], [self.NOTE]
        )
        self.assertNotIn(
            "pricing_notes", snapshot_of([self.record("4.00")])["models"]["gpt-5.6-sol"]
        )


class CatalogueRequestCountTests(unittest.TestCase):
    OPENAI = """### Standard pricing data
| Model | Short context input | Short context output |
| --- | --- | --- |
| gpt-a | $1.00 | $4.00 |
| gpt-b | $2.00 | $8.00 |
"""
    ANTHROPIC = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| --- | --- | --- | --- | --- | --- |
| Claude A | $1 / MTok | $1.25 / MTok | $2 / MTok | $0.10 / MTok | $5 / MTok |
| Claude B | $2 / MTok | $2.50 / MTok | $4 / MTok | $0.20 / MTok | $10 / MTok |
"""
    MINIMAX = """## 语言模型
| 模型 | 输入<br />元/百万 tokens | 输出<br />元/百万 tokens | 缓存读取<br />元/百万 tokens | 缓存写入<br />元/百万 tokens |
| --- | --- | --- | --- | --- |
| MiniMax-A | 1 | 2 | 0.1 | 0.2 |
| MiniMax-B | 3 | 4 | 0.3 | 0.4 |
## 语音
"""

    def test_document_catalogues_fetch_their_pricing_page_once(self):
        cases = (
            (OpenAIAdapter, OPENAI_MARKDOWN_URL, self.OPENAI),
            (AnthropicAdapter, ANTHROPIC_MARKDOWN_URL, self.ANTHROPIC),
            (MiniMaxAdapter, MINIMAX_URL, self.MINIMAX),
        )
        for adapter_type, url, document in cases:
            with self.subTest(provider=adapter_type.provider_id):
                client = MappingClient({url: document})
                records = adapter_type(client).catalog_records()
                self.assertEqual(len(records), 2)
                self.assertEqual(client.requests, [url])

    def test_every_registered_provider_owns_a_one_pass_catalogue_reader(self):
        for adapter_type in ALL_PROVIDERS:
            with self.subTest(provider=adapter_type.provider_id):
                self.assertIsNot(
                    adapter_type.catalog_records,
                    PriceSource.catalog_records,
                )

    def test_minimax_keeps_an_unpriced_language_model_row(self):
        document = self.MINIMAX.replace(
            "## 语音", "| MiniMax-Preview | - | - | - | - |\n## 语音"
        )
        adapter = MiniMaxAdapter(MappingClient({MINIMAX_URL: document}))
        self.assertEqual(adapter.query("minimax-preview")[0]["offers"], [])


class MiniMaxMixedTableTests(unittest.TestCase):
    """MiniMax's overview mixes HTML and Markdown tables in one document.

    Its video prices are rendered HTML while its language-model prices are
    Markdown pipe tables. A reader that returns only the format it finds first
    silently drops the language models, which is how MiniMax-M4 stayed invisible.
    The HTML export also writes its cell line breaks as a trailing backslash.
    """

    DOCUMENT = """# 定价概览

## 语言模型

| **模型** | **输入价格**  元/百万 tokens | **输出价格**  元/百万 tokens | **缓存读取**  元/百万 tokens |
| :- | :-: | :-: | :-: |
| **MiniMax-M4** | 5.00 | 20.00 | 0.30 |
| **MiniMax-M3.1-Flash** | 1.00 | 4.00 | 0.10 |

## 视频

<table>
  <thead>
    <tr>
      <th>模型</th>
      <th>输出分辨率</th>
      <th>输出视频\\
      每秒</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>**MiniMax-H3**\\
      画质优先，适合高品质视频创作</td>
      <td>2K</td>
      <td>¥0.80</td>
    </tr>
  </tbody>
</table>
"""

    def records(self):
        adapter = MiniMaxAdapter(MappingClient({MINIMAX_URL: self.DOCUMENT}))
        return {record["model_id"]: record for record in adapter.catalog_records()}

    def test_language_models_are_read_beside_rendered_video_tables(self):
        records = self.records()
        self.assertIn("minimax-m4", records)
        prices = {
            price["type"]: (price["amount"], price["unit"])
            for offer in records["minimax-m4"]["offers"]
            for price in offer["prices"]
        }
        self.assertEqual(
            prices,
            {
                "input": ("5.00", "CNY_per_million_tokens"),
                "output": ("20.00", "CNY_per_million_tokens"),
                "cache_hit": ("0.30", "CNY_per_million_tokens"),
            },
        )
        self.assertIn("minimax-m3.1-flash", records)

    def test_a_backslash_line_break_does_not_become_part_of_the_model_id(self):
        records = self.records()
        self.assertIn("minimax-h3", records)
        self.assertEqual(records["minimax-h3"]["display_name"], "MiniMax-H3")


XAI_MARKDOWN = """# Pricing

### Text API Pricing

| Model | Context | Input / 1M tokens | Cached input / 1M tokens | Output / 1M tokens |
| --- | --- | --- | --- | --- |
| grok-test (< 200k prompt tokens) | 500k | $2.00 | $0.50 | $6.00 |
| grok-test (≥ 200k prompt tokens) | 500k | $4.00 | $1.00 | $12.00 |
| future-family-1 | 256k | $1.25 | $0.20 | $2.50 |

### Imagine Pricing

| Model | Cost |
| --- | --- |
| grok-imagine-image | $0.02 / image |
| grok-imagine-video | $0.050 / sec |
"""


class XAIAdapterTests(unittest.TestCase):
    def adapter(self):
        return XAIAdapter(MappingClient({XAI_MARKDOWN_URL: XAI_MARKDOWN}))

    def test_official_markdown_source_is_used(self):
        self.assertEqual(XAIAdapter.source_url, XAI_MARKDOWN_URL)
        self.assertEqual(XAIAdapter.source_kind, "official_markdown")
        self.assertEqual(XAI_MARKDOWN_URL, f"{XAI_URL}.md")

    def test_token_table_is_read_without_a_model_allowlist(self):
        models = self.adapter().list_models()
        self.assertEqual(
            models,
            [
                "future-family-1",
                "grok-imagine-image",
                "grok-imagine-video",
                "grok-test",
            ],
        )

    def test_long_context_tier_is_kept_as_a_condition(self):
        record = self.adapter().query("grok-test")[0]
        tiers = [offer["conditions"]["context_tier"] for offer in record["offers"]]
        self.assertEqual(tiers, ["< 200k prompt tokens", "≥ 200k prompt tokens"])
        short, long = record["offers"]
        self.assertEqual(price_lookup(short, "input")["amount"], "2.00")
        self.assertEqual(price_lookup(long, "input")["amount"], "4.00")
        self.assertEqual(record["currency"], "USD")

    def test_non_token_tables_are_priced_in_the_unit_their_cells_name(self):
        image = self.adapter().query("grok-imagine-image")[0]["offers"][0]
        video = self.adapter().query("grok-imagine-video")[0]["offers"][0]
        image_price = price_lookup(image, "price")
        video_price = price_lookup(video, "price")
        self.assertEqual((image_price["amount"], image_price["unit"]),
                         ("0.02", "USD_per_image"))
        self.assertEqual((video_price["amount"], video_price["unit"]),
                         ("0.050", "USD_per_second"))


GEMINI_MARKDOWN = """### Free

For developers and small projects getting started.

## Gemini Test

*[`gemini-test`](https://ai.google.dev/gemini-api/docs/models/gemini-test)*

### Standard

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Free of charge | $0.50 |
| Output price (including thinking tokens) | Free of charge | $2.00 |
| Context caching price | Free of charge | $0.25 |

### Batch

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Not available | $0.25 |

## [Gemma Test](https://ai.google.dev/gemma/docs/core/model_card)

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Free of charge | Not available |

## Pricing for tools

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Google Search | 500 RPD free | $9.99 |

## Notes

- Nothing here is priced per token.
"""


class GeminiAdapterTests(unittest.TestCase):
    def adapter(self, markdown=GEMINI_MARKDOWN):
        return GeminiAdapter(MappingClient({GEMINI_MARKDOWN_URL: markdown}))

    def test_official_markdown_source_is_used(self):
        self.assertEqual(GeminiAdapter.source_url, GEMINI_URL)
        self.assertEqual(GeminiAdapter.source_kind, "official_markdown")
        self.assertEqual(GEMINI_MARKDOWN_URL, f"{GEMINI_URL}.md.txt")

    def test_a_model_the_paid_tier_prices_keeps_the_paid_rate(self):
        record = self.adapter().query("gemini-test")[0]
        self.assertEqual(record["currency"], "USD")
        self.assertEqual(record["model_id"], "gemini-test")
        self.assertEqual(record["region"], "全球")
        standard = next(o for o in record["offers"] if o["name"] == "standard")
        self.assertEqual(standard["conditions"]["billing_tier"], "paid")
        self.assertEqual(price_lookup(standard, "input")["amount"], "0.50")
        self.assertEqual(price_lookup(standard, "output")["amount"], "2.00")
        self.assertEqual(price_lookup(standard, "cache_hit")["amount"], "0.25")

    def test_a_model_only_the_free_tier_prices_is_published_as_free(self):
        record = self.adapter().query("gemma-test")[0]
        offer = record["offers"][0]
        self.assertEqual(offer["conditions"]["billing_tier"], "free")
        self.assertEqual(price_lookup(offer, "input")["amount"], "0")
        self.assertEqual(price_lookup(offer, "input")["display"], "Free of charge")
        self.assertEqual(offer["conditions"]["service_tier"], "standard")

    def test_a_rate_the_page_dates_keeps_the_day_and_the_rate_that_follows(self):
        markdown = """## Gemini Dated

*[`gemini-dated`](https://ai.google.dev/gemini-api/docs/models/gemini-dated)*

### Standard

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Free of charge | $0.75 through December 31, 2026. $1.50 starting January 1, 2027. |
| Context caching price | Free of charge | $0.075 through December 31, 2026. $0.15 starting January 1, 2027. $0.50 / 1,000,000 tokens per hour (storage price) through December 31, 2026. |
"""
        offer = self.adapter(markdown).query("gemini-dated")[0]["offers"][0]
        priced = price_lookup(offer, "input")
        self.assertEqual(priced["amount"], "0.75")
        self.assertEqual(priced["list_amount"], "1.50")
        self.assertEqual(priced["effective_until"], "2026-12-31")
        self.assertEqual(
            format_price(priced), "0.75 美元/百万 tokens 至 2026-12-31（原价 1.50）"
        )
        storage = price_lookup(offer, "cache_storage")
        self.assertEqual(storage["effective_until"], "2026-12-31")
        self.assertNotIn("list_amount", storage)
        self.assertEqual(
            format_price(storage), "0.50 美元/百万 tokens/小时 至 2026-12-31"
        )

    def test_marker_tables_keep_each_tab_as_its_service_tier(self):
        markdown = """## Gemini Marker

*[`gemini-marker`](/docs/models/gemini-marker)*

{% tabs %}
  {% tab title="Standard" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.75 through December 31, 2026.
  $1.50 starting January 1, 2027.

  ---

  * Output price (including thinking tokens)
  * Not available
  * $3.75
  {% /table %}
  {% /tab %}

  {% tab title="Batch" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.375
  {% /table %}
  {% /tab %}
{% /tabs %}
"""
        record = self.adapter(markdown).query("gemini-marker")[0]
        self.assertEqual(record["display_name"], "Gemini Marker")
        self.assertEqual(
            [offer["name"] for offer in record["offers"]], ["standard", "batch"]
        )
        standard = next(
            offer for offer in record["offers"] if offer["name"] == "standard"
        )
        self.assertEqual(price_lookup(standard, "input")["amount"], "0.75")
        self.assertEqual(price_lookup(standard, "input")["list_amount"], "1.50")
        self.assertEqual(price_lookup(standard, "output")["amount"], "3.75")

    def test_a_rate_the_page_does_not_date_carries_no_period(self):
        standard = next(
            offer
            for offer in self.adapter().query("gemini-test")[0]["offers"]
            if offer["name"] == "standard"
        )
        priced = price_lookup(standard, "input")
        self.assertNotIn("effective_until", priced)
        self.assertNotIn("list_amount", priced)
        self.assertEqual(format_price(priced), "0.50 美元/百万 tokens")

    def test_each_tier_becomes_its_own_offer(self):
        record = self.adapter().query("gemini-test")[0]
        self.assertEqual([offer["name"] for offer in record["offers"]], ["standard", "batch"])
        batch = next(o for o in record["offers"] if o["name"] == "batch")
        self.assertEqual(price_lookup(batch, "input")["amount"], "0.25")
        self.assertEqual(price_lookup(batch, "output"), None)

    def test_cache_storage_stays_a_separate_price(self):
        markdown = """## Gemini Cache Test

*[`gemini-cache-test`](https://ai.google.dev/gemini-api/docs/models/gemini-cache-test)*

### Standard

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Context caching price | Free of charge | $0.075 $0.50 / 1,000,000 tokens per hour (storage price) |
"""
        offer = self.adapter(markdown).query("gemini-cache-test")[0]["offers"][0]
        storage = price_lookup(offer, "cache_storage")
        self.assertEqual(storage["amount"], "0.50")
        self.assertEqual(storage["unit"], "USD_per_million_tokens_per_hour")

    def test_model_ids_come_from_the_link_line_the_page_publishes(self):
        markdown = """## Veo Test

*[`veo-test-generate`](https://example.test/a), [`veo-test-fast-generate`](https://example.test/b)*

|   | Free Tier | Paid Tier, per second in USD |
|---|---|---|
| Veo video price | Not available | $0.40 |
"""
        adapter = self.adapter(markdown)
        self.assertEqual(
            adapter.list_models(), ["veo-test-fast-generate", "veo-test-generate"]
        )
        records = adapter.search("veo-test")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["model_id"], "veo-test-generate")
        self.assertEqual(
            records[0]["model_aliases"],
            ["veo-test-generate", "veo-test-fast-generate"],
        )
        self.assertEqual(records[0]["offers"], [])

    def test_overview_sections_are_not_models(self):
        adapter = self.adapter()
        self.assertEqual(adapter.list_models(), ["gemini-test", "gemma-test"])
        self.assertEqual(adapter.query("pricing-for-tools"), [])
        self.assertEqual(adapter.query("notes"), [])

    def test_html_pricing_tables_and_plain_tier_labels_are_read(self):
        markdown = """## Gemini HTML {#gemini-html}

*[`gemini-html`](/docs/models/gemini-html)*

Standard

<table>
<thead>
<tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr>
</thead>
<tbody>
<tr><th>Input price</th><th>Free of charge</th><th>$0.75 through December 31, 2026.
$1.50 starting January 1, 2027.</th></tr>
<tr><td>Output price (including thinking tokens)</td><td>Free of charge</td><td>$3.75</td></tr>
</tbody>
</table>

Batch

<table>
<thead>
<tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr>
</thead>
<tbody>
<tr><td>Input price</td><td>Not available</td><td>$0.375</td></tr>
</tbody>
</table>

Contributor

> **Note:**
> Invite-only tier with 50% off.

<table>
<thead>
<tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD*</th></tr>
</thead>
<tbody>
<tr><td>Input price</td><td>Not available</td><td>$0.40</td></tr>
</tbody>
</table>
"""
        record = self.adapter(markdown).query("gemini-html")[0]
        self.assertEqual(record["display_name"], "Gemini HTML")
        self.assertEqual(
            [offer["name"] for offer in record["offers"]],
            ["standard", "batch", "contributor"],
        )
        standard = record["offers"][0]
        self.assertEqual(price_lookup(standard, "input")["amount"], "0.75")
        self.assertEqual(price_lookup(standard, "input")["list_amount"], "1.50")
        self.assertEqual(price_lookup(standard, "output")["amount"], "3.75")
        self.assertEqual(
            price_lookup(record["offers"][1], "input")["amount"], "0.375"
        )
        self.assertEqual(
            price_lookup(record["offers"][2], "input")["amount"], "0.40"
        )

    def test_tables_without_a_paid_tier_are_ignored(self):
        markdown = """## Gemini Billing {#gemini-billing}

*[`gemini-billing`](/docs/models/gemini-billing)*

<table>
<thead>
<tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, in USD</th></tr>
</thead>
<tbody>
<tr><th>Session time: audio</th><th>Free of charge</th><th>$0.09 per minute, billed per second</th></tr>
<tr><td>Thinking input (text)</td><td>Free of charge</td><td>$1.50 per 1M tokens</td></tr>
<tr><td>Thinking output (including thoughts and function calls)</td><td>Free of charge</td><td>$7.50 per 1M tokens</td></tr>
<tr><td>Context caching (thinking input)</td><td>Free of charge</td><td>$0.075 per 1M tokens (implicit caching only, 95% discount)</td></tr>
</tbody>
</table>

### How billing works

| Situation | What you pay |
|---|---|
| Connected | Audio rate per second |
| Ended | $0 |
"""
        record = self.adapter(markdown).query("gemini-billing")[0]
        self.assertEqual(record["model_id"], "gemini-billing")
        offer = record["offers"][0]
        self.assertEqual(price_lookup(offer, "input")["amount"], "1.50")
        self.assertEqual(
            price_lookup(offer, "input")["label"], "Thinking input (text)"
        )
        self.assertEqual(price_lookup(offer, "output")["amount"], "7.50")
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "0.075")
        # A session-time rate is billed per minute, not per token, and is not
        # misread as a token price.
        self.assertEqual(len(offer["prices"]), 3)


XIAOMI_HTML = """<div>更新时间<!-- --> <!-- -->2026 年 08 月 06 日</div>
<h2>模型国内定价</h2>
<table>
<tr><th>MiMo-V2.5 系列</th><th>输入（命中缓存）</th><th>输入（未命中缓存）</th><th>输出</th></tr>
<tr><td>mimo-v2.5-pro</td><td>¥0.025</td><td>¥3.00</td><td>¥6.00</td></tr>
<tr><td>mimo-v2.5</td><td>¥0.02</td><td>¥1.00</td><td>¥2.00</td></tr>
</table>
<table>
<tr><th>ASR 系列</th><th>输入音频时长</th></tr>
<tr><td>mimo-v2.5-asr</td><td>¥0.5 /小时</td></tr>
</table>
<h2>模型海外定价</h2>
<table>
<tr><th>MiMo-V2.5 系列</th><th>输入（命中缓存）</th><th>输入（未命中缓存）</th><th>输出</th></tr>
<tr><td>mimo-v2.5-pro</td><td>$0.0036</td><td>$0.435</td><td>$0.87</td></tr>
<tr><td>mimo-v2.5</td><td>$0.0028</td><td>$0.14</td><td>$0.28</td></tr>
</table>
<h2>联网服务插件定价</h2>
<table>
<tr><th>服务项</th><th>价格</th><th>说明</th></tr>
<tr><td>国内联网服务</td><td>¥16 /1000 次</td><td>包含网页搜索和网页解析</td></tr>
</table>
"""

XIAOMI_CURRENT_HTML = """<div>更新时间 2026 年 09 月 22 日</div>
<h2>模型国内定价</h2>
<table>
<tr><th>推理类型</th><th>模型名称</th><th>输入（命中缓存）</th><th>输入（未命中缓存）</th><th>输出</th></tr>
<tr><td>实时推理</td><td>mimo-v2.6-pro、mimo-v2.5-pro（即将下线）</td><td>¥0.025</td><td>¥3.00</td><td>¥6.00</td></tr>
<tr><td>实时推理</td><td>mimo-v2.6-flash、mimo-v2.5（即将下线）</td><td>¥0.02</td><td>¥1.00</td><td>¥2.00</td></tr>
<tr><td>实时推理</td><td>mimo-v2.6-pro-ultraspeed</td><td>¥0.25</td><td>¥30.00</td><td>¥60.00</td></tr>
<tr><td>批量推理</td><td>mimo-v2.6-pro</td><td>¥0.0125</td><td>¥1.50</td><td>¥3.00</td></tr>
<tr><td>批量推理</td><td>mimo-v2.6-flash</td><td>¥0.01</td><td>¥0.50</td><td>¥1.00</td></tr>
</table>
<table>
<tr><th>ASR 系列</th><th>输入音频时长</th></tr>
<tr><td>mimo-v2.5-asr</td><td>¥0.5 /小时</td></tr>
</table>
<h2>模型海外定价</h2>
<table>
<tr><th>推理类型</th><th>模型名称</th><th>输入（命中缓存）</th><th>输入（未命中缓存）</th><th>输出</th></tr>
<tr><td>实时推理</td><td>mimo-v2.6-pro</td><td>$0.0036</td><td>$0.435</td><td>$0.87</td></tr>
</table>
"""


class XiaomiAdapterTests(unittest.TestCase):
    def adapter(self):
        return XiaomiAdapter(MappingClient({XIAOMI_URL: XIAOMI_HTML}))

    def test_product_line_header_still_identifies_the_model_column(self):
        self.assertEqual(
            self.adapter().list_models(),
            ["mimo-v2.5", "mimo-v2.5-asr", "mimo-v2.5-pro"],
        )

    def test_cache_miss_maps_to_input_and_cache_hit_stays_separate(self):
        offer = self.adapter().query("mimo-v2.5")[0]["offers"][0]
        self.assertEqual(price_lookup(offer, "input")["amount"], "1.00")
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "0.02")
        self.assertEqual(price_lookup(offer, "output")["amount"], "2.00")

    def test_overseas_table_is_not_labelled_as_cny(self):
        adapter = self.adapter()
        record = adapter.query("mimo-v2.5-pro")[0]
        self.assertEqual(record["currency"], "CNY")
        self.assertEqual(price_lookup(record["offers"][0], "input")["amount"], "3.00")
        amounts = {
            item["amount"] for offer in record["offers"] for item in offer["prices"]
        }
        self.assertNotIn("0.435", amounts)

    def test_audio_duration_is_priced_per_hour_not_per_token(self):
        offer = self.adapter().query("mimo-v2.5-asr")[0]["offers"][0]
        price = price_lookup(offer, "input")
        self.assertEqual(price["amount"], "0.5")
        self.assertEqual(price["unit"], "CNY_per_hour")

    def test_plugin_pricing_section_is_ignored(self):
        self.assertEqual(self.adapter().query("国内联网服务"), [])

    def test_the_page_update_date_is_kept_on_every_record(self):
        self.assertEqual(
            self.adapter().query("mimo-v2.5")[0]["source_updated_at"],
            "2026-08-06",
        )

    def test_current_page_keeps_each_model_and_billing_mode_separate(self):
        adapter = XiaomiAdapter(MappingClient({XIAOMI_URL: XIAOMI_CURRENT_HTML}))
        self.assertEqual(
            adapter.list_models(),
            [
                "mimo-v2.5", "mimo-v2.5-asr", "mimo-v2.5-pro",
                "mimo-v2.6-flash", "mimo-v2.6-pro", "mimo-v2.6-pro-ultraspeed",
            ],
        )
        self.assertEqual(adapter.query("实时推理"), [])
        pro = adapter.query("mimo-v2.6-pro")[0]
        self.assertEqual([offer["name"] for offer in pro["offers"]],
                         ["模型国内定价", "batch"])
        self.assertEqual(price_lookup(pro["offers"][0], "input")["amount"], "3.00")
        self.assertEqual(price_lookup(pro["offers"][1], "input")["amount"], "1.50")
        legacy = adapter.query("mimo-v2.5-pro")[0]
        self.assertNotIn("model_note", legacy["offers"][0]["conditions"])
        self.assertNotIn("context_tier", legacy["offers"][0]["conditions"])
        self.assertNotIn("推理类型", legacy["offers"][0]["conditions"])
        self.assertEqual(legacy["source_updated_at"], "2026-09-22")
        self.assertEqual(legacy["currency"], "CNY")

    def test_current_page_does_not_relist_unchanged_legacy_prices(self):
        before_adapter = self.adapter()
        after_adapter = XiaomiAdapter(MappingClient({XIAOMI_URL: XIAOMI_CURRENT_HTML}))
        before = build_snapshot(before_adapter, before_adapter.catalog_records(), "2026-09-20T23:00:00+08:00")
        after = build_snapshot(after_adapter, after_adapter.catalog_records(), "2026-09-24T02:00:00+08:00")
        changes = compare_snapshots(before, after)["changes"]
        self.assertEqual(len(changes["models_added"]), 3)
        self.assertEqual(changes["models_removed"], [])
        self.assertEqual(changes["offers_added"], [])
        self.assertEqual(changes["offers_removed"], [])
        self.assertEqual(changes["price_changes"], [])


class PriceUnitTests(unittest.TestCase):
    def test_a_rate_per_thousand_tokens_is_restated_per_million(self):
        self.assertEqual(per_million_tokens("0.003", 1_000), "3")
        self.assertEqual(per_million_tokens("0.00005", 1_000), "0.05")

    def test_a_unit_that_does_not_price_tokens_is_rejected(self):
        self.assertIsNone(tokens_per_price_unit("元/页"))
        self.assertIsNone(tokens_per_price_unit("元/次"))

    def test_each_token_scale_is_read_as_its_own_multiple(self):
        self.assertEqual(tokens_per_price_unit("元/千tokens"), 1_000)
        self.assertEqual(tokens_per_price_unit("元/百万 tokens"), 1_000_000)


class FreePriceTests(unittest.TestCase):
    """A vendor charging nothing publishes a price of zero, not a gap in one."""

    def test_a_cell_stating_only_a_free_charge_is_that_rows_price(self):
        for cell in ("免费", "限时免费", "不收费", "Free of charge", "No charge"):
            self.assertTrue(is_free_statement(cell), cell)

    def test_a_free_allowance_beside_a_rate_is_not_that_rows_price(self):
        for cell in ("首张免费", "第 2 张起：0.02", "1 GB 内存储免费", "", "-"):
            self.assertFalse(is_free_statement(cell), cell)

    def test_a_zero_is_recognized_however_it_was_formatted(self):
        for value in ("0", "0.00", "0.0000"):
            self.assertTrue(is_free_amount(value), value)
        for value in (None, "", "0.02", "免费"):
            self.assertFalse(is_free_amount(value), value)

    def test_a_free_price_keeps_the_vendors_own_word(self):
        self.assertEqual(
            format_price(
                {"amount": "0", "unit": "CNY_per_million_tokens", "display": "限时免费"}
            ),
            "限时免费",
        )

    def test_a_free_price_without_a_word_of_its_own_reads_as_free(self):
        self.assertEqual(
            format_price({"amount": "0", "unit": "CNY_per_million_tokens"}),
            "免费",
        )


class DatedRateTests(unittest.TestCase):
    """A rate a vendor limits in time carries the day it stops applying.

    Reading the amount alone makes a limited-time rate look like the model's ordinary
    price, and drops an increase the vendor has already published.
    """

    def test_the_day_the_rate_stops_and_the_rate_that_follows_are_read(self):
        self.assertEqual(
            dated_rate_terms(
                "$0.75 through December 31, 2026. $1.50 starting January 1, 2027."
            ),
            {"effective_until": "2026-12-31", "list_amount": "1.50"},
        )

    def test_a_rate_with_no_announced_successor_still_carries_its_day(self):
        self.assertEqual(
            dated_rate_terms(
                "$0.50 / 1,000,000 tokens per hour (storage price) "
                "through December 31, 2026."
            ),
            {"effective_until": "2026-12-31"},
        )

    def test_a_parenthetical_beside_each_amount_does_not_hide_the_successor(self):
        self.assertEqual(
            dated_rate_terms(
                "$9.00 (audio) through December 31, 2026. $18.00 (audio) "
                "starting January 1, 2027. Equivalent to $0.00225 per 10s audio."
            ),
            {"effective_until": "2026-12-31", "list_amount": "18.00"},
        )

    def test_a_cell_that_names_no_day_states_no_period(self):
        for cell in ("$2.00", "Free of charge", "Not available", "", "$0.25"):
            self.assertEqual(dated_rate_terms(cell), {}, cell)

    def test_a_rate_that_starts_later_is_not_read_as_the_one_that_ends(self):
        # "starting" alone dates the rate coming, not the rate being billed, so it
        # is not a period this amount is limited to.
        self.assertEqual(
            dated_rate_terms("$2.00 starting January 1, 2027"), {}
        )


class DiscountedPriceTests(unittest.TestCase):
    """A rate a vendor discounts publishes two numbers, and both are shown.

    The multiplier is the vendor's, and it counts tenths of the rate it reduces:
    Aliyun's market writes 限时5折 beside ``¥ 12 ¥ 6``, so 0.5 is 5 折. Reading the
    multiplier as a 折 count would print half a rate as one twentieth of it.
    """

    def price(self, **extra):
        return {
            "type": "input",
            "label": "输入（Batch Chat)",
            "amount": "6",
            "unit": "CNY_per_million_tokens",
            **extra,
        }

    def test_a_multiplier_is_read_as_the_folds_it_names(self):
        self.assertEqual(discount_folds("0.5"), "5")
        self.assertEqual(discount_folds("0.7"), "7")
        self.assertEqual(discount_folds("0.85"), "8.5")

    def test_a_multiplier_that_reduces_nothing_names_no_folds(self):
        for value in (None, "1", "1.0", "0", "", "abc", "-0.5", "1.2"):
            self.assertIsNone(discount_folds(value), value)

    def test_the_rate_that_stands_is_shown_beside_the_one_that_is_billed(self):
        self.assertEqual(
            format_price(self.price(list_amount="12", discount="0.5")),
            "6 元/百万 tokens（原价 12，5 折）",
        )

    def test_a_list_price_without_a_multiplier_is_still_shown(self):
        self.assertEqual(
            format_price(self.price(list_amount="2")), "6 元/百万 tokens（原价 2）"
        )

    def test_a_rate_that_reduces_nothing_reads_as_one_number(self):
        for extra in ({}, {"discount": "1"}, {"discount": "abc"}, {"discount": "0"}):
            self.assertEqual(format_price(self.price(**extra)), "6 元/百万 tokens")

    def test_a_multiplier_with_no_list_price_still_names_itself(self):
        # No adapter publishes this, but a 折 is a fact about the rate whether or
        # not the page also printed the rate it reduces.
        self.assertEqual(
            format_price(self.price(discount="0.5")), "6 元/百万 tokens（5 折）"
        )

    def test_the_terms_are_written_once_however_a_price_is_shown(self):
        # The comparison and the scan read the same price through one renderer, so
        # neither can lose the terms the other shows.
        price = self.price(list_amount="12", discount="0.5")
        rendered = price_text(price)
        self.assertTrue(rendered.startswith("输入（Batch Chat)："))
        self.assertIn(format_price(price), rendered)
        self.assertEqual(rendered.count("5 折"), 1)
        self.assertNotIn("折扣", rendered)

    def test_the_terms_name_only_what_the_price_actually_carries(self):
        self.assertEqual(price_terms_text({"amount": "6"}), "")
        self.assertEqual(
            price_terms_text({"amount": "6", "list_amount": "12"}), "原价 12"
        )
        self.assertEqual(price_terms_text({"amount": "6", "discount": "0.5"}), "5 折")

    def test_a_condition_this_tool_states_is_named_in_chinese(self):
        self.assertEqual(
            conditions_text(
                {
                    "billing_mode": "pay_as_you_go",
                    "source_section": "模型价格 / 文本生成",
                    "time_band": "高峰时段",
                    "channel": "在线推理",
                    "promotion_window": "2026年9月24日 00:00 – 2026年10月7日 23:59",
                    "context_tier": "输入Token数：[0,32k]",
                }
            ),
            "time_band=高峰时段；计费通道=在线推理；"
            "活动窗口=2026年9月24日 00:00 – 2026年10月7日 23:59；"
            "context_tier=输入Token数：[0,32k]",
        )


# Baidu prices one billing item per serving channel, keeps the peak/off-peak
# window inside the item's own text, and writes the fourth row below without its
# opening <tr> — the fixture reproduces all three.
BAIDU_HTML = """<h2>模型价格</h2>

<h3>文本生成</h3>

<table>
<tr><th>模型名称</th><th>版本名称</th><th>服务内容</th><th>子项</th><th>在线推理</th><th>批量推理 （原价）</th><th>批量推理 （2月活动价）</th><th>单位</th></tr>
<tr>
<td rowspan="4">Flash-Test（空闲时段为限时活动，8月25日0点起生效）</td>
<td rowspan="4">Flash-Test-0731<br>Flash-Test-0731-Air</td>
<td rowspan="4">推理服务</td>
<td>输入（高峰时段：8:00-22:00）</td>
<td>0.003</td><td>0.0015</td><td>0.001</td><td>元/千tokens</td>
</tr>
<tr>
<td>命中缓存（高峰时段：8:00-22:00，9月9日起生效）</td>
<td>0.0001</td><td>-</td><td>-</td><td>元/千tokens</td>
</tr>
<td>输出（空闲时段：22:00-次日8:00）</td>
<td>0.0045</td><td>-</td><td>-</td><td>元/千tokens</td>
</tr>
<tr>
<td>输入（空闲时段：22:00-次日8:00）</td>
<td>0.0015</td><td>-</td><td>-</td><td>元/千tokens</td>
</tr>
</table>

<h3>按TPM付费</h3>

<table>
<tr><th>模型名称</th><th>版本名称</th><th>子项</th><th>单位规格</th><th>预付费价格（单位：元/个/月）</th></tr>
<tr><td>Flash-Test</td><td>Flash-Test-0731</td><td>输入</td><td>10</td><td>100</td></tr>
</table>

<h3>OCR</h3>

<table>
<tr><th>模型名称</th><th>版本名称</th><th>服务内容</th><th>子项</th><th>在线推理</th><th>单位</th></tr>
<tr><td>OCR-Test</td><td>OCR-Test-0.9B</td><td>推理服务</td><td>输入</td><td>0.09</td><td>元/页</td></tr>
</table>
"""


BAIDU_PAGE = (
    '<div class="post__date">更新时间<!-- -->：<!-- -->2026-09-16</div>'
    '<link rel="preload" as="fetch" '
    'href="/doc/qianfan/s/page-data/wsv6ya/page-data.json"/>'
)


# The page announces an activity in a banner above the tables and prices it in the
# cells of the rows it covers — the standing rate and the promoted one, each under
# its own label. The last two columns name activities the banner does not carry.
BAIDU_PROMOTED_HTML = """<div>
  <div>国庆限时活动</div>
  <div>热门模型国庆限时优惠</div>
  <div><div><span>活动时间：</span><span>2026年9月24日 00:00 – 2026年10月7日 23:59</span></div></div>
</div>

<h2>模型价格</h2>

<h3>文本生成</h3>

<table>
<tr><th>模型名称</th><th>版本名称</th><th>服务内容</th><th>子项</th><th>在线推理</th><th>批量推理 （原价）</th><th>批量推理 （国庆活动价）</th><th>批量推理 （2月活动价）</th><th>单位</th></tr>
<tr>
<td rowspan="3">DeepSeek-V4.1-Flash</td>
<td rowspan="3">DeepSeek-V4.1-Flash</td>
<td rowspan="3">推理服务</td>
<td>输入（高峰时段：8:00-22:00）</td>
<td>原价：0.002</br>国庆限定价：0.0012</td>
<td>原价：0.0015</td>
<td>0.0009</td>
<td>0.0006</td>
<td>元/千tokens</td>
</tr>
<tr>
<td>命中缓存（高峰时段：8:00-22:00）</td>
<td>原价：0.00004</br>国庆限定价：0.000024</td>
<td>-</td><td>-</td><td>-</td>
<td>元/千tokens</td>
</tr>
<tr>
<td>输出（高峰时段：8:00-22:00）</td>
<td>原价：0.008</br>国庆限定价：0.0048</td>
<td>-</td><td>-</td><td>-</td>
<td>元/千tokens</td>
</tr>
</table>
"""


class BaiduAdapterTests(unittest.TestCase):
    def adapter(self, body=BAIDU_HTML, page=BAIDU_PAGE):
        payload = json.dumps({"result": {"data": {"markdownRemark": {"html": body}}}})
        return BaiduAdapter(
            MappingClient({BAIDU_PAGE_URL: page, price_data_url(BAIDU_PAGE): payload})
        )

    def record(self):
        return self.adapter().query("flash-test-0731")[0]

    def test_the_article_body_is_read_from_the_pages_own_data_file(self):
        self.assertEqual(BaiduAdapter.source_kind, "official_json")
        self.assertEqual(
            self.adapter().list_models(), ["flash-test-0731", "ocr-test-0.9b"]
        )

    def test_the_page_update_date_is_kept_on_every_record(self):
        self.assertEqual(self.record()["source_updated_at"], "2026-09-16")

    def test_a_price_per_thousand_tokens_is_restated_per_million(self):
        peak = self.record()["offers"][0]
        item = price_lookup(peak, "input")
        self.assertEqual(item["amount"], "3")
        self.assertEqual(item["unit"], "CNY_per_million_tokens")
        # The figure Baidu published stays beside it, so the report can be
        # checked against the page without converting anything by hand.
        self.assertEqual(item["display"], "0.003 元/千tokens")

    def test_the_item_names_the_charge_and_the_column_names_the_channel(self):
        batch = next(
            offer for offer in self.record()["offers"] if offer["name"] == "批量推理"
        )
        self.assertEqual(price_lookup(batch, "input")["amount"], "1.5")

    def test_a_promotional_column_the_banner_lacks_is_not_read(self):
        # The page keeps the columns of an activity it has stopped running, and
        # nothing dates them. Only the banner says which activity is current.
        batch = next(
            offer for offer in self.record()["offers"] if offer["name"] == "批量推理"
        )
        self.assertEqual([item["amount"] for item in batch["prices"]], ["1.5"])

    def test_the_two_bands_stay_apart_and_carry_the_vendors_window(self):
        record = self.record()
        self.assertEqual(
            {offer["conditions"]["time_band"] for offer in record["offers"]},
            {"高峰时段", "空闲时段"},
        )
        self.assertEqual(
            record["time_bands"]["window"],
            "高峰时段 8:00-22:00；空闲时段 22:00-次日8:00",
        )
        self.assertEqual(
            record["time_bands"]["statements"],
            ["输入（高峰时段：8:00-22:00）", "输出（空闲时段：22:00-次日8:00）"],
        )

    def test_a_price_settling_on_a_later_day_keeps_its_own_offer(self):
        deferred = [
            offer
            for offer in self.record()["offers"]
            if offer["conditions"].get("effective_from") == "9月9日起生效"
        ]
        self.assertEqual(len(deferred), 1)
        self.assertEqual(price_lookup(deferred[0], "cache_hit")["amount"], "0.1")

    def test_the_settlement_named_in_the_model_cell_stays_its_own_offer(self):
        self.assertEqual(
            {offer["conditions"]["model_note"] for offer in self.record()["offers"]},
            {"空闲时段为限时活动，8月25日0点起生效"},
        )

    def test_a_prepaid_rate_is_not_read_as_a_token_price(self):
        amounts = {
            item["amount"]
            for offer in self.record()["offers"]
            for item in offer["prices"]
        }
        self.assertNotIn("100", amounts)

    def test_a_table_billed_per_page_is_read_in_pages(self):
        offer = self.adapter().query("ocr-test-0.9b")[0]["offers"][0]
        price = price_lookup(offer, "input")
        self.assertEqual(price["amount"], "0.09")
        self.assertEqual(price["unit"], "CNY_per_page")

    def test_a_listed_token_model_with_blank_rates_has_no_offer(self):
        preview = """<h3>预览</h3><table>
<tr><th>模型名称</th><th>版本名称</th><th>服务内容</th><th>子项</th><th>在线推理</th><th>单位</th></tr>
<tr><td>Future Preview</td><td>future-preview</td><td>推理服务</td><td>输入</td><td>-</td><td>元/千tokens</td></tr>
</table>"""
        self.assertEqual(self.adapter(body=BAIDU_HTML + preview).query("future-preview")[0]["offers"], [])

    def test_a_page_without_a_data_link_is_reported_as_a_broken_source(self):
        with self.assertRaises(SourceError):
            self.adapter(page="<html><body>no link here</body></html>").list_models()

    def test_an_article_without_a_pricing_table_is_reported_as_a_broken_source(self):
        with self.assertRaises(SourceError):
            self.adapter(body="<p>本页无价格表</p>").list_models()


class BaiduPromotionTests(unittest.TestCase):
    def setUp(self) -> None:
        # The fixture's dated promotion must be observed during its own window;
        # the expiry test overrides this clock with its explicit later date.
        clock = mock.patch(
            "model_price.providers.baidu.now_iso",
            return_value="2026-09-29T00:00:00+08:00",
        )
        clock.start()
        self.addCleanup(clock.stop)

    def adapter(self, body=BAIDU_PROMOTED_HTML):
        payload = json.dumps({"result": {"data": {"markdownRemark": {"html": body}}}})
        return BaiduAdapter(
            MappingClient({BAIDU_PAGE_URL: BAIDU_PAGE, price_data_url(BAIDU_PAGE): payload})
        )

    def offers(self, body=BAIDU_PROMOTED_HTML):
        return self.adapter(body).query("deepseek-v4.1-flash")[0]["offers"]

    def offer(self, name, *, channel=None):
        return next(
            offer
            for offer in self.offers()
            if offer["name"] == name
            and (channel is None or offer["conditions"].get("channel") == channel)
        )

    def test_the_banner_states_the_activity_and_the_window_it_runs_for(self):
        self.assertEqual(
            activity_card(BAIDU_PROMOTED_HTML),
            ("国庆限时活动", "2026年9月24日 00:00 – 2026年10月7日 23:59"),
        )

    def test_a_cell_that_labels_its_rates_keeps_the_two_apart(self):
        # The vendor writes the break in its closing form, and reading that form as
        # nothing runs the standing rate into the promoted one.
        parser = TextTableParser()
        parser.feed(
            "<table><tr><td>输入</td>"
            "<td>原价：0.002</br>国庆限定价：0.0012</td></tr></table>"
        )
        lines = cell_lines(parser.tables[0][0][1])
        self.assertEqual(lines, ["原价：0.002", "国庆限定价：0.0012"])
        self.assertEqual(
            labelled_amounts(lines),
            {"原价": "0.002", "国庆限定价": "0.0012"},
        )

    def test_a_promoted_rate_is_its_own_offer_and_keeps_the_rate_it_discounts(self):
        promoted = self.offer("国庆限时活动", channel="在线推理")
        self.assertEqual(price_lookup(promoted, "input")["amount"], "1.2")
        self.assertEqual(price_lookup(promoted, "input")["list_amount"], "2")
        self.assertEqual(
            promoted["conditions"]["promotion_window"],
            "2026年9月24日 00:00 – 2026年10月7日 23:59",
        )

    def test_the_standing_rate_stays_an_offer_of_its_own(self):
        standing = self.offer("在线推理")
        self.assertEqual(price_lookup(standing, "input")["amount"], "2")
        self.assertNotIn("list_amount", price_lookup(standing, "input"))

    def test_an_activity_price_sorts_by_the_channel_it_prices(self):
        # The activity takes the offer's name, so the channel it prices is the one
        # term left telling a real-time rate from a batch one.
        self.assertEqual(
            price_lookup(self.offer("国庆限时活动", channel="批量推理"), "input")["amount"],
            "0.9",
        )
        self.assertEqual(
            price_lookup(self.offer("批量推理"), "input")["amount"], "1.5"
        )

    def test_a_column_naming_an_older_activity_is_left_out(self):
        amounts = [
            item["amount"] for offer in self.offers() for item in offer["prices"]
        ]
        # The 2月活动价 column is still on the page and has long run out.
        self.assertNotIn("0.6", amounts)

    def test_an_activity_that_has_run_out_is_not_read(self):
        with mock.patch(
            "model_price.providers.baidu.now_iso",
            return_value="2026-10-08T00:00:00+08:00",
        ):
            offers = self.offers()
        self.assertEqual({offer["name"] for offer in offers}, {"在线推理", "批量推理"})
        self.assertEqual(price_lookup(offers[0], "input")["amount"], "2")

    def test_two_names_for_one_activity_are_the_same_activity(self):
        self.assertTrue(same_activity("国庆活动价", "国庆限时活动"))
        self.assertFalse(same_activity("2月活动价", "国庆限时活动"))
        self.assertFalse(same_activity("", "国庆限时活动"))

    def test_a_promotions_standing_rate_survives_into_the_baseline(self):
        # An added offer is reported out of the baseline rather than off the live
        # record, so a field the baseline drops is one the scan message cannot print.
        adapter = self.adapter()
        snapshot = build_snapshot(
            adapter, adapter.catalog_records(), "2026-09-29T00:00:00+08:00"
        )
        model = snapshot["models"]["deepseek-v4.1-flash"]
        promoted = next(
            offer for offer in model["offers"] if offer["name"] == "国庆限时活动"
        )
        self.assertEqual(
            [price["list_amount"] for price in promoted["prices"]], ["2", "0.04", "8"]
        )


ZHIPU_MARKDOWN = """# API 定价

## 旗舰模型

| 模型名称 | 上下文 | 输入单价（元/百万 Tokens） | 输出单价（元/百万 Tokens） | 缓存存储（元/百万 Tokens/小时） | 缓存命中（元/百万 Tokens） | 输入模态 |
| --- | --- | --- | --- | --- | --- | --- |
| GLM-Test | 1M | 8 | 28 | 限时免费 | 2 | 文本 |
| GLM-Test-Flash | 1M | 0.8 | 2.8 | 限时免费 | 0.23 | 图片、视频、文本 |

## 模型推理

### 文本模型

| 模型名称 | 上下文 | 输入单价（元/百万 Tokens） | 输出单价（元/百万 Tokens） | 缓存存储（元/百万 Tokens/小时） | 缓存命中（元/百万 Tokens） |
| --- | --- | --- | --- | --- | --- |
| GLM-Tiered | 输入长度 \\[0, 32K) | 6 | 24 | 限时免费 | 1.3 |
| GLM-Tiered | 输入长度 ≥32K | 8 | 28 | 限时免费 | 2 |
| GLM-Free | 128K | 免费 | 免费 | 限时免费 | 不支持 |

### 多模态生成

| 模型名称 | 简介 | 规格 | 单价 | Batch API 定价 |
| --- | --- | --- | --- | --- |
| GLM-Image-Test | 图像生成 | 多分辨率 | 0.1 元/次 | 不支持 |
"""


class ZhipuAdapterTests(unittest.TestCase):
    def adapter(self, markdown=ZHIPU_MARKDOWN):
        return ZhipuAdapter(MappingClient({ZHIPU_MARKDOWN_URL: markdown}))

    def test_official_markdown_source_is_used(self):
        self.assertEqual(ZhipuAdapter.source_url, ZHIPU_URL)
        self.assertEqual(ZhipuAdapter.source_kind, "official_markdown")
        self.assertEqual(ZHIPU_MARKDOWN_URL, f"{ZHIPU_URL}.md")

    def test_only_per_token_tables_are_read(self):
        self.assertEqual(
            self.adapter().list_models(),
            ["glm-free", "glm-image-test", "glm-test", "glm-test-flash", "glm-tiered"],
        )
        offer = self.adapter().query("glm-image-test")[0]["offers"][0]
        price = price_lookup(offer, "price")
        self.assertEqual(price["amount"], "0.1")
        self.assertEqual(price["unit"], "CNY_per_request")

    def test_each_column_maps_onto_its_schema_type(self):
        offer = self.adapter().query("glm-test")[0]["offers"][0]
        self.assertEqual(offer["name"], "pay_as_you_go")
        self.assertEqual(price_lookup(offer, "input")["amount"], "8")
        self.assertEqual(price_lookup(offer, "output")["amount"], "28")
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "2")
        self.assertEqual(offer["conditions"]["context_tier"], "1M")
        self.assertEqual(offer["conditions"]["输入模态"], "文本")
        self.assertEqual(offer["conditions"]["source_section"], "旗舰模型")

    def test_a_promotional_free_storage_cell_is_priced_at_nothing(self):
        offer = self.adapter().query("glm-test")[0]["offers"][0]
        storage = price_lookup(offer, "cache_storage")
        self.assertEqual(storage["amount"], "0")
        self.assertEqual(storage["display"], "限时免费")

    def test_a_free_model_is_priced_at_nothing(self):
        offer = self.adapter().query("glm-free")[0]["offers"][0]
        self.assertEqual(price_lookup(offer, "input")["amount"], "0")
        self.assertEqual(price_lookup(offer, "input")["display"], "免费")
        self.assertEqual(price_lookup(offer, "output")["amount"], "0")
        self.assertIsNone(price_lookup(offer, "cache_hit"))

    def test_context_tiers_stay_separate_offers(self):
        record = self.adapter().query("glm-tiered")[0]
        self.assertEqual(
            [offer["conditions"]["context_tier"] for offer in record["offers"]],
            ["输入长度 [0, 32K)", "输入长度 ≥32K"],
        )
        self.assertEqual(price_lookup(record["offers"][1], "input")["amount"], "8")


class TokenPriceHeaderTests(unittest.TestCase):
    def test_chinese_cache_hit_and_miss_are_distinct(self):
        self.assertEqual(price_kind("输入（命中缓存）"), "cache_hit")
        self.assertEqual(price_kind("输入（未命中缓存）"), "input")
        self.assertEqual(price_kind("输出"), "output")

    def test_non_token_units_are_rejected(self):
        self.assertIsNone(price_kind("输入音频时长"))
        self.assertIsNone(price_kind("价格"))
        self.assertIsNone(price_kind("说明"))

    def test_a_condition_column_naming_a_length_is_not_a_price(self):
        # Volcengine labels its condition column "条件 输入长度：千 token". Reading
        # it as an input price column used to drop the time band and the length
        # tier of every row in that table.
        self.assertIsNone(price_kind("条件<br><br>输入长度：千 token"))
        self.assertIsNone(price_kind("条件<br><br>Context length"))
        self.assertEqual(price_kind("输入(非音频)<br><br>元/百万token"), "input")

    def test_cache_storage_is_a_token_price_even_though_it_bills_an_hour(self):
        self.assertEqual(price_kind("缓存存储"), "cache_storage")
        self.assertEqual(
            price_kind("缓存存储（元/百万 Tokens/小时）"), "cache_storage"
        )
        self.assertEqual(
            price_kind("Cache storage, per 1M tokens / hour"), "cache_storage"
        )

    def test_english_headers_still_map(self):
        self.assertEqual(price_kind("Input / 1M tokens"), "input")
        self.assertEqual(price_kind("Cached input / 1M tokens"), "cache_hit")
        self.assertEqual(price_kind("Output / 1M tokens"), "output")
        self.assertIsNone(price_kind("Context"))


KIMI_INDEX = """# Kimi API 文档
- [对话模型价格](https://platform.kimi.com/docs/pricing/chat.md)
- [批量推理价格](https://platform.kimi.com/docs/pricing/batch.md)
- [速率限制](https://platform.kimi.com/docs/pricing/limits.md)
"""

KIMI_CHAT = """# 对话模型价格

["kimi-k3", "1M tokens", "¥2.00", "¥20.00", "¥100.00", "1,048,576 tokens"],
["kimi-k3-mini", "1M tokens", "¥0.50", "¥5.00", "¥25.00", "262,144 tokens"],
"""

KIMI_BATCH = """# 批量推理价格

["kimi-k3（Batch）", "1M tokens", "¥1.20", "¥12.00", "¥60.00", "1,048,576 tokens"],
"""

KIMI_CHAT_WITH_CACHE_WRITES = '''# 模型推理价格说明

<DocTable
  columns={[
{ title: "模型", width: "12%" },
{ title: "计费单位", width: "10%" },
{ title: "缓存写入（TTL 5min）", width: "13%" },
{ title: "缓存写入（TTL 1h）", width: "13%" },
{ title: "输入价格（缓存命中）", width: "13%" },
{ title: "输入价格（缓存未命中）", width: "13%" },
{ title: "输出价格", width: "10%" },
{ title: "上下文窗口", width: "16%" },
]}
  rows={[
["kimi-k3", "1M tokens", "¥20.00", "¥40.00", "¥2.00", "¥20.00", "¥100.00", "1,048,576 tokens"],
]}
/>
'''


class KimiAdapterTests(unittest.TestCase):
    def adapter(self, document=KIMI_CHAT, batch=KIMI_BATCH):
        # Only the two model-pricing documents are mapped: any other URL would
        # raise, so this also proves the tool and account documents are never
        # fetched.
        return KimiAdapter(
            MappingClient(
                {
                    KIMI_INDEX_URL: KIMI_INDEX,
                    "https://platform.kimi.com/docs/pricing/chat": document,
                    "https://platform.kimi.com/docs/pricing/batch": batch,
                }
            )
        )

    def test_chat_document_is_found_without_a_version_suffix(self):
        self.assertEqual(self.adapter().list_models(), ["kimi-k3", "kimi-k3-mini"])

    def test_a_new_row_without_rates_remains_in_the_catalogue(self):
        document = KIMI_CHAT + '["kimi-preview", "1M tokens", "-", "-", "-", "1M tokens"],\n'
        self.assertEqual(self.adapter(document).query("kimi-preview")[0]["offers"], [])

    def test_an_unpriced_row_does_not_hide_a_later_priced_row(self):
        document = '''# 对话模型价格
["kimi-preview", "1M tokens", "-", "-", "-", "1M tokens"],
["kimi-preview", "1M tokens", "¥1", "¥2", "¥3", "1M tokens"],
'''
        self.assertTrue(self.adapter(document).catalog_records()[0]["offers"])

    def test_row_layout_maps_cache_hit_input_and_output(self):
        offer = self.adapter().query("kimi-k3")[0]["offers"][0]
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "2.00")
        self.assertEqual(price_lookup(offer, "input")["amount"], "20.00")
        self.assertEqual(price_lookup(offer, "output")["amount"], "100.00")

    def test_doc_table_headers_keep_new_cache_write_columns_separate(self):
        offer = self.adapter(KIMI_CHAT_WITH_CACHE_WRITES).query("kimi-k3")[0][
            "offers"
        ][0]
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "2.00")
        self.assertEqual(price_lookup(offer, "input")["amount"], "20.00")
        self.assertEqual(price_lookup(offer, "output")["amount"], "100.00")
        cache_writes = [
            price for price in offer["prices"] if price["type"] == "cache_write"
        ]
        self.assertEqual(
            [(price["label"], price["amount"]) for price in cache_writes],
            [
                ("缓存写入（TTL 5min）", "20.00"),
                ("缓存写入（TTL 1h）", "40.00"),
            ],
        )


DEEPSEEK_HTML = """
<table>
<tr><th>模型</th><th>deepseek-flash(1)</th><th>deepseek-v4-pro(2)</th></tr>
<tr><td>模型版本</td><td>DeepSeek-V4.1-Flash</td><td>DeepSeek-V4-Pro-0813</td></tr>
<tr><td>价格(3)</td><td>百万tokens输入 （缓存命中）</td><td>空闲时段</td><td>0.02元</td><td>0.15元</td></tr>
<tr><td>高峰时段</td><td>0.04元</td><td>0.30元</td></tr>
<tr><td>百万tokens输入 （缓存未命中）</td><td>空闲时段</td><td>1元</td><td>4.5元</td></tr>
<tr><td>高峰时段</td><td>2元</td><td>9.0元</td></tr>
<tr><td>百万tokens输出</td><td>空闲时段</td><td>4元</td><td>13.5元</td></tr>
<tr><td>高峰时段</td><td>8元</td><td>27.0元</td></tr>
</table>
"""


# The update log, trimmed to two dated sections. Each heading carries the anchor's
# zero-width space, which is how the vendor publishes it and what the reader strips.
DEEPSEEK_UPDATES_HTML = """
<html><head>
<link rel="canonical" href="https://api-docs.deepseek.com/zh-cn/updates">
<meta name="description" content="时间: 2026-09-10">
</head><body>
<h2 id="时间-2026-09-10">时间: 2026-09-10<a href="#时间-2026-09-10">\u200b</a></h2>
<h3 id="deepseek-v41-flash-发布">DeepSeek-V4.1-Flash 发布<a href="#x">\u200b</a></h3>
<p>今天，我们正式发布 DeepSeek-V4.1-Flash 模型。</p>
<ul><li>GPQA Diamond: 90.9</li></ul>
<p>旧版本模型 V4 Flash 现已下线。</p>
<h2 id="时间-2026-08-13">时间: 2026-08-13<a href="#时间-2026-08-13">\u200b</a></h2>
<h3 id="deepseek-v4-pro-发布">DeepSeek-V4-Pro 发布<a href="#y">\u200b</a></h3>
<p>我们发布 DeepSeek-V4-Pro 模型。</p>
</body></html>
"""


class DeepSeekAdapterTests(unittest.TestCase):
    def adapter(self):
        return DeepSeekAdapter(MappingClient({DEEPSEEK_URL: DEEPSEEK_HTML}))

    def test_footnote_markers_do_not_break_the_catalog(self):
        self.assertEqual(
            self.adapter().list_models(), ["deepseek-flash", "deepseek-v4-pro"]
        )

    def test_prices_are_read_for_each_time_band(self):
        record = self.adapter().query("deepseek-flash")[0]
        self.assertEqual(record["model_id"], "deepseek-flash")
        self.assertEqual(len(record["offers"]), 2)
        off_peak = price_lookup(record["offers"][0], "input")
        self.assertEqual(off_peak["amount"], "1")
        self.assertEqual(
            price_lookup(record["offers"][0], "cache_hit")["amount"], "0.02"
        )
        self.assertEqual(
            price_lookup(record["offers"][1], "output")["amount"], "8"
        )

    def test_retired_name_still_resolves_through_search(self):
        records = self.adapter().search("deepseek-v4-flash")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["model_id"], "deepseek-flash")

    def test_update_log_is_read_as_dated_entries(self):
        entries = update_entries(DEEPSEEK_UPDATES_HTML)
        self.assertEqual(
            [entry.published_at for entry in entries],
            ["2026-09-10", "2026-08-13"],
        )
        self.assertEqual(entries[0].title, "DeepSeek-V4.1-Flash 发布")
        self.assertEqual(
            entries[0].summary, "今天，我们正式发布 DeepSeek-V4.1-Flash 模型。"
        )
        self.assertEqual(latest_published_at(entries), "2026-09-10")

    def test_the_permalink_anchor_leaves_no_trailing_space_behind(self):
        # The order matters: collapsing whitespace first leaves behind the space the
        # zero-width mark was separating from, and an entry's own date is matched
        # whole, so a trailing blank loses the entry.
        self.assertEqual(
            clean_zero_width_text("时间: 2026-09-10 \u200b"), "时间: 2026-09-10"
        )

    def test_update_log_refuses_another_document(self):
        # A route that does not exist answers 200 with the documentation home page,
        # so the log is trusted only when the page says which document it is.
        self.assertFalse(is_updates_page("<h1>Your First API Call</h1>"))
        client = MappingClient({DEEPSEEK_UPDATES_URL: "<h1>Your First API Call</h1>"})
        with self.assertRaises(SourceError):
            read_updates(client)

    def test_source_updated_at_comes_from_the_update_log(self):
        adapter = DeepSeekAdapter(
            MappingClient(
                {
                    DEEPSEEK_URL: DEEPSEEK_HTML,
                    DEEPSEEK_UPDATES_URL: DEEPSEEK_UPDATES_HTML,
                }
            )
        )
        self.assertEqual(
            adapter.query("deepseek-flash")[0]["source_updated_at"], "2026-09-10"
        )

    def test_prices_survive_when_the_update_log_cannot_be_read(self):
        record = self.adapter().query("deepseek-flash")[0]
        self.assertIsNone(record["source_updated_at"])

    def test_catalogue_fetches_the_pricing_document_once(self):
        client = MappingClient({DEEPSEEK_URL: DEEPSEEK_HTML})
        records = DeepSeekAdapter(client).catalog_records()
        self.assertEqual(len(records), 2)
        self.assertEqual(client.requests.count(DEEPSEEK_URL), 1)

    def test_an_empty_preview_column_does_not_erase_other_model_prices(self):
        html = """<table>
<tr><th>模型</th><th>deepseek-paid</th><th>deepseek-preview</th></tr>
<tr><td>百万tokens输入 （缓存未命中）</td><td>空闲时段</td><td>1元</td><td></td></tr>
<tr><td>百万tokens输出</td><td>空闲时段</td><td>4元</td><td></td></tr>
</table>"""
        adapter = DeepSeekAdapter(MappingClient({DEEPSEEK_URL: html}))
        self.assertEqual(adapter.query("deepseek-preview")[0]["offers"], [])
        paid = adapter.query("deepseek-paid")[0]["offers"][0]
        self.assertEqual(price_lookup(paid, "input")["amount"], "1")
        self.assertEqual(price_lookup(paid, "output")["amount"], "4")


class ModelNameCouplingTests(unittest.TestCase):
    def test_footnote_markers_are_not_part_of_model_identity(self):
        self.assertEqual(strip_footnote_markers("deepseek-flash(1)"), "deepseek-flash")
        self.assertEqual(
            strip_footnote_markers("deepseek-v4-pro（2）"), "deepseek-v4-pro"
        )
        self.assertEqual(normalize_model("deepseek-flash(1)"), "deepseek-flash")

    def test_an_unmatched_trailing_bracket_is_not_part_of_identity(self):
        self.assertEqual(normalize_model("DeepSeek-V4-Pro）"), "deepseek-v4-pro")
        self.assertEqual(normalize_model("Claude (100K)"), "claude-(100k)")

    def test_display_labels_are_single_line_and_drop_a_footnote_star(self):
        self.assertEqual(
            display_model_name("Kling-Video-v1\n（2026-09-15下线）"),
            "Kling-Video-v1 （2026-09-15下线）",
        )
        self.assertEqual(display_model_name("Gemini 3.8 Flash*"), "Gemini 3.8 Flash")
        self.assertEqual(normalize_model("Gemini 3.8 Flash*"), "gemini-3.8-flash*")

    def test_retired_alias_adds_matches_without_losing_family_expansion(self):
        self.assertTrue(model_matches("deepseek-v4-flash", "deepseek-flash"))
        self.assertTrue(
            model_matches("deepseek-v4-flash", "deepseek-v4-flash-0731")
        )
        self.assertFalse(model_matches("deepseek-v4-flash", "deepseek-v4-pro"))

    def test_anthropic_does_not_filter_rows_by_name_prefix(self):
        markdown = """## Model pricing
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| --- | --- | --- | --- | --- | --- |
| Anthropic Nova 1 | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.30 / MTok | $15 / MTok |
"""
        adapter = AnthropicAdapter(MappingClient({ANTHROPIC_MARKDOWN_URL: markdown}))
        self.assertEqual(adapter.list_models(), ["anthropic-nova-1"])
        record = adapter.query("anthropic-nova-1")[0]
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "3")

    def test_gemini_reads_any_google_family_without_a_name_allowlist(self):
        markdown = """## Gemma Test

*[`gemma-test`](https://example.test/gemma)*

### Standard

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Free of charge | $0.10 |
"""
        adapter = GeminiAdapter(MappingClient({GEMINI_MARKDOWN_URL: markdown}))
        self.assertEqual(adapter.list_models(), ["gemma-test"])
        record = adapter.query("gemma-test")[0]
        self.assertEqual(price_lookup(record["offers"][0], "input")["amount"], "0.10")

    def test_google_family_names_route_to_the_google_source(self):
        self.assertEqual(inferred_overseas_providers("gemma-4"), ("google",))
        self.assertEqual(inferred_overseas_providers("veo-3.1"), ("google",))

    def test_openai_accepts_any_pricing_tier_heading(self):
        markdown = """### Priority pricing data
| Model | Short context input | Short context cached input | Short context cache writes | Short context output | Long context input | Long context cached input | Long context cache writes | Long context output |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-test | $2.00 | $0.20 | - | $8.00 | $4.00 | $0.40 | - | $12.00 |
"""
        adapter = OpenAIAdapter(MappingClient({OPENAI_MARKDOWN_URL: markdown}))
        record = adapter.query("gpt-test")[0]
        self.assertEqual(record["offers"][0]["name"], "priority")


class MessageRenderingTests(unittest.TestCase):
    """A comparison message is read on a phone before it is ever parsed."""

    def test_matched_model_without_parseable_prices_is_explained(self):
        payload = {
            "query": "veo-3.1",
            "retrieved_at": "2026-09-11T00:00:00+08:00",
            "results": [
                {
                    "provider": {"id": "google", "name": "Google Gemini"},
                    "model_id": "veo-3.1",
                    "display_name": "Veo 3.1",
                    "region": "全球",
                    "offers": [],
                    "source": {
                        "url": "https://example.test/pricing",
                        "kind": "official_html",
                        "retrieved_at": "2026-09-11T00:00:00+08:00",
                    },
                }
            ],
            "source_checks": [],
        }
        self.assertIn("未给出本工具可解析的价格", comparison_message(payload))

    def test_the_message_opens_with_what_it_is_and_what_it_covers(self):
        message = comparison_message(comparison_payload())
        self.assertTrue(message.startswith("模型价格对比\n"))
        self.assertIn("时间：2026-09-15 00:00（UTC+8）。", message)
        self.assertIn("主题：deepseek-flash 在各渠道的价格与服务方式。", message)

    def test_the_message_states_the_conclusion_before_the_channels(self):
        message = comparison_message(comparison_payload())
        self.assertIn("【结论】", message)
        self.assertIn("1 个渠道、1 个渠道版本、1 种计费方案", message)
        self.assertLess(message.index("【结论】"), message.index("【渠道对比】"))
        self.assertLess(message.index("【渠道对比】"), message.index("【差异总结】"))

    def test_a_comparison_that_found_nothing_says_so_once(self):
        message = comparison_message(
            {
                "query": "no-such-model",
                "retrieved_at": "2026-09-15T00:00:00+08:00",
                "results": [],
            }
        )
        self.assertIn("未发现由官方来源确认提供的匹配模型或版本。", message)
        self.assertNotIn("【渠道对比】", message)

    def test_the_message_carries_no_markup_a_parser_could_reinterpret(self):
        """DingTalk reads its own Markdown, and reads this report wrong."""
        message = comparison_message(comparison_payload())
        self.assertNotIn("**", message)
        self.assertNotIn("](", message)
        self.assertNotIn("|---", message)
        self.assertFalse(
            any(line.startswith("#") for line in message.splitlines()), message
        )

    def test_a_source_line_points_back_at_a_page_the_entry_already_showed(self):
        """The channel's entry carries this page, and one message holds so much."""
        payload = comparison_payload()
        payload["source_checks"] = [
            {
                "provider": {"id": "tencent", "name": "腾讯云 TokenHub"},
                "status": "available",
                "source": {
                    "kind": "official_markdown",
                    "url": "https://example.test/pricing",
                    "retrieved_at": "2026-09-15T00:00:00+08:00",
                },
                "cache": {"status": "hit", "fetched_at": "2026-09-15T00:00:00+08:00"},
            }
        ]
        message = comparison_message(payload)
        self.assertIn("- 腾讯云 TokenHub：已找到（来源见上）", message)
        self.assertEqual(message.count("https://example.test/pricing"), 1)
        self.assertNotIn("缓存", message.split("【来源检查】")[1])

    def test_a_source_line_keeps_the_page_of_a_channel_shown_nowhere_else(self):
        """A channel that matched nothing never got an entry to carry its page."""
        payload = comparison_payload()
        payload["source_checks"] = [
            {
                "provider": {"id": "kimi", "name": "月之暗面 Kimi"},
                "status": "not_found",
                "source": {
                    "kind": "official_markdown",
                    "url": "https://example.test/kimi",
                    "retrieved_at": "2026-09-15T00:00:00+08:00",
                },
            }
        ]
        message = comparison_message(payload)
        self.assertIn(
            "- 月之暗面 Kimi：未找到匹配模型｜https://example.test/kimi", message
        )

    def test_the_comparison_leads_with_what_the_model_is_for(self):
        """A reader who does not know what the model does cannot price it."""
        message = comparison_message(comparison_payload())
        self.assertIn("【模型介绍】", message)
        self.assertIn("用途：面向代码与智能体的高吞吐模型。", message)
        self.assertIn("主打能力：文本生成、函数调用。", message)
        self.assertNotIn("生命周期：在用", message)
        self.assertLess(message.index("【模型介绍】"), message.index("【结论】"))
        self.assertLess(message.index("【模型介绍】"), message.index("【渠道对比】"))
        # The header states what the message is; the introduction opens the blocks.
        headings = [
            line for line in message.splitlines() if line.startswith("【")
        ]
        self.assertEqual(headings[0], "【模型介绍】")

    def test_an_exceptional_lifecycle_is_still_visible(self):
        payload = comparison_payload()
        payload["model_descriptions"][0]["lifecycle"] = "preview"
        self.assertIn("生命周期：预览/实验。", comparison_message(payload))

    def test_the_introduction_names_the_page_it_came_from(self):
        """A claim about what a model does is worth the page it was read from."""
        message = comparison_message(comparison_payload())
        introduction = message.split("【结论】")[0]
        self.assertIn(
            "来源：腾讯云模型广场："
            "https://example.test/models/deepseek/deepseek-flash",
            introduction,
        )
        self.assertNotIn("https://example.test/pricing", introduction)

    def test_an_over_long_summary_is_kept_whole_and_labelled(self):
        """The tool has no model to ask, so it states the overrun rather than cutting.

        Cutting would read as the vendor's own wording: a sentence that stops
        mid-clause carries no sign that it was the first part of one.
        """
        payload = comparison_payload()
        payload["model_descriptions"] = [
            description_of(
                "deepseek/deepseek-flash", "DeepSeek-V4.1-Flash", LONG_SUMMARY
            )
        ]
        message = comparison_message(payload)
        self.assertIn(f"用途（原文 {len(LONG_SUMMARY)} 字", message)
        self.assertIn(f"超过 {SUMMARY_MAX_CHARS} 字上限", message)
        self.assertIn("需先总结再发送", message)
        self.assertIn(LONG_SUMMARY, message)


class MessageBudgetTests(unittest.TestCase):
    """The message has to fit the channel it is sent through before it is sent."""

    def test_a_report_that_fits_is_sent_as_it_stands(self):
        message = comparison_message(comparison_payload())
        self.assertLessEqual(len(message), DEFAULT_MAX_CHARS)
        self.assertIn("【渠道对比】", message)
        self.assertNotIn("需总结压缩", message)

    def test_an_over_long_report_loses_nothing_and_says_it_must_be_summarized(self):
        """Nothing is dropped to fit, and that is the point.

        A report that comes in under the limit because a block was removed reports
        on less than the scan covered, and the reader cannot tell an omitted block
        from one that was never there.
        """
        message = comparison_message(crowded_comparison_payload())
        self.assertGreater(len(message), DEFAULT_MAX_CHARS)
        for position in range(9):
            self.assertIn(f"渠道{position + 1}", message)
        for amount in CROWDED_AMOUNTS:
            self.assertIn(amount, message)
        for heading in (
            "【模型介绍】",
            "【结论】",
            "【渠道对比】",
            "【差异总结】",
            "【峰谷时段】",
            "【来源检查】",
        ):
            self.assertIn(heading, message)
        self.assertIn(f"需总结压缩到 {DEFAULT_MAX_CHARS} 字内", message)

    def test_the_note_says_exactly_how_much_has_to_be_summarized_away(self):
        payload = crowded_comparison_payload()
        body = comparison_message(payload, max_chars=10_000)
        message = comparison_message(payload)
        reported = re.search(
            rf"本消息 (\d+) 字，超过 {DEFAULT_MAX_CHARS} 字上限 (\d+) 字", message
        )
        self.assertIsNotNone(reported, message.splitlines()[-1])
        chars, over = (int(value) for value in reported.groups())
        # The count is the report itself, and the overrun is what it has to shed:
        # the sender has to take away exactly that much and no more.
        self.assertEqual(chars, len(body))
        self.assertEqual(over, len(body) - DEFAULT_MAX_CHARS)

    def test_an_over_long_report_is_the_same_report_with_a_note_appended(self):
        """The note is the only difference; no line of the report changes."""
        payload = crowded_comparison_payload()
        at_default = comparison_message(payload)
        wider = comparison_message(payload, max_chars=10_000)
        self.assertTrue(at_default.startswith(wider), at_default[:200])
        self.assertEqual(
            at_default[len(wider) :].strip().splitlines()[0],
            next(
                line
                for line in at_default.splitlines()
                if line.startswith("本消息 ")
            ),
        )

    def test_the_budget_is_asked_for_per_invocation_not_built_in(self):
        payload = crowded_comparison_payload()
        self.assertEqual(
            comparison_message(payload, max_chars=10_000).count("本消息 "), 0
        )
        self.assertGreaterEqual(
            comparison_message(payload, max_chars=1).count("本消息 "), 1
        )

    def test_overage_is_what_a_message_has_to_shed(self):
        self.assertEqual(overage("abcd", 4), 0)
        self.assertEqual(overage("abcde", 4), 1)
        self.assertEqual(overage("", 4), 0)

    def test_the_budget_switch_reaches_every_subcommand_that_renders_a_message(self):
        parser = query_model_prices.build_parser()
        for argv in (
            ["compare", "deepseek-flash"],
            ["provider", "tencent", "deepseek-flash"],
            ["delta"],
        ):
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                self.assertEqual(args.max_chars, DEFAULT_MAX_CHARS)
        self.assertEqual(
            parser.parse_args(
                ["compare", "deepseek-flash", "--max-chars", "1200"]
            ).max_chars,
            1200,
        )

    def test_timeout_is_accepted_on_either_side_of_the_subcommand(self):
        parser = query_model_prices.build_parser()
        self.assertEqual(parser.parse_args(["--timeout", "45", "delta"]).timeout, 45)
        self.assertEqual(parser.parse_args(["delta", "--timeout", "45"]).timeout, 45)
        self.assertEqual(parser.parse_args(["delta"]).timeout, 30)

    def test_no_update_is_a_global_switch(self):
        parser = query_model_prices.build_parser()
        self.assertTrue(parser.parse_args(["--no-update", "delta"]).no_update)
        self.assertFalse(parser.parse_args(["delta"]).no_update)

    def test_delta_accepts_relative_and_exact_historical_baselines(self):
        parser = query_model_prices.build_parser()
        yesterday = parser.parse_args(["delta", "--since", "yesterday"]).since
        yesterday_first = parser.parse_args(
            ["delta", "--since", "yesterday-first", "--timezone", "Asia/Shanghai"]
        )
        exact = parser.parse_args(
            ["delta", "--since", "2026-09-20T12:00:00+08:00"]
        ).since
        self.assertEqual(yesterday.mode, "yesterday")
        self.assertEqual(yesterday_first.since.mode, "yesterday_first")
        self.assertEqual(yesterday_first.timezone.key, "Asia/Shanghai")
        self.assertEqual(exact.mode, "at_or_before")


def comparison_payload():
    """One priced channel, as the comparison renderer receives it."""
    return {
        "query": "deepseek-flash",
        "retrieved_at": "2026-09-15T00:00:00+08:00",
        "results": [
            {
                "provider": {"id": "tencent", "name": "腾讯云 TokenHub"},
                "model_id": "deepseek/deepseek-flash",
                "display_name": "DeepSeek-V4.1-Flash 原厂直供",
                "region": "中国区（广州）",
                "delivery_mode": "upstream_direct",
                "offers": [
                    {
                        "name": "online_standard",
                        "conditions": {},
                        "prices": [
                            price_item("input", "输入", "2", "CNY_per_million_tokens"),
                            price_item("output", "输出", "8", "CNY_per_million_tokens"),
                        ],
                    }
                ],
                "source": {
                    "url": "https://example.test/pricing",
                    "kind": "official_markdown",
                    "retrieved_at": "2026-09-15T00:00:00+08:00",
                },
            }
        ],
        "source_checks": [],
        "model_descriptions": [
            description_of(
                "deepseek/deepseek-flash",
                "DeepSeek-V4.1-Flash",
                "面向代码与智能体的高吞吐模型。",
            )
        ],
    }


def description_of(model_id, display_name, summary, **overrides):
    """One vendor introduction, as the description resolver returns it.

    Built through the record every source funnels through, so a fixture cannot
    drift from the shape — including whether the summary is over its limit.
    """
    description = description_record(
        model_id,
        display_name,
        summary,
        f"https://example.test/models/{model_id}",
        "tencent_mirror",
        source_name="腾讯云模型广场",
        capabilities=("文本生成", "函数调用"),
        lifecycle="active",
        specifications={"context_window": "128,000"},
    )
    description.update(overrides)
    return description


# A vendor's announcement, which runs past what one message may carry: the page
# DeepSeek publishes for a model is a press release rather than a summary.
LONG_SUMMARY = (
    "今天，我们正式发布新一代模型。这个版本在推理速度、吞吐与多模态理解上均有提升，"
    "并针对代码与智能体任务做了专门优化。"
) * 6


def crowded_comparison_payload(channels=9):
    """The same model priced by many channels, as a wide comparison arrives.

    Each channel publishes what a real catalogue does — two time bands, an input
    and an output rate, a cache-hit rate and a cache-storage rate — because it is
    how much each channel prices rather than how many channels there are that
    makes the first rendering too long for one message.

    Every channel is also checked, so the report carries the source blocks a real
    one does. The pages are distinct per channel because a shared one would be
    printed once and the report would come in shorter than a real one.
    """
    results = []
    checks = []
    for position in range(channels):
        price_pages = {
            "kind": "official_markdown",
            "url": f"https://example.test/p{position}/pricing",
            "retrieved_at": "2026-09-15T00:00:00+08:00",
        }
        results.append(
            {
                "provider": {"id": f"p{position}", "name": f"渠道{position + 1}"},
                "model_id": "deepseek/deepseek-flash",
                "display_name": "DeepSeek-V4.1-Flash",
                "region": "中国区（广州）",
                "delivery_mode": "upstream_direct",
                "offers": [
                    {
                        "name": "闲时",
                        "conditions": {"time_band": "闲时"},
                        "prices": [
                            price_item("input", "输入（未命中缓存）", "1", "CNY_per_million_tokens"),
                            price_item("cache_hit", "输入（命中缓存）", "0.2", "CNY_per_million_tokens"),
                            price_item("cache_storage", "缓存存储", "0.017", "CNY_per_million_tokens_per_hour"),
                            price_item("output", "输出", "4", "CNY_per_million_tokens"),
                        ],
                    },
                    {
                        "name": "忙时",
                        "conditions": {"time_band": "忙时"},
                        "prices": [
                            price_item("input", "输入（未命中缓存）", "2", "CNY_per_million_tokens"),
                            price_item("cache_hit", "输入（命中缓存）", "0.4", "CNY_per_million_tokens"),
                            price_item("cache_storage", "缓存存储", "0.017", "CNY_per_million_tokens_per_hour"),
                            price_item("output", "输出", "8", "CNY_per_million_tokens"),
                        ],
                    },
                ],
                "time_bands": {
                    "window": "00:30-08:30",
                    "statements": ["每日 00:30 至 08:30 为闲时时段"],
                    "source_url": f"https://example.test/p{position}/bands",
                },
                "source": price_pages,
            }
        )
        checks.append(
            {
                "provider": {"id": f"p{position}", "name": f"渠道{position + 1}"},
                "status": "available",
                "source": dict(price_pages),
            }
        )
    payload = comparison_payload()
    payload["results"] = results
    payload["source_checks"] = checks
    return payload


# One amount each density has to keep saying, and the terms it is billed under.
CROWDED_AMOUNTS = ("输入（未命中缓存）：1 元/百万 tokens", "输出：4 元/百万 tokens")


class AliyunAdapterTests(unittest.TestCase):
    """The Qianwen market keeps every public price and model detail anonymous."""

    def test_the_api_key_is_reported_in_the_pages_own_words(self):
        self.assertEqual(time_band_label("offpeak"), "闲时")
        self.assertEqual(time_band_label("peak"), "忙时")
        self.assertEqual(time_band_label("standard"), "standard")

    def test_the_window_comes_from_the_model_detail_tooltip(self):
        page = """<div><span>闲时</span><span class="tooltip">
错峰时段指东八区22点至次日8点，此外为忙时</span></div>"""
        self.assertEqual(
            time_bands_for(page, model_id="deepseek-v4.1-flash")["window"],
            "22点至次日8点、此外为忙时",
        )

    def test_model_urls_encode_literal_ids(self):
        self.assertEqual(
            qianwen_model_url("ZHIPU/GLM-5.3"),
            "https://www.qianwenai.com/models/ZHIPU%2FGLM-5.3",
        )

    def test_scheduled_withdrawals_are_legacy_then_retired(self):
        item = {
            "OfflineInfo": {"Inference": {"OfflineTime": "2026-10-10 00:00:00"}}
        }
        self.assertEqual(
            qianwen_lifecycle(item, at=datetime(2026, 9, 20)), "legacy"
        )
        self.assertEqual(
            qianwen_lifecycle(item, at=datetime(2026, 10, 11)), "retired"
        )
        self.assertEqual(
            qianwen_lifecycle(
                {
                    "OfflineInfo": {
                        "Inference": {"OfflineTime": "2026-10-09T16:00:00Z"}
                    }
                },
                at=datetime(2026, 10, 10),
            ),
            "retired",
        )


class QianwenPagingClient:
    """A public market API that answers pages and records every anonymous request."""

    def __init__(self, pages, details=None):
        self.pages = list(pages)
        self.requests = []
        self.idempotent_requests = []
        self.details = dict(details or {})

    def get_text(self, url):
        if url not in self.details:
            raise SourceError("request failed")
        return self.details[url]

    def post_form(self, url, fields, *, idempotent=False):
        self.idempotent_requests.append(idempotent)
        self.requests.append((url, dict(fields), json.loads(fields["params"])))
        page = self.pages[min(len(self.requests) - 1, len(self.pages) - 1)]
        return {"code": "200", "data": page}


def qianwen_page(items, total, page=1):
    return {
        "Data": [{"Items": items}],
        "Ext": {"pageNo": page, "pageSize": CATALOG_PAGE_SIZE, "totalCount": total},
    }


class QianwenCatalogueTests(unittest.TestCase):
    def test_catalogue_pages_use_the_new_public_request_without_a_security_token(self):
        client = QianwenPagingClient(
            [
                qianwen_page([{"Model": "m1"}], 201),
                qianwen_page([{"Model": "m2"}], 201, page=2),
            ]
        )
        adapter = AliyunAdapter(client)
        self.assertEqual(adapter.list_models(), ["m1", "m2"])
        self.assertEqual([request[2]["PageNo"] for request in client.requests], [1, 2])
        self.assertEqual(client.idempotent_requests, [True, True])
        for url, fields, params in client.requests:
            self.assertEqual(url, ALIYUN_API_URL)
            self.assertEqual(fields["product"], "AliyunDeliveryService")
            self.assertEqual(fields["action"], "ListModelSeries")
            self.assertNotIn("sec_token", fields)
            self.assertEqual(params["PageSize"], CATALOG_PAGE_SIZE)
            self.assertEqual(params["Language"], "zh-CN")

        # One adapter instance reuses the catalogue for exact price lookups.
        self.assertEqual(adapter.query("m2")[0]["model_id"], "m2")
        self.assertEqual(len(client.requests), 2)

    def test_multi_price_tiers_and_discounts_stay_separate(self):
        item = {
            "Model": "qwen-tiered",
            "Name": "Qwen Tiered",
            "Description": "分档测试模型。",
            "VersionTag": "MAJOR",
            "InferenceProvider": "aliyun-bailian",
            "InferenceMetadata": {
                "RequestModality": ["Text"],
                "ResponseModality": ["Text"],
            },
            "ModelInfo": {"ContextWindow": 1000000, "MaxOutputTokens": 8192},
            "MultiPrices": [
                {
                    "RangeName": "输入<=32k",
                    "Prices": [
                        {
                            "TimeBand": "standard",
                            "Type": "input_token",
                            "PriceUnit": "每百万tokens",
                            "Price": "2",
                            "Discount": "0.8",
                            "PriceName": "输入",
                        }
                    ],
                },
                {
                    "RangeName": "32k<输入<=128k",
                    "Prices": [
                        {
                            "TimeBand": "standard",
                            "Type": "input_token",
                            "PriceUnit": "每百万tokens",
                            "Price": "6",
                            "PriceName": "输入",
                        }
                    ],
                },
            ],
        }
        record = AliyunAdapter(
            QianwenPagingClient([qianwen_page([item], 1)])
        ).query("qwen-tiered")[0]
        self.assertEqual(len(record["offers"]), 2)
        self.assertEqual(
            record["offers"][0]["conditions"], {"context_tier": "输入<=32k"}
        )
        discounted = record["offers"][0]["prices"][0]
        self.assertEqual(discounted["amount"], "1.6")
        self.assertEqual(discounted["list_amount"], "2")
        self.assertEqual(discounted["discount"], "0.8")
        self.assertEqual(
            record["model_metadata"]["specifications"]["input_modalities"],
            "Text",
        )

    def test_a_formatted_zero_is_reported_as_a_free_price(self):
        item = {
            "Model": "free-entitlement",
            "Prices": [
                {
                    "Type": "image_number",
                    "PriceUnit": "每张",
                    "Price": "0.00",
                    "PriceName": "免费额度",
                }
            ],
        }
        record = AliyunAdapter(
            QianwenPagingClient([qianwen_page([item], 1)])
        ).query("free-entitlement")[0]
        price = record["offers"][0]["prices"][0]
        self.assertEqual(price["amount"], "0")
        self.assertEqual(price["unit"], "CNY_per_image")
        self.assertNotIn("list_amount", price)
        self.assertNotIn("discount", price)

    def test_a_free_model_is_published_rather_than_left_unpriced(self):
        item = {
            "Model": "decision-model-preview",
            "Name": "决策模型（预览版）",
            "VersionTag": "MAJOR",
            "Prices": [{"Type": "input_token", "Price": "0", "PriceUnit": "每百万tokens"}],
        }
        adapter = AliyunAdapter(QianwenPagingClient([qianwen_page([item], 1)]))
        record = adapter.catalog_records()[0]
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "0")
        self.assertEqual(record["model_metadata"]["lifecycle"], "preview")
        self.assertEqual(
            build_snapshot(adapter, [record], "2026-09-25T00:00:00+08:00")["models"]
            ["decision-model-preview"]["price_status"],
            "published",
        )

    def test_a_zero_multiplier_is_not_read_as_a_price_of_nothing(self):
        """``Discount`` is the multiplier a promotion applies, not a percentage."""
        item = {
            "Model": "rate-with-unset-discount",
            "Prices": [
                {
                    "Type": "input_token",
                    "PriceUnit": "每百万tokens",
                    "Price": "2",
                    "Discount": "0",
                    "PriceName": "输入",
                }
            ],
        }
        record = AliyunAdapter(
            QianwenPagingClient([qianwen_page([item], 1)])
        ).query("rate-with-unset-discount")[0]
        price = record["offers"][0]["prices"][0]
        self.assertEqual(price["amount"], "2")
        self.assertNotIn("discount", price)

    def test_a_duplicate_unpriced_item_does_not_hide_a_priced_item(self):
        items = [
            {"Model": "m-preview", "Prices": []},
            {"Model": "m-preview", "Prices": [{
                "Type": "input_token", "Price": "2", "PriceUnit": "每百万tokens",
            }]},
        ]
        adapter = AliyunAdapter(QianwenPagingClient([qianwen_page(items, 1)]))
        self.assertEqual(adapter.catalog_records()[0]["offers"][0]["prices"][0]["amount"], "2")

    def test_time_bands_use_each_models_derived_market_page(self):
        model_id = "deepseek-v4.1-flash"
        item = {
            "Model": model_id,
            "Name": "DeepSeek-V4.1-Flash",
            "Description": "高吞吐模型。",
            "InferenceProvider": "aliyun-bailian",
            "Prices": [
                {
                    "TimeBand": "offpeak",
                    "Type": "input_token",
                    "PriceUnit": "每百万tokens",
                    "Price": "1",
                    "PriceName": "输入",
                },
                {
                    "TimeBand": "peak",
                    "Type": "input_token",
                    "PriceUnit": "每百万tokens",
                    "Price": "2",
                    "PriceName": "输入",
                },
            ],
        }
        detail_url = qianwen_model_url(model_id)
        client = QianwenPagingClient(
            [
                qianwen_page([item], 1),
            ],
            {
                detail_url: (
                    "<span>错峰时段指东八区22点至次日8点，此外为忙时</span>"
                )
            },
        )
        record = AliyunAdapter(client).query(model_id)[0]
        self.assertEqual([offer["name"] for offer in record["offers"]], ["闲时", "忙时"])
        self.assertEqual(
            record["time_bands"]["window"], "22点至次日8点、此外为忙时"
        )
        self.assertEqual(record["time_bands"]["source_url"], detail_url)


class TimeBandWindowTests(unittest.TestCase):
    """Every platform draws the peak window differently, and each is quoted as written."""

    VOLCENGINE_NOTE = """* deepseek\\-v4.1\\-flash 模型高峰、空闲时段如下：

   * 高峰时段：**北京时间周一至周五 09:00–12:00、14:00–18:00**。
   * 空闲时段：除上述高峰时段外，其余均为空闲时段。
"""

    DEEPSEEK_NOTE = (
        "(3) 空闲时段价格为高峰时段价格的一半。高峰时段为北京时间"
        "周一至周五 9:00 - 12:00、14:00 - 18:00（其余为空闲时段）。"
    )

    TENCENT_NOTE = (
        "注意：DeepSeek V4【原厂直供】所有模型将跟随原厂调整峰谷计费规则："
        "工作日（周一至周五）继续执行原有峰谷计费（高峰时段为北京时间 "
        "9:00–12:00、14:00–18:00，其余为空闲时段）；"
        "周末（周六、周日）全天不再区分峰谷时段，统一按空闲时段价格计费。"
        "DeepSeek-V4-Flash 0731 正式版模型峰谷计费规则维持不变："
        "高峰时段仍为北京时间周一至周日 9:00–12:00、14:00–18:00（其余为空闲时段）。"
    )

    ALIYUN_NOTE = (
        "部分模型享有限时分时折扣（详见价格旁标签），错峰时段为东八区 "
        "22:00 至次日 8:00，其余时段为忙时，以账单时间为准。"
    )

    def window(self, document, **kwargs):
        return time_bands_for(document, **kwargs).get("window", "")

    def test_the_volcengine_window_is_read_and_its_escaped_name_unescaped(self):
        self.assertEqual(
            self.window(self.VOLCENGINE_NOTE, display_name="deepseek-v4.1-flash"),
            "周一至周五 09:00–12:00、14:00–18:00；其余均为空闲时段",
        )

    def test_a_footnote_window_without_a_model_name_still_applies(self):
        """DeepSeek states one window in a footnote, for every model it lists."""
        self.assertEqual(
            self.window(self.DEEPSEEK_NOTE, model_id="deepseek-flash"),
            "周一至周五 9:00-12:00、14:00-18:00、其余为空闲时段",
        )

    def test_a_platform_can_bill_two_generations_on_different_calendars(self):
        direct = self.window(
            self.TENCENT_NOTE,
            model_id="deepseek/deepseek-flash",
            display_name="DeepSeek-V4.1-Flash 原厂直供",
            labels=("原厂直供",),
        )
        self.assertIn("周一至周五 9:00–12:00、14:00–18:00", direct)
        self.assertIn("周末", direct)
        kept = self.window(
            self.TENCENT_NOTE,
            model_id="deepseek-v4-flash-0731",
            display_name="DeepSeek-V4-Flash 0731 正式版",
        )
        self.assertIn("周一至周日", kept)
        self.assertNotIn("周末", kept)

    def test_an_overnight_off_peak_window_is_read(self):
        self.assertEqual(
            self.window(self.ALIYUN_NOTE, model_id="deepseek-v4.1-flash"),
            "22:00至次日8:00、其余时段为忙时",
        )

    def test_a_platform_publishing_no_window_gets_none_invented(self):
        self.assertEqual(time_bands_for("本页只列出每百万 tokens 单价。"), {})
        self.assertEqual(time_bands_for("|模型|输入|输出|", model_id="anything"), {})

    def test_the_vendor_sentence_is_kept_verbatim(self):
        statements = time_bands_for(self.DEEPSEEK_NOTE, model_id="deepseek-flash")[
            "statements"
        ]
        self.assertTrue(
            any("空闲时段价格为高峰时段价格的一半" in text for text in statements)
        )

    def test_a_price_row_glued_to_the_rule_is_not_a_rule(self):
        """A rendered page can merge a price table into the note that follows it."""
        page = (
            "原价$0.276 （限时错峰4折）忙时8折 错峰时段为东八区"
            " 22:00 至次日 8:00，其余时段为忙时。\n"
            "错峰时段为东八区 22:00 至次日 8:00，其余时段为忙时。"
        )
        self.assertEqual(
            time_bands_for(page, model_id="deepseek-v4.1-flash")["statements"],
            ["错峰时段为东八区 22:00 至次日 8:00，其余时段为忙时。"],
        )


class TimeBandRenderingTests(unittest.TestCase):
    def record(self, window=""):
        return {
            "provider": {"id": "tencent", "name": "腾讯云 TokenHub"},
            "model_id": "deepseek/deepseek-flash",
            "display_name": "DeepSeek-V4.1-Flash 原厂直供",
            "region": "中国区（广州）",
            "time_bands": {
                "window": window,
                "statements": ["工作日（周一至周五）……其余为空闲时段。"],
                "source_url": "https://example.test/pricing",
            },
        }

    def test_a_banded_row_names_its_band_without_repeating_the_window(self):
        """Every offer of a model publishes the same hours, and 峰谷时段 prints
        them once, so a row that carried them again said the same thing twice."""
        offer = {
            "name": "online_conditional",
            "conditions": {"time_band": "空闲时段"},
            "prices": [],
        }
        text = offer_condition_text(offer, {})
        self.assertEqual(text, "空闲时段")

    def test_a_row_without_a_time_band_names_its_offer(self):
        """A model billed the same all day keeps whatever names its offer."""
        offer = {"name": "online_standard", "conditions": {}, "prices": []}
        text = offer_condition_text(offer, {})
        self.assertEqual(text, "online_standard")

    def test_a_band_offer_named_like_its_band_is_not_a_stutter(self):
        """Aliyun files 闲时 as both the offer's name and its ``time_band``."""
        offer = {"name": "闲时", "conditions": {"time_band": "闲时"}, "prices": []}
        self.assertEqual(offer_condition_text(offer, {}), "闲时")

    def test_terms_every_offer_shares_are_read_as_the_models_own(self):
        """Ark bills both bands the same way from the same section."""
        record = {
            "offers": [
                {
                    "name": "online_standard",
                    "conditions": {
                        "time_band": "空闲时段",
                        "billing_mode": "pay_as_you_go",
                        "release_stage": "stable",
                    },
                },
                {
                    "name": "online_standard",
                    "conditions": {
                        "time_band": "高峰时段",
                        "billing_mode": "pay_as_you_go",
                        "release_stage": "stable",
                    },
                },
            ]
        }
        shared = shared_conditions(record)
        self.assertEqual(
            shared, {"billing_mode": "pay_as_you_go", "release_stage": "stable"}
        )
        self.assertEqual(offer_condition_text(record["offers"][0], shared), "空闲时段")

    def test_a_term_only_one_offer_carries_stays_on_that_row(self):
        """A term that tells two offers apart is the one a row has to keep."""
        offer = {
            "name": "按量后付费",
            "conditions": {"time_band": "高峰时段", "release_stage": "retiring"},
        }
        self.assertEqual(
            offer_condition_text(offer, {"billing_mode": "pay_as_you_go"}),
            "高峰时段；release_stage=retiring",
        )

    def test_a_model_with_one_offer_shares_no_terms(self):
        """Nothing is common to a set of one, and nothing is hoisted for it."""
        record = {
            "offers": [
                {"name": "标准", "conditions": {"billing_mode": "pay_as_you_go"}}
            ]
        }
        self.assertEqual(shared_conditions(record), {})

    def test_the_message_quotes_each_platforms_own_words(self):
        payload = {
            "query": "deepseek-flash",
            "retrieved_at": "2026-09-15T00:00:00+08:00",
            "results": [
                {
                    **self.record("周一至周五 9:00–12:00"),
                    "offers": [
                        {
                            "name": "online_conditional",
                            "conditions": {"time_band": "空闲时段"},
                            "prices": [],
                        }
                    ],
                    "source": {
                        "url": "https://example.test/pricing",
                        "kind": "official_document",
                        "retrieved_at": "2026-09-15T00:00:00+08:00",
                    },
                }
            ],
            "source_checks": [],
        }
        message = comparison_message(payload)
        self.assertIn("【峰谷时段】", message)
        self.assertIn("腾讯云 TokenHub", message)
        self.assertIn("工作日（周一至周五）……其余为空闲时段。", message)

    def test_a_comparison_without_time_bands_has_no_window_section(self):
        self.assertEqual(band_lines([{"offers": [{"conditions": {}}]}]), [])


def scanned_record(
    model_id,
    display_name,
    input_amount,
    output_amount,
    *,
    offer="online_standard",
    band=None,
    updated_at=None,
):
    """A record as an adapter would return it, for catalogue-scan tests."""
    extra = {"source_updated_at": updated_at} if updated_at else {}
    return make_record(
        "fake",
        "假渠道",
        model_id,
        display_name,
        "中国区",
        [
            {
                "name": offer,
                "conditions": {"time_band": band} if band else {},
                "prices": [
                    price_item("input", "输入", input_amount, "CNY_per_million_tokens"),
                    price_item("output", "输出", output_amount, "CNY_per_million_tokens"),
                ],
            }
        ],
        "https://example.test/fake",
        "test",
        "2026-09-16T00:00:00+08:00",
        delivery_mode="platform_hosted",
        **extra,
    )


def scanned_offers(model_id, display_name, *offers):
    """A record carrying several offers at once, as one adapter returns them.

    Each offer is ``(name, band, input_amount, output_amount)``.
    """
    return make_record(
        "fake",
        "假渠道",
        model_id,
        display_name,
        "中国区",
        [
            {
                "name": name,
                "conditions": {"time_band": band} if band else {},
                "prices": [
                    price_item("input", "输入", input_amount, "CNY_per_million_tokens"),
                    price_item("output", "输出", output_amount, "CNY_per_million_tokens"),
                ],
            }
            for name, band, input_amount, output_amount in offers
        ],
        "https://example.test/fake",
        "test",
        "2026-09-16T00:00:00+08:00",
        delivery_mode="platform_hosted",
    )


class ScannedProvider:
    """A provider that serves a fixed catalogue, or fails on demand."""

    source_kind = "test"

    def __init__(
        self, records=(), error=None, provider_id="fake", provider_name="假渠道"
    ):
        self.records = list(records)
        self.error = error
        self.provider_id = provider_id
        self.provider_name = provider_name
        self.source_url = f"https://example.test/{provider_id}"

    def catalog_records(self):
        if self.error:
            raise self.error
        return list(self.records)


def snapshot_of(records, captured_at="2026-09-16T10:00:00+08:00"):
    return build_snapshot(ScannedProvider(records), records, captured_at)


def render_scan(store, providers, captured_at):
    """Scan these providers against the store, then render the message they make."""
    return scan_message(
        scan_providers(list(providers), store, captured_at=captured_at)
    )


class DiscountedScanTests(unittest.TestCase):
    """A scan reports the numbers a reduction is between, not only the billed one.

    An added offer is read out of a baseline rather than off the live record, so a
    field the baseline drops is one the scan message cannot print.
    """

    def record(self, amount, *, list_amount=None, discount=None):
        return make_record(
            "fake",
            "假渠道",
            "m1",
            "M1",
            "中国区",
            [
                {
                    "name": "standard",
                    "conditions": {},
                    "prices": [
                        price_item(
                            "input",
                            "输入（Batch Chat)",
                            amount,
                            "CNY_per_million_tokens",
                            list_amount=list_amount,
                            discount=discount,
                        )
                    ],
                }
            ],
            "https://example.test/fake",
            "test",
            "2026-09-16T00:00:00+08:00",
        )

    def scan(self, before, after):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider(before)], store, captured_at="2026-09-15T10:00:00+08:00"
            )
            return scan_message(
                scan_providers(
                    [ScannedProvider(after)], store, captured_at="2026-09-16T10:00:00+08:00"
                )
            )

    def test_an_added_offer_carries_the_rate_it_discounts(self):
        # A promotion arrives as an offer the baseline has never had — which is how
        # Baidu's activity and Aliyun's discounted variant both reach the report.
        anchor = scanned_record("m0", "M0", "2", "8")
        message = self.scan(
            [anchor],
            [anchor, self.record("6", list_amount="12", discount="0.5")],
        )
        self.assertIn("输入（Batch Chat) 6 元/百万 tokens（原价 12，5 折）", message)

    def test_a_moved_discount_says_what_each_end_is_a_reduction_of(self):
        message = self.scan(
            [self.record("6", list_amount="12", discount="0.5")],
            [self.record("9.6", list_amount="12", discount="0.8")],
        )
        self.assertIn("6 元/百万 tokens（原价 12，5 折） → 9.6 元/百万 tokens（原价 12，8 折）", message)

    def test_a_list_price_alone_does_not_read_as_a_promotion(self):
        message = self.scan([self.record("2")], [self.record("1.5", list_amount="2")])
        self.assertIn("2 元/百万 tokens → 1.5 元/百万 tokens（原价 2）", message)

    def test_the_terms_reach_the_baseline(self):
        snapshot = snapshot_of([self.record("6", list_amount="12", discount="0.5")])
        price = snapshot["models"]["m1"]["offers"][0]["prices"][0]
        self.assertEqual(price["list_amount"], "12")
        self.assertEqual(price["discount"], "0.5")

    def test_a_baseline_that_predates_the_terms_reads_as_unchanged(self):
        # The terms are shown with an amount but never compared by them, so a
        # baseline archived before the report could print them is still the same
        # catalogue rather than every price having moved.
        current = json.loads(
            json.dumps(snapshot_of([self.record("6", list_amount="12", discount="0.5")]))
        )
        earlier = json.loads(json.dumps(current))
        earlier["captured_at"] = "2026-09-15T10:00:00+08:00"
        for model in earlier["models"].values():
            for offer in model["offers"]:
                for price in offer["prices"]:
                    for field in ("list_amount", "discount", "effective_until"):
                        price.pop(field, None)
        report = compare_snapshots(earlier, current)
        self.assertEqual(report["status"], UNCHANGED)
        self.assertEqual(report["changes"]["total"], 0)


class SnapshotTests(unittest.TestCase):
    def test_a_model_without_a_price_stays_in_the_catalogue(self):
        unpriced = make_record(
            "fake",
            "假渠道",
            "m2",
            "M2",
            "中国区",
            [],
            "https://example.test/fake",
            "test",
            "2026-09-16T00:00:00+08:00",
        )
        snapshot = snapshot_of([scanned_record("m1", "M1", "2", "8"), unpriced])
        self.assertEqual(list(snapshot["models"]), ["m1", "m2"])
        self.assertEqual(snapshot["models"]["m1"]["price_status"], "published")
        self.assertEqual(snapshot["models"]["m2"]["price_status"], "unknown")
        self.assertEqual(snapshot["models"]["m2"]["offers"], [])

    def test_the_same_catalogue_builds_the_same_snapshot(self):
        first = snapshot_of([scanned_record("m1", "M1", "2", "8")], "2026-09-16T10:00:00+08:00")
        second = snapshot_of([scanned_record("m1", "M1", "2", "8")], "2026-09-17T10:00:00+08:00")
        first.pop("captured_at")
        second.pop("captured_at")
        self.assertEqual(first, second)

    def test_offers_use_business_priority_instead_of_alphabetical_order(self):
        record = scanned_offers(
            "m1",
            "M1",
            ("batch", None, "1", "4"),
            ("flex", None, "1.5", "6"),
            ("fast", None, "4", "16"),
            ("standard", None, "2", "8"),
        )

        offers = snapshot_of([record])["models"]["m1"]["offers"]

        self.assertEqual(
            [offer["name"] for offer in offers],
            ["standard", "fast", "flex", "batch"],
        )

    def test_equal_priority_context_tiers_keep_the_sources_order(self):
        record = scanned_offers(
            "m1",
            "M1",
            ("输入<=32k", None, "1", "4"),
            ("32k<输入<=128k", None, "2", "8"),
            ("128k<输入<=256k", None, "3", "12"),
        )

        offers = snapshot_of([record])["models"]["m1"]["offers"]

        self.assertEqual(
            [offer["name"] for offer in offers],
            ["输入<=32k", "32k<输入<=128k", "128k<输入<=256k"],
        )

    def test_prices_are_stably_ordered_from_input_through_cache_to_output(self):
        record = scanned_record("m1", "M1", "2", "8")
        record["offers"][0]["prices"] = [
            price_item("output", "Output", "8", "USD_per_million_tokens"),
            price_item("cache_hit", "Cache hit", "0.2", "USD_per_million_tokens"),
            price_item(
                "cache_write_1h", "1h cache write", "4", "USD_per_million_tokens"
            ),
            price_item("input", "Base input", "2", "USD_per_million_tokens"),
            price_item(
                "cache_write_5m", "5m cache write", "2.5", "USD_per_million_tokens"
            ),
        ]

        prices = snapshot_of([record])["models"]["m1"]["offers"][0]["prices"]

        self.assertEqual(
            [price["type"] for price in prices],
            [
                "input",
                "cache_write_5m",
                "cache_write_1h",
                "cache_hit",
                "output",
            ],
        )

    def test_model_digest_shows_standard_prices_only(self):
        digest = model_digest(
            {
                "offers": [
                    {
                        "name": "batch",
                        "conditions": {"service_tier": "batch"},
                        "prices": [
                            price_item(
                                "input", "Input", "2", "USD_per_million_tokens"
                            ),
                            price_item(
                                "output", "Output", "10", "USD_per_million_tokens"
                            ),
                        ],
                    },
                    {
                        "name": "standard",
                        "conditions": {"service_tier": "standard"},
                        "prices": [
                            price_item(
                                "output", "Output", "20", "USD_per_million_tokens"
                            ),
                            price_item(
                                "cache_hit",
                                "Cache hit",
                                "0.20",
                                "USD_per_million_tokens",
                            ),
                            price_item(
                                "input", "Base input", "4", "USD_per_million_tokens"
                            ),
                        ],
                    },
                ]
            }
        )

        self.assertEqual(
            digest,
            "standard — Base input 4 美元/百万 tokens；"
            "Cache hit 0.20 美元/百万 tokens；"
            "Output 20 美元/百万 tokens",
        )

    def test_the_documents_own_section_is_not_part_of_an_offers_identity(self):
        one = {"name": "标准", "conditions": {"source_section": "在线推理"}}
        other = {"name": "标准", "conditions": {"source_section": "批量推理"}}
        self.assertEqual(offer_identity(one), offer_identity(other))

    def test_a_billed_condition_stays_part_of_an_offers_identity(self):
        one = {"name": "闲时", "conditions": {"time_band": "闲时"}}
        other = {"name": "忙时", "conditions": {"time_band": "忙时"}}
        self.assertNotEqual(offer_identity(one), offer_identity(other))

    def test_the_newest_update_stamp_the_vendor_published_is_kept(self):
        snapshot = snapshot_of(
            [
                scanned_record("m1", "M1", "2", "8", updated_at="2026-09-10T00:00:00Z"),
                scanned_record("m2", "M2", "2", "8", updated_at="2026-09-14T03:03:07Z"),
            ]
        )
        self.assertEqual(snapshot["source"]["updated_at"], "2026-09-14T03:03:07Z")

    def test_a_vendor_publishing_no_update_stamp_reports_none(self):
        snapshot = snapshot_of([scanned_record("m1", "M1", "2", "8")])
        self.assertIsNone(snapshot["source"]["updated_at"])

    def test_two_records_for_one_model_contribute_both_sets_of_offers(self):
        snapshot = snapshot_of(
            [
                scanned_record("m1", "M1", "1", "4", offer="闲时", band="闲时"),
                scanned_record("m1", "M1", "2", "8", offer="忙时", band="忙时"),
            ]
        )
        self.assertEqual(len(snapshot["models"]["m1"]["offers"]), 2)


class SnapshotStoreTests(unittest.TestCase):
    def test_a_baseline_is_written_and_read_back(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            snapshot = snapshot_of([scanned_record("m1", "M1", "2", "8")])
            self.assertIsNone(store.read("fake"))
            store.write("fake", snapshot)
            self.assertEqual(store.read("fake"), snapshot)

    def test_a_baseline_written_by_an_older_shape_is_treated_as_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            store.path("fake").write_text(
                json.dumps({"schema_version": 1, "models": {}}), encoding="utf-8"
            )
            self.assertIsNone(store.read("fake"))

    def test_an_unreadable_baseline_reads_as_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            store.path("fake").write_text("{not json", encoding="utf-8")
            self.assertIsNone(store.read("fake"))

    def test_every_successful_scan_is_archived_even_at_the_same_second(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            snapshot = snapshot_of([scanned_record("m1", "M1", "2", "8")])
            store.write("fake", snapshot)
            store.write("fake", snapshot)
            self.assertEqual(len(list(store.iter_history("fake"))), 2)

    def test_reading_latest_opens_only_the_selected_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            for day in range(1, 5):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", str(day), "8")],
                        f"2026-09-{day:02d}T10:00:00+08:00",
                    ),
                )
            reader_store = SnapshotStore(Path(directory))
            original_glob = Path.glob
            with mock.patch.object(
                Path, "glob", autospec=True, side_effect=original_glob
            ) as glob, mock.patch.object(
                snapshots_module,
                "_read_snapshot",
                wraps=snapshots_module._read_snapshot,
            ) as reader:
                latest = reader_store.read("fake")
                selected = reader_store.select(
                    "fake",
                    parse_baseline_selection("2026-09-30T00:00:00+08:00"),
                    reference_at="2026-09-30T00:00:00+08:00",
                )
                reader_store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", "5", "8")],
                        "2026-09-05T10:00:00+08:00",
                    ),
                )
            self.assertEqual(latest["captured_at"], "2026-09-04T10:00:00+08:00")
            self.assertEqual(selected, latest)
            # One attempt checks the optional legacy path; one opens the latest
            # archive. Selection reuses both the directory listing and payload,
            # and writing/pruning reuses the same in-memory references.
            self.assertEqual(reader.call_count, 2)
            self.assertEqual(glob.call_count, 1)

    def test_a_legacy_single_baseline_is_migrated_without_losing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            old = snapshot_of(
                [scanned_record("m1", "M1", "2", "8")],
                "2026-09-15T10:00:00+08:00",
            )
            store.path("fake").write_text(
                json.dumps(old, ensure_ascii=False), encoding="utf-8"
            )
            store.write(
                "fake",
                snapshot_of(
                    [scanned_record("m1", "M1", "1", "8")],
                    "2026-09-16T10:00:00+08:00",
                ),
            )
            self.assertFalse(store.path("fake").exists())
            self.assertEqual(
                [item["captured_at"] for item in store.iter_history("fake")],
                ["2026-09-15T10:00:00+08:00", "2026-09-16T10:00:00+08:00"],
            )

    def test_an_unusable_legacy_baseline_is_quarantined_after_a_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = SnapshotStore(root)
            broken = snapshot_of(
                [scanned_record("m1", "M1", "2", "8")], "not-a-timestamp"
            )
            store.path("fake").write_text(
                json.dumps(broken, ensure_ascii=False), encoding="utf-8"
            )
            store.write(
                "fake",
                snapshot_of(
                    [scanned_record("m1", "M1", "1", "8")],
                    "2026-09-16T10:00:00+08:00",
                ),
            )
            self.assertFalse(store.path("fake").exists())
            self.assertEqual(len(list((root / "rejected").glob("fake-*.json"))), 1)

    def test_retention_is_hard_bounded_and_keeps_recent_daily_anchors(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(
                Path(directory), retention_months=3, retention_count=3
            )
            for captured_at in (
                "2026-06-15T09:00:00+08:00",
                "2026-06-15T18:00:00+08:00",
                "2026-06-16T09:00:00+08:00",
                "2026-06-16T18:00:00+08:00",
                "2026-06-17T09:00:00+08:00",
                "2026-06-17T18:00:00+08:00",
            ):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", "2", "8")], captured_at
                    ),
                )
            self.assertEqual(
                [item["captured_at"] for item in store.iter_history("fake")],
                [
                    "2026-06-15T18:00:00+08:00",
                    "2026-06-16T18:00:00+08:00",
                    "2026-06-17T18:00:00+08:00",
                ],
            )

    def test_retention_preserves_first_and_last_scan_of_recent_days(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(
                Path(directory), retention_months=3, retention_count=6
            )
            for day in (15, 16, 17):
                for hour in (9, 12, 18):
                    captured_at = f"2026-06-{day}T{hour:02d}:00:00+08:00"
                    store.write(
                        "fake",
                        snapshot_of(
                            [scanned_record("m1", "M1", "2", "8")], captured_at
                        ),
                    )
            self.assertEqual(
                [item["captured_at"] for item in store.iter_history("fake")],
                [
                    f"2026-06-{day}T{hour:02d}:00:00+08:00"
                    for day in (15, 16, 17)
                    for hour in (9, 18)
                ],
            )

    def test_sparse_history_keeps_the_latest_count_beyond_three_months(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(
                Path(directory), retention_months=3, retention_count=2
            )
            for captured_at in (
                "2025-01-01T00:00:00+08:00",
                "2025-02-01T00:00:00+08:00",
                "2026-06-17T00:00:00+08:00",
            ):
                store.write(
                    "sparse",
                    snapshot_of(
                        [scanned_record("m1", "M1", "2", "8")], captured_at
                    ),
                )
            self.assertEqual(
                [item["captured_at"] for item in store.iter_history("sparse")],
                ["2025-02-01T00:00:00+08:00", "2026-06-17T00:00:00+08:00"],
            )

    def test_since_accepts_only_extended_calendar_dates_and_timestamps(self):
        date_selection = parse_baseline_selection("2026-09-20")
        self.assertEqual(date_selection.payload()["target"], "2026-09-20")
        naive = parse_baseline_selection("2026-09-20T12:00:00")
        self.assertTrue(naive.payload()["uses_scan_timezone"])
        for unsupported in ("2026-W37-1", "20260920"):
            with self.subTest(unsupported=unsupported):
                with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                    parse_baseline_selection(unsupported)

    def test_relative_dates_choose_the_last_baseline_in_the_period(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            for captured_at in (
                "2026-08-31T23:00:00+08:00",
                "2026-09-01T09:00:00+08:00",
                "2026-09-21T09:00:00+08:00",
                "2026-09-21T23:00:00+08:00",
            ):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", "2", "8")], captured_at
                    ),
                )
            yesterday = store.select(
                "fake",
                parse_baseline_selection("yesterday"),
                reference_at="2026-09-22T10:00:00+08:00",
            )
            last_month = store.select(
                "fake",
                parse_baseline_selection("last-month"),
                reference_at="2026-10-22T10:00:00+08:00",
            )
            self.assertEqual(yesterday["captured_at"], "2026-09-21T23:00:00+08:00")
            self.assertEqual(last_month["captured_at"], "2026-09-21T23:00:00+08:00")

    def test_yesterday_first_uses_the_scan_calendar_and_earliest_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            for captured_at in (
                "2026-09-20T23:30:00+08:00",
                "2026-09-21T00:30:00+08:00",
                "2026-09-20T17:00:00Z",
                "2026-09-21T23:00:00+08:00",
            ):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", "2", "8")], captured_at
                    ),
                )
            selected = store.select(
                "fake",
                parse_baseline_selection("yesterday-first"),
                reference_at="2026-09-22T10:00:00+08:00",
            )
            self.assertEqual(selected["captured_at"], "2026-09-21T00:30:00+08:00")

    def test_date_and_timestamp_selection_have_distinct_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            for captured_at in (
                "2026-09-20T22:00:00+08:00",
                "2026-09-21T09:00:00+08:00",
                "2026-09-21T21:00:00+08:00",
            ):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", "2", "8")], captured_at
                    ),
                )
            on_day = store.select(
                "fake",
                parse_baseline_selection("2026-09-21"),
                reference_at="2026-09-22T10:00:00+08:00",
            )
            before_noon = store.select(
                "fake",
                parse_baseline_selection("2026-09-21T12:00:00+08:00"),
                reference_at="2026-09-22T10:00:00+08:00",
            )
            self.assertEqual(on_day["captured_at"], "2026-09-21T21:00:00+08:00")
            self.assertEqual(before_noon["captured_at"], "2026-09-21T09:00:00+08:00")

    def test_calendar_aliases_use_the_current_scans_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            store.write(
                "fake",
                snapshot_of(
                    [scanned_record("m1", "M1", "2", "8")],
                    "2026-09-21T15:30:00Z",
                ),
            )
            selected = store.select(
                "fake",
                parse_baseline_selection("yesterday"),
                reference_at="2026-09-22T10:00:00+08:00",
            )
            self.assertEqual(selected["captured_at"], "2026-09-21T15:30:00Z")


class DiffingTests(unittest.TestCase):
    def report(self, before, after):
        return compare_snapshots(
            snapshot_of(before, "2026-09-15T10:00:00+08:00"),
            snapshot_of(after, "2026-09-16T10:00:00+08:00"),
        )

    def test_a_new_model_carries_what_it_costs(self):
        report = self.report(
            [scanned_record("m1", "M1", "2", "8")],
            [scanned_record("m1", "M1", "2", "8"), scanned_record("m2", "M2", "3", "12")],
        )
        self.assertEqual(report["status"], CHANGED)
        added = report["changes"]["models_added"]
        self.assertEqual([model["model_id"] for model in added], ["m2"])
        self.assertEqual(price_lookup(added[0]["offers"][0], "input")["amount"], "3")

    def test_an_unpriced_listing_precedes_an_offer_without_a_second_launch(self):
        unpriced = make_record(
            "fake", "假渠道", "m2-preview", "M2 Preview", "中国区", [],
            "https://example.test/fake", "test", "2026-09-16T00:00:00+08:00",
        )
        base = [scanned_record("m1", "M1", "2", "8")]
        listed = self.report(base, [*base, unpriced])
        self.assertEqual(
            [model["model_id"] for model in listed["changes"]["models_added"]],
            ["m2-preview"],
        )
        self.assertEqual(listed["changes"]["models_added"][0]["offers"], [])
        priced = self.report([*base, unpriced], [*base, scanned_record("m2-preview", "M2 Preview", "3", "12")])
        self.assertEqual(priced["changes"]["models_added"], [])
        self.assertEqual(len(priced["changes"]["offers_added"]), 1)

    def test_a_withdrawn_model_keeps_the_price_it_had(self):
        report = self.report(
            [scanned_record("m1", "M1", "2", "8"), scanned_record("m2", "M2", "3", "12")],
            [scanned_record("m1", "M1", "2", "8")],
        )
        removed = report["changes"]["models_removed"]
        self.assertEqual([model["model_id"] for model in removed], ["m2"])
        self.assertEqual(price_lookup(removed[0]["offers"][0], "input")["amount"], "3")

    def test_a_moved_amount_is_reported_with_both_ends(self):
        report = self.report(
            [scanned_record("m1", "M1", "2", "8")],
            [scanned_record("m1", "M1", "1.5", "8")],
        )
        change = report["changes"]["price_changes"][0]
        self.assertEqual((change["type"], change["label"]), ("input", "输入"))
        self.assertEqual(
            change["from"], {"amount": "2", "unit": "CNY_per_million_tokens"}
        )
        self.assertEqual(
            change["to"], {"amount": "1.5", "unit": "CNY_per_million_tokens"}
        )

    def test_a_price_that_did_not_move_is_not_a_change(self):
        report = self.report(
            [scanned_record("m1", "M1", "2", "8")],
            [scanned_record("m1", "M1", "2", "8")],
        )
        self.assertEqual(report["status"], UNCHANGED)
        self.assertEqual(report["changes"]["total"], 0)

    def test_a_new_time_band_is_an_offer_change_not_a_moved_price(self):
        report = self.report(
            [scanned_record("m1", "M1", "2", "8")],
            [
                scanned_offers(
                    "m1",
                    "M1",
                    ("闲时", "闲时", "1", "4"),
                    ("忙时", "忙时", "2", "8"),
                )
            ],
        )
        self.assertEqual(report["changes"]["price_changes"], [])
        self.assertEqual(len(report["changes"]["offers_added"]), 2)
        self.assertEqual(len(report["changes"]["offers_removed"]), 1)

    def test_a_provider_without_a_baseline_is_not_reported_as_unchanged(self):
        report = compare_snapshots(
            None, snapshot_of([scanned_record("m1", "M1", "2", "8")])
        )
        self.assertEqual(report["status"], BASELINE_CREATED)
        self.assertIsNone(report["baseline_at"])
        self.assertEqual(report["changes"]["total"], 0)

    def test_a_requested_but_missing_baseline_is_decided_by_the_diff(self):
        report = compare_snapshots(
            None,
            snapshot_of([scanned_record("m1", "M1", "2", "8")]),
            no_baseline_status=BASELINE_NOT_FOUND,
        )
        self.assertEqual(report["status"], BASELINE_NOT_FOUND)


class DeltaScanTests(unittest.TestCase):
    def test_an_invalid_scan_timestamp_fails_before_any_provider_is_scanned(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            with self.assertRaisesRegex(ValueError, "invalid scan timestamp"):
                scan_providers(
                    [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                    store,
                    captured_at="not-a-timestamp",
                    baseline=parse_baseline_selection("yesterday"),
                )
            self.assertEqual(list(store.iter_history("fake")), [])

    def test_a_direct_scan_rejects_an_invalid_timestamp_before_reading_source(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = ScannedProvider([scanned_record("m1", "M1", "2", "8")])
            with mock.patch.object(
                provider, "catalog_records", wraps=provider.catalog_records
            ) as catalog:
                with self.assertRaisesRegex(ValueError, "invalid scan timestamp"):
                    scan_provider(
                        provider,
                        SnapshotStore(Path(directory)),
                        "not-a-timestamp",
                    )
            catalog.assert_not_called()

    def test_the_first_scan_records_a_baseline_rather_than_no_change(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            report = payload["providers"][0]
            self.assertEqual(report["status"], BASELINE_CREATED)
            self.assertEqual(report["model_count"], 1)
            self.assertIsNotNone(store.read("fake"))

    def test_a_catalogue_containing_only_an_unpriced_model_is_not_empty(self):
        unpriced = make_record(
            "fake", "假渠道", "preview", "Preview", "中国区", [],
            "https://example.test/fake", "test", "2026-09-16T00:00:00+08:00",
        )
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            report = scan_providers(
                [ScannedProvider([unpriced])], store,
                captured_at="2026-09-16T10:00:00+08:00",
            )["providers"][0]
            self.assertEqual(report["status"], BASELINE_CREATED)
            self.assertEqual(report["model_count"], 1)
            self.assertEqual(store.read("fake")["models"]["preview"]["offers"], [])

    def test_a_second_identical_scan_reports_no_change(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            records = [scanned_record("m1", "M1", "2", "8")]
            scan_providers(
                [ScannedProvider(records)],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            payload = scan_providers(
                [ScannedProvider(records)], store, captured_at="2026-09-17T10:00:00+08:00"
            )
            report = payload["providers"][0]
            self.assertEqual(report["status"], UNCHANGED)
            self.assertEqual(report["baseline_at"], "2026-09-16T10:00:00+08:00")

    def test_a_historical_scan_can_rediscover_a_change_after_the_latest_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            original = [scanned_record("m1", "M1", "2", "8")]
            released = [*original, scanned_record("m2", "M2", "3", "12")]
            scan_providers(
                [ScannedProvider(original)],
                store,
                captured_at="2026-09-19T10:00:00+08:00",
            )
            scan_providers(
                [ScannedProvider(released)],
                store,
                captured_at="2026-09-20T10:00:00+08:00",
            )
            quiet = scan_providers(
                [ScannedProvider(released)],
                store,
                captured_at="2026-09-21T10:00:00+08:00",
            )
            recalled = scan_providers(
                [ScannedProvider(released)],
                store,
                captured_at="2026-09-21T11:00:00+08:00",
                baseline=parse_baseline_selection("2026-09-19T23:59:59+08:00"),
            )
            self.assertEqual(quiet["providers"][0]["status"], UNCHANGED)
            self.assertEqual(recalled["providers"][0]["status"], CHANGED)
            self.assertEqual(
                recalled["providers"][0]["changes"]["models_added"][0]["model_id"],
                "m2",
            )

    def test_a_missing_requested_baseline_is_reported_and_current_is_archived(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-22T10:00:00+08:00",
                baseline=parse_baseline_selection("yesterday"),
            )
            self.assertEqual(payload["providers"][0]["status"], BASELINE_NOT_FOUND)
            self.assertEqual(len(list(store.iter_history("fake"))), 1)

    def test_a_failed_scan_keeps_the_baseline_the_next_scan_compares_against(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            failed = scan_providers(
                [ScannedProvider(error=SourceError("offline"))],
                store,
                captured_at="2026-09-17T10:00:00+08:00",
            )
            self.assertEqual(failed["providers"][0]["status"], "source_error")
            self.assertEqual(
                failed["providers"][0]["baseline_at"], "2026-09-16T10:00:00+08:00"
            )
            self.assertEqual(len(list(store.iter_history("fake"))), 1)
            recovered = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "1.5", "8")])],
                store,
                captured_at="2026-09-18T10:00:00+08:00",
            )
            self.assertEqual(recovered["providers"][0]["status"], CHANGED)

    def test_a_scan_that_finds_no_model_keeps_the_baseline_too(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            empty = scan_providers(
                [ScannedProvider([])], store, captured_at="2026-09-17T10:00:00+08:00"
            )
            self.assertEqual(empty["providers"][0]["status"], "empty_scan")
            self.assertEqual(store.read("fake")["captured_at"], "2026-09-16T10:00:00+08:00")

    def test_a_scan_that_loses_all_prices_keeps_the_last_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [
                    ScannedProvider(
                        [
                            scanned_record("m1", "M1", "2", "8"),
                            scanned_record("m2", "M2", "3", "12"),
                        ]
                    )
                ],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            unpriced = [
                make_record(
                    "fake",
                    "假渠道",
                    model_id,
                    model_id.upper(),
                    "中国区",
                    [],
                    "https://example.test/fake",
                    "test",
                    "2026-09-17T00:00:00+08:00",
                )
                for model_id in ("m1", "m2")
            ]
            degraded = scan_providers(
                [ScannedProvider(unpriced)],
                store,
                captured_at="2026-09-17T10:00:00+08:00",
            )
            report = degraded["providers"][0]
            self.assertEqual(report["status"], "source_error")
            self.assertIn("no priced offers were read", report["error"])
            self.assertEqual(store.read("fake")["captured_at"], "2026-09-16T10:00:00+08:00")
            self.assertEqual(len(list(store.iter_history("fake"))), 1)

    def test_an_unexpected_parser_error_hides_internal_text_in_scan_notes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            payload = scan_providers(
                [
                    ScannedProvider(
                        error=TypeError(
                            "list indices must be integers or slices, not NoneType"
                        )
                    )
                ],
                store,
                captured_at="2026-09-17T10:00:00+08:00",
            )
            report = payload["providers"][0]
            self.assertEqual(report["status"], "source_error")
            self.assertIn("price catalogue could not be parsed", report["error"])
            self.assertNotIn("list indices", report["error"])
            self.assertNotIn("NoneType", report["error"])
            self.assertIn("price catalogue could not be parsed", scan_notes(payload))

    def test_the_summary_counts_every_provider_and_every_change(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            payload = scan_providers(
                [
                    ScannedProvider([scanned_record("m1", "M1", "1", "8")]),
                    ScannedProvider(
                        error=SourceError("offline"),
                        provider_id="broken",
                        provider_name="坏渠道",
                    ),
                ],
                store,
                captured_at="2026-09-17T10:00:00+08:00",
            )
            self.assertEqual(
                payload["summary"],
                {
                    "providers": 2,
                    "changed": 1,
                    "unchanged": 0,
                    "baseline_created": 0,
                    "baseline_not_found": 0,
                    "empty_scan": 0,
                    "source_error": 1,
                    "channel_changed": 1,
                    "channel_unchanged": 0,
                    "channel_baseline_created": 0,
                    "channel_baseline_not_found": 0,
                    "channel_empty_scan": 0,
                    "channel_source_error": 1,
                    "models_added": 0,
                    "models_removed": 0,
                    "offers_added": 0,
                    "offers_removed": 0,
                    "price_changes": 1,
                    "amount_moves": 1,
                    "unit_changes": 0,
                    "price_items_added": 0,
                    "price_items_removed": 0,
                    "caption_changes": 0,
                },
            )


class CatalogScanTests(unittest.TestCase):
    def test_the_default_scan_walks_a_catalogue_it_cannot_read_at_once(self):
        records = CountingSource().catalog_records()
        self.assertEqual([record["model_id"] for record in records], ["model-a"])

    def test_a_tabular_adapter_builds_every_model_from_one_document_pass(self):
        adapter = VolcengineAdapter(volc_client())
        self.assertEqual(
            {record["model_id"] for record in adapter.catalog_records()},
            {
                "doubao-seed-2-0-pro-260215",
                "doubao-seed-2-2-turbo-261215",
                "doubao-seedream-5-0-flash-260915",
                "deepseek-v4-1-flash-1214-261214",
                "deepseek-v4-flash-ga-260731",
                "deepseek-v4-pro-preview-260101",
            },
        )

    def test_a_whole_catalogue_is_cached_as_a_single_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheStore(Path(directory))
            source = CountingSource()
            adapter = CachedPriceSource(source, cache)
            self.assertEqual(adapter.catalog_records(), [{"model_id": "model-a"}])
            self.assertEqual(source.calls, 2)
            adapter.catalog_records()
            self.assertEqual(source.calls, 2)
            self.assertEqual(len(list(Path(directory).rglob("*.json"))), 1)


class DeltaRenderingTests(unittest.TestCase):
    def test_an_internal_band_key_is_shown_in_the_vendors_own_words(self):
        self.assertEqual(offering_text("off_peak", {"time_band": "空闲时段"}), "空闲时段")

    def test_a_band_offer_is_not_named_twice(self):
        self.assertEqual(offering_text("闲时", {"time_band": "闲时"}), "闲时")

    def test_an_offer_without_a_band_keeps_its_name_and_conditions(self):
        self.assertEqual(
            offering_text("online_standard", {"context_tier": "输入长度 [0, 32]"}),
            "online_standard；context_tier=输入长度 [0, 32]",
        )

    def test_a_scan_that_moved_nothing_says_only_that_it_ran(self):
        """A scheduled run still reports itself; the catalogue stays out of it."""
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            provider = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8", updated_at="2026-09-14T03:03:07Z")]
            )
            render_scan(store, [provider], "2026-09-15T10:00:00+08:00")
            message = render_scan(store, [provider], "2026-09-16T10:00:00+08:00")
            self.assertIn("1 个渠道共 1 个模型，全部无变化。", message)
            self.assertIn("时间：2026-09-16 10:00（UTC+8）", message)
            self.assertNotIn("【模型能力】", message)
            self.assertNotIn("【模型价格】", message)

    def test_a_channel_that_moved_lists_what_moved(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            render_scan(
                store,
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                "2026-09-15T10:00:00+08:00",
            )
            report = render_scan(
                store,
                [
                    ScannedProvider(
                        [
                            scanned_record("m1", "M1", "1", "8"),
                            scanned_record("m2", "M2", "3", "12"),
                        ]
                    )
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn("新增模型（1）", report)
            self.assertIn("输入 3 元/百万 tokens", report)
            self.assertIn("2 元/百万 tokens → 1 元/百万 tokens", report)

    def test_a_failed_channel_is_named_in_the_delivery_note_with_its_kept_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            store.write(
                "broken",
                snapshot_of([scanned_record("m1", "M1", "2", "8")], "2026-09-15T10:00:00+08:00"),
            )
            payload = scan_providers(
                [
                    ScannedProvider(
                        error=SourceError("official document changed shape"),
                        provider_id="broken",
                        provider_name="坏渠道",
                    )
                ],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            self.assertNotIn("坏渠道", scan_message(payload))
            notes = scan_notes(payload)
            self.assertIn("坏渠道", notes)
            self.assertIn("来源解析失败", notes)
            self.assertIn("official document changed shape", notes)
            self.assertIn(
                "最近一次成功基线 2026-09-15 10:00（UTC+8） 及历史归档均保留",
                notes,
            )

    def test_a_baseline_run_says_how_many_models_it_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            self.assertIn("1 个本次未纳入", scan_message(payload))
            self.assertIn(
                "记录 1 个模型，下次扫描起参与对比", scan_notes(payload)
            )

    def test_a_historical_scan_names_the_requested_period_and_actual_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-21T20:00:00+08:00",
            )
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "1", "8")])],
                store,
                captured_at="2026-09-22T10:00:00+08:00",
                baseline=parse_baseline_selection("yesterday"),
            )
            message = scan_message(payload)
            self.assertIn(
                "主题：全渠道模型与计费变化（与昨天最后一次基线相比）", message
            )
            self.assertIn("对比基线：2026-09-21 20:00（UTC+8）", message)

    def test_yesterday_first_report_uses_earliest_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            for captured_at, input_amount in (
                ("2026-09-21T09:00:00+08:00", "1"),
                ("2026-09-21T20:00:00+08:00", "2"),
            ):
                store.write(
                    "fake",
                    snapshot_of(
                        [scanned_record("m1", "M1", input_amount, "8")],
                        captured_at,
                    ),
                )
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-22T10:00:00+08:00",
                baseline=parse_baseline_selection("yesterday-first"),
            )
            self.assertEqual(payload["providers"][0]["baseline_at"], "2026-09-21T09:00:00+08:00")
            self.assertEqual(payload["providers"][0]["status"], CHANGED)
            self.assertIn(
                "主题：全渠道模型与计费变化（与昨天最早一次基线相比）",
                scan_message(payload),
            )

    def test_a_missing_historical_baseline_is_not_presented_as_a_first_run(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                SnapshotStore(Path(directory)),
                captured_at="2026-09-22T10:00:00+08:00",
                baseline=parse_baseline_selection("last-month"),
            )
            message = scan_message(payload)
            self.assertIn("1 个本次未纳入", message)
            self.assertNotIn("未找到匹配的历史基线", message)
            self.assertNotIn("首次建立基线", message)
            notes = scan_notes(payload)
            self.assertIn("未找到匹配的历史基线", notes)
            self.assertIn("本次扫描已归档", notes)

    def test_differing_channel_baselines_stay_one_fact_line(self):
        self.assertEqual(
            compared_baseline_lines([
                {"status": CHANGED, "baseline_at": "2026-09-21T09:00:00+08:00"},
                {"status": UNCHANGED, "baseline_at": "2026-09-21T20:00:00+08:00"},
            ]),
            [
                "对比基线：各渠道不同（最早 2026-09-21 09:00（UTC+8），"
                "最晚 2026-09-21 20:00（UTC+8））。"
            ],
        )


class MomentFormattingTests(unittest.TestCase):
    def test_an_offset_is_written_the_way_a_person_says_it(self):
        self.assertEqual(
            format_moment("2026-09-16T13:37:04+08:00"), "2026-09-16 13:37（UTC+8）"
        )

    def test_a_zulu_stamp_keeps_the_moment_it_names(self):
        self.assertEqual(
            format_moment("2026-09-14T18:48:39Z"), "2026-09-14 18:48（UTC+0）"
        )

    def test_a_half_hour_offset_keeps_its_minutes(self):
        self.assertEqual(
            format_moment("2026-09-16T13:37:00+05:30"), "2026-09-16 13:37（UTC+5:30）"
        )

    def test_a_stamp_this_parser_cannot_read_is_passed_through(self):
        self.assertEqual(format_moment("2026年9月16日更新"), "2026年9月16日更新")

    def test_a_date_only_stamp_does_not_invent_midnight(self):
        self.assertEqual(format_moment("2026-09-16"), "2026-09-16")

    def test_an_absent_stamp_reads_as_unknown(self):
        self.assertEqual(format_moment(None), "未知")


class DetectionReportTests(unittest.TestCase):
    """What the scan report says, and in what order it says it."""

    def test_standard_tiers_remain_distinct_and_other_offers_are_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            render_scan(
                store,
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                "2026-09-15T10:00:00+08:00",
            )
            new = scanned_record("m2", "M2", "1", "5", offer="standard")
            short = new["offers"][0]
            short["conditions"] = {"service_tier": "standard", "context_tier": "短"}
            long = {
                **short,
                "conditions": {"service_tier": "standard", "context_tier": "长"},
                "prices": [
                    price_item("input", "输入", "2", "CNY_per_million_tokens"),
                    price_item("output", "输出", "8", "CNY_per_million_tokens"),
                ],
            }
            fast = {**short, "name": "fast", "conditions": {"service_tier": "fast"}}
            batch = {**short, "name": "batch", "conditions": {"service_tier": "batch"}}
            new["offers"] = [fast, short, long, batch]
            report = render_scan(
                store,
                [ScannedProvider([scanned_record("m1", "M1", "2", "8"), new])],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn("context_tier=短", report)
            self.assertIn("context_tier=长", report)
            self.assertIn("输入 1 元/百万 tokens", report)
            self.assertIn("输入 2 元/百万 tokens", report)
            self.assertNotIn("fast", report)
            self.assertNotIn("batch", report)
            self.assertNotIn("渠道概览", report)
            self.assertNotIn("渠道定价来源", report)

    def test_a_new_unpriced_model_appears_with_unknown_price(self):
        unpriced = make_record(
            "fake", "假渠道", "preview", "Preview", "中国区", [],
            "https://example.test/fake", "test", "2026-09-16T00:00:00+08:00",
        )
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            render_scan(store, [ScannedProvider([scanned_record("m1", "M1", "2", "8")])], "2026-09-15T10:00:00+08:00")
            message = render_scan(
                store,
                [ScannedProvider([scanned_record("m1", "M1", "2", "8"), unpriced])],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn("新增模型（1）", message)
            self.assertIn("Preview（preview）：价格未知", message)

    def test_new_standard_offer_includes_its_amounts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            original = scanned_record("m1", "M1", "1", "5", offer="standard")
            original["offers"][0]["conditions"] = {"context_tier": "短"}
            render_scan(store, [ScannedProvider([original])], "2026-09-15T10:00:00+08:00")
            updated = scanned_record("m1", "M1", "1", "5", offer="standard")
            updated["offers"][0]["conditions"] = {"context_tier": "短"}
            updated["offers"].append(
                {
                    "name": "standard",
                    "conditions": {"context_tier": "长"},
                    "prices": [price_item("input", "输入", "2", "CNY_per_million_tokens")],
                }
            )
            report = render_scan(
                store, [ScannedProvider([updated])], "2026-09-16T10:00:00+08:00"
            )
            self.assertIn("新增计费方式（1）", report)
            self.assertIn("standard；context_tier=长 — 输入 2 元/百万 tokens", report)

    def test_nonstandard_price_change_is_counted_without_showing_its_price(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            render_scan(
                store,
                [ScannedProvider([
                    scanned_offers(
                        "m1", "M1", ("standard", None, "1", "5"),
                        ("fast", None, "2", "10"),
                    )
                ])],
                "2026-09-15T10:00:00+08:00",
            )
            report = render_scan(
                store,
                [ScannedProvider([
                    scanned_offers(
                        "m1", "M1", ("standard", None, "1", "5"),
                        ("fast", None, "3", "10"),
                    )
                ])],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertNotIn("【模型价格】", report)
            self.assertIn("假渠道：有变化；价格变化 1。", report)

    def test_the_report_opens_with_its_title_and_the_time_it_scanned(self):
        with tempfile.TemporaryDirectory() as directory:
            report = render_scan(
                SnapshotStore(Path(directory)),
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                "2026-09-16T13:37:00+08:00",
            )
            self.assertTrue(report.startswith("模型价格自动检测\n"))
            self.assertIn("时间：2026-09-16 13:37（UTC+8）。", report)
            self.assertIn("主题：全渠道模型与计费变化。", report)

    def test_one_line_states_the_scan_before_the_channels_are_read(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            moved = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="moved",
                provider_name="动了的渠道",
            )
            quiet = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="quiet",
                provider_name="没动的渠道",
            )
            render_scan(store, [moved, quiet], "2026-09-15T10:00:00+08:00")
            report = render_scan(
                store,
                [
                    ScannedProvider(
                        [scanned_record("m1", "M1", "1", "8")],
                        provider_id="moved",
                        provider_name="动了的渠道",
                    ),
                    quiet,
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn(
                "【渠道结论】\n\n2 个渠道共 2 个模型：1 个有变化，1 个无变化，0 个本次未纳入。",
                report,
            )
            self.assertLess(report.index("【模型价格】"), report.index("【渠道结论】"))

    def test_a_failed_channel_is_counted_and_kept_in_the_delivery_note(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            working = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8", updated_at="2026-09-14T03:03:07Z")],
                provider_id="ok",
                provider_name="好渠道",
            )
            scan_providers([working], store, captured_at="2026-09-15T10:00:00+08:00")
            payload = scan_providers(
                [
                    working,
                    ScannedProvider(
                        error=SourceError("offline"),
                        provider_id="bad",
                        provider_name="坏渠道",
                    ),
                ],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            report = scan_message(payload)
            self.assertIn("好渠道", report)
            self.assertIn("无变化：好渠道。", report)
            self.assertIn("1 个本次未纳入", report)
            self.assertNotIn("坏渠道", report)
            self.assertIn("坏渠道：来源解析失败；offline。", scan_notes(payload))

    def test_a_source_without_an_official_stamp_keeps_the_comparison_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            provider = ScannedProvider([scanned_record("m1", "M1", "2", "8")])
            render_scan(store, [provider], "2026-09-15T10:00:00+08:00")
            # Force the expanded report while this provider itself stays unchanged.
            report = render_scan(
                store,
                [
                    provider,
                    ScannedProvider(
                        error=SourceError("offline"),
                        provider_id="bad",
                        provider_name="坏渠道",
                    ),
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn(
                "对比基线：2026-09-15 10:00（UTC+8）。",
                report,
            )

    def test_a_channel_that_moved_is_listed_before_the_quiet_ones(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            moved = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="moved",
                provider_name="动了的渠道",
            )
            quiet = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="quiet",
                provider_name="没动的渠道",
            )
            render_scan(store, [quiet, moved], "2026-09-15T10:00:00+08:00")
            report = render_scan(
                store,
                [
                    quiet,
                    ScannedProvider(
                        [scanned_record("m1", "M1", "1", "8")],
                        provider_id="moved",
                        provider_name="动了的渠道",
                    ),
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertLess(report.index("动了的渠道"), report.index("没动的渠道"))

    def test_a_channel_that_held_still_has_no_block_of_its_own(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            quiet = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="quiet",
                provider_name="没动的渠道",
            )
            moved = ScannedProvider(
                [scanned_record("m1", "M1", "2", "8")],
                provider_id="moved",
                provider_name="动了的渠道",
            )
            render_scan(store, [quiet, moved], "2026-09-15T10:00:00+08:00")
            report = render_scan(
                store,
                [
                    quiet,
                    ScannedProvider(
                        [scanned_record("m1", "M1", "2", "8"), scanned_record("m2", "M2", "3", "12")],
                        provider_id="moved",
                        provider_name="动了的渠道",
                    ),
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn("没动的渠道", report)
            detail = report.split("【模型价格】")[1].split("【渠道结论】")[0]
            self.assertIn("1. 动了的渠道", detail)
            self.assertNotIn("没动的渠道", detail)

    def test_a_channel_entry_says_what_moved_rather_than_only_that_something_did(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            render_scan(
                store,
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                "2026-09-15T10:00:00+08:00",
            )
            report = render_scan(
                store,
                [
                    ScannedProvider(
                        [
                            scanned_record("m1", "M1", "1", "8"),
                            scanned_record("m2", "M2", "3", "12"),
                        ]
                    )
                ],
                "2026-09-16T10:00:00+08:00",
            )
            self.assertIn("假渠道：有变化；新增模型 1；价格变化 1。", report)

    def test_the_scan_closes_with_what_its_channels_add_up_to(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SnapshotStore(Path(directory))
            scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                store,
                captured_at="2026-09-15T10:00:00+08:00",
            )
            payload = scan_providers(
                [
                    ScannedProvider(
                        [scanned_record("m1", "M1", "1", "8"), scanned_record("m2", "M2", "3", "12")]
                    ),
                    ScannedProvider(
                        error=SourceError("offline"),
                        provider_id="bad",
                        provider_name="坏渠道",
                    ),
                ],
                store,
                captured_at="2026-09-16T10:00:00+08:00",
            )
            report = scan_message(payload)
            self.assertIn("【渠道结论】", report)
            self.assertIn("1 个有变化，0 个无变化，1 个本次未纳入", report)
            self.assertNotIn("坏渠道", report)
            self.assertIn("坏渠道：来源解析失败；offline。", scan_notes(payload))
            self.assertGreater(report.index("【渠道结论】"), report.index("【模型价格】"))

    def test_the_scan_omits_its_skill_update_check(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = scan_providers(
                [ScannedProvider([scanned_record("m1", "M1", "2", "8")])],
                SnapshotStore(Path(directory)),
                captured_at="2026-09-16T13:37:00+08:00",
            )
            payload["skill_update"] = {
                "status": "up_to_date",
                "checked_at": "2026-09-16T13:37:00+08:00",
            }
            report = scan_message(payload)
            self.assertNotIn("Skill 更新检查", report)
            self.assertNotIn("当前 skill 已是远端版本", report)


class BillingUnitTests(unittest.TestCase):
    """Prices a vendor bills in something other than tokens.

    A video model billed per second, an image model billed per picture, and a
    speech model billed per character are all models with prices, and each keeps
    the unit its vendor published rather than being restated as a token rate.
    """

    def openai(self, markdown):
        return OpenAIAdapter(MappingClient({OPENAI_MARKDOWN_URL: markdown}))

    def test_openai_reads_images_audio_and_transcription_in_their_own_units(self):
        markdown = """### Image generation models

Standard


### Grouped Pricing Table data
| Model | Modality | Input | Cached input | Output |
| --- | --- | --- | --- | --- |
| gpt-image-test | Image | $8.00 | $2.00 | $30.00 |
| gpt-image-test | Text | $5.00 | $1.25 | - |

Batch


### Grouped Pricing Table data
| Model | Modality | Input | Cached input | Output |
| --- | --- | --- | --- | --- |
| gpt-image-test | Image | $4.00 | $1.00 | $15.00 |

Realtime and audio generation models


### Grouped Pricing Table data
| Model | Modality | Input | Cached input | Output / cost |
| --- | --- | --- | --- | --- |
| tts-test | Text | $15.00 / 1M characters | - | - |

Transcription models


### Grouped Pricing Table data
| Model | Use case | Input | Output | Estimated cost |
| --- | --- | --- | --- | --- |
| whisper-test | Transcription | - | - | $0.006 / minute |

GPT-Live sessions


### Pricing Table data
| Model | Price per minute |
| --- | --- |
| gpt-live-test | $0.05 |
"""
        adapter = self.openai(markdown)
        # One model, two price lists: the batch rate is another offer, not a
        # replacement for the standard one.
        image = adapter.query("gpt-image-test")[0]
        # The image and text charges are different offers, and the batch list is a
        # third: none of them replaces another.
        self.assertEqual(
            [(offer["name"], offer["conditions"]["Modality"]) for offer in image["offers"]],
            [("standard", "Image"), ("standard", "Text"), ("batch", "Image")],
        )
        self.assertEqual(price_lookup(image["offers"][2], "input")["amount"], "4.00")
        tts = adapter.query("tts-test")[0]
        self.assertEqual(
            tts["offers"][0]["prices"][0]["unit"], "USD_per_million_characters"
        )
        whisper = adapter.query("whisper-test")[0]
        self.assertEqual(whisper["offers"][0]["prices"][0]["unit"], "USD_per_minute")
        live = adapter.query("gpt-live-test")[0]
        self.assertEqual(live["offers"][0]["prices"][0]["unit"], "USD_per_minute")

    def test_openai_does_not_price_a_tool_or_a_training_run_as_a_model(self):
        markdown = """Tools


### Grouped Pricing Table data
| Tool | Details | Pricing |
| --- | --- | --- |
| Web search | Web search (all models) | $10.00 / 1k calls |

Finetuning


### Pricing Table data
| Model | Training | Input | Cached input | Output |
| --- | --- | --- | --- | --- |
| o4-mini-snapshot | $100.00 / hour | $4.00 | $1.00 | $16.00 |
"""
        adapter = self.openai(markdown)
        self.assertEqual(adapter.list_models(), [])

    def test_google_prices_a_video_family_one_variant_at_a_time(self):
        markdown = """## Veo Test

*[`veo-test-generate`](https://example.test/a), [`veo-test-fast-generate`](https://example.test/b)*

|   | Free Tier | Paid Tier, per second in USD |
|---|---|---|
| Veo Test Standard video with audio price (default) | Not available | $0.40 (720p and 1080p) $0.60 (4k) |
| Veo Test Fast video with audio price (default) | Not available | $0.10 (720p) |
| Used to improve our products | [Yes](https://example.test/t) | [No](https://example.test/t) |
"""
        adapter = GeminiAdapter(MappingClient({GEMINI_MARKDOWN_URL: markdown}))
        default = adapter.query("veo-test-generate")[0]
        fast = adapter.query("veo-test-fast-generate")[0]
        self.assertEqual(
            [
                (price["amount"], price["unit"], offer["conditions"]["price_scope"])
                for offer in default["offers"]
                for price in offer["prices"]
            ],
            [
                ("0.40", "USD_per_second", "(720p and 1080p)"),
                ("0.60", "USD_per_second", "(4k)"),
            ],
        )
        self.assertEqual(
            [price["amount"] for offer in fast["offers"] for price in offer["prices"]],
            ["0.10"],
        )

    def test_google_prices_a_song_and_keeps_each_equivalent_unit(self):
        markdown = """## Lyria Test

*[`lyria-test`](https://example.test/c)*

|   | Free Tier | Paid Tier, per request in USD |
|---|---|---|
| Lyria Test (Full Song) | Not available | $0.08 per song |

## Image Test

*[`image-test`](https://example.test/d)*

### Standard

|   | Free Tier | Paid Tier, per 1M tokens in USD |
|---|---|---|
| Input price | Not available | $0.50 per image |
| Audio input price | Free of charge | $6.50 ($0.00016 per second) |
| Output price | Not available | $3 (text and thinking) Equivalent to $0.045 per 1K image |
"""
        adapter = GeminiAdapter(MappingClient({GEMINI_MARKDOWN_URL: markdown}))
        song = adapter.query("lyria-test")[0]
        self.assertEqual(
            [
                (price["amount"], price["unit"])
                for offer in song["offers"]
                for price in offer["prices"]
            ],
            [("0.08", "USD_per_song")],
        )
        image = adapter.query("image-test")[0]
        units = {
            price["label"]: (price["amount"], price["unit"])
            for offer in image["offers"]
            for price in offer["prices"]
        }
        # A cell that is nothing but a rate in another unit prices that unit.
        self.assertEqual(units["Input price"], ("0.50", "USD_per_image"))
        # A rate the page restates in another unit is kept in both.
        self.assertEqual(units["Audio input price（per second）"], ("0.00016", "USD_per_second"))
        self.assertEqual(
            units["Output price（Equivalent to 1K image）"], ("0.045", "USD_per_image")
        )

    def test_kimi_batch_is_a_service_tier_of_the_model_it_discounts(self):
        adapter = KimiAdapter(
            MappingClient(
                {
                    KIMI_INDEX_URL: KIMI_INDEX,
                    "https://platform.kimi.com/docs/pricing/chat": KIMI_CHAT,
                    "https://platform.kimi.com/docs/pricing/batch": KIMI_BATCH,
                }
            )
        )
        record = adapter.query("kimi-k3")[0]
        self.assertEqual([offer["name"] for offer in record["offers"]], ["online_standard", "batch"])
        self.assertEqual(price_lookup(record["offers"][1], "output")["amount"], "60.00")
        self.assertEqual(record["offers"][1]["conditions"]["service_tier"], "batch")



class SnapshotPriceDisplayTests(unittest.TestCase):
    def test_a_snapshot_keeps_the_vendors_own_price_wording(self):
        record = make_record(
            "fake", "假渠道", "m1", "M1", "中国区",
            [{
                "name": "standard", "conditions": {},
                "prices": [price_item(
                    "input", "输入", "0.000125", "/ 1,000 count",
                    display="$0.000125 / 1,000 count",
                )],
            }],
            "https://example.test/fake", "test", "2026-09-16T00:00:00+08:00",
        )
        price = snapshot_of([record])["models"]["m1"]["offers"][0]["prices"][0]
        self.assertEqual(price["display"], "$0.000125 / 1,000 count")


if __name__ == "__main__":
    unittest.main()


OPENROUTER_MODELS_JSON = json.dumps(
    {
        "data": [
            {
                "id": "anthropic/claude-sonnet-5.5",
                "name": "Anthropic: Claude Sonnet 5.5",
                "created": 1790618686,
                "description": "A Sonnet-class model for everyday work.",
                "context_length": 1000000,
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                    "tokenizer": "Claude",
                },
                "pricing": {
                    "prompt": "0.000002",
                    "completion": "0.00001",
                    "input_cache_read": "0.0000002",
                    "web_search": "0.01",
                },
                "top_provider": {"max_completion_tokens": 128000},
                "supported_parameters": ["tools"],
            },
            {
                "id": "anthropic/claude-sonnet-5.5:batch",
                "name": "Anthropic: Claude Sonnet 5.5 (batch)",
                "canonical_slug": "anthropic/claude-sonnet-5.5-20260928",
                "pricing": {"prompt": "0.000001", "completion": "0.000005"},
                "architecture": {"output_modalities": ["text"]},
            },
            {
                "id": "qwen/qwen3.8-27b:free",
                "name": "Qwen: Qwen3.8 27B (free)",
                "description": "An open-weight model from Qwen.",
                "architecture": {"output_modalities": ["text"]},
                "pricing": {"prompt": "0", "completion": "0"},
            },
            {
                "id": "openrouter/auto",
                "name": "Auto Router",
                "description": "Routes a request to the best model for it.",
                "architecture": {"output_modalities": ["text"]},
                "pricing": {"prompt": "-1", "completion": "-1"},
            },
            {
                "id": "~openai/gpt-latest",
                "name": "OpenAI: GPT (latest)",
                "alias_target": {"slug": "openai/gpt-6-sol", "name": "GPT-6 Sol"},
                "architecture": {"output_modalities": ["text"]},
                "pricing": {"prompt": "0.000002", "completion": "0.00001"},
            },
            {
                "id": "openai/gpt-6-sol",
                "name": "OpenAI: GPT-6 Sol",
                "description": "A frontier model from OpenAI.",
                "expiration_date": "2026-11-11",
                "context_length": 272000,
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "pricing": {
                    "prompt": "0.000004",
                    "completion": "0.000015",
                    "overrides": [
                        {
                            "min_prompt_tokens": 272000,
                            "prompt": "0.000008",
                            "completion": "0.00003",
                        }
                    ],
                },
            },
            {
                "id": "tencent/hy3",
                "name": "Tencent: Hunyuan 3",
                "description": "A model billed by the hour of the day.",
                "architecture": {"output_modalities": ["text"]},
                "pricing": {
                    "prompt": "0.0000000825",
                    "completion": "0.00000033",
                    "overrides": [
                        {
                            "utc_start": 0,
                            "utc_end": 1600,
                            "prompt": "0.000000132",
                            "completion": "0.000000528",
                        },
                        {
                            "utc_start": 1600,
                            "utc_end": 0,
                            "prompt": "0.0000000825",
                            "completion": "0.00000033",
                        },
                    ],
                },
            },
            {
                "id": "x-ai/grok-imagine-image-2.0",
                "name": "xAI: Grok Imagine Image 2.0",
                "description": "An image model billed per picture and per image token.",
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["image"],
                },
                "pricing": {
                    "prompt": "0",
                    "completion": "0",
                    "image": "0.01",
                    "image_token": "0.00000958083832335329",
                    "image_output": "0.00000958083832335329",
                },
            },
            {
                "id": "alibaba/wan-3.0",
                "name": "Alibaba: Wan 3.0",
                "description": "A video generation model from Alibaba.",
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["video"],
                },
                "pricing": {"prompt": "0", "completion": "0"},
            },
        ]
    }
)

OPENROUTER_VIDEOS_JSON = json.dumps(
    {
        "data": [
            {
                "id": "alibaba/wan-3.0",
                "pricing_skus": {
                    "duration_seconds_480p": "0.05",
                    "duration_seconds_1080p": "0.2",
                },
            },
            {
                "id": "runway/aleph-2",
                "pricing_skus": {
                    "cents_per_second_output": "28",
                    "minimum_cents_per_generation": "56",
                },
            },
            {
                "id": "bytedance/seedance-2.5",
                "pricing_skus": {"video_tokens": "0.0000035"},
            },
            {
                "id": "black-forest-labs/flux-video-upscale",
                "pricing_skus": {"cents_per_megapixel_second_creative": "10.5"},
            },
        ]
    }
)


def openrouter_adapter(models=OPENROUTER_MODELS_JSON, videos=OPENROUTER_VIDEOS_JSON):
    return OpenRouterAdapter(
        MappingClient(
            {OPENROUTER_MODELS_URL: models, OPENROUTER_VIDEOS_URL: videos}
        )
    )


class OpenRouterAdapterTests(unittest.TestCase):
    def test_both_documents_are_read_once_and_aliases_are_left_out(self):
        client = MappingClient(
            {
                OPENROUTER_MODELS_URL: OPENROUTER_MODELS_JSON,
                OPENROUTER_VIDEOS_URL: OPENROUTER_VIDEOS_JSON,
            }
        )
        models = OpenRouterAdapter(client).list_models()
        self.assertEqual(client.requests, [OPENROUTER_MODELS_URL, OPENROUTER_VIDEOS_URL])
        self.assertNotIn("~openai/gpt-latest", models)
        self.assertIn("openai/gpt-6-sol", models)

    def test_a_per_token_rate_is_restated_per_million_tokens(self):
        offer = openrouter_adapter().query("anthropic/claude-sonnet-5.5")[0]["offers"][0]
        self.assertEqual(price_lookup(offer, "input")["amount"], "2")
        self.assertEqual(price_lookup(offer, "output")["amount"], "10")
        self.assertEqual(price_lookup(offer, "cache_hit")["amount"], "0.2")
        self.assertEqual(price_lookup(offer, "input")["unit"], "USD_per_million_tokens")

    def test_a_search_charge_stays_a_charge_per_search(self):
        offer = openrouter_adapter().query("anthropic/claude-sonnet-5.5")[0]["offers"][0]
        search = price_lookup(offer, "web_search")
        self.assertEqual(search["amount"], "0.01")
        self.assertEqual(search["unit"], "USD_per_request")

    def test_a_batch_id_prices_a_tier_of_the_model_it_belongs_to(self):
        record = openrouter_adapter().query("anthropic/claude-sonnet-5.5")[0]
        self.assertEqual(record["model_id"], "anthropic/claude-sonnet-5.5")
        self.assertEqual([offer["name"] for offer in record["offers"]], ["pay_as_you_go", "batch"])
        self.assertEqual(record["offers"][1]["conditions"]["service_tier"], "batch")
        self.assertEqual(price_lookup(record["offers"][1], "input")["amount"], "1")

    def test_a_query_naming_the_batch_id_reads_the_model_it_belongs_to(self):
        record = openrouter_adapter().query("anthropic/claude-sonnet-5.5:batch")[0]
        self.assertEqual(record["model_id"], "anthropic/claude-sonnet-5.5")
        self.assertEqual(len(record["offers"]), 2)

    def test_a_free_entry_is_listed_with_its_state_and_no_price(self):
        record = openrouter_adapter().query("qwen/qwen3.8-27b:free")[0]
        self.assertEqual(record["model_id"], "qwen/qwen3.8-27b:free")
        self.assertEqual(record["offers"], [])
        self.assertEqual(record["pricing_state"], "free")

    def test_a_router_whose_charge_depends_on_what_it_picks_states_that(self):
        record = openrouter_adapter().query("openrouter/auto")[0]
        self.assertEqual(record["offers"], [])
        self.assertEqual(record["pricing_state"], "varies")

    def test_a_long_prompt_rate_is_an_offer_of_its_own(self):
        record = openrouter_adapter().query("openai/gpt-6-sol")[0]
        standard, long_context = record["offers"]
        self.assertEqual(price_lookup(standard, "input")["amount"], "4")
        self.assertEqual(
            long_context["conditions"]["context_tier"], "min_prompt_tokens > 272000"
        )
        self.assertEqual(price_lookup(long_context, "input")["amount"], "8")

    def test_a_daily_window_prices_the_model_without_offering_the_current_rate_twice(self):
        record = openrouter_adapter().query("tencent/hy3")[0]
        self.assertEqual(
            [offer["name"] for offer in record["offers"]],
            ["UTC 00:00–16:00", "UTC 16:00–00:00"],
        )
        self.assertEqual(price_lookup(record["offers"][0], "input")["amount"], "0.132")
        self.assertEqual(price_lookup(record["offers"][1], "input")["amount"], "0.0825")
        self.assertEqual(
            record["time_bands"]["window"], "UTC 00:00–16:00；UTC 16:00–00:00"
        )

    def test_video_rates_come_from_the_video_document(self):
        record = openrouter_adapter().query("alibaba/wan-3.0")[0]
        offer = record["offers"][0]
        self.assertEqual(offer["conditions"]["output_modality"], "video")
        amounts = {
            price["label"]: price["amount"] for price in offer["prices"]
        }
        self.assertEqual(amounts["duration_seconds（480p）"], "0.05")
        self.assertEqual(price_lookup(offer, "output_video")["unit"], "USD_per_second")

    def test_a_rate_published_in_cents_is_converted_to_dollars(self):
        record = openrouter_adapter().query("runway/aleph-2")[0]
        offer = record["offers"][0]
        amounts = {price["label"]: price["amount"] for price in offer["prices"]}
        self.assertEqual(amounts["cents_per_second_output"], "0.28")
        self.assertEqual(amounts["minimum_cents_per_generation"], "0.56")

    def test_a_video_token_rate_keeps_the_measure_the_vendor_bills(self):
        record = openrouter_adapter().query("bytedance/seedance-2.5")[0]
        self.assertEqual(record["model_id"], "bytedance/seedance-2.5")
        price = price_lookup(record["offers"][0], "output_video_token")
        self.assertEqual(price["amount"], "3.5")
        self.assertEqual(price["unit"], "USD_per_million_video_tokens")

    def test_a_megapixel_second_rate_keeps_its_own_measure(self):
        record = openrouter_adapter().query("black-forest-labs/flux-video-upscale")[0]
        price = record["offers"][0]["prices"][0]
        self.assertEqual(price["amount"], "0.105")
        self.assertEqual(price["unit"], "USD_per_megapixel_second")

    def test_a_picture_rate_is_read_per_picture_only_when_the_token_rate_is_published(self):
        offer = openrouter_adapter().query("x-ai/grok-imagine-image-2.0")[0]["offers"][0]
        units = {
            price["unit"]: price["amount"]
            for price in offer["prices"]
            if price["type"] == "input_image"
        }
        self.assertEqual(units["USD_per_image"], "0.01")
        self.assertEqual(units["USD_per_million_tokens"], "9.58083832335329")

    def test_an_entry_that_publishes_only_token_rates_keeps_image_input_per_token(self):
        models = json.loads(OPENROUTER_MODELS_JSON)
        entry = next(m for m in models["data"] if m["id"] == "openai/gpt-6-sol")
        entry["pricing"]["image"] = "0.00000025"
        record = openrouter_adapter(json.dumps(models)).query("openai/gpt-6-sol")[0]
        image = next(
            price
            for price in record["offers"][0]["prices"]
            if price["type"] == "input_image"
        )
        self.assertEqual(image["amount"], "0.25")
        self.assertEqual(image["unit"], "USD_per_million_tokens")

    def test_the_catalogue_covers_both_documents(self):
        keys = {
            record["model_id"] for record in openrouter_adapter().catalog_records()
        }
        self.assertEqual(
            keys,
            {
                "anthropic/claude-sonnet-5.5",
                "qwen/qwen3.8-27b:free",
                "openrouter/auto",
                "openai/gpt-6-sol",
                "tencent/hy3",
                "x-ai/grok-imagine-image-2.0",
                "alibaba/wan-3.0",
                "runway/aleph-2",
                "bytedance/seedance-2.5",
                "black-forest-labs/flux-video-upscale",
            },
        )

    def test_a_payload_without_models_is_a_source_error(self):
        with self.assertRaises(SourceError):
            openrouter_entries(MappingClient({OPENROUTER_MODELS_URL: "{}"}))


KLING_IMAGE_MARKDOWN = """# 图片

## Pricing Table

| 模型 | 功能 | 画质 | 价格 |
| --- | --- | --- | --- |
| Kling Image 3.0 | 文生图、图生图 | 1K、2K | 8积分（¥0.2）/张 |
| Kling Image 3.0 Omni | 文生图、图生图 | 4K | 16积分（¥0.4）/张 |
| 通用 | 智能补全主体图 | 1K | 20积分（¥0.5）/次 |
"""

KLING_VIDEO_MARKDOWN = """# 视频

## Pricing Table

| 模型 | 计费方式 | 功能 | 价格（720P） | 价格（1080P） | 价格（4K） |
| --- | --- | --- | --- | --- | --- |
| Kling 3.0 Turbo | 按秒收费 | 有声 | 0.8积分（¥0.8）/秒 | 1.0积分（¥1.0）/秒 | - |
| Kling 3.0 | 按秒收费 | 无声 | 0.6积分（¥0.6）/秒 | 0.8积分（¥0.8）/秒 | 3.0积分（¥3.0）/秒 |
| 对口型 | 按每5秒收费 | 对口型 | 0.5积分（¥0.5）/5秒 | - | - |
"""


class KlingAdapterTests(unittest.TestCase):
    def adapter(self):
        return KlingAdapter(
            MappingClient(
                {
                    KLING_IMAGE_URL: KLING_IMAGE_MARKDOWN,
                    KLING_VIDEO_URL: KLING_VIDEO_MARKDOWN,
                }
            )
        )

    def test_both_price_pages_are_read_once(self):
        client = MappingClient(
            {
                KLING_IMAGE_URL: KLING_IMAGE_MARKDOWN,
                KLING_VIDEO_URL: KLING_VIDEO_MARKDOWN,
            }
        )
        models = KlingAdapter(client).list_models()
        self.assertEqual(client.requests, [KLING_IMAGE_URL, KLING_VIDEO_URL])
        self.assertEqual(
            models,
            ["kling-3.0", "kling-3.0-turbo", "kling-image-3.0", "kling-image-3.0-omni", "对口型", "通用"],
        )

    def test_a_credit_price_keeps_the_credit_the_vendor_deducts(self):
        price = self.adapter().query("kling-image-3.0")[0]["offers"][0]["prices"][0]
        self.assertEqual(price["amount"], "8")
        self.assertEqual(price["unit"], "积分/张")
        self.assertEqual(price["display"], "8积分/张")

    def test_each_resolution_is_its_own_price(self):
        offer = self.adapter().query("kling-3.0")[0]["offers"][0]
        self.assertEqual(
            [(price["label"], price["amount"]) for price in offer["prices"]],
            [("价格（720P）", "0.6"), ("价格（1080P）", "0.8"), ("价格（4K）", "3.0")],
        )

    def test_a_resolution_the_page_does_not_quote_prices_nothing(self):
        offer = self.adapter().query("kling-3.0-turbo")[0]["offers"][0]
        self.assertEqual(
            [price["label"] for price in offer["prices"]],
            ["价格（720P）", "价格（1080P）"],
        )

    def test_the_function_a_row_charges_for_names_its_offer(self):
        record = self.adapter().query("kling-image-3.0-omni")[0]
        self.assertEqual(record["offers"][0]["name"], "文生图、图生图")
        self.assertNotIn("功能", record["offers"][0]["conditions"])

    def test_the_platform_capabilities_the_page_prices_are_kept(self):
        record = self.adapter().query("通用")[0]
        self.assertEqual(record["offers"][0]["name"], "智能补全主体图")
        self.assertEqual(record["offers"][0]["prices"][0]["unit"], "积分/次")

    def test_a_row_carries_the_page_that_published_it(self):
        records = {record["model_id"]: record for record in self.adapter().catalog_records()}
        self.assertEqual(records["kling-3.0"]["source"]["url"], KLING_VIDEO_URL)
        self.assertEqual(records["kling-image-3.0"]["source"]["url"], KLING_IMAGE_URL)

    def test_an_unreadable_price_page_is_a_source_error(self):
        with self.assertRaises(SourceError):
            KlingAdapter(
                MappingClient({KLING_IMAGE_URL: "# 图片\n", KLING_VIDEO_URL: "# 视频\n"})
            ).list_models()


BEDROCK_FIRST_PARTY_JSON = json.dumps(
    {
        "formatVersion": "v1.0",
        "offerCode": "AmazonBedrock",
        "products": {
            "SKU-A": {
                "sku": "SKU-A",
                "attributes": {
                    "location": "US East (N. Virginia)",
                    "regionCode": "us-east-1",
                    "inferenceType": "Input tokens",
                    "model": "Claude 3 Haiku",
                },
            },
            "SKU-B": {
                "sku": "SKU-B",
                "attributes": {
                    "location": "US East (N. Virginia)",
                    "regionCode": "us-east-1",
                    "inferenceType": "Input tokens",
                    "model": "Claude 3 Haiku",
                },
            },
            "SKU-C": {
                "sku": "SKU-C",
                "attributes": {
                    "location": "US East (N. Virginia)",
                    "regionCode": "us-east-1",
                    "inferenceType": "Output tokens",
                    "model": "Claude 3 Haiku",
                },
            },
            "SKU-D": {
                "sku": "SKU-D",
                "attributes": {
                    "location": "US West (Oregon)",
                    "regionCode": "us-west-2",
                    "inferenceType": "Input tokens",
                    "model": "Claude 3 Haiku",
                },
            },
            "SKU-E": {
                "sku": "SKU-E",
                "attributes": {
                    "location": "US East (N. Virginia)",
                    "regionCode": "us-east-1",
                    "servicename": "Amazon Bedrock",
                },
            },
            "SKU-F": {
                "sku": "SKU-F",
                "attributes": {
                    "location": "US East (N. Virginia)",
                    "regionCode": "us-east-1",
                    "model": "Claude 3 Haiku",
                },
            },
        },
        "terms": {
            "OnDemand": {
                "SKU-A": {
                    "SKU-A.T": {
                        "effectiveDate": "2026-09-01T00:00:00Z",
                        "priceDimensions": {
                            "SKU-A.T.R": {
                                "description": "$0.00025 per 1K tokens",
                                "unit": "1K tokens",
                                "pricePerUnit": {"USD": "0.0002500000"},
                            }
                        },
                    }
                },
                "SKU-B": {
                    "SKU-B.T": {
                        "priceDimensions": {
                            "SKU-B.T.R": {
                                "description": "the same rate under a regional SKU",
                                "unit": "1K tokens",
                                "pricePerUnit": {"USD": "0.0002500000"},
                            }
                        }
                    }
                },
                "SKU-C": {
                    "SKU-C.T": {
                        "priceDimensions": {
                            "SKU-C.T.R": {
                                "description": "output",
                                "unit": "1M tokens",
                                "pricePerUnit": {"USD": "1.25"},
                            }
                        }
                    }
                },
                "SKU-D": {
                    "SKU-D.T": {
                        "priceDimensions": {
                            "SKU-D.T.R": {
                                "description": "input",
                                "unit": "1M tokens",
                                "pricePerUnit": {"USD": "0.3"},
                            }
                        }
                    }
                },
                "SKU-E": {
                    "SKU-E.T": {
                        "priceDimensions": {
                            "SKU-E.T.R": {
                                "description": "service charge with no model",
                                "unit": "1K tokens",
                                "pricePerUnit": {"USD": "9.99"},
                            }
                        }
                    }
                },
                "SKU-F": {
                    "SKU-F.T": {
                        "priceDimensions": {
                            "SKU-F.T.R": {
                                "description": "Batch Input Tokens Global",
                                "unit": "1M tokens",
                                "pricePerUnit": {"USD": "0.125"},
                            }
                        }
                    }
                },
            }
        },
    }
)

BEDROCK_MARKETPLACE_JSON = json.dumps(
    {
        "formatVersion": "v1.0",
        "offerCode": "AmazonBedrockFoundationModels",
        "products": {
            "SKU-M": {
                "sku": "SKU-M",
                "attributes": {
                    "location": "Europe (Zurich)",
                    "regionCode": "eu-central-2",
                    "usagetype": "EUC2-MP:EUC2_InputTokenCount_Regional-Units",
                    "servicename": "Claude Sonnet 4.5 (Amazon Bedrock Edition)",
                },
            }
        },
        "terms": {
            "OnDemand": {
                "SKU-M": {
                    "SKU-M.T": {
                        "effectiveDate": "2026-09-01T00:00:00Z",
                        "priceDimensions": {
                            "SKU-M.T.R": {
                                "description": (
                                    "AWS Marketplace software usage|eu-central-2|"
                                    "Million Input Tokens Regional"
                                ),
                                "unit": "1M tokens",
                                "pricePerUnit": {"USD": "3.3000000000"},
                            }
                        },
                    }
                }
            }
        },
    }
)


def bedrock_adapter(first_party=BEDROCK_FIRST_PARTY_JSON):
    return AWSBedrockAdapter(
        MappingClient(
            {
                BEDROCK_MODELS_URL: first_party,
                BEDROCK_MARKETPLACE_URL: BEDROCK_MARKETPLACE_JSON,
            }
        )
    )


class AWSBedrockAdapterTests(unittest.TestCase):
    @staticmethod
    def standard_offer(model="claude-3-haiku", region="us-east-1"):
        record = bedrock_adapter().query(model)[0]
        return next(
            offer
            for offer in record["offers"]
            if is_standard_offer(offer)
            and offer["conditions"]["region_code"] == region
        )

    def test_both_offer_files_are_read_once(self):
        client = MappingClient(
            {
                BEDROCK_MODELS_URL: BEDROCK_FIRST_PARTY_JSON,
                BEDROCK_MARKETPLACE_URL: BEDROCK_MARKETPLACE_JSON,
            }
        )
        models = AWSBedrockAdapter(client).list_models()
        self.assertEqual(client.requests, [BEDROCK_MODELS_URL, BEDROCK_MARKETPLACE_URL])
        self.assertEqual(models, ["claude-3-haiku", "claude-sonnet-4.5"])
        self.assertEqual(bedrock_adapter().list_models(), models)

    def test_a_rate_per_thousand_tokens_is_restated_per_million(self):
        inputs = [
            price
            for price in self.standard_offer()["prices"]
            if price["label"].startswith("Input tokens")
        ]
        self.assertEqual([price["amount"] for price in inputs], ["0.25"])
        self.assertEqual(inputs[0]["unit"], "USD_per_million_tokens")

    def test_a_rate_already_per_million_tokens_is_left_as_published(self):
        offer = self.standard_offer()
        output = next(price for price in offer["prices"] if price["type"] == "output")
        self.assertEqual(output["amount"], "1.25")
        self.assertEqual(output["unit"], "USD_per_million_tokens")

    def test_the_same_rate_under_two_skus_is_stated_once(self):
        inputs = [
            price
            for price in self.standard_offer()["prices"]
            if price["label"].startswith("Input tokens")
        ]
        self.assertEqual(len(inputs), 1)

    def test_one_region_is_read_and_named_on_the_record(self):
        record = bedrock_adapter().query("claude-3-haiku")[0]
        self.assertEqual(record["region"], "US East (N. Virginia)")
        self.assertEqual(
            {offer["conditions"]["region_code"] for offer in record["offers"]},
            {"us-east-1"},
        )
        self.assertNotIn("0.3", {p["amount"] for o in record["offers"] for p in o["prices"]})

    def test_a_model_the_first_region_does_not_list_is_read_where_it_is(self):
        rates = json.loads(BEDROCK_FIRST_PARTY_JSON)
        # Move every rate of one model out of us-east-1 and into Ohio.
        for sku in ("SKU-A", "SKU-B", "SKU-C", "SKU-F"):
            attributes = rates["products"][sku]["attributes"]
            attributes["regionCode"] = "us-east-2"
            attributes["location"] = "US East (Ohio)"
        record = bedrock_adapter(json.dumps(rates)).query("claude-3-haiku")[0]
        self.assertEqual(record["region"], "US East (Ohio)")
        self.assertEqual(
            {offer["conditions"]["region_code"] for offer in record["offers"]},
            {"us-east-2"},
        )

    def test_a_model_with_no_american_region_is_read_where_the_list_prices_it(self):
        rates = json.loads(BEDROCK_FIRST_PARTY_JSON)
        for sku in ("SKU-A", "SKU-B", "SKU-C", "SKU-D", "SKU-F"):
            attributes = rates["products"][sku]["attributes"]
            attributes["regionCode"] = "ap-south-1"
            attributes["location"] = "Asia Pacific (Mumbai)"
        record = bedrock_adapter(json.dumps(rates)).query("claude-3-haiku")[0]
        self.assertEqual(record["region"], "Asia Pacific (Mumbai)")

    def test_a_batch_rate_is_a_tier_beside_the_standard_one(self):
        record = bedrock_adapter().query("claude-3-haiku")[0]
        batch = next(offer for offer in record["offers"] if offer["name"] == "batch")
        self.assertEqual(batch["conditions"]["service_tier"], "batch")
        self.assertFalse(is_standard_offer(batch))

    def test_a_product_that_names_no_model_is_not_a_model(self):
        self.assertEqual(bedrock_adapter().query("amazon-bedrock"), [])

    def test_the_marketplace_suffix_is_not_part_of_the_model_name(self):
        record = bedrock_adapter().query("claude-sonnet-4.5")[0]
        self.assertEqual(record["display_name"], "Claude Sonnet 4.5")
        self.assertEqual(record["region"], "Europe (Zurich)")
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "3.3")

    def test_a_price_list_that_is_not_json_is_a_source_error(self):
        with self.assertRaises(SourceError):
            AWSBedrockAdapter(
                MappingClient(
                    {
                        BEDROCK_MODELS_URL: "<html>",
                        BEDROCK_MARKETPLACE_URL: BEDROCK_MARKETPLACE_JSON,
                    }
                )
            ).list_models()


GOOGLE_CLOUD_HTML = """
<html><body>
<h1>Google models</h1>
<h2>Gemini 3</h2>
<div role="tablist">
  <button role="tab" id="tab-a-g0-t0" track-metadata-eventdetail="Standard Model">Standard Model</button>
  <button role="tab" id="tab-a-g0-t1" track-metadata-eventdetail="Priority">Priority</button>
</div>
<div role="tabpanel" aria-labelledby="tab-a-g0-t0">
  <table>
    <thead><tr>
      <th><div><p>Model</p></div></th>
      <th><div><p>Type</p></div></th>
      <th><div><p>Region</p></div></th>
      <th><div><p>Price (/1M tokens)</p><p>&lt;= 200K input tokens</p></div></th>
      <th><div><p>Price (/1M tokens)</p><p>&gt; 200K input tokens</p></div></th>
    </tr></thead>
    <tbody>
      <tr><td><p>Gemini 2.5 Pro</p></td><td><p>Input (text, image, video, audio)</p></td>
        <td><p>Global</p></td><td>$1.25</td><td>$2.50</td></tr>
      <tr><td></td><td><p>Text output (response and reasoning)</p></td>
        <td><p>Global</p></td><td>$10.00</td><td>$15.00</td></tr>
      <tr><td><p>Gemini 2.5 Pro</p><p>Computer Use-Preview</p></td>
        <td><p>Input (text, image, video, audio)</p></td>
        <td><p>Global</p></td><td>$1.25</td><td>$2.50</td></tr>
    </tbody>
  </table>
</div>
<div role="tabpanel" aria-labelledby="tab-a-g0-t1">
  <table>
    <thead><tr>
      <th><div><p>Model</p></div></th>
      <th><div><p>Type</p></div></th>
      <th><div><p>Region</p></div></th>
      <th><div><p>Price (/1M tokens)</p><p>&lt;= 200K input tokens with Priority</p></div></th>
    </tr></thead>
    <tbody>
      <tr><td><p>Gemini 2.5 Pro</p></td><td><p>Input (text, image, video, audio)</p></td>
        <td><p>Global</p></td><td>$2.25</td></tr>
    </tbody>
  </table>
</div>
<h2>Other Google models</h2>
<h3>Imagen</h3>
<table>
  <thead><tr><th><p>Model</p></th><th><p>Feature</p></th><th><p>Input</p></th>
    <th><p>Output</p></th><th><p>Price / 1 count (USD)</p></th></tr></thead>
  <tbody><tr><td><p>Imagen 4</p></td><td><p>Image generation</p></td>
    <td><p>Text prompt</p></td><td><p>Image</p></td><td>$0.04</td></tr></tbody>
</table>
<h3>Context Cache Storage price for Explicit Caching</h3>
<div role="tablist">
  <button role="tab" id="tab-b-g0-t0" track-metadata-eventdetail="Token-based pricing">Token-based pricing</button>
</div>
<div role="tabpanel" aria-labelledby="tab-b-g0-t0">
  <table>
    <thead><tr><th><p>Model</p></th>
      <th><p>Price Tok/hr&lt;= 200K input tokens</p></th></tr></thead>
    <tbody><tr><td><p>Gemini 2.5 Pro</p></td><td>$0.0000045</td></tr></tbody>
  </table>
</div>
<h3>MultiModal Embeddings</h3>
<table>
  <thead><tr><th><p>Open Source Model</p></th><th><p>Type</p></th>
    <th><p>Request Type</p></th><th><p>Price /1M tokens (USD)</p></th></tr></thead>
  <tbody><tr><td><p>multilingual-e5-small</p></td><td><p>Input</p></td>
    <td><p>Online requests</p></td><td>$0.015</td></tr></tbody>
</table>
<h2>Anthropic's Claude models</h2>
<div role="tablist">
  <button role="tab" id="tab-c-g1-t0" track-metadata-eventdetail="Global">Global</button>
  <button role="tab" id="tab-c-g1-t1" track-metadata-eventdetail="europe-west1">europe-west1</button>
</div>
<div role="tabpanel" aria-labelledby="tab-c-g1-t0">
  <table>
    <thead><tr><th><p>Model</p></th><th><p>Type</p></th>
      <th><p>Price (/1M tokens) =&lt; 200K input tokens</p></th></tr></thead>
    <tbody><tr><td><p>Claude Sonnet 5</p></td><td><p>Input</p></td><td>$2.00</td></tr></tbody>
  </table>
</div>
<div role="tabpanel" aria-labelledby="tab-c-g1-t1">
  <table>
    <thead><tr><th><p>Model</p></th><th><p>Type</p></th>
      <th><p>Price (/1M tokens) =&lt; 200K input tokens</p></th></tr></thead>
    <tbody><tr><td><p>Claude Sonnet 5</p></td><td><p>Input</p></td><td>$2.20</td></tr></tbody>
  </table>
</div>
</body></html>
"""


def google_cloud_adapter():
    return GoogleCloudAdapter(MappingClient({GOOGLE_CLOUD_PRICING_URL: GOOGLE_CLOUD_HTML}))


class GoogleCloudAdapterTests(unittest.TestCase):
    def test_the_pricing_page_is_read_once(self):
        client = MappingClient({GOOGLE_CLOUD_PRICING_URL: GOOGLE_CLOUD_HTML})
        GoogleCloudAdapter(client).catalog_records()
        self.assertEqual(client.requests, [GOOGLE_CLOUD_PRICING_URL])

    def test_a_tab_panel_becomes_the_tier_and_is_not_left_in_the_section(self):
        document = google_cloud_document(GOOGLE_CLOUD_HTML)
        self.assertIn("pricing tab:", document)
        record = google_cloud_adapter().query("gemini-2.5-pro")[0]
        self.assertEqual(
            record["offers"][0]["conditions"]["service_tier"], "standard"
        )
        self.assertNotIn("source_section", record["offers"][0]["conditions"])

    def test_a_region_tab_is_a_region_rather_than_a_tier(self):
        record = google_cloud_adapter().query("claude-sonnet-5")[0]
        self.assertEqual(
            [offer["conditions"].get("Region") for offer in record["offers"]],
            ["Global", "europe-west1"],
        )
        self.assertEqual(
            [offer["name"] for offer in record["offers"]],
            ["pay_as_you_go", "pay_as_you_go"],
        )
        self.assertEqual(record["offers"][1]["prices"][0]["amount"], "2.20")

    def test_priority_is_a_tier_beside_the_standard_rate(self):
        record = google_cloud_adapter().query("gemini-2.5-pro")[0]
        priority = next(
            offer for offer in record["offers"] if offer["name"] == "priority"
        )
        self.assertEqual(priority["prices"][0]["amount"], "2.25")
        self.assertFalse(is_standard_offer(priority))

    def test_a_second_line_in_a_model_cell_stays_a_note(self):
        record = google_cloud_adapter().query("gemini-2.5-pro")[0]
        notes = {
            offer["conditions"].get("model_note") for offer in record["offers"]
        }
        self.assertIn("Computer Use-Preview", notes)

    def test_a_token_rate_column_is_read_per_million_tokens(self):
        offer = google_cloud_adapter().query("gemini-2.5-pro")[0]["offers"][0]
        self.assertEqual(offer["prices"][0]["amount"], "1.25")
        self.assertEqual(offer["prices"][0]["unit"], "USD_per_million_tokens")
        self.assertEqual(offer["prices"][1]["amount"], "2.50")

    def test_a_storage_rate_per_token_hour_is_restated_per_million(self):
        record = google_cloud_adapter().query("gemini-2.5-pro")
        storage = next(
            price
            for offer in record[0]["offers"]
            for price in offer["prices"]
            if price["unit"] == "USD_per_million_tokens_per_hour"
        )
        self.assertEqual(storage["amount"], "4.5")
        self.assertEqual(storage["type"], "cache_storage")

    def test_a_modality_column_is_a_condition_rather_than_a_price(self):
        offer = google_cloud_adapter().query("imagen-4")[0]["offers"][0]
        self.assertEqual(offer["conditions"]["Input"], "Text prompt")
        self.assertEqual(offer["conditions"]["Output"], "Image")
        self.assertEqual([price["type"] for price in offer["prices"]], ["price"])
        self.assertEqual(offer["prices"][0]["amount"], "0.04")

    def test_a_column_stating_no_unit_keeps_the_amount_as_published(self):
        offer = google_cloud_adapter().query("imagen-4")[0]["offers"][0]
        self.assertEqual(offer["prices"][0]["unit"], "provider_defined")

    def test_the_open_source_table_is_read_as_models(self):
        record = google_cloud_adapter().query("multilingual-e5-small")[0]
        self.assertEqual(record["offers"][0]["prices"][0]["amount"], "0.015")
        self.assertEqual(record["offers"][0]["prices"][0]["unit"], "USD_per_million_tokens")

    def test_a_page_with_no_pricing_table_is_a_source_error(self):
        with self.assertRaises(SourceError):
            GoogleCloudAdapter(
                MappingClient({GOOGLE_CLOUD_PRICING_URL: "<html></html>"})
            ).list_models()


AZURE_PRICE = (
    "<span class='price-data ' data-amount='{{\"regional\":{{\"australia-east\":{au},"
    "\"us-east\":{us},\"us-east-2\":{us},\"us-west\":{us}}}}}' data-disclaimer='False' "
    "data-decimals=\"{decimals}\" data-region-unavailable=\"N/A\" "
    "data-hide-meter-type-if-no-price='true'>"
    "<span class='price-value'>$-</span></span>"
)


def azure_span(us, au=1.0, decimals="2"):
    return AZURE_PRICE.format(us=us, au=au, decimals=decimals)


AZURE_OPENAI_HTML = f"""<html><body>
<h2>GPT-6 Series</h2>
<div><table aria-label="GPT-6 Series" summary="GPT-6 Series">
<thead><tr><th>Model</th><th>Pricing (1M Tokens)</th>
<th>Priority Processing (1M Tokens)</th></tr></thead>
<tbody>
<tr><td>GPT-6 Astra (short context) Global</td>
<td>Input: {azure_span(10)}<br /> Cached Input: {azure_span(1)}<br /> Output: {azure_span(50)}</td>
<td>Input: {azure_span(25)}<br /> Output: {azure_span(125)}</td></tr>
<tr><td>GPT-6 Astra (short context) Data Zone</td>
<td>Input: {azure_span(11)}<br /> Cached Input: {azure_span(1.1)}<br /> Output: {azure_span(55)}</td>
<td>N/A</td></tr>
</tbody></table></div>
<h2>Speech Models</h2>
<div><table aria-label="Speech Models" summary="Speech Models">
<thead><tr><th rowspan="2">Models</th><th>Price</th></tr></thead>
<tbody>
<tr><td>Whisper</td><td>N/A/hour</td></tr>
<tr><td>TTS (Text to Speech)</td><td>$15 /1M characters</td></tr>
</tbody></table></div>
<h2>Image models</h2>
<div><table aria-label="Image models" summary="Image models">
<thead><tr><th>Models</th><th>Quality</th><th>Resolution</th>
<th>Price (per 100 images)</th></tr></thead>
<tbody>
<tr><td rowspan="2">Dall-E-3</td><td>Standard</td><td>1024 * 1024</td><td>{azure_span(4.4)}</td></tr>
<tr><td>HD</td><td>1024 * 1024</td><td>{azure_span(8.8)}</td></tr>
</tbody></table></div>
<h2>Provisioned</h2>
<div><table aria-label="Provisioned" summary="Provisioned">
<thead><tr><th>Model</th><th>Min PTUs</th><th>Per PTU Hourly pricing</th>
<th>Per PTU Monthly Reservation Pricing</th></tr></thead>
<tbody>
<tr><td>GPT-6 Astra (short context) Global</td><td>15</td>
<td>{azure_span(1.0)}</td><td>{azure_span(260.0)}</td></tr>
</tbody></table></div>
</body></html>
"""

AZURE_SERVERLESS_HTML = f"""<html><body>
<div><table aria-label="Language models" summary="Language models">
<thead><tr><th>Models</th><th>Input (Per 1M tokens)</th>
<th>Cached Input (Per 1M tokens)</th><th>Output (Per 1M tokens)</th></tr></thead>
<tbody>
<tr><td>DeepSeek V3.2 Global</td><td>{azure_span(0.58, decimals="5")}</td><td>N/A</td>
<td>{azure_span(1.68, decimals="5")}</td></tr>
<tr><td>DeepSeek V3.2 DataZone</td><td>{azure_span(0.64, decimals="5")}</td><td>N/A</td>
<td>{azure_span(1.85, decimals="5")}</td></tr>
</tbody></table></div>
</body></html>
"""

AZURE_TABS_HTML = """<html><body>
<a href="/en-us/pricing/details/ai-foundry-models/aoai/" role="tab">AOAI</a>
<a href="/en-us/pricing/details/ai-foundry-models/deepseek/" role="tab">DeepSeek</a>
</body></html>
"""

AZURE_FOUNDRY_MARKDOWN = """# Claude in Microsoft Foundry

| Model | Default deployment name | Hosted on Azure | Hosted on Anthropic |
| --- | --- | --- | --- |
| Claude Opus 5.5 | `claude-opus-5-5` | ✓ | ✓ |
| Claude Sonnet 4.5 | `claude-sonnet-4-5` |  | ✓ |
"""

AZURE_ANTHROPIC_MARKDOWN = """# Pricing

## Claude in Microsoft Foundry pricing

A Foundry deployment is billed at Anthropic's standard rates. On Claude in Microsoft
Foundry, the same 1.1x multiplier applies to deployments that use the US Data Zone
Standard deployment type.

## Model pricing

| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Claude Opus 5.5 | $4 / MTok | $5 / MTok | $8 / MTok | $0.20 / MTok | $20 / MTok |
| Claude Sonnet 4.5 | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.30 / MTok | $15 / MTok |
"""


def azure_adapter(openai=AZURE_OPENAI_HTML, serverless=AZURE_SERVERLESS_HTML):
    return AzureAdapter(
        MappingClient(
            {
                AZURE_OPENAI_URL: openai,
                AZURE_FOUNDRY_TABS_URL: AZURE_TABS_HTML,
                f"{AZURE_FOUNDRY_MODELS_URL}/deepseek/": serverless,
                ANTHROPIC_FOUNDRY_MARKDOWN_URL: AZURE_FOUNDRY_MARKDOWN,
                ANTHROPIC_MARKDOWN_URL: AZURE_ANTHROPIC_MARKDOWN,
            }
        )
    )


class AzureAdapterTests(unittest.TestCase):
    def test_every_price_page_is_read_once(self):
        client = MappingClient(
            {
                AZURE_OPENAI_URL: AZURE_OPENAI_HTML,
                AZURE_FOUNDRY_TABS_URL: AZURE_TABS_HTML,
                f"{AZURE_FOUNDRY_MODELS_URL}/deepseek/": AZURE_SERVERLESS_HTML,
                ANTHROPIC_FOUNDRY_MARKDOWN_URL: AZURE_FOUNDRY_MARKDOWN,
                ANTHROPIC_MARKDOWN_URL: AZURE_ANTHROPIC_MARKDOWN,
            }
        )
        models = AzureAdapter(client).list_models()
        self.assertEqual(
            set(client.requests),
            {
                AZURE_OPENAI_URL,
                AZURE_FOUNDRY_TABS_URL,
                f"{AZURE_FOUNDRY_MODELS_URL}/deepseek/",
                ANTHROPIC_FOUNDRY_MARKDOWN_URL,
                ANTHROPIC_MARKDOWN_URL,
            },
        )
        self.assertIn("gpt-6-astra", models)
        self.assertIn("deepseek-v3.2", models)
        self.assertIn("claude-opus-5.5", models)

    def test_only_the_american_region_is_read_and_named(self):
        record = azure_adapter().query("gpt-6-astra")[0]
        self.assertEqual(record["region"], "us-east")
        amounts = {
            price["amount"] for offer in record["offers"] for price in offer["prices"]
        }
        # The Australian figure of 1.0 would appear beside the American ones if the
        # region were not chosen, and "1" is an American cached-input price, so the
        # distinction is which figures are present at all.
        self.assertIn("10", amounts)
        self.assertIn("55", amounts)
        self.assertNotIn("1.0", amounts)

    def test_a_deployment_scope_is_a_condition_rather_than_a_model(self):
        record = azure_adapter().query("gpt-6-astra")[0]
        self.assertEqual(
            {offer["conditions"]["deployment_scope"] for offer in record["offers"]},
            {"Global", "Data Zone"},
        )
        self.assertEqual(
            {offer["conditions"]["context_tier"] for offer in record["offers"]},
            {"short context"},
        )
        self.assertEqual(record["model_id"], "gpt-6-astra")
        self.assertEqual(record["display_name"], "GPT-6 Astra (short context)")

    def test_the_meter_inside_a_cell_keeps_its_own_scope(self):
        scopes = {
            offer["conditions"].get("price_scope")
            for offer in azure_adapter().query("gpt-6-astra")[0]["offers"]
        }
        self.assertLessEqual({"Input", "Cached Input", "Output"}, scopes)

    def test_an_amount_for_a_hundred_pictures_keeps_that_unit(self):
        offers = azure_adapter().query("dall-e-3")[0]["offers"]
        price = offers[0]["prices"][0]
        self.assertEqual(price["amount"], "4.4")
        self.assertEqual(price["unit"], "USD_per_hundred_images")
        self.assertEqual(offers[0]["conditions"]["Quality"], "Standard")

    def test_a_model_the_page_lists_without_a_figure_is_still_listed(self):
        record = azure_adapter().query("whisper")[0]
        self.assertEqual(record["offers"], [])
        self.assertEqual(record["display_name"], "Whisper")

    def test_reserved_capacity_is_not_priced_as_use_of_a_model(self):
        record = azure_adapter().query("gpt-6-astra")[0]
        labels = {price["label"] for offer in record["offers"] for price in offer["prices"]}
        self.assertFalse([label for label in labels if "PTU" in label])

    def test_a_serverless_page_is_read_from_the_tab_strip(self):
        record = azure_adapter().query("deepseek-v3.2")[0]
        self.assertEqual(
            [offer["name"] for offer in record["offers"]], ["Global", "DataZone"]
        )
        self.assertEqual(price_lookup(record["offers"][0], "input")["amount"], "0.58")
        self.assertEqual(
            price_lookup(record["offers"][0], "input")["unit"], "USD_per_million_tokens"
        )

    def test_claude_is_priced_at_the_rates_anthropic_publishes(self):
        record = azure_adapter().query("claude-opus-5.5")[0]
        self.assertEqual(record["model_id"], "claude-opus-5.5")
        standard, data_zone = record["offers"]
        self.assertEqual(standard["conditions"]["deployment_name"], "claude-opus-5-5")
        self.assertEqual(price_lookup(standard, "input")["amount"], "4")
        self.assertEqual(standard["conditions"]["deployment_scope"], "Global Standard")

    def test_the_data_zone_premium_is_the_multiplier_the_vendor_published(self):
        record = azure_adapter().query("claude-opus-5.5")[0]
        data_zone = record["offers"][1]
        self.assertEqual(data_zone["conditions"]["deployment_scope"], "US Data Zone Standard")
        input_price = price_lookup(data_zone, "input")
        self.assertEqual(input_price["amount"], "4.4")
        self.assertEqual(input_price["list_amount"], "4")
        self.assertEqual(input_price["discount"], "1.1")

    def test_a_multiplier_without_a_foundry_sentence_is_not_applied(self):
        adapter = azure_adapter(
            openai=AZURE_OPENAI_HTML,
            serverless=AZURE_SERVERLESS_HTML,
        )
        adapter.client.values[ANTHROPIC_MARKDOWN_URL] = AZURE_ANTHROPIC_MARKDOWN.replace(
            "Foundry", "another platform"
        )
        record = adapter.query("claude-opus-5.5")[0]
        self.assertEqual(len(record["offers"]), 1)

    def test_a_header_rowspan_the_table_never_uses_does_not_eat_a_model(self):
        models = azure_adapter().list_models()
        self.assertIn("whisper", models)
        self.assertNotIn("models", models)

    def test_a_page_with_no_price_table_is_a_source_error(self):
        with self.assertRaises(SourceError):
            AzureAdapter(
                MappingClient(
                    {
                        AZURE_OPENAI_URL: "<html></html>",
                        AZURE_FOUNDRY_TABS_URL: AZURE_TABS_HTML,
                        f"{AZURE_FOUNDRY_MODELS_URL}/deepseek/": "<html></html>",
                        ANTHROPIC_FOUNDRY_MARKDOWN_URL: "<html></html>",
                        ANTHROPIC_MARKDOWN_URL: AZURE_ANTHROPIC_MARKDOWN,
                    }
                )
            ).list_models()
