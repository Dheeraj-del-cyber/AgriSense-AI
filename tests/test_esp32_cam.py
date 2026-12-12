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


class Esp32ServoControlTests(unittest.TestCase):
    def setUp(self):
        server_app.esp32_servo_state["mode"] = "auto"
        server_app.esp32_servo_state["angle"] = 90
        server_app.esp32_servo_state["last_seen"] = 0.0
        self.client = server_app.app.test_client()

    def test_servo_auto_manual_left_right_and_moisture_sync(self):
        initial = self.client.get("/esp32/servo")
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.get_json()["mode"], "auto")
        self.assertEqual(initial.get_json()["angle"], 90)
        self.assertFalse(initial.get_json()["is_online"])

        step_left = self.client.post("/esp32/servo", json={"direction": "left", "step": 30})
        self.assertEqual(step_left.status_code, 200)
        self.assertEqual(step_left.get_json()["mode"], "manual")
        self.assertEqual(step_left.get_json()["angle"], 60)

        step_right = self.client.post("/esp32/servo", json={"direction": "right", "step": 45})
        self.assertEqual(step_right.status_code, 200)
        self.assertEqual(step_right.get_json()["mode"], "manual")
        self.assertEqual(step_right.get_json()["angle"], 105)

        moisture_post = self.client.post("/update_moisture", json={"moisture": 48.5})
        self.assertEqual(moisture_post.status_code, 200)
        m_data = moisture_post.get_json()
        self.assertEqual(m_data["servo_mode"], "manual")
        self.assertEqual(m_data["servo_angle"], 105)

        after_moisture = self.client.get("/esp32/servo")
        self.assertTrue(after_moisture.get_json()["is_online"])

        back_auto = self.client.post("/esp32/servo", json={"mode": "auto"})
        self.assertEqual(back_auto.status_code, 200)
        self.assertEqual(back_auto.get_json()["mode"], "auto")

    def test_invalid_servo_payloads_return_400(self):
        self.assertEqual(self.client.post("/esp32/servo", json={}).status_code, 400)
        self.assertEqual(self.client.post("/esp32/servo", json={"mode": "turbo"}).status_code, 400)
        self.assertEqual(self.client.post("/esp32/servo", json={"direction": "up"}).status_code, 400)
        self.assertEqual(self.client.post("/esp32/servo", json={"angle": "bad"}).status_code, 400)
