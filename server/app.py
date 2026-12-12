"""
AgriSense AI Flask Application Server
Handles crop disease detection, AI recommendations, and static file serving.
"""
import datetime
import logging
import os
import sys
import time
from typing import Any, Dict

os.environ['TF_ENABLE_ONEDNN_OPTS'] = '0'
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_cors import CORS

load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

from server.handlers import llm_handler, model_handler, profile_handler

# Set static folder to the web directory (located one level up)
app = Flask(__name__, static_folder='../web', static_url_path='')
app.register_blueprint(profile_handler.profile_bp)
profile_handler.initialize_profile_store()

# Production-safe CORS: read allowed origins from env (comma-separated)
allowed = os.getenv('ALLOWED_ORIGINS', '')
if allowed:
    origins = [o.strip() for o in allowed.split(',') if o.strip()]
    CORS(app, resources={r"/*": {"origins": origins}})
else:
    # Default: allow all origins only in non-production modes
    CORS(app)

# Security / upload limits
app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_CONTENT_LENGTH', 8 * 1024 * 1024))  # 8 MB default

# Logging: integrate with gunicorn if present
logger = logging.getLogger('gunicorn.error')
if logger.handlers:
    app.logger.handlers = logger.handlers
    app.logger.setLevel(logger.level)

@app.route('/')
def index():
    """Serve the index.html file from the web folder."""
    return app.send_static_file('index.html')

@app.route('/web/<path:path>')
def send_web(path):
    """Serve other static assets from the web folder."""
    return app.send_static_file(path)


@app.route('/detect', methods=['POST'])
def detect():
    if 'image' not in request.files:
        return jsonify({"error": "No image uploaded"}), 400
    
    file = request.files['image']
    language = request.form.get('language', 'English')
    
    if file.filename == '':
        return jsonify({"error": "No file selected"}), 400

    # Read image bytes
    img_bytes = file.read()

    # -------------------------------------------------------------
    # STAGE 1: PLANT LEAF CHECK (Lightweight YOLO ONNX + Color Guard)
    # -------------------------------------------------------------
    is_plant, green_percentage, leaf_check = model_handler.plant_check_details(img_bytes)
    if not is_plant:
        return jsonify({
            "error": "Invalid image. Please upload a clear plant leaf image",
            "green_percentage": round(green_percentage, 2),
            "leaf_confidence": round(leaf_check.get("yolo_confidence", 0.0) * 100, 2),
            "detector": leaf_check.get("method", "unknown")
        }), 400

    # -------------------------------------------------------------
    # STAGE 3 & 4: CNN PREDICTION & CONFIDENCE FILTERING
    # -------------------------------------------------------------
    prediction = model_handler.predict_image(img_bytes)
    
    if "error" in prediction:
        # Check if it was a confidence error or a server error
        status_code = 400 if "confidence" in str(prediction["error"]).lower() else 500
        return jsonify({"error": prediction["error"]}), status_code

    # -------------------------------------------------------------
    # STAGE 5: LLM GUIDANCE GENERATION
    # -------------------------------------------------------------
    # Infer crop name from disease name (e.g., 'Apple Scab' -> 'Apple')
    disease_name = prediction.get("disease", "plant")
    crop_type = "plant" 
    if "Apple" in disease_name: crop_type = "Apple"
    elif "Grape" in disease_name or "Esca" in disease_name: crop_type = "Grape"
    elif "Tomato" in disease_name or "Curl" in disease_name: crop_type = "Tomato"
    
    # Call LLM with Moisture Context (None if sensor is offline) and Language
    current_moisture = get_live_moisture()
    guidance = llm_handler.get_agricultural_guidance(disease_name, crop_type, moisture=current_moisture, language=language)
    
    # FINAL OUTPUT
    return jsonify({
        "status": "clear",
        "message": "Plant leaf detected and successfully analyzed.",
        "prediction_results": prediction,
        "guidance": guidance.get("full_guidance", "Guidance not available."),
        "moisture": current_moisture,
        "is_sensor_online": current_moisture is not None
    })

# ---------------------------------------------------------------
# CROP RECOMMENDATION ENDPOINT
# ---------------------------------------------------------------
@app.route('/recommend_crop', methods=['POST'])
def recommend_crop():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data provided"}), 400
    
    location = data.get("location", "Unknown")
    temperature = data.get("temperature", 25)
    humidity = data.get("humidity", 50)
    soil_type = data.get("soil_type", "Loamy")
    season = data.get("season", "Kharif")
    language = data.get("language", "English")
    
    result = llm_handler.get_crop_recommendation(
        location, temperature, humidity, soil_type, season, language
    )
    
    if result.get("success"):
        return jsonify(result)
    else:
        return jsonify({"error": result.get("recommendation", "Unknown error")}), 500


