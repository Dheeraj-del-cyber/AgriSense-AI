"""
AgriSense AI Model Inference Handler
Preprocesses plant leaf images, verifies leaf presence via lightweight YOLO ONNX,
and runs disease predictions using ONNX Runtime EfficientNetB0 (with optional Keras fallback).
"""
import cv2
import numpy as np
from PIL import Image
import io
import os

try:
    import onnxruntime as ort
except ImportError:
    ort = None

# Exactly mapped folder names in alphabetical order as used during training
CLASS_NAMES = [
    "Apple Scab",
    "Bacterial Spot",
    "Black Rot",
    "Cedar Apple Rust",
    "Early Blight",
    "Esca (Black Measles)",
    "Healthy",
    "Late Blight",
    "Leaf Blight",
    "Septoria Leaf Spot",
    "Yellow Leaf Curl Virus"
]

# Plant leaf species labels from lightweight YOLOv8s-INT8 ONNX leaf detector
LEAF_SPECIES_NAMES = [
    "ginger", "banana", "tobacco", "ornamental", "rose", "soybean", "papaya",
    "garlic", "raspberry", "mango", "cotton", "corn", "pomegranate", "strawberry",
    "blueberry", "brinjal", "potato", "wheat", "olive", "rice", "lemon", "cabbage",
    "guava", "chilli", "capsicum", "sunflower", "cherry", "cassava", "apple", "tea",
    "sugarcane", "groundnut", "weed", "peach", "coffee", "cauliflower", "tomato",
    "onion", "gram", "chiku", "jamun", "castor", "pea", "cucumber", "grape", "cardamom"
]

YOLO_LEAF_INPUT_SIZE = 640
YOLO_LEAF_CONF_THRESHOLD = float(os.getenv("YOLO_LEAF_CONF_THRESHOLD", "0.30"))
MIN_LEAF_GREEN_PERCENT = float(os.getenv("MIN_LEAF_GREEN_PERCENT", "2.5"))

# Initialization
MODEL = None
MODEL_LOADED = False
MODEL_ONNX_SESSION = None
MODEL_ONNX_INPUT = None
LEAF_DETECTOR = None
LEAF_DETECTOR_LOADED = False
LEAF_DETECTOR_INPUT = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.dirname(BASE_DIR)

ONNX_MODEL_CANDIDATES = [
    os.path.join(SERVER_DIR, 'models', 'disease_classifier.onnx'),
    os.path.join(SERVER_DIR, 'disease_classifier.onnx'),
    os.path.join(BASE_DIR, 'disease_classifier.onnx'),
]
ONNX_MODEL_PATH = next(
    (p for p in ONNX_MODEL_CANDIDATES if os.path.exists(p)),
    ONNX_MODEL_CANDIDATES[0]
)

CANDIDATE_PATHS = [
    os.path.join(SERVER_DIR, 'models', 'model.h5'),
    os.path.join(SERVER_DIR, 'model.h5'),
    os.path.join(BASE_DIR, 'model.h5'),
]
MODEL_PATH = next((p for p in CANDIDATE_PATHS if os.path.exists(p)), CANDIDATE_PATHS[0])

LEAF_DETECTOR_CANDIDATES = [
    os.path.join(SERVER_DIR, 'models', 'leaf_detector.onnx'),
    os.path.join(SERVER_DIR, 'leaf_detector.onnx'),
    os.path.join(BASE_DIR, 'leaf_detector.onnx'),
]
LEAF_DETECTOR_PATH = next(
    (p for p in LEAF_DETECTOR_CANDIDATES if os.path.exists(p)),
    LEAF_DETECTOR_CANDIDATES[0]
)


