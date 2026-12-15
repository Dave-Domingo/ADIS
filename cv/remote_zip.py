"""Read or extract individual files from a large remote zip using HTTP Range requests.

Only the zip's central directory and the requested entries are downloaded, not the whole
archive. Works with Figshare's ndownloader URLs (each request re-resolves the short-lived
S3 redirect).

Usage:
  python remote_zip.py list <url> [--grep TEXT]
  python remote_zip.py extract <url> <out_dir> <member> [<member> ...]
"""

import argparse
import io
import os
import zipfile

import requests


class HttpRangeFile(io.IOBase):
    def __init__(self, url):
        self.url, self.pos, self.fetched = url, 0, 0
        r = requests.get(url, headers={"Range": "bytes=0-0"}, timeout=60)
        if r.status_code != 206:
            raise SystemExit(f"Server does not support range requests (HTTP {r.status_code})")
        self.size = int(r.headers["Content-Range"].split("/")[-1])

    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = {io.SEEK_SET: offset, io.SEEK_CUR: self.pos + offset, io.SEEK_END: self.size + offset}[whence]
        return self.pos

    def prefetch(self, start, end):
        """Download bytes [start, end) in one request; later reads inside it are served locally."""
        r = requests.get(self.url, headers={"Range": f"bytes={start}-{end - 1}"}, timeout=600)
        r.raise_for_status()
        self.cache_start, self.cache = start, r.content
        self.fetched += len(r.content)

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        if n == 0 or self.pos >= self.size:
            return b""
        cache = getattr(self, "cache", None)
        if cache is not None and self.cache_start <= self.pos and self.pos + n <= self.cache_start + len(cache):
            i = self.pos - self.cache_start
            self.pos += n
            return cache[i:i + n]
        end = min(self.pos + n, self.size) - 1
        r = requests.get(self.url, headers={"Range": f"bytes={self.pos}-{end}"}, timeout=120)
        r.raise_for_status()
        self.pos += len(r.content)
        self.fetched += len(r.content)
        return r.content


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("url"); ls.add_argument("--grep")
    ex = sub.add_parser("extract"); ex.add_argument("url"); ex.add_argument("out_dir"); ex.add_argument("members", nargs="+")
    eg = sub.add_parser("extract-matching", help="Extract every entry containing TEXT, fetched as one byte span")
    eg.add_argument("url"); eg.add_argument("out_dir"); eg.add_argument("text")
    args = ap.parse_args()

    f = HttpRangeFile(args.url)
    z = zipfile.ZipFile(f)
    if args.cmd == "list":
        infos = [i for i in z.infolist() if not args.grep or args.grep in i.filename]
        for i in infos:
            print(f"{i.compress_size:>12}  {i.filename}")
        print(f"# {len(infos)} entries, archive {f.size / 1e9:.2f} GB, fetched {f.fetched / 1e6:.2f} MB")
    elif args.cmd == "extract-matching":
        infos = sorted((i for i in z.infolist() if args.text in i.filename and not i.is_dir()),
                       key=lambda i: i.header_offset)
        offsets = sorted(i.header_offset for i in z.infolist())
        last = infos[-1].header_offset
        nxt = next((o for o in offsets if o > last), f.size)  # end of the last wanted entry
        if nxt - infos[0].header_offset > 50e6:
            raise SystemExit(f"Span {(nxt - infos[0].header_offset) / 1e6:.0f} MB is too large; entries aren't contiguous")
        f.prefetch(infos[0].header_offset, nxt)
        os.makedirs(args.out_dir, exist_ok=True)
        for i in infos:
            with z.open(i) as src, open(os.path.join(args.out_dir, os.path.basename(i.filename)), "wb") as dst:
                dst.write(src.read())
        print(f"extracted {len(infos)} entries to {args.out_dir}; fetched {f.fetched / 1e6:.2f} MB")
    else:
        os.makedirs(args.out_dir, exist_ok=True)
        for m in args.members:
            dest = os.path.join(args.out_dir, os.path.basename(m))
            with z.open(m) as src, open(dest, "wb") as dst:
                dst.write(src.read())
            print(f"extracted {m} -> {dest}")
        print(f"# fetched {f.fetched / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
