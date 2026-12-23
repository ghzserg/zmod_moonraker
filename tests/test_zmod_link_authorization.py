import importlib.util
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from tornado.httputil import HTTPHeaders, HTTPServerRequest, RequestStartLine

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "moonraker", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
package = importlib.util.module_from_spec(spec)
sys.modules["moonraker"] = package
spec.loader.exec_module(package)

from moonraker.common import ConnInfo, ServerError, UserInfo
from moonraker.components.authorization import Authorization, TRUSTED_USER


class TestZModLinkAuthorization(unittest.IsolatedAsyncioTestCase):
    def make_auth(self, domains=("*.zmod.link:*",),
                  trusted=("0.0.0.0/0",), allowed_hosts=()):
        config = Mock()
        config.get.side_effect = lambda key, default=None: default
        config.getboolean.side_effect = lambda key, default=None: default
        config.getint.side_effect = lambda key, default=None, **kw: default
        config.has_section.return_value = False
        config.getlist.side_effect = lambda key, default: {
            "cors_domains": domains,
            "trusted_clients": trusted,
            "allowed_hosts": allowed_hosts,
        }.get(key, default)
        server = config.get_server.return_value
        server.get_host_info.return_value = {
            "hostname": "test-printer", "port": 7125,
        }
        server.lookup_component.return_value.get_system_info.return_value = {
            "network": {},
        }
        return Authorization(config)

    def request(self, host, origin=None, remote_ip="127.0.0.1",
                client_ip="198.51.100.10", protocol="http", websocket=False):
        headers = HTTPHeaders({"Host": host, "Sec-Fetch-Site": "same-origin"})
        if client_ip is not None:
            headers["X-Real-IP"] = client_ip
            headers["X-Forwarded-For"] = client_ip
        if origin is not None:
            headers["Origin"] = origin
        if websocket:
            headers["Upgrade"] = "websocket"
            headers["Connection"] = "Upgrade"
        request = HTTPServerRequest(
            start_line=RequestStartLine(
                "GET", "/websocket" if websocket else "/server/info", "HTTP/1.1"),
            headers=headers)
        request.remote_ip = remote_ip
        request.protocol = protocol
        conn = ConnInfo.from_request(SimpleNamespace(
            request=request, settings={"use_xheaders": True}))
        return request, conn

    async def assert_trusted(self, auth, host, **kwargs):
        request, conn = self.request(host, **kwargs)
        user = await auth.authenticate_request(request, conn)
        self.assertEqual(user.username, TRUSTED_USER)

    async def assert_rejected(self, auth, host, message, **kwargs):
        request, conn = self.request(host, **kwargs)
        with self.assertRaisesRegex(ServerError, message):
            await auth.authenticate_request(request, conn)

    async def test_link_http_without_origin(self):
        for protocol in ("http", "https"):
            with self.subTest(protocol=protocol):
                await self.assert_trusted(
                    self.make_auth(), "printer.zmod.link", protocol=protocol)

    async def test_link_websocket_without_port(self):
        await self.assert_trusted(
            self.make_auth(), "printer.zmod.link",
            origin="https://printer.zmod.link", websocket=True)

    async def test_access_info_reports_trusted(self):
        auth = self.make_auth()
        request, conn = self.request("printer.zmod.link")
        info = await auth._handle_info_request(SimpleNamespace(
            get_current_user=lambda: None, get_conn_info=lambda: conn))
        self.assertTrue(info["trusted"])

    async def test_link_explicit_port(self):
        await self.assert_trusted(
            self.make_auth(), "printer.zmod.link:8443",
            origin="https://printer.zmod.link:8443")

    async def test_cors(self):
        auth = self.make_auth()
        for origin in ("https://printer.zmod.link",
                       "http://printer.zmod.link",
                       "https://printer.zmod.link:8443"):
            with self.subTest(origin=origin):
                self.assertTrue(await auth.check_cors(origin))
        for origin in ("https://zmod.link",
                       "https://printer.zmod.link.example.invalid",
                       "https://example.invalid"):
            with self.subTest(origin=origin):
                self.assertFalse(await auth.check_cors(origin))

    async def test_unrelated_hosts_rejected(self):
        auth = self.make_auth()
        for host in ("example.invalid", "printer.zmod.link.example.invalid",
                     "zmod.link"):
            with self.subTest(host=host):
                await self.assert_rejected(auth, host, "Unauthorized Host")

    async def test_link_default_without_configuration(self):
        auth = self.make_auth(domains=())
        await self.assert_trusted(auth, "printer.zmod.link")
        await self.assert_trusted(auth, "printer.zmod.link:8443")
        self.assertTrue(await auth.check_cors("https://printer.zmod.link"))
        self.assertFalse(await auth.check_cors("https://example.invalid"))
        await self.assert_rejected(auth, "example.invalid", "Unauthorized Host")

    async def test_config_extends_default(self):
        auth = self.make_auth(domains=("https://custom.example.invalid",))
        await self.assert_trusted(auth, "printer.zmod.link")
        await self.assert_trusted(
            auth, "custom.example.invalid", protocol="https")
        self.assertTrue(await auth.check_cors("https://custom.example.invalid"))

    async def test_strict_host_check_remains(self):
        await self.assert_rejected(
            self.make_auth(allowed_hosts=("localhost",)), "printer.zmod.link",
            "Host is forbidden")

    async def test_untrusted_proxy_rejected(self):
        await self.assert_rejected(
            self.make_auth(trusted=("198.51.100.10",)), "printer.zmod.link",
            "Proxy address.*not trusted")

    async def test_untrusted_client_rejected(self):
        await self.assert_rejected(
            self.make_auth(trusted=("127.0.0.1",)), "printer.zmod.link",
            "Unauthorized")

    async def test_force_logins_remains(self):
        auth = self.make_auth()
        auth.force_logins = True
        auth.users = {"alice": UserInfo("alice", ""), "bob": UserInfo("bob", "")}
        await self.assert_rejected(
            auth, "printer.zmod.link", "Force Logins Enabled")

    async def test_local_access_remains(self):
        await self.assert_trusted(
            self.make_auth(trusted=("127.0.0.1",)), "localhost:7125",
            client_ip=None)


if __name__ == "__main__":
    unittest.main()
