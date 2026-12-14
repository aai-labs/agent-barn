"""The kubelet is read directly, over TLS checked against the cluster's CA, with the API's own credentials."""

import ipaddress
import json
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from hamcrest import assert_that, equal_to
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from urllib3.exceptions import MaxRetryError

from api.infrastructure.kubernetes.client import KubernetesClient, kubelet_url

_SUMMARY = {"node": {"nodeName": "node-a"}, "pods": []}
_TOKEN = "Bearer test-token"


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _ca(common_name: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(_name(common_name))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _write_server_cert(directory: Path, ca: tuple[ec.EllipticCurvePrivateKey, x509.Certificate]) -> tuple[Path, Path]:
    """A kubelet serving certificate for 127.0.0.1, signed by `ca`."""
    ca_key, ca_cert = ca
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name("node-a"))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    cert_path, key_path = directory / "kubelet.crt", directory / "kubelet.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


def _write_ca(directory: Path, ca: tuple[ec.EllipticCurvePrivateKey, x509.Certificate]) -> Path:
    path = directory / "ca.crt"
    path.write_bytes(ca[1].public_bytes(serialization.Encoding.PEM))
    return path


@contextmanager
def _kubelet(cert: Path, key: Path, *, status: int = 200) -> Iterator[tuple[int, list[str]]]:
    """A stand-in kubelet on 127.0.0.1 that records the Authorization header of each request."""
    seen: list[str] = []

    class Kubelet(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(f"{self.path} {self.headers.get('Authorization')}")
            body = json.dumps(_SUMMARY if status == 200 else {"message": "Forbidden"}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Kubelet)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def _client(ca_file: Path, *, tls_server_name: str | None = None) -> KubernetesClient:
    """A client configured as the kubernetes config loaders configure it.

    API server host, cluster CA and a token, plus the hook the in-cluster and kubeconfig
    loaders install: before each authenticated call it re-applies the loaded settings,
    the API server's host among them, along with a freshly read token.
    """
    configuration = client.Configuration()
    configuration.ssl_ca_cert = str(ca_file)
    configuration.tls_server_name = tls_server_name

    # Since kubernetes client v36 the loaders keep the token under `BearerToken`.
    def reload(target: client.Configuration) -> None:
        target.host = "https://kubernetes.default.svc"
        target.api_key = {"BearerToken": _TOKEN}

    reload(configuration)
    configuration.api_key = {"BearerToken": "Bearer expired-token"}
    configuration.refresh_api_key_hook = reload
    k8s = KubernetesClient(config=MagicMock())
    k8s._core_v1 = client.CoreV1Api(client.ApiClient(configuration))
    return k8s


def test_reads_the_summary_from_the_node_with_the_apis_own_credentials(tmp_path):
    cluster_ca = _ca("cluster-ca")
    cert, key = _write_server_cert(tmp_path, cluster_ca)

    with _kubelet(cert, key) as (port, seen):
        summary = _client(_write_ca(tmp_path, cluster_ca)).kubelet_stats_summary("127.0.0.1", port=port)

    assert_that(summary, equal_to(_SUMMARY))
    assert_that(seen, equal_to([f"/stats/summary {_TOKEN}"]))


def test_the_api_servers_own_tls_name_is_not_expected_of_the_kubelet(tmp_path):
    cluster_ca = _ca("cluster-ca")
    cert, key = _write_server_cert(tmp_path, cluster_ca)

    with _kubelet(cert, key) as (port, _):
        summary = _client(_write_ca(tmp_path, cluster_ca), tls_server_name="kubernetes").kubelet_stats_summary(
            "127.0.0.1", port=port
        )

    assert_that(summary, equal_to(_SUMMARY))


def test_a_kubelet_the_cluster_ca_did_not_sign_is_not_sent_the_credentials(tmp_path):
    cert, key = _write_server_cert(tmp_path, _ca("someone-else"))

    with _kubelet(cert, key) as (port, seen):
        with pytest.raises(MaxRetryError):
            _client(_write_ca(tmp_path, _ca("cluster-ca"))).kubelet_stats_summary("127.0.0.1", port=port)

    assert_that(seen, equal_to([]))


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_is_raised_with_its_status(tmp_path, status):
    cluster_ca = _ca("cluster-ca")
    cert, key = _write_server_cert(tmp_path, cluster_ca)

    with _kubelet(cert, key, status=status) as (port, _):
        with pytest.raises(ApiException) as refused:
            _client(_write_ca(tmp_path, cluster_ca)).kubelet_stats_summary("127.0.0.1", port=port)

    assert_that(refused.value.status, equal_to(status))


@pytest.mark.parametrize(
    ("address", "url"),
    [("10.0.0.5", "https://10.0.0.5:10250"), ("fd00::5", "https://[fd00::5]:10250")],
)
def test_the_kubelet_is_addressed_by_ip_on_its_port(address, url):
    assert_that(kubelet_url(address), equal_to(url))
