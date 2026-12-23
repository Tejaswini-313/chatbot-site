from http.server import BaseHTTPRequestHandler
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

PYPDF_ERROR = None
DOCX_ERROR = None

try:
    from pypdf import PdfReader
except Exception as e:
    PdfReader = None
    PYPDF_ERROR = str(e)

try:
    from docx import Document
except Exception as e:
    Document = None
    DOCX_ERROR = str(e)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".log"}

STOP_WORDS = {
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "was",
    "how", "what", "when", "where", "which", "who", "why", "does", "did",
    "from", "with", "this", "that", "have", "will", "your", "about",
    "into", "tell", "give", "show", "explain", "please", "some", "many",
    "its", "their", "there", "they", "would", "could", "should", "just",
}

# In-memory cache to keep repeat queries fast on warm instances
GITHUB_CACHE = {}

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Personal AI Assistant (GitHub MCP Connected)</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; }
    body { background: #0f172a; color: #f8fafc; display: flex; justify-content: center; align-items: center; height: 100vh; }
    .chat-container { width: 100%; max-width: 720px; height: 90vh; background: #1e293b; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 10px 30px rgba(0,0,0,0.4); border: 1px solid #334155; }
    .chat-header { background: #0f2942; padding: 16px 20px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; }
    .chat-header h1 { font-size: 1.1rem; font-weight: 600; color: #ffffff; }
    .status-badge { font-size: 0.75rem; background: #0284c7; color: #fff; padding: 4px 10px; border-radius: 20px; font-weight: 600; }
    .chat-box { flex: 1; padding: 20px; overflow-y: auto; display: flex; flex-direction: column; gap: 14px; }
    .message { max-width: 80%; padding: 12px 16px; border-radius: 12px; line-height: 1.5; font-size: 0.95rem; white-space: pre-wrap; }
    .user-msg { background: #0284c7; color: #ffffff; align-self: flex-end; border-bottom-right-radius: 2px; }
    .bot-msg { background: #334155; color: #f1f5f9; align-self: flex-start; border-bottom-left-radius: 2px; }
    .source-tag { display: block; font-size: 0.72rem; color: #38bdf8; margin-top: 6px; font-weight: 600; }
    .input-area { display: flex; padding: 14px; background: #0f172a; border-top: 1px solid #334155; gap: 10px; }
    input[type="text"] { flex: 1; padding: 12px 15px; border-radius: 8px; border: 1px solid #475569; background: #1e293b; color: #fff; font-size: 0.95rem; outline: none; }
    input[type="text"]:focus { border-color: #38bdf8; }
    button { background: #0284c7; color: #fff; border: none; padding: 0 20px; border-radius: 8px; font-weight: 600; cursor: pointer; transition: 0.2s; }
    button:hover { background: #0369a1; }
    button:disabled { background: #475569; cursor: not-allowed; }
  </style>
</head>
<body>
  <div class="chat-container">
    <div class="chat-header">
      <h1>My Personal AI Bot</h1>
      <span class="status-badge">Gemini + GitHub MCP</span>
    </div>
    <div class="chat-box" id="chatBox">
      <div class="message bot-msg">Hello! I am your personal AI assistant. Ask me anything or query your GitHub knowledge base files!</div>
    </div>
    <div class="input-area">
      <input type="text" id="userInput" placeholder="Type your message here..." onkeypress="if(event.key==='Enter') sendMessage()" />
      <button id="sendBtn" onclick="sendMessage()">Send</button>
    </div>
  </div>
  <script>
    const chatBox = document.getElementById("chatBox");
    const userInput = document.getElementById("userInput");
    const sendBtn = document.getElementById("sendBtn");

    function appendMessage(text, sender, sourceInfo = "") {
      const msgDiv = document.createElement("div");
      msgDiv.className = `message ${sender === "user" ? "user-msg" : "bot-msg"}`;
      msgDiv.textContent = text;
      if (sourceInfo) {
        const tag = document.createElement("span");
        tag.className = "source-tag";
        tag.textContent = sourceInfo;
        msgDiv.appendChild(tag);
      }
      chatBox.appendChild(msgDiv);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    async function sendMessage() {
      const text = userInput.value.trim();
      if (!text) return;
      appendMessage(text, "user");
      userInput.value = "";
      sendBtn.disabled = true;
      sendBtn.textContent = "...";

      try {
        const response = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text })
        });
        const data = await response.json();
        if (data.error) {
          appendMessage("Error: " + data.error, "bot");
        } else {
          appendMessage(data.reply, "bot", data.source);
        }
      } catch (err) {
        appendMessage("Network error: " + err.message, "bot");
      } finally {
        sendBtn.disabled = false;
        sendBtn.textContent = "Send";
      }
    }
  </script>
</body>
</html>"""


def normalize_repo(repo_value: str) -> str:
    cleaned = repo_value.strip()
    for prefix in ("https://github.com/", "http://github.com/"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned.strip("/")


def post_json(url: str, payload: dict, timeout: int = 25) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_json(url: str, headers: dict = None, timeout: int = 15):
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_bytes(url: str, headers: dict = None, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def list_github_files(repo: str, folder: str, api_headers: dict) -> list:
    clean_folder = folder.strip("/")
    encoded_folder = urllib.parse.quote(clean_folder, safe="/")
    api_url = f"https://api.github.com/repos/{repo}/contents"
    if encoded_folder:
        api_url += f"/{encoded_folder}"

    items = fetch_json(api_url, headers=api_headers)
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []

    found = []
    for item in items:
        name = item.get("name", "")
        if name.startswith((".", "~$")):
            continue
        item_type = item.get("type")
        if item_type == "dir":
            found.extend(list_github_files(repo, item.get("path", ""), api_headers))
        elif item_type == "file":
            found.append(item)
    return found


def extract_text_from_bytes(filename: str, raw_bytes: bytes) -> str:
    ext = os.path.splitext(filename)[1].lower()

    if ext == ".pdf":
        if PdfReader is None:
            raise RuntimeError(f"pypdf missing ({PYPDF_ERROR or 'check requirements.txt'})")
        reader = PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise RuntimeError("PDF is password-protected")
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append(f"[Page {idx}]\n{text}")
        return "\n\n".join(pages)

    if ext == ".docx":
        if Document is None:
            raise RuntimeError(f"python-docx missing ({DOCX_ERROR or 'check requirements.txt'})")
        doc = Document(io.BytesIO(raw_bytes))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts)

    if ext in {".txt", ".md", ".csv", ".json", ".log"}:
        return raw_bytes.decode("utf-8", errors="ignore")

    return ""


def get_search_words(query: str) -> list:
    raw_words = re.findall(r"[a-zA-Z0-9]+", query.lower())
    filtered = [w for w in raw_words if len(w) > 2 and w not in STOP_WORDS]
    if filtered:
        return list(dict.fromkeys(filtered))
    return list(dict.fromkeys(w for w in raw_words if len(w) >= 2))


def search_github_knowledge_base(query: str, repo: str, folder: str, token: str = "") -> tuple[str, str]:
    api_headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "vercel-mcp-chatbot",
    }
    raw_headers = {
        "User-Agent": "vercel-mcp-chatbot",
    }
    if token:
        api_headers["Authorization"] = f"Bearer {token}"
        raw_headers["Authorization"] = f"Bearer {token}"

    files = list_github_files(repo, folder, api_headers)
    if not files:
        return "", f"No files found in '{folder}'"

    query_words = get_search_words(query)
    query_lower = query.lower().strip()

    scored_matches = []
    readable_count = 0
    issues = []

    for item in files:
        name = item.get("name", "")
        path = item.get("path", name)
        sha = item.get("sha", "")
        download_url = item.get("download_url", "")
        ext = os.path.splitext(name)[1].lower()

        if not download_url or ext not in SUPPORTED_EXTENSIONS:
            continue

        cached = GITHUB_CACHE.get(path)
        if cached and cached["sha"] == sha:
            text = cached["text"]
        else:
            try:
                raw_bytes = fetch_bytes(download_url, headers=raw_headers)
                text = extract_text_from_bytes(name, raw_bytes)
                GITHUB_CACHE[path] = {"sha": sha, "text": text}
            except Exception as file_err:
                issues.append(f"{name}: {file_err}")
                continue

        if not text.strip():
            if ext == ".pdf":
                issues.append(f"{name}: no selectable text (likely scanned image)")
            continue

        readable_count += 1
        lower_text = text.lower()
        lower_path = path.lower()

        if not query_words:
            scored_matches.append((1, name, f"--- File: {path} ---\n{text[:2000]}"))
            continue

        matched_words = [w for w in query_words if w in lower_text or w in lower_path]
        if not matched_words:
            continue

        score = len(matched_words)
        if len(query_lower) > 3 and query_lower in lower_text:
            score += 2
        if any(w in lower_path for w in matched_words):
            score += 1

        idx = -1
        for word in matched_words:
            pos = lower_text.find(word)
            if pos != -1:
                idx = pos
                break

        if idx != -1:
            start = max(0, idx - 800)
            end = min(len(text), idx + 4200)
            snippet = f"--- File: {path} ---\n{text[start:end]}"
        else:
            snippet = f"--- File: {path} ---\n{text[:4500]}"

        scored_matches.append((score, name, snippet))

    if scored_matches:
        scored_matches.sort(key=lambda item: item[0], reverse=True)
        matched_files = [item[1] for item in scored_matches]
        combined = "\n\n".join(item[2] for item in scored_matches)[:12000]
        return combined, f"Source: GitHub MCP Repository ({', '.join(matched_files)})"

    if issues:
        unique_issues = "; ".join(dict.fromkeys(issues))
        return "", f"Checked '{folder}' ({readable_count} readable) | Issue: {unique_issues}"

    return "", f"Searched {readable_count} file(s) in '{folder}' for {query_words}: no match"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        # Serve the chat interface when the user opens the website URL
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(HTML_PAGE.encode("utf-8"))

    def do_POST(self):
        # Handle incoming chat messages from the web UI
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(content_length).decode("utf-8"))
            user_message = body.get("message", "").strip()

            if not user_message:
                self._send_json(400, {"error": "Message cannot be empty"})
                return

            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                self._send_json(
                    500,
                    {"error": "GEMINI_API_KEY is missing in Vercel Environment Variables."},
                )
                return

            github_repo = normalize_repo(os.environ.get("GITHUB_REPO", ""))
            github_folder = os.environ.get("GITHUB_FOLDER", "Information").strip()
            github_token = os.environ.get("GITHUB_TOKEN", "").strip()

            mcp_context = ""
            source_label = "Mode: General Gemini Chat"

            # Read knowledge base files directly from GitHub repository
            if github_repo:
                try:
                    mcp_context, status_label = search_github_knowledge_base(
                        user_message, github_repo, github_folder, github_token
                    )
                    if mcp_context:
                        source_label = status_label
                    else:
                        source_label = f"Mode: GitHub Connected ({status_label})"
                except Exception as gh_err:
                    source_label = (
                        f"Mode: General Chat (Repo: {github_repo}/{github_folder} | Error: {gh_err})"
                    )

            # Build the prompt for Gemini
            if mcp_context:
                prompt = (
                    "You are a helpful AI assistant. Answer the user's question directly, naturally, and concisely "
                    "using the information provided below. STRICT RULE: Do NOT mention that you are reading from a file, "
                    "document, context, or GitHub repository, and do NOT cite file names (such as 'according to the document' "
                    "or 'based on the provided text'). Present the facts seamlessly as your own direct knowledge. "
                    "If the provided information does not contain the answer, answer naturally using your general knowledge.\n\n"
                    f"{mcp_context}\n\n"
                    f"User Question: {user_message}"
                )
            else:
                prompt = f"You are a friendly, helpful personal AI assistant. Answer naturally:\n\nUser: {user_message}"

            # Call the Gemini API
            gemini_url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent?key={api_key}"
            gemini_data = post_json(
                gemini_url,
                {"contents": [{"parts": [{"text": prompt}]}]},
                timeout=25,
            )
            reply_text = gemini_data["candidates"][0]["content"]["parts"][0]["text"]

            self._send_json(200, {"reply": reply_text, "source": source_label})

        except urllib.error.HTTPError as http_err:
            err_body = http_err.read().decode("utf-8", errors="ignore")
            self._send_json(http_err.code, {"error": f"API Error: {err_body}"})
        except Exception as e:
            self._send_json(500, {"error": str(e)})

    def _send_json(self, status_code, payload):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode("utf-8"))