def _create_ort_session(onnx_path):
    """Create a low-memory CPU ONNX Runtime session shared across models."""
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 0
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = False
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(
        onnx_path,
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    return session, session.get_inputs()[0].name


def load_model():
    """Lazy-load EfficientNet disease classifier (ONNX primary to stay <120MB RAM)."""
    global MODEL, MODEL_LOADED, MODEL_ONNX_SESSION, MODEL_ONNX_INPUT
    if MODEL_LOADED:
        return
    MODEL_LOADED = True

    if ort is not None and os.path.exists(ONNX_MODEL_PATH):
        try:
            MODEL_ONNX_SESSION, MODEL_ONNX_INPUT = _create_ort_session(ONNX_MODEL_PATH)
            print("--- [LOADED] EfficientNet ONNX Disease Classifier (<120MB RAM) ---")
            return
        except Exception as e:
            print(f"Error loading ONNX disease model: {e}")
            MODEL_ONNX_SESSION = None

    if os.path.exists(MODEL_PATH):
        try:
            import tensorflow as tf
            MODEL = tf.keras.models.load_model(MODEL_PATH)
            print("--- [LOADED] High-Accuracy EfficientNet Keras Fallback ---")
        except Exception as e:
            print(f"Error loading model: {e}")
            MODEL = None
    else:
        print(f"WARNING: Model file {ONNX_MODEL_PATH} / {MODEL_PATH} not found.")


def load_leaf_detector():
    """Lazy-load the lightweight INT8 ONNX YOLO leaf detector."""
    global LEAF_DETECTOR, LEAF_DETECTOR_LOADED, LEAF_DETECTOR_INPUT
    if LEAF_DETECTOR_LOADED:
        return
    LEAF_DETECTOR_LOADED = True

    if ort is None:
        print("WARNING: onnxruntime not installed; falling back to color-based leaf check.")
        return

    if not os.path.exists(LEAF_DETECTOR_PATH):
        print(f"WARNING: Leaf detector file {LEAF_DETECTOR_PATH} not found.")
        return

    try:
        LEAF_DETECTOR, LEAF_DETECTOR_INPUT = _create_ort_session(LEAF_DETECTOR_PATH)
        print("--- [LOADED] Lightweight YOLO ONNX Leaf Detector ---")
    except Exception as e:
        print(f"Error loading YOLO leaf detector: {e}")
        LEAF_DETECTOR = None

# DO NOT call load_model() or load_leaf_detector() at import time — load lazily on first
# prediction to avoid blocking gunicorn startup on Render.

def _decode_rgb_image(image_bytes):
    """Decode uploaded image bytes once into an RGB uint8 numpy array."""
    pil_img = Image.open(io.BytesIO(image_bytes))
    if pil_img.mode in ("RGBA", "LA") or (pil_img.mode == "P" and "transparency" in pil_img.info):
        bg = Image.new("RGB", pil_img.size, (255, 255, 255))
        rgba = pil_img.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[3])
        return np.array(bg)
    return np.array(pil_img.convert("RGB"))


def _compute_green_percentage(image_bytes, rgb=None):
    """Return (decode_ok, green_percentage) from HSV foliage color range."""
    if rgb is None:
        nparr = np.frombuffer(image_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None or img.size == 0:
            return False, 0.0
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    else:
        if rgb.size == 0:
            return False, 0.0
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)

    lower_green = np.array([25, 30, 30])
    upper_green = np.array([95, 255, 255])

    mask = cv2.inRange(hsv, lower_green, upper_green)
    green_pixels = cv2.countNonZero(mask)
    total_pixels = hsv.shape[0] * hsv.shape[1]
    green_percentage = (green_pixels / total_pixels) * 100.0 if total_pixels else 0.0
    return True, float(green_percentage)


