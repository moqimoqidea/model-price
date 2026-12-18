"""Read vendor-published model retirement milestones without guessing availability.

Price catalogues and retirement notices answer different questions. These readers
keep the vendor's model id, platform scope, dates, and redirect behavior together;
an unreadable notice is never interpreted as a withdrawn model.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Callable, Iterator
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from .deepseek_updates import DEEPSEEK_UPDATES_URL, UpdateEntry, read_updates
from .errors import SourceError
from .mistral_catalogue import MISTRAL_LIFECYCLE_URL, MISTRAL_MODELS_URL, model_url, read_catalogue
from .models import normalize_model
from .providers.aliyun import ALIYUN_TIMEZONE
from .providers.ant_ling import ANT_LING_DEPRECATION_URL
from .providers.azure import AZURE_MODEL_RETIREMENTS_URL
from .providers.google_cloud import GOOGLE_CLOUD_MODEL_VERSIONS_URL
from .providers.openrouter import OPENROUTER_MODELS_URL
from .providers.tencent import read_tencent_article
from .parsing import (
    NUMERIC_DATE_RE,
    date_value,
    headed_document_tables,
    markdown_link_text,
    markdown_tables,
    marker_tables,
    prose_blocks,
)
from .text import clean_text, clean_zero_width_text

LifecycleEvent = dict[str, Any]

SOURCES = {
    "aliyun": "https://help.aliyun.com/zh/model-studio/model-depreciation.md",
    "volcengine": "https://docs.volcengine.com/docs/ark/model-deprecation-notice?lang=zh",
    "tencent": "https://cloud.tencent.com/document/product/1823/130758",
    "baidu": "https://cloud.baidu.com/doc/qianfan/s/zmh4stou3",
    "deepseek": DEEPSEEK_UPDATES_URL,
    "kimi": "https://platform.kimi.com/docs/models.md",
    "xiaomi": "https://mimo.mi.com/static/docs/updates/deprecate.md",
    "ant-ling": ANT_LING_DEPRECATION_URL,
    "openai": "https://developers.openai.com/api/docs/deprecations.md",
    "anthropic": "https://platform.claude.com/docs/en/about-claude/model-deprecations.md",
    "google": "https://aistudio.google.com/docs/deprecations",
    "xai": "https://docs.grok.com/llms.txt",
    "mistral": MISTRAL_MODELS_URL,
    "zhipu": "https://docs.bigmodel.cn/cn/guide/models/free/glm-4.5-flash.md",
    "minimax": "https://platform.minimax.io/docs/guides/models-intro.md",
    "google-cloud": GOOGLE_CLOUD_MODEL_VERSIONS_URL,
    "openrouter": OPENROUTER_MODELS_URL,
    "azure": AZURE_MODEL_RETIREMENTS_URL,
    "aws-bedrock": "https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle-legacy.md",
}
# Kling's public update log dates effect-template withdrawals, not model EOS.
# A console notice requiring sign-in is outside this credential-free reader.
# Network failures on registered sources must remain source_error instead.
NO_PUBLIC_SCHEDULE = frozenset({"kling"})
ALIYUN_NOTICE_API = "https://t.aliyun.com/abs/bulletin/bulletinDetail"
ALIYUN_NOTICE_URL_RE = re.compile(r"https://www\.aliyun\.com/notice/\d+")
ZHIPU_NOTICE_URLS = (
    SOURCES["zhipu"],
    "https://docs.bigmodel.cn/cn/guide/models/text/glm-z1.md",
    "https://docs.bigmodel.cn/cn/guide/models/text/glm-4.5.md",
)
VOLCENGINE_NOTICE_API = (
    "https://docs.volcengine.com/api/doc/getDocDetail"
    "?DocumentID=1350667&LibraryID=82379&lang=zh"
)

ENGLISH_DATE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\b",
    re.I,
)
MODEL_ID = re.compile(r"[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+", re.I)


def event(
    model_id: str,
    source_url: str,
    *,
    announced_at: str | None = None,
    eom_at: str | None = None,
    redirect_at: str | None = None,
    eos_at: str | None = None,
    replacement: str | None = None,
    end_behavior: str = "unknown",
    eos_earliest: bool = False,
    notice_status: str | None = None,
    scope: str = "API",
) -> LifecycleEvent:
    return {
        "model_id": model_id,
        "announced_at": announced_at,
        "eom_at": eom_at,
        "redirect_at": redirect_at,
        "eos_at": eos_at,
        "replacement": replacement,
        "end_behavior": end_behavior,
        "eos_earliest": eos_earliest,
        "notice_status": notice_status,
        "scope": scope,
        "source_url": source_url,
    }


def model_ids(value: str) -> list[str]:
    """Read literal ids only from the vendor's model column or model-id phrase."""
    return list(dict.fromkeys(MODEL_ID.findall(clean_text(value))))


def aliyun_model_names(value: str) -> list[str]:
    """Read literal names only inside a model cell or a labelled shutdown list."""
    return list(dict.fromkeys(re.findall(r"[a-z][a-z0-9_.:-]*", clean_text(value), re.I)))


def aliyun_tables(document: str) -> list[tuple[list[str], list[list[str]]]]:
    """Keep names in adjacent paragraphs separate before the shared table read."""
    return headed_document_tables(
        re.sub(r"</p>\s*<p\b[^>]*>", "<br>", document, flags=re.I)
    )


