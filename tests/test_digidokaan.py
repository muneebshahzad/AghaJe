import asyncio
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import digidokaan


class FakeResponse:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def json(self, content_type=None):
        return self.body


class FakeSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse(*next(self.responses))


class DigiDokaanTrackingTests(IsolatedAsyncioTestCase):
    def setUp(self):
        digidokaan._status_cache.clear()
        digidokaan._inflight.clear()

    def test_requires_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(digidokaan.configuration())

    async def test_concurrent_requests_are_deduplicated_and_cached(self):
        async def delayed_status(*_args):
            await asyncio.sleep(0)
            return "Delivered"

        environment = {"DIGIDOKAAN_PHONE": "923000000000", "DIGIDOKAAN_PASSWORD": "secret"}
        with patch.dict(os.environ, environment, clear=True), patch.object(
            digidokaan, "_fetch_status", AsyncMock(side_effect=delayed_status)
        ) as fetch:
            statuses = await asyncio.gather(
                digidokaan.fetch_tracking_status(object(), "223 22367960798"),
                digidokaan.fetch_tracking_status(object(), "22322367960798"),
            )
            cached = await digidokaan.fetch_tracking_status(object(), "22322367960798")

        self.assertEqual(statuses, ["Delivered", "Delivered"])
        self.assertEqual(cached, "Delivered")
        fetch.assert_awaited_once()

    async def test_detail_status_wins_over_stale_search_status(self):
        config = {
            "base_url": "https://digidokaan.example",
            "phone": "923000000000",
            "password": "secret",
            "gateway_id": "5",
        }
        session = FakeSession([
            ({"data": [{"tracking_no": "22315868148789", "order_id": "PK2924A01", "courier_status": "Delivery In Transit"}]},),
            ({"data": {"tracking_response": {"data": [
                {"status": "Shipment - Delivery Unsuccessful", "status_reason": "Customer unavailable", "date_time": "26/09/2026 02:13 PM"},
                {"status": "Shipment - Out for Delivery", "date_time": "26/09/2026 11:28 AM"},
            ]}}},),
        ])
        with patch.object(digidokaan, "_access_token", AsyncMock(return_value="token")):
            status = await digidokaan._fetch_status(session, "22315868148789", config)

        self.assertEqual(status, "Undelivered - Customer unavailable")

    def test_public_tracker_parser_returns_oldest_to_newest_history(self):
        parser = digidokaan._PublicTrackingParser("22317469504278")
        parser.feed("""
            <table><tr><td><b>Destination :</b></td><td>Islamabad</td></tr>
            <tr><td><b>Consignee :</b></td><td>Umair Nasir</td></tr></table>
            <table class="ChildGrid tracking-table"><tr><th>Date/Time</th><th>Status</th></tr>
            <tr><td>26-10-2026 12:13:00</td><td>Shipment - In Transit</td></tr>
            <tr><td>24-10-2026 07:15:00</td><td>Shipment - Booked</td></tr></table>
        """)
        history = parser.history()

        self.assertEqual([event["ProcessDescForPortal"] for event in history], ["Booked", "In Transit"])
        self.assertEqual(history[-1]["ConsigneeName"], "Umair Nasir")
        self.assertEqual(history[-1]["ConsigneeCity"], "Islamabad")

    async def test_tcs_public_bridge_returns_latest_checkpoint(self):
        session = FakeSession([({
            "isSuccess": True,
            "responseData": {
                "shipmentinfo": [{"consignee": "Shakeel Ahmed Khan", "destination": "GUJARKHAN"}],
                "checkpoints": [
                    {"datetime": "Thursday Nov 05, 2026 12:18", "status": "Recipient Refused To Accept"},
                    {"datetime": "Thursday Nov 05, 2026 11:44", "status": "Out For Delivery"},
                    {"datetime": "Wednesday Nov 4, 2026 18:30", "status": "Shipment Picked Up"},
                ],
            },
        },)])

        history = await digidokaan._tcs_tracking_history(session, "173019568699")

        self.assertEqual([event["ProcessDescForPortal"] for event in history], [
            "Shipment Picked Up", "Out For Delivery", "Recipient Refused To Accept"
        ])
        self.assertEqual(history[-1]["ConsigneeCity"], "GUJARKHAN")
        self.assertEqual(session.calls[0][1]["json"]["body"]["param"], "consignee=173019568699")


def test_aghaje_routes_digidokaan_tracking(monkeypatch):
    monkeypatch.setenv("INITIALIZE_APP", "false")
    import main

    assert main.is_digidokaan_tracking("22322367960798")
    assert main.is_digidokaan_tracking("22320269504284")
    assert main.is_digidokaan_tracking("173019568699")
    assert main.courier_label_for_tracking("", "22322367960798") == "DigiDokaan"
    assert main.courier_label_for_tracking("DigiDokaan", "173019568699") == "TCS"
    assert not main.is_digidokaan_tracking("LE123456")
    assert main.summarize_tracking_result("22317469504278", [])["status"] == "Booked"
    assert main.summarize_tracking_result("173019652512", [])["status"] == "Booked"


def test_pending_uses_latest_source_and_keeps_progress(monkeypatch):
    monkeypatch.setenv("INITIALIZE_APP", "false")
    import main

    number = "173019652512"
    order = {"order_id": "AJ1709", "status": "Booked",
             "line_items": [{"tracking_number": number, "status": "Booked"}]}
    monkeypatch.setattr(main, "order_details", [order])
    monkeypatch.setattr(main, "tracking_summary_cache", {})
    monkeypatch.setattr(main, "load_order_statuses", lambda: {})
    monkeypatch.setattr(digidokaan, "configuration", lambda: None)

    def source(day, status):
        return AsyncMock(return_value=[dict(ConsignmentNo=number, TransactionDate=day,
                                           ProcessDescForPortal=status)])

    monkeypatch.setattr(digidokaan, "_public_tracking_history",
                        source("21-11-2026 12:04:00", "Departed From TCS Facility"))
    monkeypatch.setattr(digidokaan, "_tcs_tracking_history",
                        source("Thursday Nov 05, 2026 12:18", "Booked"))
    response = main.app.test_client().get("/pending")
    assert response.status_code == 200 and b"AJ1709" not in response.data
    assert order["status"] == "Departed From TCS Facility"
    for data in ([], [{"ProcessDescForPortal": "Booked"}]):
        assert main.summarize_tracking_result(number, data)["status"] == order["status"]

    monkeypatch.setattr(digidokaan, "_tcs_tracking_history",
                        source("Sunday Nov 22, 2026 12:18", "Delivered"))
    assert main.build_tracking_summary_payload(number)["status"] == "Delivered"
    assert order["status"] == "Delivered"
