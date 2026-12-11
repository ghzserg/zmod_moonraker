"""Проверка выдачи списка объектов при запуске Klipper."""
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "moonraker", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
package = importlib.util.module_from_spec(spec)
sys.modules["moonraker"] = package
spec.loader.exec_module(package)
from moonraker.components.klippy_apis import KlippyAPI
from moonraker.common import KlippyState, RequestType, WebRequest
from moonraker.utils.exceptions import ServerError


class ObjectListTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = KlippyAPI.__new__(KlippyAPI)
        self.rpc = mock.Mock()
        self.api.server = types.SimpleNamespace(
            error=ServerError, lookup_component=mock.Mock(return_value=self.rpc)
        )
        self.api.klippy = mock.Mock()
        self.api.klippy.is_connected.return_value = True
        self.api.klippy.state = KlippyState.READY
        self.api.get_object_list = mock.AsyncMock(
            return_value=["toolhead", "output_pin power_off"]
        )

    async def request(self):
        return await self.api._get_object_list(
            WebRequest("/printer/objects/list", {}, RequestType.GET)
        )

    async def assert_unavailable(self):
        with self.assertRaises(ServerError) as cm:
            await self.request()
        self.assertEqual(cm.exception.status_code, 503)

    async def test_missing_subscription(self):
        self.rpc.get_method.return_value = None
        await self.assert_unavailable()
        self.api.get_object_list.assert_not_awaited()

    async def test_startup_with_cached_registration(self):
        self.api.klippy.state = KlippyState.STARTUP
        await self.assert_unavailable()
        self.api.get_object_list.assert_not_awaited()

    async def test_disconnected_with_cached_registration(self):
        self.api.klippy.is_connected.return_value = False
        await self.assert_unavailable()
        self.api.get_object_list.assert_not_awaited()

    async def test_available_in_ready_error_and_shutdown(self):
        for state in (KlippyState.READY, KlippyState.ERROR, KlippyState.SHUTDOWN):
            with self.subTest(state=state):
                self.api.klippy.state = state
                self.api.get_object_list.return_value = [
                    "toolhead", "output_pin power_off"
                ]
                with mock.patch("builtins.open", mock.mock_open(read_data="")):
                    self.assertEqual(await self.request(), {"objects": ["toolhead"]})

    async def test_propagates_klippy_error(self):
        self.api.get_object_list.side_effect = ServerError("Klippy disconnected", 503)
        await self.assert_unavailable()

    async def test_null_result_is_not_success(self):
        self.api.get_object_list.return_value = None
        await self.assert_unavailable()


if __name__ == "__main__":
    unittest.main()