def aliyun_notice(payload: dict[str, Any], url: str) -> list[LifecycleEvent]:
    """Read the public bulletin's own model list, clock, and manual replacement."""
    try:
        data = payload["data"]
        info = data["info"]
        if payload.get("success") is not True or data.get("success") is not True:
            raise ValueError("unsuccessful bulletin response")
        if str(info["id"]) != url.rsplit("/", 1)[-1] or info.get("website") != "cn":
            raise ValueError("bulletin identity or platform mismatch")
        detail = next(item for item in info["detailList"] if item["language"] == "zh")
        title = str(detail["title"])
        if "百炼" not in title or "下线" not in title:
            raise ValueError("not a Bailian model withdrawal")
        body = detail["contentHtml"]
        if not isinstance(body, str) or not body.strip():
            raise ValueError("missing bulletin body")
        announced = datetime.fromtimestamp(
            float(detail["publishTime"]) / 1000, ALIYUN_TIMEZONE
        ).isoformat(timespec="seconds")
    except (
        KeyError, TypeError, ValueError, AttributeError,
        StopIteration, OverflowError, OSError,
    ) as exc:
        raise SourceError(f"unexpected Aliyun retirement bulletin; source: {url}") from exc

    text = clean_text(body)
    shutdown = re.search(r"(?:将于|将在)(?P<date>[^。]*?)对[^。]*?模型[^。]*?下线", text)
    when = date_value(shutdown["date"], utc_offset="+08:00") if shutdown else None
    if when is None:
        raise SourceError(f"Aliyun bulletin has no readable model shutdown date; source: {url}")
    try:
        impacts = json.loads(detail.get("impactTime") or "[]")
        for impact in impacts:
            raw = impact.get("startTime") or ""
            if (
                impact.get("timeZone") == "Asia/Shanghai"
                and detail.get("impactTimeType") == "time-point"
                and not impact.get("endTime")
                and (date_value(raw) or "").split("T", 1)[0] == when
            ):
                # A published time-point may refine the prose's day. A change
                # window's start is not an asserted shutdown instant.
                when = date_value(raw, utc_offset="+08:00") or when
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceError(f"Aliyun bulletin has unreadable impact times; source: {url}") from exc

    found = []
    for _, rows in aliyun_tables(body):
        headers = [clean_text(cell) for cell in rows[0]] if rows else []
        model_column = next(
            (i for i, cell in enumerate(headers) if cell.endswith("模型名称")), None
        )
        if model_column is None:
            continue
        replacement_column = (
            headers.index("推荐替换模型") if "推荐替换模型" in headers else None
        )
        for row in rows[1:]:
            if model_column >= len(row) or not (names := aliyun_model_names(row[model_column])):
                raise SourceError(f"Aliyun withdrawal table contains an unreadable model; source: {url}")
            replacements = (
                aliyun_model_names(row[replacement_column])
                if replacement_column is not None and replacement_column < len(row)
                else []
            )
            for name in names:
                found.append(event(
                    name, url, announced_at=announced, eos_at=when,
                    replacement=replacements[0] if len(replacements) == 1 else None,
                    end_behavior="unavailable", scope="百炼推理",
                ))
    # A notice may publish its list as a bullet list, or as a table followed by
    # an unrelated timeline list. Only a list standing where the list belongs —
    # immediately after the phrase, before any table — is a model list.
    phrase = re.search(r"具体下线清单[^<]*</(?:strong|p)>", body)
    if phrase:
        rest = body[phrase.end():]
        table_at = rest.find("<table")
        listed = re.search(r"<ul\b.*?</ul>", rest if table_at < 0 else rest[:table_at], re.S)
    else:
        listed = None
    if listed:
        for value in re.findall(r"<li\b[^>]*>(.*?)</li>", listed[0], re.S):
            # A family label before the colon does not withdraw the mainline ID.
            names = aliyun_model_names(re.split(r"[：:]", clean_text(value), maxsplit=1)[-1])
            if not names:
                raise SourceError(f"Aliyun withdrawal list contains an unreadable model; source: {url}")
            found.extend(event(
                name, url, announced_at=announced, eos_at=when,
                end_behavior="unavailable", scope="百炼推理",
            ) for name in names)
    if not found and shutdown:
        direct = re.search(
            r"对\s*(?P<model>[a-z][a-z0-9_.:-]*)\s*模型进行下线", shutdown[0], re.I
        )
        if direct:
            replacement = re.search(r"模型替换为\s*([a-z][a-z0-9_.:-]*)\s*模型", text, re.I)
            found.append(event(
                direct["model"], url, announced_at=announced, eos_at=when,
                replacement=replacement[1] if replacement else None,
                end_behavior="unavailable", scope="百炼推理",
            ))
    if not found and not re.search(r'<img\b[^>]*alt="[^"]*(?:表格|模型|下线)[^"]*"', body):
        raise SourceError(f"Aliyun bulletin published no readable withdrawal list; source: {url}")
    # A rowspan repeats the same model list across pricing tiers. The retirement
    # fact is identical, so return it once without merging conflicting evidence.
    return list({tuple(item.items()): item for item in found}.values())


def _without_parentheticals(value: str) -> str:
    """Drop a cell's own notes; the vendor nests full-width parentheses."""
    kept: list[str] = []
    depth = 0
    for char in value:
        if char in "（(":
            depth += 1
        elif char in "）)":
            if depth:
                depth -= 1
        elif depth == 0:
            kept.append(char)
    return "".join(kept)


def aliyun_index_models(value: str) -> list[str]:
    """Read the literal IDs one dated row lists, never its notes or replacements."""
    text = clean_text(_without_parentheticals(value))
    names = [
        part.strip()
        for part in re.split(r"[、,，]", text)
        if part.strip() and part.strip() != "-"
    ]
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]*", name):
            raise SourceError(
                "Aliyun retirement table contains an unreadable model: " + name
            )
    return list(dict.fromkeys(names))


def _aliyun_rows(index: str) -> list[dict[str, Any]]:
    """Read the two dated model tables the deprecation index publishes."""
    rows: list[dict[str, Any]] = []
    for headings, table in aliyun_tables(index):
        section = next(
            (
                heading
                for heading in headings
                if heading in ("计划下线模型", "已下线模型")
            ),
            None,
        )
        if section is None or not table:
            continue
        headers = [clean_text(cell) for cell in table[0]]
        try:
            date_column = headers.index("日期")
            model_column = headers.index("模型 ID")
            notice_column = headers.index("公告")
        except ValueError:
            continue
        for row in table[1:]:
            if max(date_column, model_column, notice_column) >= len(row):
                raise SourceError("Aliyun retirement table contains an incomplete row")
            when = date_value(clean_text(row[date_column]), utc_offset="+08:00")
            if when is None:
                raise SourceError("Aliyun retirement table contains an unreadable date")
            rows.append(
                {
                    "when": when,
                    "names": aliyun_index_models(row[model_column]),
                    "urls": ALIYUN_NOTICE_URL_RE.findall(row[notice_column]),
                    "section": section,
                }
            )
    if not rows:
        raise SourceError("Aliyun deprecation document has no readable retirement table")
    return rows


