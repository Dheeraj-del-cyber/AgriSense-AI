import unittest

from server import app as server_app


class Esp32CamFlashTests(unittest.TestCase):
    def setUp(self):
        server_app.esp32_cam_state["flash"] = False
        server_app.esp32_cam_state["last_seen"] = 0.0
        server_app.esp32_cam_state["ip"] = ""
        self.client = server_app.app.test_client()

    def test_flash_toggle_and_heartbeat(self):
        initial = self.client.get("/esp32_cam/flash")
        self.assertEqual(initial.status_code, 200)
        self.assertFalse(initial.get_json()["flash"])
        self.assertFalse(initial.get_json()["is_online"])

        turn_on = self.client.post("/esp32_cam/flash", json={"flash": True})
        self.assertEqual(turn_on.status_code, 200)
        self.assertTrue(turn_on.get_json()["flash"])

        cam_poll = self.client.get("/esp32_cam/flash?heartbeat=1&ip=192.168.1.45")
        self.assertEqual(cam_poll.status_code, 200)
        cam_data = cam_poll.get_json()
        self.assertTrue(cam_data["flash"])
        self.assertTrue(cam_data["is_online"])
        self.assertEqual(cam_data["ip"], "192.168.1.45")

        turn_off = self.client.post("/esp32_cam/flash", json={"flash": False})
        self.assertEqual(turn_off.status_code, 200)
        self.assertFalse(turn_off.get_json()["flash"])
        self.assertTrue(turn_off.get_json()["is_online"])

    def test_invalid_flash_payload_returns_400(self):
        bad_missing = self.client.post("/esp32_cam/flash", json={})
        self.assertEqual(bad_missing.status_code, 400)

        bad_type = self.client.post("/esp32_cam/flash", json={"flash": "maybe"})
        self.assertEqual(bad_type.status_code, 400)
