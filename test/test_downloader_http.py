#!/usr/bin/env python3

# Allow direct execution
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


import http.server
import os
import re
import tempfile
import threading
import urllib.parse

from test.helper import http_server_port, try_rm
from yt_dlp import YoutubeDL
from yt_dlp.downloader import get_suitable_downloader
from yt_dlp.downloader.http import HttpFD
from yt_dlp.downloader.http_range import HttpRangeFD
from yt_dlp.utils._utils import _YDLLogger as FakeLogger

TEST_DIR = os.path.dirname(os.path.abspath(__file__))


TEST_SIZE = 10 * 1024


class HTTPTestRequestHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_content_range(self, total=None):
        range_header = self.headers.get('Range')
        start = end = None
        if range_header:
            mobj = re.search(r'^bytes=(\d+)-(\d+)', range_header)
            if mobj:
                start = int(mobj.group(1))
                end = int(mobj.group(2))
        valid_range = start is not None and end is not None
        if valid_range:
            content_range = f'bytes {start}-{end}'
            if total:
                content_range += f'/{total}'
            self.send_header('Content-Range', content_range)
        return (end - start + 1) if valid_range else total

    def serve(self, range=True, content_length=True):
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        size = TEST_SIZE
        if range:
            size = self.send_content_range(TEST_SIZE)
        if content_length:
            self.send_header('Content-Length', size)
        self.end_headers()
        self.wfile.write(b'#' * size)

    def do_GET(self):
        if self.path == '/regular':
            self.serve()
        elif self.path == '/no-content-length':
            self.serve(content_length=False)
        elif self.path == '/no-range':
            self.serve(range=False)
        elif self.path == '/no-range-no-content-length':
            self.serve(range=False, content_length=False)
        else:
            assert False


class RangeQueryRequestHandler(http.server.BaseHTTPRequestHandler):
    DATA = os.urandom(10_500)

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        data, status, headers = self.DATA, 200, {}
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if 'range' in query:
            start, end = map(int, query['range'][0].split('-'))
            data = data[start:end + 1]
        if mobj := re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or ''):
            start, end = int(mobj[1]), min(int(mobj[2] or len(data)), len(data) - 1)
            headers['Content-Range'] = f'bytes {start}-{end}/{len(data)}'
            data, status = data[start:end + 1], 206
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TestHttpRangeFD(unittest.TestCase):
    CHUNK_SIZE = 1000

    def setUp(self):
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), RangeQueryRequestHandler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.filename = os.path.join(tmpdir.name, 'testfile.mp4')

    def info_dict(self):
        return {
            'url': f'http://127.0.0.1:{http_server_port(self.httpd)}/',
            'protocol': 'http',
            'filesize': len(RangeQueryRequestHandler.DATA),
            'downloader_options': {'http_chunk_size': self.CHUNK_SIZE, 'range_query': 'range'},
        }

    def download(self, **params):
        params = {'logger': FakeLogger(), 'noprogress': True, 'concurrent_fragment_downloads': 4, **params}
        info_dict = self.info_dict()
        fd = get_suitable_downloader(info_dict, params)
        self.assertIs(fd, HttpRangeFD)
        with YoutubeDL(params) as ydl:
            self.assertTrue(fd(ydl, params).real_download(self.filename, info_dict))
        with open(self.filename, 'rb') as f:
            self.assertEqual(f.read(), RangeQueryRequestHandler.DATA)
        self.assertEqual(os.listdir(os.path.dirname(self.filename)), [os.path.basename(self.filename)])

    def write_partial(self, size, fragment_index=None):
        with open(f'{self.filename}.part', 'wb') as f:
            f.write(RangeQueryRequestHandler.DATA[:size])
        if fragment_index is not None:
            with open(f'{self.filename}.ytdl', 'w') as f:
                f.write('{"downloader": {"current_fragment": {"index": %d}}}' % fragment_index)

    def test_download(self):
        self.download()

    def test_resume_own_partial(self):
        self.write_partial(3 * self.CHUNK_SIZE, fragment_index=3)
        self.download()

    def test_resume_httpfd_partial(self):
        self.write_partial(3456)
        self.download()

    def test_resume_stale_fragment_state(self):
        self.write_partial(4567, fragment_index=3)
        self.download()

    def test_no_continue(self):
        self.write_partial(3 * self.CHUNK_SIZE, fragment_index=3)
        self.download(continuedl=False)

    def test_falls_back_to_httpfd(self):
        for params in (
            {},
            {'concurrent_fragment_downloads': 4, 'ratelimit': 1000},
            {'concurrent_fragment_downloads': 4, 'max_filesize': 1000},
            {'concurrent_fragment_downloads': 4, 'test': True},
        ):
            with self.subTest(params=params):
                self.assertIs(get_suitable_downloader(self.info_dict(), params), HttpFD)
        self.assertIs(get_suitable_downloader(
            self.info_dict(), {'concurrent_fragment_downloads': 4}, to_stdout=True), HttpFD)


class TestHttpFD(unittest.TestCase):
    def setUp(self):
        self.httpd = http.server.HTTPServer(
            ('127.0.0.1', 0), HTTPTestRequestHandler)
        self.port = http_server_port(self.httpd)
        self.server_thread = threading.Thread(target=self.httpd.serve_forever)
        self.server_thread.daemon = True
        self.server_thread.start()

    def download(self, params, ep):
        params['logger'] = FakeLogger()
        ydl = YoutubeDL(params)
        downloader = HttpFD(ydl, params)
        filename = 'testfile.mp4'
        try_rm(filename)
        self.assertTrue(downloader.real_download(filename, {
            'url': f'http://127.0.0.1:{self.port}/{ep}',
        }), ep)
        self.assertEqual(os.path.getsize(filename), TEST_SIZE, ep)
        try_rm(filename)

    def download_all(self, params):
        for ep in ('regular', 'no-content-length', 'no-range', 'no-range-no-content-length'):
            self.download(params, ep)

    def test_regular(self):
        self.download_all({})

    def test_chunked(self):
        self.download_all({
            'http_chunk_size': 1000,
        })


if __name__ == '__main__':
    unittest.main()