def aliyun_events(client: Any, index: str) -> tuple[list[LifecycleEvent], list[str]]:
    """Read the dated index tables, enriching them with each linked bulletin.

    The index now publishes the date, literal model IDs, and notice link for every
    retired and scheduled batch. A bulletin adds its announcement date, precise
    time, and manual replacement; an unreadable bulletin leaves those fields
    empty while the index's own facts stay readable.
    """
    if "下线模型列表" not in index:
        raise SourceError("Aliyun deprecation document has no withdrawal index")
    rows = _aliyun_rows(index)
    bulletins: dict[str, LifecycleEvent] = {}
    for url in dict.fromkeys(url for row in rows for url in row["urls"]):
        identifier = url.rsplit("/", 1)[-1]
        api = f"{ALIYUN_NOTICE_API}?language=zh&website=cn&id={identifier}"
        try:
            payload = json.loads(client.get_text(api))
            notices = aliyun_notice(payload, url)
        except (ValueError, SourceError):
            # The index already publishes this batch's IDs and date.
            continue
        for item in notices:
            bulletins.setdefault(item["model_id"], item)
    found: list[LifecycleEvent] = []
    image_only: list[str] = []
    for row in rows:
        if not row["names"]:
            image_only.append(row["when"].split("T", 1)[0])
            continue
        status = "retired" if row["section"] == "已下线模型" else "scheduled"
        source_url = row["urls"][0] if row["urls"] else SOURCES["aliyun"]
        for name in row["names"]:
            bulletin = bulletins.get(name)
            if bulletin is None:
                found.append(
                    event(
                        name, source_url, eos_at=row["when"],
                        notice_status=status, end_behavior="unavailable",
                        scope="百炼推理",
                    )
                )
                continue
            item = dict(bulletin)
            item["eos_at"] = row["when"]
            item["source_url"] = bulletin.get("source_url") or source_url
            item["notice_status"] = bulletin.get("notice_status") or status
            found.append(item)
    deduped: dict[tuple[str, str], LifecycleEvent] = {}
    for item in found:
        deduped.setdefault((item["scope"], item["model_id"]), item)
    return list(deduped.values()), sorted(set(image_only))
def volcengine_events(document: str) -> list[LifecycleEvent]:
    """Pair each official batch's timeline with its following model table."""
    tables = [rows for _, rows in headed_document_tables(document)]
    found = []
    for index, timeline in enumerate(tables[:-1]):
        if not timeline or "节点" not in clean_text(timeline[0][0]):
            continue
        models = tables[index + 1]
        if not models or "模型 ID" not in clean_text(models[0][0]):
            continue
        times: dict[str, str] = {}
        exception: dict[str, str] = {}
        for row in timeline[1:]:
            label = clean_zero_width_text(row[0])
            value = clean_zero_width_text(row[1]) if len(row) > 1 else ""
            if "启动" in label:
                times["announced_at"] = date_value(value, utc_offset="+08:00") or ""
            elif "EOM" in label:
                times["eom_at"] = date_value(value, utc_offset="+08:00") or ""
            elif "EOS" in label:
                times["eos_at"] = date_value(value, utc_offset="+08:00") or ""
                for note in re.finditer(
                    r"(?P<ids>(?:[a-z][a-z0-9_.-]+\s*(?:及|、|,)?\s*)+)"
                    r"模型的\s*EOS\s*时间[：:]\s*(?P<date>[^。]+)",
                    value,
                    re.I,
                ):
                    override = date_value(note["date"], utc_offset="+08:00")
                    if override:
                        exception.update(
                            {name: override for name in model_ids(note["ids"])}
                        )
        if not times.get("eom_at") and not times.get("eos_at"):
            continue
        headings = [clean_text(value) for value in models[0]]
        suggested_column = next(
            (i for i, value in enumerate(headings) if "建议迁移" in value), None
        )
        system_column = next(
            (i for i, value in enumerate(headings) if "系统替换" in value), None
        )
        for row in models[1:]:
            ids = model_ids(row[0])
            if not ids:
                continue
            model_id = ids[0]
            is_embedding = "embedding" in normalize_model(model_id)
            system_text = (
                row[system_column]
                if system_column is not None and system_column < len(row)
                else ""
            )
            system_names = model_ids(system_text)
            suggested_text = (
                row[suggested_column]
                if suggested_column is not None and suggested_column < len(row)
                else ""
            )
            suggested_names = model_ids(suggested_text)
            replacement = (system_names or suggested_names or [None])[0]
            behavior = (
                "redirect"
                if system_names
                else "unavailable" if "关停" in system_text else "unknown"
            )
            found.append(
                event(
                    model_id,
                    SOURCES["volcengine"],
                    announced_at=times.get("announced_at") or None,
                    eom_at=times.get("eom_at") or None,
                    eos_at=(
                        None
                        if is_embedding
                        else exception.get(model_id, times.get("eos_at") or None)
                    ),
                    replacement=replacement,
                    end_behavior=(
                        "existing_access_continues" if is_embedding else behavior
                    ),
                    scope="方舟接入点",
                )
            )
    return found


def baidu_events(document: str) -> list[LifecycleEvent]:
    """Use the historical register, excluding its explicitly illustrative row."""
    found = []
    for headings, rows in headed_document_tables(document):
        if "完整模型退役历史记录" not in " ".join(headings) or not rows:
            continue
        headers = [clean_text(value) for value in rows[0]]
        if "登记日期" not in headers or "退役日期" not in " ".join(headers):
            continue
        model_column = (
            headers.index("退役模型版本")
            if "退役模型版本" in headers
            else headers.index("基础模型版本") if "基础模型版本" in headers else None
        )
        if model_column is None:
            continue
        announced_column = headers.index("登记日期")
        end_column = next(i for i, value in enumerate(headers) if "退役日期" in value)
        replacement_column = (
            headers.index("推荐替换模型") if "推荐替换模型" in headers else None
        )
        for row in rows[1:]:
            if max(model_column, end_column) >= len(row) or "示意" in " ".join(row):
                continue
            announced = (
                date_value(row[announced_column])
                if announced_column < len(row)
                else None
            )
            eos = date_value(row[end_column])
            if not eos:
                continue
            replacement = (
                clean_text(row[replacement_column])
                if replacement_column is not None and replacement_column < len(row)
                else None
            )
            for name in model_ids(row[model_column]):
                found.append(
                    event(
                        name,
                        SOURCES["baidu"],
                        announced_at=announced,
                        eos_at=eos,
                        replacement=replacement,
                        end_behavior="unavailable",
                        scope="千帆模型服务",
                    )
                )
    return found


