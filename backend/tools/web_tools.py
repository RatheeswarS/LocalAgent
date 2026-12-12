from html.parser import HTMLParser
import ipaddress
import re
import socket
import ssl
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import certifi
from ddgs import DDGS

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppuLocalAssistant/1.0"
MAX_DOWNLOAD_BYTES = 500_000  # 500 KB cap per webpage


class _ReadableTextParser(HTMLParser):
    """Strip HTML tags, scripts, and styles to leave clean readable text."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "head"}

    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() in self.SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str):
        if tag.lower() in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str):
        if self._skip_depth == 0:
            stripped = data.strip()
            if stripped:
                self._chunks.append(stripped)

    def get_text(self) -> str:
        joined = " ".join(self._chunks)
        return re.sub(r"\s+", " ", joined).strip()


def _validate_public_url(url: str) -> str:
    """Ensure a URL uses http/https and resolves strictly to a public internet IP."""
    clean_url = (url or "").strip()
    parsed = urlparse(clean_url)

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Blocked: URL must be a valid http:// or https:// address.")

    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith((".local", ".internal", ".ts.net")):
        raise PermissionError("Blocked: cannot fetch local or Tailscale addresses.")

    try:
        addr_info = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as error:
        raise ValueError(f"Could not resolve hostname '{host}': {error}") from error

    for entry in addr_info:
        ip = ipaddress.ip_address(entry[4][0])
        if not ip.is_global:
            raise PermissionError(f"Blocked: '{host}' resolves to a non-public IP ({ip}).")

    return clean_url


def web_search(query: str, max_results: int = 5) -> dict:
    """Search the live web using DDGS metasearch (no API key required)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {"status": "error", "message": "Please provide a search query."}

    limit = max(1, min(int(max_results), 10))
    try:
        raw_results = DDGS().text(clean_query, max_results=limit) or []
    except Exception as error:
        return {"status": "error", "message": f"Web search failed: {error}"}

    results = [
        {
            "title": item.get("title", ""),
            "url": item.get("href", ""),
            "snippet": item.get("body", ""),
        }
        for item in raw_results
    ]
    return {
        "status": "success",
        "query": clean_query,
        "count": len(results),
        "results": results,
    }


def news_search(query: str, max_results: int = 5) -> dict:
    """Search recent news articles using DDGS."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {"status": "error", "message": "Please provide a news query."}

    limit = max(1, min(int(max_results), 10))
    try:
        raw_results = DDGS().news(clean_query, max_results=limit) or []
    except Exception as error:
        return {"status": "error", "message": f"News search failed: {error}"}

    results = [
        {
            "title": item.get("title", ""),
            "source": item.get("source", ""),
            "date": item.get("date", ""),
            "url": item.get("url", ""),
            "snippet": item.get("body", ""),
        }
        for item in raw_results
    ]
    return {
        "status": "success",
        "query": clean_query,
        "count": len(results),
        "results": results,
    }


def fetch_webpage(url: str, max_chars: int = 4000) -> dict:
    """Safely download a public webpage and extract clean readable text."""
    try:
        safe_url = _validate_public_url(url)
    except (ValueError, PermissionError) as error:
        return {"status": "error", "message": str(error)}

    ssl_context = ssl.create_default_context(cafile=certifi.where())
    request = Request(safe_url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=10, context=ssl_context) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" not in content_type and "text/plain" not in content_type:
                return {
                    "status": "error",
                    "message": f"Unsupported content type: {content_type or 'unknown'}",
                }
            raw_bytes = response.read(MAX_DOWNLOAD_BYTES)
    except Exception as error:
        return {"status": "error", "message": f"Could not fetch webpage: {error}"}

    html_text = raw_bytes.decode("utf-8", errors="replace")
    parser = _ReadableTextParser()
    parser.feed(html_text)
    clean_text = parser.get_text()

    limit = max(500, min(int(max_chars), 8000))
    truncated = len(clean_text) > limit
    return {
        "status": "success",
        "url": safe_url,
        "truncated": truncated,
        "content": clean_text[:limit],
    }


# Independent self-test: live search, security block, and webpage text extraction
if __name__ == "__main__":
    print("--- TEST 1: Live Web Search ---")
    search_out = web_search("Python FastAPI documentation", max_results=3)
    print(search_out)

    print("\n--- TEST 2: Security Block (should refuse local server & Tailscale IP) ---")
    print("Localhost:", fetch_webpage("http://127.0.0.1:8000/health"))
    print("Tailscale:", fetch_webpage("http://100.69.101.74:8000/health"))

    print("\n--- TEST 3: Fetch Clean Text From Public Webpage ---")
    print(fetch_webpage("https://example.com", max_chars=500))