"""v66: lấy chữ của đề bài từ một link.

Máy chủ tự đi tải trang theo link người lạ đưa, nên phải chặn việc bị lợi dụng để gọi vào mạng nội bộ (SSRF):
chỉ http/https cổng 80/443, mọi địa chỉ IP phải là địa chỉ công khai, kết nối đúng vào IP đã kiểm tra
(chống đổi DNS giữa chừng), tự kiểm tra lại từng lần chuyển hướng, giới hạn dung lượng và thời gian.
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
import zlib
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

MAX_BYTES = 1_500_000
MAX_CHARS = 6000
DEADLINE = 12


class LinkError(Exception):
    pass


def _public_ip(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise LinkError("Không tìm thấy trang web này. Bạn kiểm tra lại link nhé.")
    ips = [info[4][0] for info in infos]
    for ip in ips:
        address = ipaddress.ip_address(ip.split("%")[0])
        address = getattr(address, "ipv4_mapped", None) or address
        if not address.is_global or address.is_multicast:
            raise LinkError("Link này không được phép.")
    if not ips:
        raise LinkError("Không tìm thấy trang web này.")
    return sorted(ips, key=lambda x: ":" in x)[0]  # ưu tiên IPv4


def _get(url: str, deadline: float):
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise LinkError("Link không hợp lệ.")
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise LinkError("Link phải bắt đầu bằng http:// hoặc https://")
    default = 443 if parts.scheme == "https" else 80
    if port not in (None, default):
        raise LinkError("Link này không được phép.")
    host = parts.hostname
    ip = _public_ip(host, default)

    def connect(*_args, **_kwargs):
        return socket.create_connection((ip, default), timeout=8)

    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(host, default, timeout=8, context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(host, default, timeout=8)
    conn._create_connection = connect  # nối đúng IP đã kiểm tra, vẫn giữ tên miền cho TLS và header Host
    try:
        path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parts.query:
            path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=-._~?")
        conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0 (compatible; cppflow)", "Accept": "text/html,text/plain",
                                           "Accept-Encoding": "identity", "Accept-Language": "vi,en;q=0.8"})
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            return response.status, response.headers, b""
        data = bytearray()
        while len(data) < MAX_BYTES:
            if time.monotonic() > deadline:
                raise LinkError("Trang này tải quá lâu.")
            chunk = response.read1(65536)
            if not chunk:
                break
            data += chunk
        return response.status, response.headers, bytes(data[:MAX_BYTES])
    finally:
        conn.close()


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer", "form", "select", "button", "template", "head"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "table", "section", "ul", "ol"}
    VOID = {"br", "img", "input", "meta", "link", "hr", "area", "base", "col", "embed", "source", "track", "wbr"}
    MAIN = {"problem-statement", "content-description", "problem-content", "task-statement", "md"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.all: list[str] = []
        self.main: list[str] = []
        self.stack: list[tuple[str, bool, bool]] = []  # (thẻ, bỏ qua?, là khung đề?)
        self.skip = 0
        self.inside = 0

    def _put(self, text: str):
        if not self.skip:
            self.all.append(text)
            if self.inside:
                self.main.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK:
            self._put("\n")
        if tag in ("sup", "sub"):  # 10<sup>5</sup> phải thành 10^5, không phải 105
            self._put("^" if tag == "sup" else "_")
        if tag in self.VOID:
            return
        a = dict(attrs)
        names = set((a.get("class") or "").split()) | {a.get("id") or ""}
        skip, main = tag in self.SKIP, bool(names & self.MAIN)
        self.stack.append((tag, skip, main))
        self.skip += skip
        self.inside += main

    def handle_endtag(self, tag):
        if tag in self.BLOCK:
            self._put("\n")
        if not any(t == tag for t, _, _ in self.stack):
            return
        while self.stack:
            t, skip, main = self.stack.pop()
            self.skip -= skip
            self.inside -= main
            if t == tag:
                break

    def handle_data(self, data):
        pre = any(t == "pre" for t, _, _ in self.stack)
        self._put(data if pre else re.sub(r"\s+", " ", data))


def _clean(text: str) -> str:
    text = text.replace("$$$", "").replace("\xa0", " ")  # Codeforces bọc công thức bằng $$$
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    parser.close()
    main = _clean("".join(parser.main))
    return main if len(main) >= 80 else _clean("".join(parser.all))


def fetch_problem(url: str) -> tuple[str, bool]:
    """Trả về (chữ của đề, có bị cắt bớt không)."""
    url = url.strip()
    deadline = time.monotonic() + DEADLINE
    try:
        for _ in range(5):
            status, headers, data = _get(url, deadline)
            if status in (301, 302, 303, 307, 308):
                location = headers.get("Location")
                if not location:
                    break
                url = urljoin(url, location)
                continue
            if status != 200:
                raise LinkError(f"Trang này không cho web đọc (mã {status}), có thể cần đăng nhập. Bạn chụp màn hình đề rồi chọn ảnh nhé.")
            kind = (headers.get_content_type() or "").lower()
            if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
                raise LinkError("Link này không phải trang chữ (ví dụ file PDF hoặc ảnh). Bạn chụp màn hình đề rồi chọn ảnh nhé.")
            if (headers.get("Content-Encoding") or "").lower() in ("gzip", "deflate"):
                data = zlib.decompressobj(47).decompress(data, MAX_BYTES)
            try:
                page = data.decode(headers.get_content_charset() or "utf-8", "replace")
            except LookupError:
                page = data.decode("utf-8", "replace")
            text = _clean(page) if kind == "text/plain" else extract(page)
            if len(text) < 40:
                raise LinkError("Không đọc được đề từ trang này (có thể trang cần đăng nhập). Bạn chụp màn hình đề rồi chọn ảnh nhé.")
            return text[:MAX_CHARS], len(text) > MAX_CHARS
        raise LinkError("Link chuyển hướng quá nhiều lần.")
    except LinkError:
        raise
    except Exception as exc:  # mạng, TLS, HTML hỏng
        print(f"[link] {type(exc).__name__}: {str(exc)[:200]}", flush=True)
        raise LinkError("Không mở được link này. Bạn chụp màn hình đề rồi chọn ảnh nhé.")