def openai_events(document: str) -> list[LifecycleEvent]:
    found = []
    for path, rows in markdown_tables(document):
        if not rows or "shutdown date" not in " ".join(rows[0]).lower():
            continue
        headers = [clean_text(cell).lower() for cell in rows[0]]
        model_column = next(
            (index for index, cell in enumerate(headers) if "model" in cell), None
        )
        # A feature/endpoint table withdraws a product surface, not a model id.
        if model_column is None or model_column == 0:
            continue
        replacement_column = next(
            (index for index, cell in enumerate(headers) if "replacement" in cell), None
        )
        notice_column = next(
            (index for index, cell in enumerate(headers) if "notice" in cell), None
        )
        announced = date_value(path[-1]) if path else None
        for row in rows[1:]:
            # The official Markdown escapes pipes between aliases; the shared
            # table reader may still split them into extra cells. Those extras
            # belong to the model column, so rejoin them before reading.
            extra = len(row) - len(headers)
            if extra > 0 and model_column + extra < len(row):
                row = [
                    *row[:model_column],
                    " ".join(row[model_column:model_column + extra + 1]),
                    *row[model_column + extra + 1:],
                ]
            if len(row) <= model_column or not (eos := date_value(row[0])):
                continue
            # Backticks distinguish actual model ids from endpoint names and prose.
            names = re.findall(r"`([^`]+)`", row[model_column])
            replacements = (
                re.findall(r"`([^`]+)`", row[replacement_column])
                if replacement_column is not None and replacement_column < len(row)
                else []
            )
            notice = (
                date_value(row[notice_column])
                if notice_column is not None and notice_column < len(row)
                else None
            )
            for name in names:
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
                    found.append(
                        event(
                            name,
                            SOURCES["openai"],
                            announced_at=notice or announced,
                            eos_at=eos,
                            # Two alternatives name no single replacement.
                            replacement=replacements[0] if len(replacements) == 1 else None,
                            end_behavior="unavailable",
                            scope="OpenAI API",
                        )
                    )
    return found


def anthropic_events(document: str) -> list[LifecycleEvent]:
    """Only deprecated/retired rows are promises; active 'not sooner' is not."""
    for _, rows in markdown_tables(document):
        if rows and rows[0][:2] == ["API model name", "Current state"]:
            return [
                event(
                    row[0],
                    SOURCES["anthropic"],
                    announced_at=date_value(row[2]),
                    eos_at=date_value(row[3]),
                    end_behavior="unavailable",
                    notice_status="retired" if row[1] == "Retired" else "scheduled",
                    scope="Anthropic-operated API",
                )
                for row in rows[1:]
                if len(row) >= 4
                and row[1] in ("Deprecated", "Retired")
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", row[0])
            ]
    raise SourceError("Anthropic model status table was not found")


class GrayModelRowParser(HTMLParser):
    """Google marks completed shutdowns with a row-gray table class."""

    def __init__(self) -> None:
        super().__init__()
        self.models: set[str] = set()
        self.gray = False
        self.first_cell = False
        self.cell_count = 0
        self.words: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.gray = "row-gray" in (dict(attrs).get("class") or "").split()
            self.cell_count = 0
        elif self.gray and tag in ("td", "th"):
            self.first_cell = self.cell_count == 0
            self.cell_count += 1
            if self.first_cell:
                self.words = []

    def handle_data(self, data: str) -> None:
        if self.first_cell:
            self.words.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self.first_cell:
            name = clean_text(" ".join(self.words))
            if MODEL_ID.fullmatch(name):
                self.models.add(normalize_model(name))
            self.first_cell = False
        elif tag == "tr":
            self.gray = False


def google_markdown_tables(
    document: str,
) -> list[tuple[list[str], list[list[str]]]]:
    """Read the Markdown source DevSite serves inside its noscript pre block.

    Google's documentation shell renders client-side and embeds the page's
    Markdown source escaped inside ``<noscript><pre>``. That source carries the
    tables as HTML tags and headings as Markdown ``##``/``###`` lines, so decode
    the entities and turn the headings into HTML headings for the shared table
    reader to keep the Deprecated models section context.
    """
    pre = re.search(
        r"<noscript>\s*<pre[^>]*>(.*?)</pre>\s*</noscript>",
        document,
        re.S | re.I,
    )
    if pre:
        source = html.unescape(pre.group(1))
    elif "&lt;table" in document:
        source = html.unescape(document)
    else:
        source = document

    def html_heading(match: re.Match[str]) -> str:
        level = len(match.group(1))
        title = re.sub(r"\s*\{#[^}]*\}\s*$", "", match.group(2)).strip()
        return f"<h{level}>{title}</h{level}>"

    converted = re.sub(
        r"^(#{1,6})\s+(.+?)\s*$", html_heading, source, flags=re.M
    )
    return [
        (
            headings,
            [
                [
                    clean_text(re.sub(r"`", "", markdown_link_text(cell)))
                    for cell in row
                ]
                for row in rows
            ],
        )
        for headings, rows in headed_document_tables(converted)
    ]


def google_marker_tables(
    document: str,
) -> list[tuple[list[str], list[list[str]]]]:
    """Read the docs platform's marker tables with their heading context.

    The deprecations page moved from rendered HTML tables to ``{% table %}``
    blocks: each cell is a ``*`` line and ``---`` separates rows. The heading is
    what separates an already-shutdown "Deprecated models" table from a schedule
    of earliest-possible dates.
    """
    return [
        (
            headings,
            [
                [
                    clean_text(re.sub(r"`", "", markdown_link_text(cell)))
                    for cell in row
                ]
                for row in rows
            ],
        )
        for headings, rows in marker_tables(document)
    ]


def gemini_events(document: str) -> list[LifecycleEvent]:
    """Use gray rows for actual shutdowns; other dates are only earliest dates."""
    gray_rows = GrayModelRowParser()
    gray_rows.feed(document)
    found = []
    for headings, rows in [
        *google_markdown_tables(document),
        *google_marker_tables(document),
    ]:
        if not rows or rows[0][:3] != ["Model", "Release date", "Shutdown date"]:
            continue
        heading_text = " ".join(headings)
        if "Managed agents" in heading_text or "Deprecated agents" in heading_text:
            continue
        deprecated = "deprecated models" in heading_text.lower()
        for row in rows[1:]:
            if len(row) < 3 or not model_ids(row[0]):
                continue
            confirmed = deprecated or normalize_model(row[0]) in gray_rows.models
            eos = date_value(row[2])
            if not eos and not confirmed:
                continue
            found.append(
                event(
                    row[0],
                    SOURCES["google"],
                    eos_at=eos,
                    eos_earliest=bool(eos),
                    notice_status="retired" if confirmed else "scheduled",
                    replacement=row[3] if len(row) > 3 else None,
                    scope="Gemini API",
                )
            )
    return found


# A retirement date a vendor qualifies is the earliest it could happen rather than
# the day it will: "July 21, 2027 or later" and "no sooner than May 20, 2028" both
# state a floor, and neither is a shutdown the vendor has announced.
EARLIEST_DATE_RE = re.compile(r"or later|or earlier|no sooner than|at the earliest", re.I)
NO_DATE_RE = re.compile(r"no (?:retirement )?date announced|not announced|^[-—]*$", re.I)


