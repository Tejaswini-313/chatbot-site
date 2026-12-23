from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pypdf import PdfReader
from docx import Document

# ---- GitHub Source Configuration ----
GITHUB_OWNER = os.environ.get("GITHUB_OWNER", "Tejaswini-313")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "chatbot-site")
GITHUB_FOLDER = os.environ.get("GITHUB_FOLDER", "chatbot-site/Information")
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()  # Optional for public repos

PORT = 8000
CACHE_TTL_SECONDS = 60  # Avoid hitting GitHub's 60 req/hr unauthenticated limit
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".log"}

STOP_WORDS = {
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had",
    "her", "was", "one", "our", "out", "get", "has", "him", "his", "how",
    "its", "may", "new", "now", "old", "see", "way", "who", "did", "let",
    "put", "say", "she", "too", "use", "from", "with", "this", "that",
    "have", "will", "your", "what", "when", "where", "which", "does",
    "tell", "give", "show", "about", "into", "many", "much", "some",
    "there", "their", "they", "would", "could", "should", "please",
    "want", "know", "explain", "yes", "just", "any",
}

# In-memory caches
FILE_LIST_CACHE = {"timestamp": 0.0, "files": []}
FILE_TEXT_CACHE = {}  # {path: {"sha": ..., "text": ...}}


def github_headers(accept: str = "application/vnd.github+json") -> dict:
    headers = {
        "Accept": accept,
        "User-Agent": "MyServer-MCP-GitHub-Bridge",
    }
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return headers


