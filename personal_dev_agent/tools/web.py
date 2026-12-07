"""Free, keyless read-only web tools with SSRF and XXE defenses."""
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from personal_dev_agent.tools.registry import ToolContext, ToolPolicyError, ToolRegistry, ToolSpec

MAX_WEB_BYTES = 262_144
_USER_AGENT = "JARVIS-Local/1.0"
_FORBIDDEN_XML = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _is_public_ip(ip_obj) -> bool:
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_https_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] | None = None,
    resolve_dns: bool = True,
) -> str:
    """Require an HTTPS public URL and block loopback/private/metadata targets."""
    if (not isinstance(url, str) or not url or len(url) > 500
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)):
        raise ToolPolicyError("invalid_url")
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ToolPolicyError("invalid_url") from None
    host = parsed.hostname
    if (parsed.scheme != "https" or not host
            or parsed.username is not None or parsed.password is not None
            or (port is not None and not 1 <= port <= 65535)):
        raise ToolPolicyError("invalid_url")
    lowered = host.lower().rstrip(".")
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise ToolPolicyError("blocked_private_host")
    if allowed_hosts is not None and lowered not in allowed_hosts:
        raise ToolPolicyError("host_not_allowed")
    try:
        ip_obj = ipaddress.ip_address(lowered)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if not _is_public_ip(ip_obj):
            raise ToolPolicyError("blocked_private_ip")
    elif resolve_dns:
        try:
            infos = socket.getaddrinfo(lowered, port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise ToolPolicyError("dns_resolution_failed") from None
        if not infos:
            raise ToolPolicyError("dns_resolution_failed")
        for _fam, _kind, _proto, _canon, sockaddr in infos:
            addr = sockaddr[0].split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(addr)
            except ValueError:
                raise ToolPolicyError("blocked_private_ip") from None
            if not _is_public_ip(resolved_ip):
                raise ToolPolicyError("blocked_private_ip")
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        joined = urllib.parse.urljoin(req.full_url, newurl)
        orig_host = urllib.parse.urlsplit(req.full_url).hostname
        new_host = urllib.parse.urlsplit(joined).hostname
        if not orig_host or not new_host or orig_host.lower() != new_host.lower():
            raise urllib.error.HTTPError(joined, code, "Cross-host redirect blocked", headers, fp)
        validate_public_https_url(joined, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, joined)


def default_http_get(url: str, timeout: float, max_bytes: int) -> bytes:
    validate_public_https_url(url, resolve_dns=True)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json, application/xml, text/xml, */*"})
    with opener.open(request, timeout=timeout) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ToolPolicyError("response_too_large")
    return data


def _fetch(
    context: ToolContext,
    url: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = MAX_WEB_BYTES,
    allowed_hosts: frozenset[str] | None = None,
) -> bytes:
    validate_public_https_url(
        url,
        allowed_hosts=allowed_hosts,
        resolve_dns=(context.http_get is None),
    )
    if context.http_get is not None:
        data = context.http_get(url, timeout, max_bytes)
        if not isinstance(data, (bytes, bytearray)) or len(data) > max_bytes:
            raise ToolPolicyError("response_too_large")
        return bytes(data)
    return default_http_get(url, timeout, max_bytes)


def _fetch_json(context: ToolContext, url: str, *, allowed_hosts: frozenset[str] | None = None) -> dict:
    raw = _fetch(context, url, allowed_hosts=allowed_hosts)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ToolPolicyError("invalid_web_json") from None
    if not isinstance(data, dict):
        raise ToolPolicyError("invalid_web_json")
    return data


def _collect_ddg_topics(items: list, out: list[dict], limit: int) -> None:
    for item in items:
        if len(out) >= limit:
            return
        if not isinstance(item, dict):
            continue
        if "Topics" in item and isinstance(item["Topics"], list):
            _collect_ddg_topics(item["Topics"], out, limit)
        elif "Text" in item:
            out.append({
                "text": str(item.get("Text", ""))[:300],
                "url": str(item.get("FirstURL", ""))[:300],
            })


def _web_search(args: dict, context: ToolContext) -> dict:
    query = args["query"].strip()
    if not query:
        raise ValueError("Search query cannot be empty")
    max_results = args.get("max_results", 5)
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "no_html": "1",
        "skip_disambig": "1",
    })
    data = _fetch_json(context, url, allowed_hosts=frozenset({"api.duckduckgo.com"}))
    related: list[dict] = []
    if isinstance(data.get("RelatedTopics"), list):
        _collect_ddg_topics(data["RelatedTopics"], related, max_results)
    heading = str(data.get("Heading", ""))
    abstract = str(data.get("AbstractText", ""))[:1000]
    abstract_url = str(data.get("AbstractURL", ""))
    lines = []
    if heading or abstract:
        lines.append(f"{heading}: {abstract}".strip(": "))
    if abstract_url:
        lines.append(f"Source: {abstract_url}")
    for entry in related:
        lines.append(f"- {entry['text']} ({entry['url']})")
    body = "\n".join(lines) if lines else "No DuckDuckGo instant results found."
    return {
        "ok": True,
        "heading": heading,
        "abstract": abstract,
        "source_url": abstract_url,
        "results": related,
        "evidence": f"LOCAL: DuckDuckGo search for {query!r}\n{body}",
    }


def _wikipedia_summary(args: dict, context: ToolContext) -> dict:
    topic = args["topic"].strip()
    if not topic:
        raise ValueError("Wikipedia topic cannot be empty")
    slug = urllib.parse.quote(topic.replace(" ", "_"), safe="")
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    data = _fetch_json(context, url, allowed_hosts=frozenset({"en.wikipedia.org"}))
    title = str(data.get("title", topic))
    description = str(data.get("description", ""))
    extract = str(data.get("extract", ""))[:1500]
    page_url = str((data.get("content_urls") or {}).get("desktop", {}).get("page", ""))
    lines = [f"{title}" + (f" — {description}" if description else "")]
    if extract:
        lines.append(extract)
    if page_url:
        lines.append(f"URL: {page_url}")
    return {
        "ok": True,
        "title": title,
        "description": description,
        "extract": extract,
        "url": page_url,
        "evidence": "LOCAL: Wikipedia summary\n" + "\n".join(lines),
    }


def _get_weather(args: dict, context: ToolContext) -> dict:
    location = args["location"].strip()
    if not location:
        raise ValueError("Location cannot be empty")
    geo_url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({
        "name": location,
        "count": "1",
        "language": "en",
        "format": "json",
    })
    geo = _fetch_json(context, geo_url, allowed_hosts=frozenset({"geocoding-api.open-meteo.com"}))
    results = geo.get("results") or []
    if not results or not isinstance(results[0], dict):
        return {
            "ok": False,
            "evidence": f"LOCAL: no weather location found for {location!r}",
        }
    place = results[0]
    lat, lon = place["latitude"], place["longitude"]
    resolved_name = ", ".join(str(place[k]) for k in ("name", "admin1", "country") if place.get(k))
    forecast_url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": str(lat),
        "longitude": str(lon),
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": "3",
        "timezone": "auto",
    })
    forecast = _fetch_json(context, forecast_url, allowed_hosts=frozenset({"api.open-meteo.com"}))
    current = forecast.get("current") or {}
    daily = forecast.get("daily") or {}
    days = []
    dates = daily.get("time") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    precip = daily.get("precipitation_probability_max") or []
    for idx, day in enumerate(dates[:3]):
        days.append({
            "date": day,
            "temp_max_c": tmax[idx] if idx < len(tmax) else None,
            "temp_min_c": tmin[idx] if idx < len(tmin) else None,
            "precip_prob": precip[idx] if idx < len(precip) else None,
        })
    summary_lines = [
        f"Weather for {resolved_name}: {current.get('temperature_2m')}C "
        f"(feels {current.get('apparent_temperature')}C), "
        f"humidity {current.get('relative_humidity_2m')}%, "
        f"wind {current.get('wind_speed_10m')} km/h",
    ]
    for item in days:
        summary_lines.append(
            f"- {item['date']}: {item['temp_min_c']}..{item['temp_max_c']}C, precip {item['precip_prob']}%"
        )
    return {
        "ok": True,
        "location": resolved_name,
        "current": current,
        "daily": days,
        "evidence": "LOCAL: " + "\n".join(summary_lines),
    }


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(elem, name: str) -> str:
    for child in elem:
        if _local_tag(child.tag) == name and child.text:
            return child.text.strip()
    return ""


def _fetch_rss(args: dict, context: ToolContext) -> dict:
    url = args["url"]
    max_items = args.get("max_items", 5)
    raw = _fetch(context, url)
    try:
        xml_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ToolPolicyError("invalid_rss_encoding") from None
    if _FORBIDDEN_XML.search(xml_text):
        raise ToolPolicyError("forbidden_xml_dtd")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        raise ToolPolicyError("invalid_rss_xml") from None
    root_name = _local_tag(root.tag)
    items: list[dict] = []
    feed_title = ""
    if root_name == "rss":
        channel = next((c for c in root if _local_tag(c.tag) == "channel"), None)
        if channel is None:
            raise ToolPolicyError("invalid_rss_xml")
        feed_title = _child_text(channel, "title")
        for item in channel:
            if _local_tag(item.tag) != "item":
                continue
            items.append({
                "title": _child_text(item, "title")[:200],
                "link": _child_text(item, "link")[:300],
                "published": _child_text(item, "pubDate")[:100],
            })
            if len(items) >= max_items:
                break
    elif root_name == "feed":
        feed_title = _child_text(root, "title")
        for entry in root:
            if _local_tag(entry.tag) != "entry":
                continue
            link_href = ""
            for child in entry:
                if _local_tag(child.tag) == "link":
                    link_href = (child.attrib.get("href") or child.text or "").strip()
                    if link_href:
                        break
            items.append({
                "title": _child_text(entry, "title")[:200],
                "link": link_href[:300],
                "published": (_child_text(entry, "updated") or _child_text(entry, "published"))[:100],
            })
            if len(items) >= max_items:
                break
    else:
        raise ToolPolicyError("unsupported_feed_format")
    lines = [f"Feed: {feed_title or url}"]
    for entry in items:
        lines.append(f"- {entry['title']} ({entry['link']})")
    return {
        "ok": True,
        "title": feed_title,
        "items": items,
        "evidence": "LOCAL: " + "\n".join(lines),
    }


def register_web_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="web_search",
        description="Search public web summaries via DuckDuckGo Instant Answer API (no API key).",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=10.0,
        handler=_web_search,
    ))
    registry.register(ToolSpec(
        name="wikipedia_summary",
        description="Fetch a concise summary from Wikipedia REST API.",
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "required": ["topic"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=10.0,
        handler=_wikipedia_summary,
    ))
    registry.register(ToolSpec(
        name="get_weather",
        description="Fetch current weather and 3-day forecast via Open-Meteo (no API key).",
        parameters={
            "type": "object",
            "properties": {
                "location": {"type": "string", "minLength": 1, "maxLength": 100},
            },
            "required": ["location"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=10.0,
        handler=_get_weather,
    ))
    registry.register(ToolSpec(
        name="fetch_rss",
        description="Fetch headlines from a public HTTPS RSS or Atom news feed.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "minLength": 1, "maxLength": 500},
                "max_items": {"type": "integer", "minimum": 1, "maximum": 15},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=10.0,
        handler=_fetch_rss,
    ))