def google_cloud_events(document: str) -> list[LifecycleEvent]:
    """Read the model-versions schedule the page publishes for its own models."""
    found = []
    for _, rows in headed_document_tables(document):
        header = [clean_text(cell) for cell in rows[0]] if rows else []
        if "Model ID" not in header or "Retirement date" not in header:
            continue
        for row in rows[1:]:
            cells = [clean_text(cell) for cell in row] + [""] * len(header)
            model_id = cells[header.index("Model ID")]
            stated = cells[header.index("Retirement date")]
            if not model_id or NO_DATE_RE.match(stated):
                continue
            replacement = ""
            for key in ("Replacement model ID", "Recommended upgrade"):
                if key in header and cells[header.index(key)]:
                    replacement = cells[header.index(key)]
            earliest = bool(EARLIEST_DATE_RE.search(stated))
            when = date_value(stated)
            if when is None and not earliest:
                continue
            found.append(
                event(
                    model_id,
                    SOURCES["google-cloud"],
                    eos_at=when,
                    replacement=replacement or None,
                    end_behavior="unavailable",
                    eos_earliest=earliest,
                    scope="Vertex AI",
                )
            )
    return found


def azure_events(document: str) -> list[LifecycleEvent]:
    """Read Microsoft's own retirement schedule for the models it hosts.

    The page dates two milestones: the last day a model can be trained on, and the
    day its deployments stop. Only dates the vendor states are read — a training date
    published as a floor ("No earlier than 2027-04-01") is not a day anything happens,
    and recording it as one would assert a shutdown Microsoft did not announce. The
    model keeps the literal name Microsoft publishes, which is the name its price
    pages use as well; the version beside it pins the deployment rather than naming
    a different model.
    """
    found = []
    for _, rows in headed_document_tables(document):
        header = [clean_text(cell) for cell in rows[0]] if rows else []
        if "Model" not in header or "Deployment retirement date" not in header:
            continue
        for row in rows[1:]:
            cells = [clean_text(cell) for cell in row] + [""] * len(header)
            model_id = cells[header.index("Model")]
            when = date_value(cells[header.index("Deployment retirement date")])
            if not model_id or not when:
                continue
            found.append(
                event(
                    model_id,
                    SOURCES["azure"],
                    eos_at=when,
                    end_behavior="unavailable",
                    scope="Azure Foundry",
                )
            )
    return found


def bedrock_notice_row(row: dict[str, str], *, retired: bool) -> LifecycleEvent:
    """Keep Bedrock's namespaced ID and regional scope on its own milestones."""
    model_id = clean_text(row.get("Model ID", "")).strip("`")
    regions = clean_text(row.get("Regions", ""))
    if not model_id or not regions:
        raise SourceError("AWS Bedrock retirement row has no model ID or regional scope")
    dates: dict[str, str | None] = {}
    for column, field in (("Legacy date", "eom_at"), ("EOL date", "eos_at")):
        raw = row.get(column, "")
        dates[field] = date_value(raw)
        if dates[field] is None and raw not in ("", "-", "—", "N/A"):
            raise SourceError(f"AWS Bedrock retirement row has an unreadable {column}: {model_id}")
    return event(
        model_id, SOURCES["aws-bedrock"], **dates,
        notice_status=(
            "retired" if retired else "scheduled" if dates["eos_at"] else "legacy"
        ),
        end_behavior="unavailable",
        eos_earliest=bool(re.search(
            r"no sooner than|no earlier than|or later", row.get("EOL date", ""), re.I
        )),
        scope=f"Amazon Bedrock（区域：{regions}；不含私有延长访问协议）",
    )


def bedrock_events(document: str) -> list[LifecycleEvent]:
    """Read the official Markdown's scheduled tables and retired field lists."""
    found = []
    for section in re.split(
        r"(?m)(?=^(?:\*\*|#{1,6}\s+)Models (?:with a scheduled EOL date|that have reached EOL))",
        document,
    ):
        retired = "Models that have reached EOL" in next(iter(section.splitlines()), "")
        for _, rows in headed_document_tables(section):
            header = [clean_text(cell) for cell in rows[0]] if rows else []
            if not {"Model ID", "Regions", "EOL date"}.issubset(header):
                continue
            for row in rows[1:]:
                if len(row) != len(header):
                    raise SourceError("AWS Bedrock retirement table contains an incomplete row")
                found.append(bedrock_notice_row(dict(zip(header, row)), retired=retired))
        # AWS renders its historical HTML table as labelled Markdown lists.
        # Each repeated Regions field starts a separate scope for the same ID.
        for block in re.finditer(
            r"(?ms)^- \*\*[^*]+\*\*\s*\n(?P<body>.*?)(?=^- \*\*|\Z)", section
        ):
            fields: dict[str, str] = {}
            for field in re.finditer(r"\*\*([^*]+):\*\*\s*([^*\n]+)", block["body"]):
                label, value = field[1].strip(), field[2].strip().rstrip(" /")
                if label == "Regions" and "Regions" in fields:
                    found.append(bedrock_notice_row(fields, retired=retired))
                    fields = {"Model ID": fields.get("Model ID", "")}
                fields[label] = value
            if "Model ID" in fields:
                found.append(bedrock_notice_row(fields, retired=retired))
    return found


def openrouter_events(records: list[dict[str, Any]]) -> list[LifecycleEvent]:
    """Read the deprecation date each catalogue entry publishes for itself.

    OpenRouter dates an entry's withdrawal in the same record that prices it, and
    the date is published while the model is still served — so this is an announced
    end of service rather than the catalogue going quiet.
    """
    found = []
    for record in records:
        when = record.get("expiration_date")
        if not when:
            continue
        found.append(
            event(
                record["model_id"],
                record.get("source", {}).get("url") or OPENROUTER_MODELS_URL,
                eos_at=str(when),
                end_behavior="unavailable",
                scope="OpenRouter",
            )
        )
    return found


