
import os
import re

import cv2
import numpy as np
import pytesseract

from django.conf import settings


# ==========================================================
# TESSERACT CONFIGURATION
# ==========================================================

TESSERACT_PATH = getattr(
    settings,
    "TESSERACT_CMD",
    os.getenv(
        "TESSERACT_CMD",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )
)

if TESSERACT_PATH and os.path.exists(TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH


# ==========================================================
# IMAGE LOADING
# ==========================================================

def load_invoice_image(image_path):

    if not os.path.exists(image_path):
        raise FileNotFoundError(
            f"Invoice image not found: {image_path}"
        )

    image_data = np.fromfile(
        image_path,
        dtype=np.uint8
    )

    image = cv2.imdecode(
        image_data,
        cv2.IMREAD_COLOR
    )

    if image is None:
        raise ValueError(
            "Unable to read invoice image."
        )

    return image


# ==========================================================
# IMAGE RESIZING
# ==========================================================

def resize_invoice(image):

    height, width = image.shape[:2]
    largest = max(height, width)

    if largest < 2200:

        image = cv2.resize(
            image,
            None,
            fx=2,
            fy=2,
            interpolation=cv2.INTER_CUBIC
        )

    elif largest > 4500:

        scale = 4500 / largest

        image = cv2.resize(
            image,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_AREA
        )

    return image


# ==========================================================
# DESKEW
# ==========================================================

def deskew_image(gray):

    try:

        binary = cv2.threshold(
            gray,
            0,
            255,
            cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
        )[1]

        coordinates = np.column_stack(
            np.where(binary > 0)
        )

        if len(coordinates) < 100:
            return gray

        if len(coordinates) > 30000:

            step = max(
                1,
                len(coordinates) // 30000
            )

            coordinates = coordinates[::step]

        angle = cv2.minAreaRect(
            coordinates.astype(np.float32)
        )[-1]

        if angle < -45:
            angle = -(90 + angle)
        else:
            angle = -angle

        if abs(angle) < 0.5 or abs(angle) > 7:
            return gray

        height, width = gray.shape

        center = (
            width // 2,
            height // 2
        )

        matrix = cv2.getRotationMatrix2D(
            center,
            angle,
            1.0
        )

        return cv2.warpAffine(
            gray,
            matrix,
            (width, height),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE
        )

    except Exception as exc:

        print(
            "DESKEW ERROR:",
            repr(exc)
        )

        return gray


# ==========================================================
# IMAGE PREPROCESSING
# ==========================================================

def preprocess_invoice(image):

    image = resize_invoice(image)

    gray = cv2.cvtColor(
        image,
        cv2.COLOR_BGR2GRAY
    )

    gray = deskew_image(gray)

    clahe = cv2.createCLAHE(
        clipLimit=2.5,
        tileGridSize=(8, 8)
    )

    enhanced = clahe.apply(gray)

    denoised = cv2.fastNlMeansDenoising(
        enhanced,
        None,
        10,
        7,
        21
    )

    gaussian = cv2.GaussianBlur(
        denoised,
        (0, 0),
        2
    )

    sharpened = cv2.addWeighted(
        denoised,
        1.5,
        gaussian,
        -0.5,
        0
    )

    otsu = cv2.threshold(
        sharpened,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )[1]

    adaptive = cv2.adaptiveThreshold(
        sharpened,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11
    )

    smooth = cv2.GaussianBlur(
        enhanced,
        (3, 3),
        0
    )

    smooth_otsu = cv2.threshold(
        smooth,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )[1]

    return {
        "grayscale": gray,
        "enhanced": enhanced,
        "sharpened": sharpened,
        "otsu": otsu,
        "adaptive": adaptive,
        "smooth_otsu": smooth_otsu,
    }


# ==========================================================
# OCR EXTRACTION WITH COORDINATES
# ==========================================================

def extract_text_with_coordinates(image, psm=6):

    config = (
        f"--oem 3 --psm {psm} -l eng"
    )

    data = pytesseract.image_to_data(
        image,
        config=config,
        output_type=pytesseract.Output.DICT
    )

    lines = {}
    words = []
    confidences = []

    for index, raw_word in enumerate(data["text"]):

        word = str(raw_word).strip()

        if not word:
            continue

        try:
            confidence = float(
                data["conf"][index]
            )

        except (ValueError, TypeError):
            continue

        if confidence < 0:
            continue

        x = int(data["left"][index])
        y = int(data["top"][index])

        width = int(data["width"][index])
        height = int(data["height"][index])

        block = int(data["block_num"][index])
        paragraph = int(data["par_num"][index])
        line = int(data["line_num"][index])

        line_key = (
            block,
            paragraph,
            line
        )

        lines.setdefault(
            line_key,
            []
        ).append(word)

        words.append({
            "text": word,
            "confidence": round(confidence, 2),
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "right": x + width,
            "bottom": y + height,
            "block": block,
            "paragraph": paragraph,
            "line": line,
        })

        confidences.append(confidence)

    text = "\n".join(
        " ".join(line_words)
        for line_words in lines.values()
    ).strip()

    average_confidence = (
        sum(confidences) / len(confidences)
        if confidences else 0
    )

    return {
        "text": text,
        "confidence": round(
            average_confidence,
            2
        ),
        "word_count": len(words),
        "words": words,
    }


# ==========================================================
# OCR TEXT STRUCTURE ANALYSIS
# ==========================================================

def analyze_invoice_structure(text):

    normalized = re.sub(
        r"\s+",
        " ",
        str(text).upper()
    )

    features = {
        "invoice_number": bool(
            re.search(
                r"\b(?:INV|INVOICE)\s*(?:NO|NUMBER)?\.?\s*[:#-]?\s*[A-Z0-9/-]{3,}",
                normalized
            )
        ),

        "invoice_date": bool(
            re.search(
                r"\b(?:INV\.?\s*DT|INVOICE\s*DATE|DATE)\b",
                normalized
            )
        ),

        "gst": bool(
            re.search(
                r"\bGST(?:IN)?\b",
                normalized
            )
        ),

        "amount": bool(
            re.search(
                r"\b(?:TOTAL|GRAND\s*TOTAL|AMOUNT\s*PAYABLE|NET\s*AMOUNT)\b",
                normalized
            )
        ),

        "product_table": bool(
            re.search(
                r"\b(?:DESCRIPTION|PRODUCT|ITEM|PARTICULARS)\b",
                normalized
            )
        ),

        "quantity": bool(
            re.search(
                r"\b(?:QTY|QUANTITY)\b",
                normalized
            )
        ),

        "rate": bool(
            re.search(
                r"\b(?:RATE|UNIT\s*PRICE)\b",
                normalized
            )
        ),

        "hsn": bool(
            re.search(
                r"\bHSN\b",
                normalized
            )
        ),

        "tax": bool(
            re.search(
                r"\b(?:CGST|SGST|IGST|GST\s*%)\b",
                normalized
            )
        ),
    }

    return features


# ==========================================================
# OCR RESULT SCORING
# ==========================================================

def calculate_result_score(result):

    confidence = result.get(
        "confidence",
        0
    )

    word_count = result.get(
        "word_count",
        0
    )

    text = result.get(
        "text",
        ""
    )

    text_length = len(text)

    score = confidence

    # Word coverage
    score += min(
        word_count,
        150
    ) * 0.05

    # Text coverage
    score += min(
        text_length,
        1500
    ) * 0.002

    if word_count < 10:
        score -= 15

    # Invoice structure
    features = analyze_invoice_structure(
        text
    )

    result["structure"] = features

    weights = {
        "invoice_number": 3,
        "invoice_date": 2,
        "gst": 2,
        "amount": 4,
        "product_table": 5,
        "quantity": 2,
        "rate": 2,
        "hsn": 2,
        "tax": 2,
    }

    for feature, weight in weights.items():

        if features.get(feature):
            score += weight

    # Penalize very short output
    if text_length < 50:
        score -= 10

    # Reward readable multi-line output
    line_count = len(
        [
            line
            for line in text.splitlines()
            if line.strip()
        ]
    )

    score += min(
        line_count,
        40
    ) * 0.10

    return round(score, 2)


# ==========================================================
# MAIN OCR ENGINE
# ==========================================================

def run_ocr_detailed(image_path):

    original = load_invoice_image(
        image_path
    )

    processed_images = preprocess_invoice(
        original
    )

    psm_modes = [
        6,
        4,
        11,
        12
    ]

    best_result = None
    best_score = float("-inf")

    for image_name, processed_image in processed_images.items():

        for psm in psm_modes:

            try:

                result = extract_text_with_coordinates(
                    processed_image,
                    psm=psm
                )

                if not result["text"]:
                    continue

                score = calculate_result_score(
                    result
                )

                print(
                    f"OCR TEST | "
                    f"Image: {image_name} | "
                    f"PSM: {psm} | "
                    f"Confidence: {result['confidence']} | "
                    f"Words: {result['word_count']} | "
                    f"Score: {score} | "
                    f"Structure: {result['structure']}"
                )

                if score > best_score:

                    best_score = score
                    best_result = result

                    best_result["image_variant"] = (
                        image_name
                    )

                    best_result["psm"] = psm

            except Exception as exc:

                print(
                    f"OCR attempt failed: "
                    f"{image_name}, "
                    f"PSM {psm}: {repr(exc)}"
                )

    if not best_result or not best_result["text"]:

        raise ValueError(
            "OCR could not extract readable text."
        )

    print(
        "BEST OCR RESULT:",
        best_result["confidence"],
        "Confidence |",
        best_result["word_count"],
        "Words | Score:",
        best_score
    )

    print(
        "BEST OCR VARIANT:",
        best_result.get("image_variant"),
        "| PSM:",
        best_result.get("psm")
    )

    return best_result


# ==========================================================
# BACKWARD COMPATIBILITY
# ==========================================================

def run_ocr(image_path):

    result = run_ocr_detailed(
        image_path
    )

    return (
        result["text"],
        result["confidence"]
    )
