"""Drives OpenCode through the sandbox's own bridge, in the image, on the standard library.

It sends short messages to a stand-in provider with a large window, then one more once the
window is too small even for the request that summarizes the chat. It prints a JSON object:
how each turn ended, and what the provider was then asked.
"""

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MESSAGES = 24
WORDS = 1_000
#: In characters of a request's messages, for the last turn.
SMALL_WINDOW = 80_000

window = 10_000_000
requests: list[dict[str, object]] = []


class Provider(BaseHTTPRequestHandler):
    """A chat completions endpoint that refuses what is longer than the window."""

    def log_message(self, *_args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        said = json.dumps(body["messages"])
        fits = len(said) <= window
        if not fits:
            error = {
                "message": "maximum context length exceeded",
                "code": "context_length_exceeded",
            }
            self._reply(400, "application/json", json.dumps({"error": error}))
        else:
            chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m"}
            answer = {"index": 0, "delta": {"role": "assistant", "content": "an answer"}}
            last = {"index": 0, "delta": {}, "finish_reason": "stop"}
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            chunks = [{**chunk, "choices": [choice]} for choice in (answer, last)]
            chunks[1]["usage"] = usage
            lines = [f"data: {json.dumps(one)}\n\n" for one in chunks]
            self._reply(200, "text/event-stream", "".join([*lines, "data: [DONE]\n\n"]))
        requests.append(
            {
                "agent": bool(body.get("tools")),
                "fits": fits,
                "first": "message 0 " in said,
                "owner_plugin": "from the owner's plugin" in said,
            }
        )

    def _reply(self, status: int, kind: str, body: str) -> None:
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())


def main() -> None:
    global window
    server = ThreadingHTTPServer(("127.0.0.1", 8900), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bridge = subprocess.Popen(
        sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    assert bridge.stdin is not None
    assert bridge.stdout is not None
    lines = map(json.loads, bridge.stdout)
    next(line for line in lines if line["bridge"] == "ready")
    ends = []
    for number in range(MESSAGES + 1):
        if number == MESSAGES:
            window = SMALL_WINDOW
            requests.clear()
        prompt = f"message {number} " + "word " * WORDS
        command = {"id": f"turn-{number}", "type": "turn", "prompt": prompt}
        bridge.stdin.write(json.dumps(command) + "\n")
        bridge.stdin.flush()
        ends.append(next(line for line in lines if line["bridge"] == "settled")["status"])
    bridge.terminate()
    print(json.dumps({"ends": ends, "requests": requests}))


main()