def kimi_events(document: str) -> list[LifecycleEvent]:
    section = document.split("## 已下线模型", 1)[-1]
    if section == document:
        raise SourceError("Kimi retired-model section was not found")
    dates: dict[str, str] = {}
    for line in section.splitlines():
        if not line.startswith(">") or not (when := date_value(line)):
            continue
        names = [name for name in re.findall(r"`([^`]+)`", line) if model_ids(name)]
        if names:
            dates[names[0]] = when
    names: list[str] = []
    retired: list[str] = []
    for _, rows in markdown_tables("## 已下线模型\n" + section):
        if not rows or "模型名称" not in rows[0][0]:
            continue
        for row in rows[1:]:
            names.extend(re.findall(r"`([^`]+)`", row[0]))
            # The page now states retirement as a status. Only rows that assert
            # the model is already offline are evidence; a promise with an
            # expected month is a schedule this reader has no exact date for.
            note = clean_text(row[1]) if len(row) > 1 else ""
            if "已下线" in note and "预计" not in note and "停止向新注册" not in note:
                retired.extend(re.findall(r"`([^`]+)`", row[0]))
    names.extend(dates)
    found = []
    for name in dict.fromkeys(names):
        matches = [key for key in dates if name == key or name.startswith(key + "-")]
        if matches:
            found.append(
                event(
                    name,
                    SOURCES["kimi"],
                    eos_at=dates[max(matches, key=len)],
                    end_behavior="unavailable",
                    scope="Kimi API",
                )
            )
        elif name in retired:
            found.append(
                event(
                    name,
                    SOURCES["kimi"],
                    notice_status="retired",
                    end_behavior="unavailable",
                    scope="Kimi API",
                )
            )
    return found


def xiaomi_events(document: str) -> list[LifecycleEvent]:
    tables = [rows for _, rows in headed_document_tables(document)]
    found = []
    for rows in tables:
        if not rows or "Deprecated Time" not in rows[0]:
            continue
        header = rows[0]
        model_col = 0
        eos_col = header.index("Deprecated Time")
        redirect_col = (
            header.index("System replacement time")
            if "System replacement time" in header
            else None
        )
        replacement_col = (
            header.index("System Replacement Model")
            if "System Replacement Model" in header
            else None
        )
        for row in rows[1:]:
            if eos_col >= len(row) or not (
                eos := date_value(row[eos_col], utc_offset="+08:00")
            ):
                continue
            redirect_at = (
                date_value(row[redirect_col], utc_offset="+08:00")
                if redirect_col is not None and redirect_col < len(row)
                else None
            )
            replacement = (
                row[replacement_col]
                if replacement_col is not None and replacement_col < len(row)
                else None
            )
            found.append(
                event(
                    row[model_col],
                    SOURCES["xiaomi"],
                    redirect_at=redirect_at,
                    eos_at=eos,
                    replacement=replacement,
                    end_behavior="unavailable",
                    scope="MiMo API",
                )
            )
    return found


def ant_ling_events(document: str) -> list[LifecycleEvent]:
    """Read planned and confirmed API shutdowns, without treating migration as redirect."""
    found = []
    for headings, rows in headed_document_tables(document):
        if not rows or "第三方平台" in headings:
            continue
        headers = [clean_text(cell) for cell in rows[0]]
        if "模型 ID" not in headers:
            continue
        date_col = next(
            (headers.index(label) for label in ("计划下架日期", "下架日期") if label in headers),
            None,
        )
        if date_col is None:
            continue
        model_col = headers.index("模型 ID")
        replacement_col = (
            headers.index("推荐替代模型") if "推荐替代模型" in headers else None
        )
        retired = "已下架" in headings
        for row in rows[1:]:
            if max(model_col, date_col) >= len(row) or not clean_text(row[model_col]):
                raise SourceError("Ant Ling retirement table contains an incomplete row")
            model_id = clean_text(row[model_col])
            raw_date = clean_text(row[date_col])
            eos = date_value(raw_date, utc_offset="+08:00")
            if eos is None and (not retired or raw_date not in ("", "-", "—")):
                raise SourceError(f"Ant Ling retirement date could not be read for {model_id}")
            replacement = (
                clean_text(row[replacement_col])
                if replacement_col is not None and replacement_col < len(row)
                else None
            )
            found.append(
                event(
                    model_id,
                    ANT_LING_DEPRECATION_URL,
                    eos_at=eos,
                    replacement=(
                        replacement if replacement not in ("", "-", "—") else None
                    ),
                    end_behavior="unavailable",
                    notice_status="retired" if retired else "scheduled",
                    scope="蚂蚁百灵 API",
                )
            )
    return found


def zhipu_events(pages: dict[str, str]) -> list[LifecycleEvent]:
    """Read explicit status sentences on model pages, without assuming a timetable."""
    found: dict[str, LifecycleEvent] = {}
    status_pattern = re.compile(
        r"(?P<status>已下线|即将下线|将于\s*[^。；，]{0,45}?下线)"
    )
    for url, document in pages.items():
        page_found = False
        for line in document.splitlines():
            match = status_pattern.search(line)
            if not match:
                continue
            names = model_ids(line[: match.start()])
            if not names:
                continue
            page_found = True
            sentence = line[match.end() :]
            replacements = model_ids(sentence)
            redirect = "自动路由" in sentence
            status = "retired" if match["status"] == "已下线" else "scheduled"
            eos = date_value(match["status"]) if "将于" in match["status"] else None
            if redirect:
                behavior = "redirect"
            elif status == "retired":
                behavior = "unavailable"
            else:
                behavior = "unknown"
            for name in names:
                found[name] = event(
                    name,
                    url,
                    eos_at=eos,
                    replacement=replacements[0] if replacements else None,
                    end_behavior=behavior,
                    notice_status=status,
                    scope="智谱 BigModel API",
                )
        if not page_found:
            raise SourceError(f"Zhipu model page published no readable status: {url}")
    return list(found.values())


def _minimax_notice_blocks(document: str) -> Iterator[tuple[str, str]]:
    """An exported quote owns the same scope as its original MDX container."""
    for match in re.finditer(r"<(Accordion|Note)\b([^>]*)>(.*?)</\1>", document, re.I | re.S):
        title = re.search(r'''\btitle\s*=\s*(["'])(.*?)\1''', match[2])
        yield clean_text(title[2]) if title else "", match[3]
    lines: list[str] = []
    fence = ""
    for line in [*document.splitlines(), ""]:
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            fence = "" if fence == marker[1][0] else marker[1][0]
        quote = re.match(r"^\s*> ?(.*)$", line) if not fence and not marker else None
        if quote:
            lines.append(quote[1])
        elif lines:
            # The newer export marks a container as ``[accordion] Legacy Models``
            # instead of the ``**Legacy Models**`` label it used before. The marker
            # names the container, not the scope, so it comes off the title.
            title = re.sub(r"^\[(?:accordion|tab)\]\s*", "", lines[0], flags=re.I)
            yield clean_text(title), "\n".join(lines)
            lines = []


