"""Serve intact, corrupt and interrupted downloads to a disposable installer client."""
import http.server
import ssl
import tempfile
from pathlib import Path
import shutil
import subprocess
import sys
import threading

IMAGES = {"arch": "docker.io/library/archlinux:latest", "ubuntu": "docker.io/library/ubuntu:24.04",
          "ubuntu-old": "docker.io/library/ubuntu:24.04",
          "fedora": "registry.fedoraproject.org/fedora:latest"}
ROOT = Path(sys.argv[1])
ASSET, = (ROOT / "v1.0.0").glob("*.tar.gz")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        kind, _, name = self.path[1:].partition("/")
        if kind == "downgrade":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/v1.0.0/{name}")
            self.end_headers()
            return
        if kind not in ("v1.0.0", "v1.0.1", "bad", "short") or name not in ("SHA256SUMS", ASSET.name):
            self.send_error(404)
            return
        data = (ROOT / ("v1.0.0" if kind in ("bad", "short") else kind) / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if name == ASSET.name:
            if kind == "bad":
                data = b"!" + data[1:]
            elif kind == "short":
                data = data[:100]
        self.wfile.write(data)


def container(engine, distro, url):
    image = IMAGES[distro]
    prior = subprocess.run([engine, "image", "inspect", image], capture_output=True)
    if prior.returncode and b"no such" not in prior.stderr.lower() and b"not known" not in prior.stderr.lower():
        raise RuntimeError(prior.stderr.decode())
    created = prior.returncode != 0
    try:
        if created:
            subprocess.run([engine, "pull", image], check=True)
        cmd = [engine, "run", "--rm", "--network=host", "-v", f"{ROOT}:/fixtures:ro",
               image, "bash", "-ec", Path("tests/release_client.bash").read_text(), "client", url, distro, "/fixtures"]
        subprocess.run(cmd, check=True)
    finally:
        if created:
            subprocess.run([engine, "image", "rm", image], check=True)


with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as tmp:
        key, cert = Path(tmp) / "key", ROOT / "cert.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", key, "-out", cert], stderr=subprocess.DEVNULL, check=True)
        tls.load_cert_chain(cert, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"https://127.0.0.1:{server.server_port}"
    print("Archive bytes", ASSET.stat().st_size, flush=True)
    failures = []
    for distro in sys.argv[2:] or IMAGES:
        if distro in ("local", "live"):
            subprocess.run(["bash", "tests/release_client.bash", url, distro, ROOT], check=True)
            continue
        engine = shutil.which("podman") or shutil.which("docker")
        if not engine:
            sys.exit("SKIP: no Podman or Docker")
        try:
            container(engine, distro, url)
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            print(distro, "failed", exc.returncode if hasattr(exc, "returncode") else exc, flush=True)
            failures.append(distro)
    if failures:
        sys.exit("Failed: " + ", ".join(failures))
