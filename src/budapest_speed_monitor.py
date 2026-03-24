from __future__ import annotations

import dataclasses
import datetime as dt
import html
import json
import os
import pathlib
import re
import urllib.parse
import zipfile
from collections.abc import Iterable

import scrapy
from scrapy.crawler import CrawlerProcess


OFFICIAL_NEWS_HINTS = (
    "hír",
    "hírek",
    "news",
    "aktuális",
    "aktualitás",
    "közlemény",
    "sajtó",
    "magazin",
    "újság",
    "portal",
)

DEFAULT_HEADERS = [
    "run_date",
    "district",
    "source_site",
    "article_title",
    "article_url",
    "published_date",
    "matched_terms",
    "model_decision",
    "reason",
]

DEFAULT_NEWS_SUFFIXES = (
    "/hirek",
    "/hírek",
    "/news",
    "/aktualis",
    "/aktualitasok",
    "/sajto",
    "/kozlemenyek",
    "/onkormanyzat/hirek",
    "/rovat/hirek",
)


@dataclasses.dataclass
class Source:
    district: str
    display_name: str
    official_url: str
    seed_urls: list[str] | None = None
    extra_urls: list[str] | None = None


@dataclasses.dataclass
class ArticleRecord:
    run_date: str
    district: str
    source_site: str
    article_title: str
    article_url: str
    published_date: str
    matched_terms: str
    model_decision: str
    reason: str
    content_snippet: str = ""

    def to_row(self) -> dict[str, str]:
        return {
            "run_date": self.run_date,
            "district": self.district,
            "source_site": self.source_site,
            "article_title": self.article_title,
            "article_url": self.article_url,
            "published_date": self.published_date,
            "matched_terms": self.matched_terms,
            "model_decision": self.model_decision,
            "reason": self.reason,
        }


def load_settings(settings_path: str) -> dict:
    path = pathlib.Path(settings_path).resolve()
    settings = json.loads(path.read_text(encoding="utf-8"))
    project_root = path.parent.parent if path.parent.name.lower() == "config" else path.parent
    for key in ("source_registry", "state_file"):
        value = pathlib.Path(settings["paths"][key])
        if not value.is_absolute():
            settings["paths"][key] = str((project_root / value).resolve())
    return settings


def load_sources(settings: dict) -> list[Source]:
    data = json.loads(pathlib.Path(settings["paths"]["source_registry"]).read_text(encoding="utf-8"))
    return [Source(**item) for item in data]


def ensure_directories(settings: dict) -> None:
    state_path = pathlib.Path(settings["paths"]["state_file"])
    state_path.parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(settings["paths"]["output_workbook"]).parent.mkdir(parents=True, exist_ok=True)