def minimax_events(document: str) -> list[LifecycleEvent]:
    """Legacy stays distinct from shutdown in both MDX and exported Markdown."""
    found: list[LifecycleEvent] = []
    for title, body in _minimax_notice_blocks(document):
        if title.lower() == "legacy models":
            legacy: list[LifecycleEvent] = []
            for _, table in markdown_tables(body):
                column = next(
                    (index for index, header in enumerate(table[0])
                     if clean_text(header).lower() in ("model", "models")),
                    None,
                )
                if column is None:
                    continue
                for row in table[1:]:
                    if len(row) > column and (name := markdown_link_text(row[column])):
                        legacy.append(event(
                            name, SOURCES["minimax"],
                            notice_status="legacy", scope="MiniMax API",
                        ))
            if not legacy:
                raise SourceError("MiniMax legacy section published no readable model table")
            found.extend(legacy)
        note = clean_text(" ".join(value for _, value in prose_blocks(body)))
        if "free music generation apis" not in note.lower():
            continue
        music = re.search(
            r"free music generation APIs\s*\((?P<ids>[^)]+)\)\s*"
            r"will be discontinued",
            note,
            re.I | re.S,
        )
        eos = date_value(note)
        names = model_ids(music["ids"]) if music else []
        if not names or not eos:
            raise SourceError("MiniMax free music shutdown notice changed shape")
        found.extend(
            event(
                name, SOURCES["minimax"], eos_at=eos,
                end_behavior="unavailable", notice_status="scheduled",
                scope="MiniMax free music API",
            )
            for name in names
        )
    return found


class NoticeLinkParser(HTMLParser):
    """Collect official announcement links and their visible titles."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.href: str | None = None
        self.words: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.words = []

    def handle_data(self, data: str) -> None:
        if self.href is not None:
            self.words.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.href:
            self.links.append((self.href, clean_text(" ".join(self.words))))
            self.href = None


def tencent_events(client: Any, index: str) -> list[LifecycleEvent]:
    """The TokenHub index links individual notices with exact model IDs and dates."""
    parser = NoticeLinkParser()
    parser.feed(index)
    notices = [
        urljoin(SOURCES["tencent"], href)
        for href, title in parser.links
        if "TokenHub" in title and "模型下线" in title and "/announce/detail/" in href
    ]
    if not notices:
        raise SourceError(
            "Tencent retirement index contained no readable model shutdown links "
            f"(source: {SOURCES['tencent']}; response: {len(index)} characters)"
        )
    found = []
    # The index is newest first. A bounded read stays inside the shared per-host
    # request budget, while archived events retain older notices on later scans.
    # A normal scan also reads the catalogue, prices, and this index on the same
    # host. Reserve those three requests before following individual notices.
    selected = list(dict.fromkeys(notices))[:17]
    for url in selected:
        found.extend(tencent_notice(client.get_text(url), url))
    if not found:
        raise SourceError(
            "Tencent model shutdown links were readable but their milestones "
            "could not be parsed; sources: " + ", ".join(selected)
        )
    return found


def tencent_notice(page: str, url: str) -> list[LifecycleEvent]:
    """Read both prose and labelled shutdown schedules, preserving exact IDs."""
    body = clean_zero_width_text(page)
    ids = re.search(r"model\s*参数值[：:]\s*([^）)]+)", body, re.I)
    if not ids:
        affected = re.search(r"下线模型[：:]\s*([^。]+)", body)
        ids = re.search(r"[（(]([^）)]+)[）)]", affected[1]) if affected else None
    clock = "北京时间\\s*" + NUMERIC_DATE_RE.pattern
    end = re.search(r"(" + clock + r")\s*起?\s*正式下线", body)
    if not end:
        end = re.search(r"下线时间[：:]\s*(" + clock + r")", body)
    if not ids or not end or not (eos := date_value(end[1], utc_offset="+08:00")):
        return []
    metadata_at = body.rfind("addTime")
    announced = (
        date_value(body[metadata_at : metadata_at + 100], utc_offset="+08:00")
        if metadata_at >= 0
        else None
    )
    redirect = re.search(r"自动切换将于(" + clock + r")", body)
    if not redirect:
        redirect = re.search(
            r"自(" + clock + r")\s*起[，,]\s*系统将[^。]*自动切换", body
        )
    redirected = bool(redirect) or "系统将自动为您切换" in body or "自动升级" in body
    replacement_match = re.search(r"系统将自动为您切换至\s*([^。；]+)", body)
    replacement = (
        clean_text(replacement_match[1]).removesuffix("模型").strip()
        if replacement_match
        else None
    )
    # A current/latest model at announcement time is not a fixed redirect target.
    # Conditional redirects cannot claim every user will be migrated.
    if replacement and re.search(r"最新|实际切换|届时|latest", replacement, re.I):
        replacement = None
    conditional = bool(re.search(r"符合条件的用户|不满足上述条件|不满足.*条件", body))
    shutdown_statement = re.split(r"[。；;]", body[: end.end()])[-1]
    earliest = bool(re.search(r"最早|预计|可能|不早于", shutdown_statement))
    return [
        event(
            name,
            url,
            announced_at=announced,
            redirect_at=(
                date_value(redirect[1], utc_offset="+08:00") if redirect else None
            ),
            eos_at=eos,
            eos_earliest=earliest,
            replacement=replacement,
            end_behavior="redirect" if redirected else "unknown",
            scope=(
                "TokenHub（自动切换仅适用于公告指定条件）"
                if conditional
                else "TokenHub"
            ),
        )
        for name in model_ids(ids[1])
    ]


def xai_events(client: Any, index: str) -> list[LifecycleEvent]:
    """Discover migration notices from xAI's official documentation index."""
    links = re.findall(
        r"\((https://docs\.(?:x\.ai|grok\.com)/developers/migration/[^)]+\.md)\)", index
    )
    found = []
    for url in dict.fromkeys(links):
        document = client.get_text(url)
        headline = document.splitlines()[:12]
        redirect = date_value(" ".join(headline))
        if not redirect:
            continue
        timed = re.search(
            r"Effective\s+(?P<date>"
            + ENGLISH_DATE.pattern
            + r")\s+at\s+(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>AM|PM)\s*PT",
            document,
            re.I,
        )
        if timed:
            hour = int(timed["hour"]) % 12 + (
                12 if timed["ampm"].upper() == "PM" else 0
            )
            local = datetime.fromisoformat(redirect).replace(
                hour=hour,
                minute=int(timed["minute"]),
                tzinfo=ZoneInfo("America/Los_Angeles"),
            )
            redirect = local.isoformat(timespec="minutes")
        announced = None
        match = re.search(r"(?:notice|announc\w*)[^.\n]{0,100}", document, re.I)
        if match:
            announced = date_value(match[0])
        for _, rows in markdown_tables(document):
            if not rows or "Model being retired" not in rows[0][0]:
                continue
            for row in rows[1:]:
                if len(row) < 2:
                    continue
                names = re.findall(r"`([^`]+)`", row[0])
                replacements = re.findall(r"`([^`]+)`", row[1])
                for name in names:
                    found.append(
                        event(
                            name,
                            url,
                            announced_at=announced,
                            redirect_at=redirect,
                            replacement=replacements[0] if replacements else None,
                            end_behavior="redirect",
                            scope="xAI API",
                        )
                    )
    return found


