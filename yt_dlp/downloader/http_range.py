import os

from .dash import DashSegmentsFD
from .http import HttpFD
from ..utils import update_url_query


class HttpRangeFD(DashSegmentsFD):
    """
    Download one HTTP(S) file as concurrent byte ranges, for servers that accept the range as a query parameter.
    Formats opt in with the 'range_query' and 'http_chunk_size' downloader options
    """

    FD_NAME = 'httprange'

    @classmethod
    def can_download(cls, info_dict, params):
        options = info_dict.get('downloader_options') or {}
        return bool(
            (params.get('concurrent_fragment_downloads') or 1) > 1
            and options.get('range_query')
            and (info_dict.get('filesize') or 0) > options['http_chunk_size']
            and not info_dict.get('to_stdout')
            and not params.get('test')
            # Only HttpFD applies these to the file as a whole
            and not any(params.get(key) is not None for key in ('ratelimit', 'min_filesize', 'max_filesize')))

    def real_download(self, filename, info_dict):
        options = info_dict['downloader_options']
        chunk_size, filesize = options['http_chunk_size'], info_dict['filesize']

        if not self._can_start_or_resume(filename, chunk_size):
            # HttpFD can continue any partial file; the fragment state no longer describes it
            self.try_remove(self.ytdl_filename(filename))
            return HttpFD(self.ydl, self.params).real_download(filename, info_dict)

        range_info = {
            **info_dict,
            'fragments': [{
                'url': update_url_query(info_dict['url'], {
                    options['range_query']: f'{start}-{min(start + chunk_size, filesize) - 1}',
                }),
            } for start in range(0, filesize, chunk_size)],
            # Each range is already a single chunk
            'downloader_options': {},
        }
        success = super().real_download(filename, range_info)
        if 'filetime' in range_info:
            info_dict['filetime'] = range_info['filetime']
        return success

    def _can_start_or_resume(self, filename, chunk_size):
        part_size = self.filesize_or_none(self.temp_name(filename)) or 0
        if not part_size:
            return True
        if not self.params.get('continuedl', True) or not os.path.isfile(self.ytdl_filename(filename)):
            return False
        ctx = {'filename': filename}
        self._read_ytdl_file(ctx)
        return ctx.get('fragment_index', 0) * chunk_size == part_size
