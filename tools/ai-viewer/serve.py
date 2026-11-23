#!/usr/bin/env python3
"""Serve the AI telemetry viewer and a log file, for replay or live following.

  python3 serve.py [--log PATH] [--dir DIR] [--port 8765]

  GET /               the viewer (index.html next to this script)
  GET /log            the log: --log PATH, or else the newest *.jsonl under --dir.
                      Supports a single "Range: bytes=..." (206 / 416), so the page can
                      fetch only what was appended. 404 while the file does not exist.
  GET /log?name=F     the file F (relative path) under --dir instead
  GET /logs           JSON list of *.jsonl under --dir: [{"name", "size", "mtime"}]

Responses carry "Cache-Control: no-store"; /log also sends "X-Log-Name". Binds to
127.0.0.1 only. Standard library only.
"""
import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.html")
DEFAULT_DIR = os.path.normpath(os.path.join(HERE, "..", "..", ".run", "ai-logs"))
RANGE_RE = re.compile(r"^\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*$")


def list_logs(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.endswith(".jsonl"):
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                out.append({"name": os.path.relpath(p, root).replace(os.sep, "/"),
                            "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda f: -f["mtime"])
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "ai-viewer/1"
    log_path = None   # set from args
    log_dir = DEFAULT_DIR
    quiet = False

    def log_message(self, fmt, *args):
        if not self.quiet:
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # -- helpers
    def send_plain(self, code, text, extra=None):
        body = (text + "\n").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def resolve_log(self, query):
        """Return (path, display name) or (None, error message)."""
        name = (query.get("name") or [""])[0]
        if name:
            root = os.path.realpath(self.log_dir)
            p = os.path.realpath(os.path.join(root, name))
            if not name.endswith(".jsonl") or not p.startswith(root + os.sep):
                return None, "bad log name %r: must be a .jsonl file under %s" % (name, self.log_dir)
            return p, name
        if self.log_path:
            return self.log_path, os.path.basename(self.log_path)
        logs = list_logs(self.log_dir)
        if logs:
            return os.path.join(self.log_dir, logs[0]["name"]), logs[0]["name"]
        return None, "no --log given and no *.jsonl under %s yet" % self.log_dir

    # -- routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html"):
                with open(INDEX, "rb") as f:
                    self.send_bytes(200, f.read(), "text/html; charset=utf-8")
            elif url.path == "/log":
                self.serve_log(q)
            elif url.path == "/logs":
                body = json.dumps(list_logs(self.log_dir)).encode("utf-8")
                self.send_bytes(200, body, "application/json; charset=utf-8")
            elif url.path == "/favicon.ico":
                self.send_bytes(204, b"", "image/x-icon")
            else:
                self.send_plain(404, "not found: %s" % url.path)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_log(self, q):
        path, name = self.resolve_log(q)
        if path is None:
            self.send_plain(404 if "no --log" in name else 400, name)
            return
        try:
            f = open(path, "rb")
        except FileNotFoundError:
            self.send_plain(404, "log file does not exist yet: %s (the viewer keeps retrying)" % path,
                            {"X-Log-Name": name})
            return
        except OSError as e:
            self.send_plain(500, "cannot open %s: %s" % (path, e))
            return
        with f:
            size = os.fstat(f.fileno()).st_size   # one consistent size for this response
            hdrs = {"X-Log-Name": name, "Accept-Ranges": "bytes"}
            rng = self.headers.get("Range")
            if rng is None:
                body = f.read(size)
                self.send_bytes(200, body, "application/x-ndjson; charset=utf-8", hdrs)
                return
            m = RANGE_RE.match(rng)
            if not m or (m.group(1) == "" and m.group(2) == ""):
                hdrs["Content-Range"] = "bytes */%d" % size
                self.send_plain(416, "unsupported Range %r (single bytes=a-b only)" % rng, hdrs)
                return
            a, b = m.group(1), m.group(2)
            if a == "":                      # suffix: last N bytes
                n = int(b)
                start, end = max(0, size - n), size - 1
                if n == 0:
                    start = size
            else:
                start = int(a)
                end = size - 1 if b == "" else min(int(b), size - 1)
            if start >= size or end < start:
                hdrs["Content-Range"] = "bytes */%d" % size
                self.send_plain(416, "range not satisfiable: file has %d bytes" % size, hdrs)
                return
            f.seek(start)
            body = f.read(end - start + 1)
            # The file can only have shrunk in between (truncation); report what we really read.
            end = start + len(body) - 1
            if not body:
                hdrs["Content-Range"] = "bytes */%d" % size
                self.send_plain(416, "range not satisfiable", hdrs)
                return
            hdrs["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
            self.send_bytes(206, body, "application/x-ndjson; charset=utf-8", hdrs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", help="log file to serve at /log (may not exist yet)")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="directory searched for *.jsonl (default %(default)s)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--quiet", action="store_true", help="do not log requests")
    a = ap.parse_args()
    Handler.log_path = os.path.abspath(a.log) if a.log else None
    Handler.log_dir = os.path.abspath(a.dir)
    Handler.quiet = a.quiet
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError as e:
        sys.exit("cannot listen on 127.0.0.1:%d: %s" % (a.port, e))
    httpd.daemon_threads = True
    src = Handler.log_path or ("newest *.jsonl in " + Handler.log_dir)
    print("AI viewer on http://127.0.0.1:%d/  (log: %s)" % (a.port, src), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