def deepseek_events(entries: list[UpdateEntry]) -> list[LifecycleEvent]:
    """Record only explicit old-version withdrawals in the official changelog.

    The entry publishes both the date and the sentence, and the sentence names the
    ids it withdrew literally, so neither is inferred from the surrounding prose.
    Only the newest such entry is read: the log is a history, and a later entry
    restating an older withdrawal is the same event, not a second one.
    """
    for entry in entries:
        match = re.search(r"旧版本模型(?P<retired>[^。]+现已下线[^。]+。)", entry.body)
        if not match:
            continue
        replacement_match = re.search(
            r"模型名称更改为\s*(deepseek-[a-z0-9-.]+)", entry.body, re.I
        )
        replacement = replacement_match[1] if replacement_match else None
        return [
            event(
                name,
                DEEPSEEK_UPDATES_URL,
                announced_at=entry.published_at,
                eos_at=entry.published_at,
                end_behavior="redirect",
                replacement=replacement,
                scope="DeepSeek API",
            )
            for name in re.findall(r"deepseek-[a-z0-9-.]+", match["retired"], re.I)
            if name.lower() != (replacement or "").lower()
        ]
    return []


def mistral_events(client: Any) -> list[LifecycleEvent]:
    """Read per-model dates, while the policy alone defines old-ID behavior."""
    policy = client.get_text(MISTRAL_LIFECYCLE_URL)
    if not re.search(
        r"retired[^.]*requests[^.]*(?:400\s*invalid_model|404)",
        clean_text(policy),
        re.I,
    ):
        raise SourceError("Mistral lifecycle policy did not establish retired API behavior")
    catalogue = read_catalogue(client)
    current_ids = {
        normalize_model(name)
        for entry in catalogue.current_entries()
        for name in entry["identifiers"]["apiNames"]
    }
    found = []
    for entry in catalogue.entries:
        if entry["status"] not in ("Deprecated", "Retired"):
            continue
        notice_ids = entry.get("notice_ids") or []
        if not notice_ids:
            continue
        dates = {
            "announced_at": entry.get("deprecated_at"),
            "eos_at": entry.get("retired_at"),
        }
        for model_id in notice_ids:
            # The same public alias can now point at a current generation. An
            # older revision's dates do not retire that currently assigned ID.
            if normalize_model(model_id) in current_ids:
                continue
            found.append(event(
                model_id, model_url(entry), **dates,
                replacement=entry.get("replacement"),
                end_behavior="unavailable",
                notice_status="retired" if entry["status"] == "Retired" else "scheduled",
                scope="Mistral Serverless API",
            ))
    return found

PARSERS: dict[str, Callable[[str], list[LifecycleEvent]]] = {
    "volcengine": volcengine_events,
    "baidu": baidu_events,
    "kimi": kimi_events,
    "xiaomi": xiaomi_events,
    "ant-ling": ant_ling_events,
    "openai": openai_events,
    "anthropic": anthropic_events,
    "google": gemini_events,
    "minimax": minimax_events,
    "google-cloud": google_cloud_events,
    "azure": azure_events,
    "aws-bedrock": bedrock_events,
}


def read_events(
    provider_id: str, client: Any, records: list[dict[str, Any]]
) -> tuple[str | None, list[LifecycleEvent], list[str]]:
    """Read one provider's official evidence fresh on each scan.

    The third element names dated batches the read could not turn into model
    events — an official notice that published its list only as an image, with no
    readable equivalent — so the result stays a successful read that says what is
    missing instead of one that claims nothing could be read at all.
    """
    if provider_id in NO_PUBLIC_SCHEDULE:
        return None, [], []
    if provider_id == "openrouter":
        found = openrouter_events(records)
        if not found:
            raise SourceError(
                "OpenRouter catalogue published no dated deprecation"
            )
        return OPENROUTER_MODELS_URL, found, []
    if provider_id == "mistral":
        found = mistral_events(client)
        if not found:
            raise SourceError("Mistral model directory published no retirement notices")
        return MISTRAL_MODELS_URL, found, []
    url = SOURCES.get(provider_id)
    if not url:
        return None, [], []
    if provider_id == "zhipu":
        pages = {page_url: client.get_text(page_url) for page_url in ZHIPU_NOTICE_URLS}
        found = zhipu_events(pages)
        if not found:
            raise SourceError("Zhipu model pages published no readable withdrawal notices")
        return url, found, []
    if provider_id == "deepseek":
        # Read the same dated entries the price stamp and the introductions use,
        # rather than scraping the withdrawal sentence out of a whole HTML page.
        found = deepseek_events(read_updates(client))
        if not found:
            raise SourceError(
                "DeepSeek update log published no readable withdrawal notice"
            )
        return url, found, []
    if provider_id == "tencent":
        document = read_tencent_article(client, url).get("body")
        if not isinstance(document, str) or not document.strip():
            raise SourceError(f"Tencent retirement document published no HTML; source: {url}")
    else:
        document = client.get_text(
            VOLCENGINE_NOTICE_API if provider_id == "volcengine" else url
        )
    if provider_id == "volcengine":
        try:
            document = json.loads(document)["Result"]["MDContent"]
        except (ValueError, KeyError, TypeError) as exc:
            raise SourceError("unexpected Volcengine retirement document response") from exc
        if not isinstance(document, str) or not document.strip():
            raise SourceError("Volcengine retirement document published no Markdown")
    image_only_dates: list[str] = []
    if provider_id == "tencent":
        found = tencent_events(client, document)
    elif provider_id == "aliyun":
        found, image_only_dates = aliyun_events(client, document)
    elif provider_id == "xai":
        found = xai_events(client, document)
    else:
        found = PARSERS[provider_id](document)
    if not found:
        raise SourceError(
            f"{provider_id} published no readable model retirement milestones"
        )
    return url, found, image_only_dates