# ---------------------------------------------------------------
# CHATBOT ENDPOINT — Context-Aware Multilingual RAG Farming Assistant
# ---------------------------------------------------------------
@app.route('/chat', methods=['POST'])
def chat():
    data = request.get_json()
    if not data or 'messages' not in data:
        return jsonify({"error": "No messages provided"}), 400

    messages = data['messages']
    language = data.get('language', 'English')
    user_context = data.get('user_context')

    # If moisture is available in server IoT memory, attach it to user_context if missing
    live_moist = get_live_moisture()
    if user_context and isinstance(user_context, dict):
        if 'iot_moisture' not in user_context:
            user_context['iot_moisture'] = live_moist
    elif not user_context:
        user_context = {'iot_moisture': live_moist}

    try:
        if hasattr(llm_handler, 'get_rag_chat_reply'):
            res = llm_handler.get_rag_chat_reply(messages, user_context=user_context, language=language)
            return jsonify({
                "reply": res["reply"],
                "success": True,
                "language": res.get("language", language),
                "offline_fallback": res.get("offline_fallback", False)
            })
        else:
            # Fallback legacy behavior
            payload = {
                "model": getattr(llm_handler, 'GROQ_MODEL', 'qwen/qwen3.8-27b'),
                "messages": messages,
                "temperature": 0.6,
                "max_tokens": 400
            }
            response = llm_handler.post_groq(payload, timeout=20)
            reply = response.json()['choices'][0]['message']['content'].strip()
            return jsonify({"reply": reply, "success": True})

    except Exception as e:
        print(f"Chat API Error: {e}")
        # Localized error fallback
        err_msg = str(e)
        if "429" in err_msg or "Too Many Requests" in err_msg:
            err_msg = "⚠️ AI is currently at capacity. Please wait a few seconds and try again."
        return jsonify({"error": err_msg, "success": False}), 500

# ---------------------------------------------------------------
# IOT MONITORING & ESP32 DEVICE STATE
# ---------------------------------------------------------------
IOT_TIMEOUT_SECONDS = 120  # Sensor is considered offline if no update for 2 minutes
ESP32_CAM_TIMEOUT_SECONDS = 30
ESP32_SERVO_TIMEOUT_SECONDS = 30

iot_data: Dict[str, Any] = {
    "moisture": 0.0,
    "last_updated": "Never",
    "last_timestamp": 0.0
}

esp32_cam_state: Dict[str, Any] = {
    "flash": False,
    "last_seen": 0.0,
    "ip": "",
}

esp32_servo_state: Dict[str, Any] = {
    "mode": "auto",
    "angle": 90,
    "last_seen": 0.0,
}


def _is_recent_timestamp(raw_ts: Any, timeout_seconds: int) -> bool:
    if not isinstance(raw_ts, (int, float)) or isinstance(raw_ts, bool) or raw_ts <= 0:
        return False
    return (time.time() - float(raw_ts)) <= timeout_seconds


def get_live_moisture():
    """Returns live moisture float if sensor was updated within last 2 minutes, else None (Offline)."""
    if not _is_recent_timestamp(iot_data.get("last_timestamp", 0.0), IOT_TIMEOUT_SECONDS):
        return None
    return iot_data.get("moisture")


@app.route('/update_moisture', methods=['POST'])
def update_moisture():
    data = request.get_json(silent=True)
    if not data or 'moisture' not in data:
        return jsonify({"error": "No moisture value provided"}), 400

    try:
        iot_data["moisture"] = float(data['moisture'])
        iot_data["last_timestamp"] = time.time()
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid moisture value"}), 400

    iot_data["last_updated"] = datetime.datetime.now().strftime("%H:%M:%S")
    esp32_servo_state["last_seen"] = time.time()

    return jsonify({
        "success": True,
        "received": iot_data["moisture"],
        "is_online": True,
        "servo_mode": esp32_servo_state["mode"],
        "servo_angle": int(esp32_servo_state["angle"]),
    })


@app.route('/get_moisture', methods=['GET'])
def get_moisture():
    live_moist = get_live_moisture()
    is_online = live_moist is not None
    return jsonify({
        "moisture": live_moist if is_online else 0,
        "live_moisture": live_moist,
        "is_online": is_online,
        "last_updated": iot_data.get("last_updated", "Never")
    })


# ---------------------------------------------------------------
# ESP32-CAM REMOTE FLASH CONTROL (Cloud Relay for Vercel <-> ESP32-CAM)
# ---------------------------------------------------------------
def _esp32_cam_is_online() -> bool:
    return _is_recent_timestamp(esp32_cam_state.get("last_seen", 0.0), ESP32_CAM_TIMEOUT_SECONDS)