def load_state(settings: dict) -> dict:
    path = pathlib.Path(settings["paths"]["state_file"])
    if not path.exists():
        return {"seen_urls": [], "rows": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(settings: dict, state: dict) -> None:
    path = pathlib.Path(settings["paths"]["state_file"])
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    normalized = text.lower()
    normalized = normalized.translate(
        str.maketrans(
            {
                "á": "a",
                "é": "e",
                "í": "i",
                "ó": "o",
                "ö": "o",
                "ő": "o",
                "ú": "u",
                "ü": "u",
                "ű": "u",
            }
        )
    )
    return re.sub(r"\s+", " ", normalized).strip()


def strip_html(raw_html: str) -> str:
    text = re.sub(r"(?is)<script.*?</script>", " ", raw_html)
    text = re.sub(r"(?is)<style.*?</style>", " ", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def canonical_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def likely_news_link(url: str, text: str) -> bool:
    haystack = normalize_text(f"{url} {text}")
    return any(hint in haystack for hint in OFFICIAL_NEWS_HINTS)


def likely_article_url(url: str) -> bool:
    normalized = normalize_text(url)
    if re.search(r"\.(jpg|jpeg|png|gif|svg|pdf|doc|docx|xls|xlsx|zip)$", normalized):
        return False
    if re.search(r"/(wp-admin|login|bejelentkezes|kereses|search|tag|cimke)\b", normalized):
        return False
    if re.search(r"/(category|kategoria)/", normalized):
        return False
    return bool(re.search(r"(20\d{2}|hir|hír|news|cikk|article|sajto|kozlemeny|közlemény|aktual)", normalized))


def likely_listing_url(url: str, text: str) -> bool:
    normalized = normalize_text(f"{url} {text}")
    if re.search(r"\.(jpg|jpeg|png|gif|svg|pdf|doc|docx|xls|xlsx|zip)$", normalized):
        return False
    return any(
        marker in normalized
        for marker in (
            "/hirek",
            "/hírek",
            "/news",
            "/articles",
            "/kategoria/hirek",
            "/category/",
            "/hirdetotabla",
            "hírek",
            "hirek",
            "news",
            "articles",
            "közlemény",
            "kozlemeny",
        )
    )


def should_follow_internal_url(url: str) -> bool:
    normalized = normalize_text(url)
    if re.search(r"\.(jpg|jpeg|png|gif|svg|pdf|doc|docx|xls|xlsx|zip|mp4|mp3)$", normalized):
        return False
    if re.search(r"[?&](replytocom|output)=|/wp-admin\b|/feed\b", normalized):
        return False
    return True


def article_title_from_html(raw_html: str) -> str:
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw_html)
    if title_match:
        return strip_html(title_match.group(1))
    h1_match = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", raw_html)
    if h1_match:
        return strip_html(h1_match.group(1))
    return ""


def article_published_date(raw_html: str) -> str:
    for pattern in (
        r'(?i)(?:datetime|content)\s*=\s*"((?:20\d{2})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?:[t ][^"]+)?)"',
        r"(?i)((?:20\d{2})\.(?:0?[1-9]|1[0-2])\.(?:0?[1-9]|[12]\d|3[01])\.)",
        r"(?i)((?:20\d{2})/(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01]))",
    ):
        match = re.search(pattern, raw_html)
        if match:
            return match.group(1).strip()
    return ""


def recent_enough(published_date: str, lookback_days: int) -> bool:
    if not published_date:
        return True
    normalized = published_date.strip()
    if "T" in normalized:
        normalized = normalized.split("T", 1)[0]
    if " " in normalized and "-" in normalized:
        normalized = normalized.split(" ", 1)[0]
    for candidate, fmt in (
        (normalized, "%Y-%m-%d"),
        (normalized, "%Y.%m.%d."),
        (normalized, "%Y/%m/%d"),
    ):
        try:
            parsed = dt.datetime.strptime(candidate, fmt)
            return parsed.date() >= (dt.date.today() - dt.timedelta(days=lookback_days))
        except ValueError:
            continue
    return True


def matched_keywords(text: str, keywords: Iterable[str]) -> list[str]:
    normalized = normalize_text(text)
    matches = []
    for keyword in keywords:
        if normalize_text(keyword) in normalized and keyword not in matches:
            matches.append(keyword)
    return matches


def is_speed_limit_candidate(title: str, plain_text: str, matches: list[str]) -> bool:
    return bool(matches)


def review_article_with_model(record: ArticleRecord, settings: dict) -> tuple[bool, str, str]:
    if not settings["openai"]["enabled"] or not os.environ.get("OPENAI_API_KEY"):
        return True, "keyword_only", "OPENAI_API_KEY missing or model review disabled; kept based on keyword match."

    import urllib.request
    import ssl

    payload = {
        "model": settings["openai"]["model"],
        "reasoning": {"effort": settings["openai"]["reasoning_effort"]},
        "instructions": (
            "You review Hungarian local-government news. "
            "Return relevant=true only when the article is about a district-level speed-limit change, "
            "a reduction in speed limits, Tempo 30 expansion, or another traffic-calming measure that materially "
            "changes how fast vehicles may travel. Return not_relevant for roadworks, parking, general safety "
            "messaging, or transport news without a speed-limit or traffic-calming policy change."
        ),
        "input": (
            f"District: {record.district}\n"
            f"Source: {record.source_site}\n"
            f"Title: {record.article_title}\n"
            f"Published: {record.published_date}\n"
            f"Matched terms: {record.matched_terms}\n"
            f"Snippet:\n{record.content_snippet}"
        ),
        "text": {
            "format": {
                "type": "json_schema",
                "name": "speed_limit_review",
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "relevant": {"type": "boolean"},
                        "model_decision": {
                            "type": "string",
                            "enum": ["speed_limit_change", "traffic_calming_related", "not_relevant"],
                        },
                        "reason": {"type": "string"},
                    },
                    "required": ["relevant", "model_decision", "reason"],
                },
            }
        },
    }

    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        settings["openai"]["base_url"],
        data=body,
        headers={
            "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60, context=ssl.create_default_context()) as response:
            parsed = json.loads(response.read().decode("utf-8"))
    except Exception:
        return True, "keyword_only", "OpenAI review failed; kept based on keyword match."

    output_text = parsed.get("output_text", "")
    if not output_text:
        for item in parsed.get("output", []):
            for content in item.get("content", []):
                maybe_text = content.get("text")
                if maybe_text:
                    output_text = maybe_text
                    break
            if output_text:
                break
    if not output_text:
        return True, "keyword_only", "OpenAI response did not contain parseable JSON; kept based on keyword match."

    try:
        review = json.loads(output_text)
    except json.JSONDecodeError:
        return True, "keyword_only", "OpenAI response JSON parsing failed; kept based on keyword match."

    return bool(review["relevant"]), review["model_decision"], review["reason"]


def build_source_seed_urls(source: Source) -> list[str]:
    seed_urls = [source.official_url]
    seed_urls.extend(source.seed_urls or [])
    seed_urls.extend(source.extra_urls or [])
    for suffix in DEFAULT_NEWS_SUFFIXES:
        seed_urls.append(urllib.parse.urljoin(source.official_url.rstrip("/") + "/", suffix.lstrip("/")))
    unique: list[str] = []
    for candidate in seed_urls:
        item = canonical_url(candidate)
        if item not in unique:
            unique.append(item)
    return unique


class BudapestSpeedSpider(scrapy.Spider):
    name = "budapest_speed_monitor"

    def __init__(
        self,
        *,
        sources: list[Source],
        settings_data: dict,
        seen_urls: set[str],
        lookback_days: int,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.sources = sources
        self.settings_data = settings_data
        self.lookback_days = lookback_days
        self.known_seen_urls = set(seen_urls)
        self.records: list[ArticleRecord] = []
        self.per_source_state: dict[str, dict] = {}
        self.max_seed_pages = int(settings_data["crawl"]["max_seed_pages_per_source"])
        self.max_pages = int(settings_data["crawl"]["max_pages_per_source"])
        self.max_matches = int(settings_data["crawl"]["max_matches_per_source"])
        self.max_depth = int(settings_data["crawl"]["max_depth_per_source"])
        self.keywords = settings_data["filtering"]["keywords"]

        for source in sources:
            seed_urls = build_source_seed_urls(source)
            self.per_source_state[source.district] = {
                "source": source,
                "allowed_hosts": {
                    urllib.parse.urlsplit(source.official_url).netloc,
                    *(urllib.parse.urlsplit(url).netloc for url in seed_urls),
                },
                "seed_urls": seed_urls[: self.max_seed_pages],
                "scheduled_pages": set(),
                "visited_pages": set(),
                "matched_urls": set(),
            }

    def start_requests(self):
        for source in self.sources:
            state = self.per_source_state[source.district]
            for url in state["seed_urls"]:
                state["scheduled_pages"].add(canonical_url(url))
                yield scrapy.Request(
                    url,
                    callback=self.parse_page,
                    errback=self.handle_request_error,
                    dont_filter=True,
                    meta={"district": source.district, "depth_level": 0},
                )

    def handle_request_error(self, failure):
        request = failure.request
        self.logger.debug("Request failed for %s: %s", request.url, failure.value)

    def parse_page(self, response: scrapy.http.Response):
        district = response.meta["district"]
        state = self.per_source_state[district]
        current_url = canonical_url(response.url)
        if current_url in state["visited_pages"]:
            return
        state["visited_pages"].add(current_url)
        state["allowed_hosts"].add(urllib.parse.urlsplit(response.url).netloc)
        current_depth = int(response.meta.get("depth_level", 0))

        self.maybe_collect_record(state["source"], response)

        if len(state["visited_pages"]) >= self.max_pages or current_depth >= self.max_depth:
            return

        for href, text in extract_links_from_response(response):
            url = canonical_url(response.urljoin(href))
            host = urllib.parse.urlsplit(url).netloc
            if not host:
                continue
            if not should_follow_internal_url(url):
                continue
            if host not in state["allowed_hosts"]:
                continue
            if not self.should_queue_page(district, url):
                continue
            if likely_listing_url(url, text) or likely_article_url(url) or likely_news_link(url, text):
                yield scrapy.Request(
                    url,
                    callback=self.parse_page,
                    errback=self.handle_request_error,
                    dont_filter=True,
                    meta={"district": district, "depth_level": current_depth + 1},
                )
            elif current_depth + 1 <= self.max_depth:
                yield scrapy.Request(
                    url,
                    callback=self.parse_page,
                    errback=self.handle_request_error,
                    dont_filter=True,
                    meta={"district": district, "depth_level": current_depth + 1},
                )

    def should_queue_page(self, district: str, url: str) -> bool:
        state = self.per_source_state[district]
        if len(state["scheduled_pages"]) >= self.max_pages:
            return False
        canonical = canonical_url(url)
        if canonical in state["visited_pages"]:
            return False
        if canonical in state["scheduled_pages"]:
            return False
        state["scheduled_pages"].add(canonical)
        return True

    def maybe_collect_record(self, source: Source, response: scrapy.http.Response) -> None:
        district = source.district
        state = self.per_source_state[district]
        canonical = canonical_url(response.url)
        if canonical in self.known_seen_urls or canonical in state["matched_urls"]:
            return
        if len(state["matched_urls"]) >= self.max_matches:
            return
        raw_html = response.text
        title = article_title_from_html(raw_html)
        published_date = article_published_date(raw_html)
        if not recent_enough(published_date, self.lookback_days):
            return

        plain_text = strip_html(raw_html)
        matches = matched_keywords(f"{title} {plain_text}", self.keywords)
        if not is_speed_limit_candidate(title, plain_text, matches):
            return

        record = ArticleRecord(
            run_date=dt.date.today().isoformat(),
            district=source.district,
            source_site=urllib.parse.urlsplit(response.url).netloc,
            article_title=title,
            article_url=canonical,
            published_date=published_date,
            matched_terms="; ".join(matches),
            model_decision="",
            reason="",
            content_snippet=plain_text[:2500],
        )
        relevant, model_decision, reason = review_article_with_model(record, self.settings_data)
        if not relevant:
            return
        record.model_decision = model_decision
        record.reason = reason
        self.records.append(record)
        self.known_seen_urls.add(canonical)
        state["matched_urls"].add(canonical)


def extract_links_from_response(response: scrapy.http.Response) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    for anchor in response.css("a"):
        href = anchor.attrib.get("href")
        if not href or href.startswith("#") or href.lower().startswith(("javascript:", "mailto:")):
            continue
        text = " ".join(part.strip() for part in anchor.css("::text").getall() if part.strip())
        results.append((href, text))
    return results


def collect_records_with_scrapy(
    sources: list[Source], settings: dict, seen_urls: set[str], lookback_days: int
) -> list[ArticleRecord]:
    spider_holder: dict[str, BudapestSpeedSpider] = {}

    class CaptureSpider(BudapestSpeedSpider):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            spider_holder["spider"] = self

    process = CrawlerProcess(
        settings={
            "LOG_ENABLED": False,
            "ROBOTSTXT_OBEY": False,
            "USER_AGENT": settings["crawl"]["user_agent"],
            "DOWNLOAD_TIMEOUT": int(settings["crawl"]["timeout_seconds"]),
            "RETRY_TIMES": 1,
            "TELNETCONSOLE_ENABLED": False,
            "CLOSESPIDER_ERRORCOUNT": 50,
            "REQUEST_FINGERPRINTER_IMPLEMENTATION": "2.7",
        }
    )
    process.crawl(
        CaptureSpider,
        sources=sources,
        settings_data=settings,
        seen_urls=seen_urls,
        lookback_days=lookback_days,
    )
    process.start()
    spider = spider_holder.get("spider")
    return spider.records if spider else []


def collect_specific_article_with_scrapy(
    source: Source, article_url: str, settings: dict, lookback_days: int
) -> ArticleRecord | None:
    spider_holder: dict[str, scrapy.Spider] = {}
    target_url = canonical_url(article_url)

    class SingleArticleSpider(scrapy.Spider):
        name = "budapest_speed_single_article"

        custom_settings = {
            "LOG_ENABLED": False,
        }

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.record: ArticleRecord | None = None
            spider_holder["spider"] = self

        def start_requests(self):
            yield scrapy.Request(
                article_url,
                callback=self.parse_article,
                errback=self.handle_request_error,
                dont_filter=True,
            )

        def handle_request_error(self, failure):
            self.logger.debug("Request failed for %s: %s", failure.request.url, failure.value)

        def parse_article(self, response: scrapy.http.Response):
            raw_html = response.text
            title = article_title_from_html(raw_html)
            published_date = article_published_date(raw_html)
            if not recent_enough(published_date, lookback_days):
                return
            plain_text = strip_html(raw_html)
            matches = matched_keywords(f"{title} {plain_text}", settings["filtering"]["keywords"])
            if not is_speed_limit_candidate(title, plain_text, matches):
                return
            record = ArticleRecord(
                run_date=dt.date.today().isoformat(),
                district=source.district,
                source_site=urllib.parse.urlsplit(response.url).netloc,
                article_title=title,
                article_url=canonical_url(response.url),
                published_date=published_date,
                matched_terms="; ".join(matches),
                model_decision="",
                reason="",
                content_snippet=plain_text[:2500],
            )
            relevant, model_decision, reason = review_article_with_model(record, settings)
            if not relevant or record.article_url != target_url:
                return
            record.model_decision = model_decision
            record.reason = reason
            self.record = record

    process = CrawlerProcess(
        settings={
            "LOG_ENABLED": False,
            "ROBOTSTXT_OBEY": False,
            "USER_AGENT": settings["crawl"]["user_agent"],
            "DOWNLOAD_TIMEOUT": int(settings["crawl"]["timeout_seconds"]),
            "RETRY_TIMES": 1,
            "TELNETCONSOLE_ENABLED": False,
        }
    )
    process.crawl(SingleArticleSpider)
    process.start()
    spider = spider_holder.get("spider")
    return getattr(spider, "record", None) if spider else None


def escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def excel_column_name(number: int) -> str:
    result = ""
    while number:
        number -= 1
        result = chr(65 + number % 26) + result
        number //= 26
    return result


def worksheet_xml(rows: list[dict[str, str]]) -> str:
    rendered_rows = []
    all_rows = [dict(zip(DEFAULT_HEADERS, DEFAULT_HEADERS, strict=True))] + rows
    for row_index, row in enumerate(all_rows, start=1):
        cells = []
        for column_index, header in enumerate(DEFAULT_HEADERS, start=1):
            value = escape_xml(str(row.get(header, "")))
            cell_ref = f"{excel_column_name(column_index)}{row_index}"
            cells.append(f'<c r="{cell_ref}" t="inlineStr"><is><t>{value}</t></is></c>')
        rendered_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        + "".join(rendered_rows)
        + "</sheetData></worksheet>"
    )


def write_xlsx(output_path: str, worksheet_name: str, rows: list[dict[str, str]]) -> None:
    output = pathlib.Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
  <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>""",
        )
        archive.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>""",
        )
        archive.writestr(
            "docProps/core.xml",
            f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:creator>Codex</dc:creator>
  <cp:lastModifiedBy>Codex</cp:lastModifiedBy>
  <dcterms:created xsi:type="dcterms:W3CDTF">{timestamp}</dcterms:created>
  <dcterms:modified xsi:type="dcterms:W3CDTF">{timestamp}</dcterms:modified>
</cp:coreProperties>""",
        )
        archive.writestr(
            "docProps/app.xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">
  <Application>Microsoft Excel</Application>
</Properties>""",
        )
        archive.writestr(
            "xl/workbook.xml",
            f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    <sheet name="{escape_xml(worksheet_name)}" sheetId="1" r:id="rId1"/>
  </sheets>
</workbook>""",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>""",
        )
        archive.writestr(
            "xl/styles.xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>
  <fills count="1"><fill><patternFill patternType="none"/></fill></fills>
  <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>
  <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>""",
        )
        archive.writestr("xl/worksheets/sheet1.xml", worksheet_xml(rows))


def article_record(source: Source, article_url: str, settings: dict) -> ArticleRecord | None:
    return collect_specific_article_with_scrapy(
        source,
        article_url,
        settings,
        int(settings["crawl"]["lookback_days_recent"]),
    )


def invoke_monitor(settings_path: str, mode: str = "weekly") -> dict[str, str | int]:
    settings = load_settings(settings_path)
    ensure_directories(settings)
    state = load_state(settings)
    seen_urls = set(state.get("seen_urls", []))
    rows = list(state.get("rows", []))
    starting_row_count = len(rows)
    lookback_days = int(settings["crawl"]["lookback_days_backfill"] if mode == "backfill" else settings["crawl"]["lookback_days_recent"])

    sources = load_sources(settings)
    for source in sources:
        print(f"Scanning district {source.district} ({source.official_url}) [{mode}]")

    records = collect_records_with_scrapy(sources, settings, seen_urls, lookback_days)
    for record in records:
        if record.article_url in seen_urls:
            continue
        rows.append(record.to_row())
        seen_urls.add(record.article_url)
        print(f"Matched {record.article_url}")

    state["rows"] = rows
    state["seen_urls"] = sorted(seen_urls)
    save_state(settings, state)
    write_xlsx(settings["paths"]["output_workbook"], settings["worksheet_name"], rows)
    added_count = len(rows) - starting_row_count
    print(f"Completed. Added {added_count} new rows. Workbook: {settings['paths']['output_workbook']}")
    return {
        "added_rows": added_count,
        "workbook": settings["paths"]["output_workbook"],
        "state_file": settings["paths"]["state_file"],
        "mode": mode,
    }