def fetch_url_bytes(url: str, accept: str = "*/*", timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers=github_headers(accept), method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def list_github_folder_recursive(folder_path: str) -> list[dict]:
    clean_path = folder_path.strip("/")
    encoded_path = urllib.parse.quote(clean_path, safe="/")
    encoded_branch = urllib.parse.quote(GITHUB_BRANCH, safe="")
    url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents"
    if encoded_path:
        url += f"/{encoded_path}"
    url += f"?ref={encoded_branch}"

    raw = fetch_url_bytes(url, accept="application/vnd.github+json", timeout=15)
    items = json.loads(raw.decode("utf-8"))
    if isinstance(items, dict):
        items = [items]

    found_files = []
    for item in items:
        name = item.get("name", "")
        if name.startswith((".", "~$")):
            continue

        item_type = item.get("type")
        if item_type == "dir":
            found_files.extend(list_github_folder_recursive(item["path"]))
        elif item_type == "file":
            ext = os.path.splitext(name)[1].lower()
            if ext in SUPPORTED_EXTENSIONS and item.get("download_url"):
                found_files.append(
                    {
                        "name": name,
                        "path": item["path"],
                        "sha": item["sha"],
                        "download_url": item["download_url"],
                    }
                )
    return found_files


def get_github_files(force_refresh: bool = False) -> list[dict]:
    now = time.time()
    cached = FILE_LIST_CACHE["files"]
    if not force_refresh and cached and (now - FILE_LIST_CACHE["timestamp"]) < CACHE_TTL_SECONDS:
        return cached

    try:
        files = list_github_folder_recursive(GITHUB_FOLDER)
        FILE_LIST_CACHE["files"] = files
        FILE_LIST_CACHE["timestamp"] = now

        # Drop deleted files from text cache
        active_paths = {f["path"] for f in files}
        for stale_path in list(FILE_TEXT_CACHE.keys()):
            if stale_path not in active_paths:
                del FILE_TEXT_CACHE[stale_path]

        return files
    except Exception as e:
        if cached:
            print(f"[Warning] GitHub refresh failed, using cached file list: {e}")
            return cached
        raise


def extract_text_from_bytes(filename: str, raw_bytes: bytes) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            page_text = page.extract_text() or ""
            if page_text.strip():
                pages.append(f"[Page {i}]\n{page_text}")
        return "\n".join(pages)
    if ext == ".docx":
        doc = Document(io.BytesIO(raw_bytes))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n".join(paragraphs)
    return raw_bytes.decode("utf-8", errors="ignore")


def get_file_text(file_info: dict) -> str:
    path = file_info["path"]
    sha = file_info["sha"]
    cached = FILE_TEXT_CACHE.get(path)
    if cached and cached["sha"] == sha:
        return cached["text"]

    raw_bytes = fetch_url_bytes(file_info["download_url"], timeout=25)
    text = extract_text_from_bytes(file_info["name"], raw_bytes)
    FILE_TEXT_CACHE[path] = {"sha": sha, "text": text}
    return text


def get_search_words(query: str) -> list[str]:
    raw_words = re.findall(r"[a-zA-Z0-9]+", query.lower())
    filtered = [w for w in raw_words if len(w) > 2 and w not in STOP_WORDS]
    if filtered:
        return list(dict.fromkeys(filtered))
    return list(dict.fromkeys([w for w in raw_words if len(w) >= 2]))


def search_github_files(query: str) -> tuple[str, list[str]]:
    query_words = get_search_words(query)
    if not query_words:
        return "", []

    files = get_github_files()
    if not files:
        return "", []

    scored_matches = []
    query_lower = query.lower().strip()

    for file_info in files:
        try:
            content = get_file_text(file_info)
            if not content.strip():
                continue

            content_lower = content.lower()
            path_lower = file_info["path"].lower()

            matched_words = [
                w for w in query_words if w in content_lower or w in path_lower
            ]
            if not matched_words:
                continue

            score = len(matched_words)
            if len(query_lower) > 3 and query_lower in content_lower:
                score += 2
            if any(w in path_lower for w in matched_words):
                score += 1

            idx = -1
            for word in matched_words:
                pos = content_lower.find(word)
                if pos != -1:
                    idx = pos
                    break

            if idx != -1:
                start = max(0, idx - 1500)
                end = min(len(content), idx + 3500)
                snippet = content[start:end]
            else:
                snippet = content[:4000]

            scored_matches.append((score, file_info["path"], snippet))
        except Exception as e:
            print(f"[Error] Reading {file_info['path']}: {e}")

    if not scored_matches:
        return "", []

    scored_matches.sort(key=lambda item: item[0], reverse=True)

    snippets = []
    matched_files = []
    for _, rel_path, snippet in scored_matches:
        matched_files.append(rel_path)
        snippets.append(f"--- {rel_path} ---\n{snippet}")

    return "\n\n".join(snippets)[:12000], matched_files


class MCPGitHubBridgeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return

        force_refresh = "refresh=1" in self.path
        try:
            files = get_github_files(force_refresh=force_refresh)
            self._send_json(
                200,
                {
                    "status": "online",
                    "source": f"github:{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_FOLDER}",
                    "branch": GITHUB_BRANCH,
                    "files_count": len(files),
                    "files": sorted(f["path"] for f in files),
                },
            )
        except urllib.error.HTTPError as err:
            self._send_json(
                err.code,
                {
                    "status": "error",
                    "error": f"GitHub HTTP {err.code}: {err.reason}",
                    "source": f"github:{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_FOLDER}",
                },
            )
        except Exception as e:
            self._send_json(500, {"status": "error", "error": str(e)})

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            raw_body = self.rfile.read(content_length).decode("utf-8") if content_length else "{}"
            body = json.loads(raw_body)
            keyword = body.get("keyword", "").strip()

            result_text, matched_files = search_github_files(keyword)
            self._send_json(
                200,
                {
                    "result": result_text,
                    "files": matched_files,
                    "source": f"github:{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_FOLDER}",
                },
            )
        except urllib.error.HTTPError as err:
            self._send_json(err.code, {"error": f"GitHub HTTP {err.code}: {err.reason}"})
        except Exception as e:
            self._send_json(500, {"error": str(e)})

    def _send_json(self, status_code: int, payload: dict):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode("utf-8"))


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), MCPGitHubBridgeHandler)
    print(f"MCP GitHub Bridge Server running on http://localhost:{PORT}")
    print(f"GitHub Source: https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/tree/{GITHUB_BRANCH}/{GITHUB_FOLDER}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped cleanly.")
        server.server_close()
