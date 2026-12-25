"""Server-side model gateway with fallback to the local Laya service.

Listens on 127.0.0.1:18080 and tries the real model upstream first
(127.0.0.1:18081, an SSH reverse tunnel to the office VPN). When that tunnel
is unavailable, requests are forwarded to the local deterministic Laya service
(127.0.0.1:8100, path /v1/*), so the site stays fully usable on the server.

OCR requests (PaddleOCR / image content) are never answered by the text-only
Laya service: they get 503 so the caller can fall back to local RapidOCR.
"""

from __future__ import annotations

import http.client
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = ("127.0.0.1", 18080)
REAL_UPSTREAM = ("127.0.0.1", 18081)
LOCAL_LAYA = ("127.0.0.1", 8100)
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "content-length",
    "expect",
    "upgrade",
    "host",
}


def _is_ocr(body: bytes | None) -> bool:
    if not body:
        return False
    try:
        data = json.loads(body)
    except Exception:  # noqa: BLE001
        return False
    model = str(data.get("model") or "").lower()
    if "paddle" in model or "ocr" in model:
        return True
    for message in data.get("messages") or []:
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        ):
            return True
    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _relay_response(self, resp: http.client.HTTPResponse, conn: http.client.HTTPConnection):
        self.send_response(resp.status, resp.reason)
        for key, value in resp.getheaders():
            if key.lower() in HOP_BY_HOP:
                continue
            self.send_header(key, value)
        self.send_header("Connection", "close")
        self.end_headers()
        while True:
            chunk = resp.read1(8192)
            if not chunk:
                break
            self.wfile.write(chunk)
            self.wfile.flush()
        self.close_connection = True
        conn.close()

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else None
        is_ocr = _is_ocr(body)

        headers = {
            key: value for key, value in self.headers.items() if key.lower() not in HOP_BY_HOP
        }
        headers["Connection"] = "close"

        # 1) real upstream through the VPN tunnel
        real_headers = {**headers, "Host": f"{REAL_UPSTREAM[0]}:{REAL_UPSTREAM[1]}"}
        conn = http.client.HTTPConnection(*REAL_UPSTREAM, timeout=600)
        try:
            conn.request(self.command, self.path, body=body, headers=real_headers)
            resp = conn.getresponse()
            if resp.status < 400:
                self._relay_response(resp, conn)
                return
            resp.close()
        except Exception:  # noqa: BLE001 - tunnel down or upstream broken
            pass
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

        # 2) OCR must not be answered by the text-only fallback
        if is_ocr:
            payload = json.dumps(
                {"error": {"message": "real OCR upstream unavailable", "type": "relay_unavailable"}}
            ).encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True
            return

        # 3) fallback to local Laya (/imaas/v1/... -> /v1/...)
        local_path = self.path
        if local_path.startswith("/imaas/v1"):
            local_path = "/v1" + local_path[len("/imaas/v1") :]
        local_headers = {
            key: value for key, value in headers.items() if key.lower() != "authorization"
        }
        local_headers["Host"] = f"{LOCAL_LAYA[0]}:{LOCAL_LAYA[1]}"
        conn = http.client.HTTPConnection(*LOCAL_LAYA, timeout=600)
        try:
            conn.request(self.command, local_path, body=body, headers=local_headers)
            resp = conn.getresponse()
            self._relay_response(resp, conn)
        except Exception as exc:  # noqa: BLE001
            try:
                self.send_error(502, f"model relay error: {exc}")
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True


if __name__ == "__main__":
    server = ThreadingHTTPServer(LISTEN, Handler)
    print(f"[model-relay] listening on http://{LISTEN[0]}:{LISTEN[1]}", flush=True)
    server.serve_forever()
