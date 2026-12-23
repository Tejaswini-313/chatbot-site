from http.server import BaseHTTPRequestHandler
import io
import json
import os
import urllib.request
import urllib.error

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    from docx import Document
except ImportError:
    Document = None

# In-memory cache to keep repeat queries fast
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
      msgDiv.className = message ${sender === "user" ? "user-msg" : "bot-msg"};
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


def post_json(url: str, payload: dict, timeout: int = 20) -> dict:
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


def fetch_bytes(url: str, headers: dict = None, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def extract_text_from_bytes(filename: str, raw_bytes: bytes) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".pdf" and PdfReader:
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append(f"[Page {idx}]\n{text}")
        return "\n\n".join(pages)
    if ext == ".docx" and Document:
        doc = Document(io.BytesIO(raw_bytes))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    if ext in {".txt", ".md", ".csv", ".json", ".log"}:
        return raw_bytes.decode("utf-8", errors="ignore")
    return ""


def search_github_knowledge_base(query: str, repo: str, folder: str, token: str = "") -> str:
    api_url = f"https://api.github.com/repos/{repo}/contents/{folder}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "vercel-mcp-chatbot"
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    files = fetch_json(api_url, headers=headers)
    if not isinstance(files, list):
        return ""

    query_words = [w.lower() for w in query.split() if len(w) > 2]
    matches = []

    for item in files:
        if item.get("type") != "file":
            continue
        name = item.get("name", "")
        sha = item.get("sha", "")
        download_url = item.get("download_url", "")
        if not download_url:
            continue

        cached = GITHUB_CACHE.get(name)
        if cached and cached["sha"] == sha:
            text = cached["text"]
        else:
            raw = fetch_bytes(download_url, headers=headers)
            text = extract_text_from_bytes(name, raw)
            GITHUB_CACHE[name] = {"sha": sha, "text": text}

        if not text:
            continue

        lower_text = text.lower()
        if not query_words:
            matches.append(f"--- File: {name} ---\n{text[:2000]}")
            continue

        for word in query_words:
            idx = lower_text.find(word)
            if idx != -1:
                start = max(0, idx - 500)
                end = min(len(text), idx + 4500)
                matches.append(f"--- File: {name} ---\n{text[start:end]}")
                break

    return "\n\n".join(matches)[:10000]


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
                self._send_json(500, {"error": "GEMINI_API_KEY is missing in Vercel Environment Variables."})
                return

            github_repo = os.environ.get("GITHUB_REPO", "").strip()
            github_folder = os.environ.get("GITHUB_FOLDER", "knowledge_base").strip()
            github_token = os.environ.get("GITHUB_TOKEN", "").strip()

            mcp_context = ""
            source_label = "Mode: General Gemini Chat"

            # Read knowledge base files directly from GitHub repository
            if github_repo:
                try:
                    mcp_context = search_github_knowledge_base(
                        user_message, github_repo, github_folder, github_token
                    )
                    if mcp_context:
                        source_label = "Source: GitHub MCP Repository"
                    else:
                        source_label = "Mode: GitHub Connected (No matching text found in files)"
                except Exception as gh_err:
                    source_label = f"Mode: General Chat (URL: https://api.github.com/repos/{github_repo}/contents/{github_folder} | Error: {str(gh_err)})"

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
            gemini_data = post_json(gemini_url, {"contents": [{"parts": [{"text": prompt}]}]}, timeout=25)
            reply_text = gemini_data["candidates"][0]["content"]["parts"][0]["text"]

            self._send_json(200, {
                "reply": reply_text,
                "source": source_label
            })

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
