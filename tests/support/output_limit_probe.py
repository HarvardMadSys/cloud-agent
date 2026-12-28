"""Runs pi, OpenCode and Kilo by their wrappers, in the image, on the standard library.

The stand-in provider knows the answer's length only as ``max_completion_tokens`` and gives
at most 8,192 tokens. Prints what each CLI said and what it asked for, as a JSON object.
"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIMIT = 8192
COMMANDS = {
    "pi": ["pi-freeinference", "--no-session", "--provider", "freeinference", "--model", "m", "-p"],
    "opencode": ["opencode-freeinference", "run", "--model", "freeinference/m"],
    "kilo": ["kilo-freeinference", "run", "--model", "freeinference/m"],
}
asked: list[dict[str, int]] = []


class Provider(BaseHTTPRequestHandler):
    """A chat completions endpoint of a reasoning model."""

    def log_message(self, *_args: object) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        limits = {k: body[k] for k in ("max_tokens", "max_completion_tokens") if k in body}
        asked.append(limits)
        message = None
        if "max_tokens" in limits:
            message = (
                "Unsupported parameter: 'max_tokens' is not supported with this model. "
                "Use 'max_completion_tokens' instead."
            )
        elif (most := limits["max_completion_tokens"]) > LIMIT:
            message = (
                f"max_completion_tokens is too large: {most}. This model supports at most "
                f"{LIMIT} completion tokens, whereas you provided {most}."
            )
        if message:
            self._send(400, "application/json", {"error": {"message": message}})
            return
        delta = {"role": "assistant", "content": "the answer"}
        choices = [{"index": 0, "delta": delta, "finish_reason": "stop"}]
        self._send(200, "text/event-stream", {"id": "a", "model": "m", "choices": choices})

    def _send(self, status: int, kind: str, value: dict[str, object]) -> None:
        text = json.dumps(value)
        data = (text if status != 200 else f"data: {text}\n\ndata: [DONE]\n\n").encode()
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
threading.Thread(target=server.serve_forever, daemon=True).start()
runtime = sys.argv[1]
env = {
    **os.environ,
    "OPENAI_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
    "OPENAI_API_KEY": "placeholder",
    f"{runtime.upper()}_GATEWAY_MODEL": "m",
}
ran = subprocess.run(
    [*COMMANDS[runtime], "hello"],
    env=env,
    stdin=subprocess.DEVNULL,
    capture_output=True,
    text=True,
    timeout=240,
    check=False,
)
print(json.dumps({"said": ran.stdout[-2000:], "errors": ran.stderr[-2000:], "asked": asked}))
