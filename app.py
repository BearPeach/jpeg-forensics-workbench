"""Local HTTP interface for the JPEG fragment workbench. Run: python app.py"""

import argparse
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit

from carve import analyze, MAX_IMAGE_BYTES, SearchLimit


ROOT = Path(__file__).resolve().parent
SEARCH_SLOT = BoundedSemaphore(1)
SAMPLES = {
    'reverse': '乱序双片',
    'contiguous': '连续文件',
    'ambiguous': '双尾歧义',
    'overwritten': '局部覆盖',
}
ASSETS = {
    '/': ('web/index.html', 'text/html; charset=utf-8'),
    '/app.js': ('web/app.js', 'text/javascript; charset=utf-8'),
    '/style.css': ('web/style.css', 'text/css; charset=utf-8'),
}
for sample_id in SAMPLES:
    ASSETS[f'/samples/{sample_id}.img'] = (f'samples/{sample_id}.img', 'application/octet-stream')


class Handler(BaseHTTPRequestHandler):
    server_version = 'FragmentWorkbench/1'

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def answer(self, status, payload, mime):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, obj):
        self.answer(status, json.dumps(obj, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def local_request(self):
        host = self.headers.get('Host', '')
        allowed = (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
        if host not in allowed or self.headers.get('Origin', 'http://' + host) != 'http://' + host:
            self.json(403, {'error': '仅接受本机同源请求。'})
            return False
        return True

    def do_GET(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        if path == '/api/samples':
            self.json(200, {'samples': [{'id': key, 'name': name, 'url': f'/samples/{key}.img'}
                                       for key, name in SAMPLES.items()]})
        elif path in ASSETS:
            name, mime = ASSETS[path]
            self.answer(200, (ROOT/name).read_bytes(), mime)
        else:
            self.json(404, {'error': '未找到资源。'})

    def do_POST(self):
        if not self.local_request():
            return
        url = urlsplit(self.path)
        if url.path != '/api/analyze':
            return self.json(404, {'error': '未找到分析接口。'})
        if self.headers.get_content_type() != 'application/octet-stream':
            return self.json(415, {'error': '请使用原始二进制镜像。'})
        try:
            query = parse_qs(url.query, strict_parsing=True)
            mode = query.get('mode', ['gap'])[0]
            sector = int(query.get('sector', ['512'])[0])
            limit = int(query.get('limit', ['12'])[0])
            size = int(self.headers.get('Content-Length', ''))
        except ValueError:
            return self.json(400, {'error': '镜像长度或参数格式无效。'})
        if size > MAX_IMAGE_BYTES:
            return self.json(413, {'error': '镜像最多 16 MiB。'})
        if size < 1 or sector not in (256, 512, 1024, 2048, 4096) or not 1 <= limit <= 64 or mode not in ('gap', 'contiguous'):
            return self.json(400, {'error': '请检查镜像、搜索模式、扇区大小与片长。'})
        if not SEARCH_SLOT.acquire(blocking=False):
            return self.json(429, {'error': '已有分析正在运行，请稍后重试。'})
        try:
            image = self.rfile.read(size)
            if len(image) != size:
                return self.json(400, {'error': '镜像接收不完整。'})
            manifest, files = analyze(image, sector, limit, mode == 'contiguous')
            self.json(200, {'manifest': manifest,
                            'files': {name: b64encode(data).decode('ascii') for name, data in files.items()}})
        except SearchLimit as error:
            self.json(422, {'error': str(error)})
        except TimeoutError:
            self.json(408, {'error': '读取镜像超时。'})
        finally:
            SEARCH_SLOT.release()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        print(f'Open http://127.0.0.1:{server.server_port}/  (Ctrl+C to stop)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