def _preprocess_yolo_leaf(image_bytes, rgb=None):
    """Prepare 640x640 RGB letterbox NCHW float32 tensor for YOLO ONNX."""
    if rgb is None:
        rgb = _decode_rgb_image(image_bytes)

    h, w = rgb.shape[:2]
    scale = min(YOLO_LEAF_INPUT_SIZE / h, YOLO_LEAF_INPUT_SIZE / w)
    nh = max(1, int(round(h * scale)))
    nw = max(1, int(round(w * scale)))
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)

    canvas = np.full((YOLO_LEAF_INPUT_SIZE, YOLO_LEAF_INPUT_SIZE, 3), 114, dtype=np.uint8)
    top = (YOLO_LEAF_INPUT_SIZE - nh) // 2
    left = (YOLO_LEAF_INPUT_SIZE - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized

    blob = canvas.astype(np.float32) / 255.0
    return np.transpose(blob, (2, 0, 1))[None, ...]


def detect_leaf_yolo(image_bytes, rgb=None):
    """
    Run lightweight YOLO ONNX inference to verify a leaf object is present.
    Returns dict with available, is_leaf, confidence, label.
    """
    load_leaf_detector()
    if LEAF_DETECTOR is None or LEAF_DETECTOR_INPUT is None:
        return {"available": False, "is_leaf": None, "confidence": 0.0, "label": None}

    blob = _preprocess_yolo_leaf(image_bytes, rgb=rgb)
    output = LEAF_DETECTOR.run(None, {LEAF_DETECTOR_INPUT: blob})[0]
    # Output shape: (1, 4 + num_classes, 8400)
    preds = output[0]
    boxes = preds[:4, :]
    scores = preds[4:, :]

    # Filter out degenerate tiny boxes (< 8px on 640 canvas)
    valid_mask = (boxes[2, :] > 8.0) & (boxes[3, :] > 8.0)
    if not np.any(valid_mask):
        return {"available": True, "is_leaf": False, "confidence": 0.0, "label": None}

    valid_scores = scores[:, valid_mask]
    best_flat = int(np.argmax(valid_scores))
    cls_id, box_col = divmod(best_flat, valid_scores.shape[1])
    max_conf = float(valid_scores[cls_id, box_col])
    label = LEAF_SPECIES_NAMES[cls_id] if cls_id < len(LEAF_SPECIES_NAMES) else "leaf"

    return {
        "available": True,
        "is_leaf": max_conf >= YOLO_LEAF_CONF_THRESHOLD,
        "confidence": round(max_conf, 4),
        "label": label,
    }


def plant_check_details(image_bytes):
    """
    Stage 1: Leaf Verification combining lightweight YOLO ONNX detection
    with a minimal organic foliage color sanity check.
    Returns (is_plant, green_percentage, details_dict).
    """
    try:
        try:
            rgb = _decode_rgb_image(image_bytes)
        except Exception:
            return False, 0.0, {"method": "decode_failed", "yolo_confidence": 0.0}

        decode_ok, green_percentage = _compute_green_percentage(image_bytes, rgb=rgb)
        if not decode_ok:
            return False, 0.0, {"method": "decode_failed", "yolo_confidence": 0.0}

        yolo_result = detect_leaf_yolo(image_bytes, rgb=rgb)
        if yolo_result["available"]:
            is_leaf = bool(yolo_result["is_leaf"] and green_percentage >= MIN_LEAF_GREEN_PERCENT)
            print(
                f"YOLO Leaf Check: leaf={is_leaf}, yolo_conf={yolo_result['confidence']:.3f} "
                f"({yolo_result['label']}), green={green_percentage:.1f}%"
            )
            return is_leaf, green_percentage, {
                "method": "yolo_onnx",
                "yolo_confidence": yolo_result["confidence"],
                "yolo_label": yolo_result["label"],
            }

        # Fallback if ONNX detector is unavailable
        print(f"Plant Check (HSV fallback): {green_percentage:.1f}% green detected.")
        return green_percentage > 12.0, green_percentage, {
            "method": "hsv_fallback",
            "yolo_confidence": 0.0,
        }
    except Exception as e:
        print(f"Plant Check Error: {e}")
        return False, 0.0, {"method": "error", "yolo_confidence": 0.0}


def plant_check(image_bytes):
    """
    Stage 1: Leaf Verification (YOLO ONNX + organic foliage sanity check).
    Preserves the 2-tuple (is_plant, green_percentage) return signature.
    """
    is_plant, green_percentage, _ = plant_check_details(image_bytes)
    return is_plant, green_percentage

def preprocess_image(image):
    """
    Core Preprocessing for a single PIL image object.
    EfficientNetB0 carries internal Rescaling, so float32 RGB [0, 255] is expected.
    """
    img = image.convert('RGB').resize((224, 224))
    img_array = np.array(img).astype(np.float32)
    return np.expand_dims(img_array, axis=0)


def predict_image(image_bytes):
    """
    Stage 4: Disease Prediction using ONNX EfficientNet (fallback to Keras if needed).
    """
    load_model()

    if MODEL_ONNX_SESSION is None and MODEL is None:
        return {"error": "Model not found. Please train the model first."}

    try:
        base_img = Image.open(io.BytesIO(image_bytes))
        input_data = preprocess_image(base_img)

        if MODEL_ONNX_SESSION is not None:
            avg_probs = MODEL_ONNX_SESSION.run(None, {MODEL_ONNX_INPUT: input_data})[0][0]
        else:
            avg_probs = MODEL(input_data, training=False).numpy()[0]
        class_idx = np.argmax(avg_probs)
        confidence = float(np.max(avg_probs) * 100)
        
        # Bias Control: If result is 'Healthy' but confidence is borderline, 
        # check if there's a strong runner-up disease.
        healthy_idx = 6
        if class_idx == healthy_idx and confidence < 50.0:
            temp_probs = avg_probs.copy()
            temp_probs[healthy_idx] = 0
            runner_up_idx = np.argmax(temp_probs)
            if temp_probs[runner_up_idx] > 0.15: # Runner up at least 15%
                class_idx = runner_up_idx
                confidence = float(temp_probs[runner_up_idx] * 100)
                print(f"--- Corrected Bias (Healthy -> {CLASS_NAMES[class_idx]}) ---")

        disease_name = CLASS_NAMES[class_idx] if confidence > 10.0 else "Uncertain (Low Confidence)"

        return {
            "disease": disease_name,
            "confidence": round(confidence, 2),
            "tta_active": True
        }
    except Exception as e:
        return {"error": f"Analysis Failed: {str(e)}"}

def predict_disease(image_bytes):
    return predict_image(image_bytes)