@app.route('/esp32_cam/flash', methods=['GET', 'POST'])
def esp32_cam_flash():
    if request.method == 'POST':
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or 'flash' not in data:
            return jsonify({"error": "Missing 'flash' field"}), 400

        raw_val = data['flash']
        if isinstance(raw_val, bool):
            flash_on = raw_val
        elif isinstance(raw_val, (int, float)) and raw_val in (0, 1):
            flash_on = bool(raw_val)
        elif isinstance(raw_val, str) and raw_val.strip().lower() in ("true", "1", "on", "false", "0", "off"):
            flash_on = raw_val.strip().lower() in ("true", "1", "on")
        else:
            return jsonify({"error": "Invalid 'flash' value; expected boolean"}), 400

        esp32_cam_state["flash"] = flash_on
        return jsonify({
            "success": True,
            "flash": esp32_cam_state["flash"],
            "is_online": _esp32_cam_is_online(),
            "ip": esp32_cam_state.get("ip", "")
        })

    if request.args.get("heartbeat") == "1":
        esp32_cam_state["last_seen"] = time.time()
        ip_param = (request.args.get("ip") or "").strip()
        if ip_param:
            esp32_cam_state["ip"] = ip_param[:64]

    return jsonify({
        "flash": bool(esp32_cam_state["flash"]),
        "is_online": _esp32_cam_is_online(),
        "ip": esp32_cam_state.get("ip", "")
    })


# ---------------------------------------------------------------
# ESP32 SERVO REMOTE CONTROL (Automated Sweep <-> Manual Left/Right)
# ---------------------------------------------------------------
def _esp32_servo_is_online() -> bool:
    return _is_recent_timestamp(esp32_servo_state.get("last_seen", 0.0), ESP32_SERVO_TIMEOUT_SECONDS)


def _servo_status_payload():
    return {
        "mode": esp32_servo_state["mode"],
        "angle": int(esp32_servo_state["angle"]),
        "is_online": _esp32_servo_is_online(),
    }


@app.route('/esp32/servo', methods=['GET', 'POST'])
def esp32_servo_control():
    if request.method == 'POST':
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not any(k in data for k in ('mode', 'angle', 'direction')):
            return jsonify({"error": "Missing 'mode', 'angle', or 'direction' field"}), 400

        mode_val = data.get('mode')
        if mode_val is not None:
            if not isinstance(mode_val, str) or mode_val.strip().lower() not in ('auto', 'manual'):
                return jsonify({"error": "Invalid 'mode'; expected 'auto' or 'manual'"}), 400
            mode_val = mode_val.strip().lower()

        direction_val = data.get('direction')
        if direction_val is not None:
            if not isinstance(direction_val, str) or direction_val.strip().lower() not in ('left', 'right'):
                return jsonify({"error": "Invalid 'direction'; expected 'left' or 'right'"}), 400
            direction_val = direction_val.strip().lower()
            step_raw = data.get('step', 30)
            if isinstance(step_raw, bool) or not isinstance(step_raw, (int, float)):
                return jsonify({"error": "Invalid 'step'; expected number"}), 400
            step = max(1, min(90, int(round(float(step_raw)))))
            delta = -step if direction_val == 'left' else step
            esp32_servo_state["angle"] = max(0, min(180, int(esp32_servo_state["angle"]) + delta))
            if mode_val is None:
                mode_val = 'manual'

        if 'angle' in data and data['angle'] is not None:
            raw_angle = data['angle']
            if isinstance(raw_angle, bool):
                return jsonify({"error": "Invalid 'angle'; expected number 0-180"}), 400
            try:
                parsed_angle = int(round(float(raw_angle)))
            except (ValueError, TypeError):
                return jsonify({"error": "Invalid 'angle'; expected number 0-180"}), 400
            esp32_servo_state["angle"] = max(0, min(180, parsed_angle))
            if mode_val is None:
                mode_val = 'manual'

        if mode_val is not None:
            esp32_servo_state["mode"] = mode_val

        return jsonify({"success": True, **_servo_status_payload()})

    if request.args.get("heartbeat") == "1":
        esp32_servo_state["last_seen"] = time.time()

    return jsonify(_servo_status_payload())

# ---------- Production-friendly error handlers ----------
@app.errorhandler(413)
def too_large(e):
    return jsonify({"error": "Uploaded file is too large (max 8MB)."}), 413


@app.errorhandler(404)
def not_found(e):
    # If the request expects JSON (API), return JSON
    api_prefixes = ('/api', '/detect', '/chat', '/recommend', '/esp32', '/get_moisture', '/update_moisture')
    if request.path.startswith(api_prefixes):
        return jsonify({"error": "Not found"}), 404
    return app.send_static_file('index.html')


@app.errorhandler(Exception)
def handle_exception(e):
    app.logger.exception('Unhandled Exception: %s', e)
    return jsonify({"error": "Internal server error"}), 500


if __name__ == '__main__':
    # Threaded=True for responsiveness when running locally
    debug_mode = os.getenv('FLASK_DEBUG', '0') in ['1', 'true', 'True']
    app.run(debug=debug_mode, host='0.0.0.0', port=int(os.getenv('PORT', 5000)), threaded=True)
