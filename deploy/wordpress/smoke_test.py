#!/usr/bin/env python3
"""End-to-end WordPress smoke test through Rust -> FastCGI -> PHP-FPM."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

BASE = f"http://127.0.0.1:{os.environ.get('WP_PORT', '18090')}".rstrip("/")
COMPOSE = [
    "docker", "compose", "-p", "wordpress-demo",
    "-f", "deploy/wordpress/compose.yml",
]
RESULTS = []
ADMIN_USER = "admin"
ADMIN_PASS = "AdminPass123!"


def record(ok, name, detail=""):
    RESULTS.append((bool(ok), name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))
    return ok


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self):
        self.jar = CookieJar()
        self.follow = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.nofollow = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), NoRedirect()
        )

    def request(self, path, method="GET", data=None, headers=None, follow=True, timeout=30):
        request_headers = {"User-Agent": "WordPress-Rust-Smoke/1.0"}
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            BASE + path, data=data, headers=request_headers, method=method
        )
        opener = self.follow if follow else self.nofollow
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()
        except Exception as error:  # noqa: BLE001
            return None, {}, str(error).encode()

    def form(self, path, fields, follow=True):
        data = urllib.parse.urlencode(fields).encode()
        return self.request(
            path,
            method="POST",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            follow=follow,
        )

    def json(self, path, payload, headers=None):
        request_headers = {"Content-Type": "application/json"}
        if headers:
            request_headers.update(headers)
        return self.request(
            path, method="POST", data=json.dumps(payload).encode(),
            headers=request_headers, follow=True,
        )


def compose(*args, check=True):
    return subprocess.run(
        COMPOSE + list(args), capture_output=True, text=True, check=check
    )


def wait_for(predicate, description, timeout=120):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            value = predicate()
            if value:
                return value
            last = value
        except Exception as error:  # noqa: BLE001
            last = error
        time.sleep(1)
    raise AssertionError(f"timed out waiting for {description} (last={last!r})")


def multipart(fields, files):
    boundary = "----wprust" + str(int(time.time() * 1000))
    chunks = []
    for name, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    for name, (filename, content, mime) in files.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f'Content-Type: {mime}\r\n\r\n'.encode()
        )
        chunks.append(content + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return boundary, b"".join(chunks)


def find_fpm_pids():
    script = (
        'for p in /proc/[0-9]*; do '
        'if tr "\\0" " " < "$p/cmdline" 2>/dev/null | grep -q "php-fpm"; '
        'then echo "${p#/proc/}"; fi; done'
    )
    result = compose("exec", "-T", "wordpress", "sh", "-c", script, check=False)
    return [line for line in result.stdout.splitlines() if line.strip().isdigit()]


def main():
    wait_for(lambda: b'"fpm_ready":true' in (Client().request("/healthz")[2] or b""),
             "Rust /healthz with PHP-FPM ready", 180)
    record(True, "fastcgi: Rust health reports PHP-FPM ready")

    # 1. Fresh install.
    installer = Client()
    installer.request("/wp-admin/install.php")
    installer.form("/wp-admin/install.php?step=1", {"language": "en_US", "Submit": "Continue"})
    status, _, body = installer.form(
        "/wp-admin/install.php?step=2",
        {
            "weblog_title": "WordPress on Rust",
            "user_name": ADMIN_USER,
            "admin_password": ADMIN_PASS,
            "admin_password2": ADMIN_PASS,
            "pw_weak": "on",
            "admin_email": "admin@example.test",
            "blog_public": "0",
            "Submit": "Install WordPress",
            "language": "en_US",
        },
    )
    record(status == 200 and b"Success" in body, "wordpress: fresh database install", status)

    # 2. Homepage + theme CSS (static file served by Rust).
    guest = Client()
    status, _, home = guest.request("/")
    text = home.decode("utf-8", "replace")
    record(status == 200 and "WordPress on Rust" in text, "wordpress: homepage renders", status)

    css_match = re.search(r'href=["\']([^"\']+\.css[^"\']*)', text)
    if css_match:
        css_url = css_match.group(1)
        if css_url.startswith("//"):
            css_url = "http:" + css_url
        elif css_url.startswith("/"):
            css_url = BASE + css_url
        elif not css_url.startswith("http"):
            css_url = BASE + "/" + css_url
        status, headers, css = guest.request(urllib.parse.urlparse(css_url).path or "/")
        record(
            status == 200 and "text/css" in (headers.get("Content-Type") or "") and len(css) > 0,
            "wordpress: theme CSS served as a static asset",
            f"{status} {headers.get('Content-Type')}",
        )
    else:
        record(False, "wordpress: theme CSS link found on homepage", "no .css link")

    # 3. Redirect for unauthenticated admin.
    status, headers, _ = guest.request("/wp-admin/", follow=False)
    record(
        status == 302 and "wp-login.php" in (headers.get("Location") or ""),
        "wordpress: unauthenticated /wp-admin redirects to login",
        f"{status} {headers.get('Location')}",
    )

    # 4. Login, cookies, admin dashboard.
    admin = Client()
    admin.request("/wp-login.php")
    status, headers, _ = admin.form(
        "/wp-login.php",
        {
            "log": ADMIN_USER,
            "pwd": ADMIN_PASS,
            "wp-submit": "Log In",
            "redirect_to": BASE + "/wp-admin/",
            "testcookie": "1",
        },
        follow=False,
    )
    set_cookies = headers.get_all("Set-Cookie") if hasattr(headers, "get_all") else None
    set_cookies = set_cookies or []
    record(status == 302, "wordpress: login POST returns a redirect", status)
    record(
        len(set_cookies) >= 2 and any("wordpress_logged_in" in value for value in set_cookies),
        "wordpress: login preserves multiple Set-Cookie headers",
        set_cookies,
    )

    status, _, dashboard = admin.request("/wp-admin/")
    record(
        status == 200 and b"Dashboard" in dashboard,
        "wordpress: authenticated /wp-admin dashboard",
        status,
    )

    # 5. Pretty permalinks + create a post through the REST API.
    compose(
        "exec", "-T", "wordpress", "php", "-r",
        'require "/var/www/html/wp-load.php"; update_option("permalink_structure", "/%postname%/"); flush_rewrite_rules(false); echo get_option("permalink_structure");',
    )
    status, _, nonce_body = admin.request("/wp-admin/admin-ajax.php?action=rest-nonce")
    nonce = nonce_body.decode("utf-8", "replace").strip()
    record(status == 200 and nonce != "", "wordpress: REST nonce", nonce[:12])

    status, _, post_body = admin.json(
        "/wp-json/wp/v2/posts",
        {
            "title": "Hello from Rust FastCGI",
            "content": "Created through Rust -> FastCGI -> PHP-FPM.",
            "status": "publish",
        },
        headers={"X-WP-Nonce": nonce},
    )
    post = json.loads(post_body) if status == 201 else {}
    link = post.get("link", "")
    record(status == 201 and "/hello-from-rust-fastcgi/" in link, "wordpress: create post via REST", f"{status} {link}")

    path = urllib.parse.urlparse(link).path or "/"
    status, _, pretty = admin.request(path)
    record(
        status == 200 and b"Hello from Rust FastCGI" in pretty,
        "wordpress: pretty permalink resolves the post",
        f"{status} {path}",
    )

    # 6. Multipart upload through Rust -> FastCGI, then serve the attachment.
    png = __import__("base64").b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nGQAAAAASUVORK5CYII="
    )
    boundary, payload = multipart({}, {"file": ("rust-fastcgi.png", png, "image/png")})
    status, _, media_body = admin.request(
        "/wp-json/wp/v2/media",
        method="POST",
        data=payload,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-WP-Nonce": nonce,
        },
    )
    media = json.loads(media_body) if status == 201 else {}
    source = media.get("source_url", "")
    record(status == 201 and source.endswith("rust-fastcgi.png"), "wordpress: multipart media upload", f"{status} {source}")

    media_path = urllib.parse.urlparse(source).path or "/"
    status, headers, uploaded = admin.request(media_path)
    record(
        status == 200 and (headers.get("Content-Type") or "").startswith("image/png") and uploaded == png,
        "wordpress: uploaded image served as static data",
        f"{status} {headers.get('Content-Type')} {len(uploaded)}B",
    )

    # 7. Executable scripts under uploads must not run.
    compose(
        "exec", "-T", "wordpress", "sh", "-c",
        'printf "<?php echo 1;" > /var/www/html/wp-content/uploads/evil.php',
    )
    status, _, _ = admin.request("/wp-content/uploads/evil.php")
    record(status == 403, "security: PHP under wp-content/uploads is not executable", status)
    compose(
        "exec", "-T", "wordpress", "sh", "-c",
        'rm -f /var/www/html/wp-content/uploads/evil.php',
    )

    # 8. Kill PHP-FPM; the Rust supervisor must restart it.
    baseline = compose("logs", "--no-color", "wordpress").stdout.count("php-fpm: started pid")
    pids = wait_for(find_fpm_pids, "PHP-FPM processes", 30)
    compose(
        "exec", "-T", "wordpress", "sh", "-c",
        "kill -9 " + " ".join(pids) + " 2>/dev/null || true",
    )

    def restarted():
        count = compose("logs", "--no-color", "wordpress").stdout.count("php-fpm: started pid")
        return count if count > baseline else None

    after = wait_for(restarted, "supervisor PHP-FPM restart log", 30)
    record(after > baseline, "resilience: supervisor restarted PHP-FPM", f"{baseline} -> {after} (killed {pids})")

    def serving():
        health = Client().request("/healthz")[2] or b""
        page = Client().request("/")[0]
        return b'"fpm_ready":true' in health and page == 200

    wait_for(serving, "WordPress serving after PHP-FPM restart", 60)
    record(True, "resilience: WordPress serves after PHP-FPM restart")

    total = len(RESULTS)
    passed = sum(1 for ok, _, _ in RESULTS if ok)
    print(f"\n==== {passed}/{total} WordPress checks passed ====")
    if passed != total:
        print("failed:")
        for ok, name, detail in RESULTS:
            if not ok:
                print(f"  - {name} [{detail}]")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
