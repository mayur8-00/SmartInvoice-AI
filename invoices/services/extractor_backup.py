
import os
import re
import json
import time
from pathlib import Path
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from statistics import median

from django.conf import settings
from google import genai
from google.genai import types


CENT = Decimal("0.01")
QUANTITY_STEP = Decimal("0.001")


# ==========================================================
# DEFAULT RESULT
# ==========================================================

def empty_result(text=""):
    return {
        "supplier_name": "",
        "supplier_gstin": "",
        "buyer_name": "",
        "invoice_number": "",
        "invoice_date": None,
        "due_date": None,
        "currency": "INR",
        "subtotal": None,
        "scheme_amount": None,
        "discount_amount": None,
        "cgst_amount": None,
        "sgst_amount": None,
        "igst_amount": None,
        "total_amount": None,
        "round_off": None,
        "amount_payable": None,
        "items": [],
        "raw_text": text,
        "extraction_method": "regex_fallback",
        "ai_error": None,
        "extraction_warnings": [],
        "expected_item_count": None,
    }


# ==========================================================
# BASIC HELPERS
# ==========================================================

def clean(value):
    if value is None:
        return ""
    return str(value).strip()


def normalize_text(text):
    text = clean(text)
    text = text.replace("\x0c", "\n")
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_money(value):
    if value is None:
        return None

    value = str(value).strip()

    if not value:
        return None

    value = (
        value.replace(",", "")
        .replace("₹", "")
        .replace("INR", "")
        .replace("Rs.", "")
        .replace("Rs", "")
        .replace(" ", "")
    )

    value = re.sub(r"[^\d.\-+]", "", value)

    if value in ("", ".", "-", "+", "-.", "+."):
        return None

    # Handle OCR values such as -.08
    if value.startswith("-."):
        value = value.replace("-.", "-0.", 1)
    elif value.startswith("+."):
        value = value.replace("+.", "+0.", 1)
    elif value.startswith("."):
        value = "0" + value

    try:
        number = Decimal(value)

        if not number.is_finite():
            return None

        return str(
            number.quantize(CENT, rounding=ROUND_HALF_UP)
        )

    except (InvalidOperation, ValueError, TypeError):
        return None


def parse_quantity(value):
    if value is None:
        return None

    try:
        number = Decimal(
            str(value).replace(",", "").strip()
        )

        if not number.is_finite() or number <= 0:
            return None

        return str(
            number.quantize(
                QUANTITY_STEP,
                rounding=ROUND_HALF_UP
            )
        ).rstrip("0").rstrip(".")

    except (InvalidOperation, ValueError, TypeError):
        return None


def parse_date(value):
    if not value:
        return None

    if isinstance(value, datetime):
        return value.date().isoformat()

    value = str(value).strip()

    formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d.%m.%Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue

    return None


def clean_invoice_number(value):
    value = clean(value)
    value = re.sub(r"[*#]+$", "", value)
    return value.strip(" :-|")[:100]


def money_pattern():
    return r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)"


def normalize_token(value):
    return re.sub(r"[^A-Z0-9]", "", clean(value).upper())


def unique_append(target, value):
    if value and value not in target:
        target.append(value)


# ==========================================================
# GSTIN
# ==========================================================

GSTIN_PATTERN = re.compile(
    r"(?<![A-Z0-9])"
    r"[0-9]{2}[A-Z]{5}[0-9]{4}"
    r"[A-Z][1-9A-Z]Z[A-Z0-9]"
    r"(?![A-Z0-9])"
)


def extract_gstin(text):
    if not text:
        return "", False

    for line in str(text).upper().splitlines():
        match = GSTIN_PATTERN.search(line)

        if match:
            return match.group(0), False

    return "", False


# ==========================================================
# OCR WORD HELPERS
# ==========================================================

def word_value(word, *keys, default=0):
    for key in keys:
        if key in word and word[key] not in (None, ""):
            return word[key]
    return default


def prepare_ocr_words(ocr_words):
    prepared = []

    if not isinstance(ocr_words, list):
        return prepared

    for word in ocr_words:
        if not isinstance(word, dict):
            continue

        token = clean(word.get("text"))

        if not token:
            continue

        try:
            x = int(word_value(word, "x", "left", "x1"))
            y = int(word_value(word, "y", "top", "y1"))
            width = int(word_value(word, "width", "w"))
            height = int(word_value(word, "height", "h"))
        except (TypeError, ValueError):
            continue

        if width <= 0 or height <= 0:
            continue

        try:
            confidence = float(
                word_value(word, "confidence", "conf", default=0)
            )
        except (TypeError, ValueError):
            confidence = 0

        prepared.append({
            "text": token,
            "token": normalize_token(token),
            "x": x,
            "y": y,
            "right": x + width,
            "bottom": y + height,
            "width": width,
            "height": height,
            "cx": x + width / 2,
            "cy": y + height / 2,
            "confidence": confidence,
        })

    return prepared


def build_ocr_lines(ocr_words):
    from collections import defaultdict

    grouped = defaultdict(list)

    if not isinstance(ocr_words, list):
        return []

    for word in ocr_words:
        if not isinstance(word, dict):
            continue

        token = clean(word.get("text"))

        if not token:
            continue

        try:
            x = int(word_value(word, "x", "left", "x1"))
            y = int(word_value(word, "y", "top", "y1"))
            width = int(word_value(word, "width", "w"))
            height = int(word_value(word, "height", "h"))
        except (TypeError, ValueError):
            continue

        key = (
            word_value(word, "block", "block_num"),
            word_value(word, "paragraph", "par_num"),
            word_value(word, "line", "line_num"),
        )

        grouped[key].append({
            "text": token,
            "x": x,
            "y": y,
            "right": x + width,
            "width": width,
            "height": height,
        })

    lines = []

    for words in grouped.values():
        words.sort(key=lambda item: item["x"])

        lines.append({
            "y": min(word["y"] for word in words),
            "bottom": max(
                word["y"] + word["height"] for word in words
            ),
            "text": " ".join(word["text"] for word in words),
            "words": words,
        })

    return sorted(lines, key=lambda item: item["y"])


def get_coordinate_text(ocr_words):
    return "\n".join(
        line["text"] for line in build_ocr_lines(ocr_words)
    )


# ==========================================================
# SUPPLIER AND BUYER
# ==========================================================

def extract_supplier_name(text):
    lines = [
        line.strip(" :-|")
        for line in normalize_text(text).splitlines()
        if line.strip()
    ]

    # Common distributor/company name patterns.
    business_terms = [
        "PHARMA",
        "DISTRIBUTORS",
        "DISTRIBUTOR",
        "MEDICAL AGENCIES",
        "TRADERS",
        "ENTERPRISES",
        "PRIVATE LIMITED",
        "PVT LTD",
        "PVT. LTD",
        "LIMITED",
        "LTD",
    ]

    ignored_terms = [
        "TAX INVOICE",
        "INVOICE NO",
        "GSTIN",
        "GST:",
        "PHONE",
        "EMAIL",
        "OFFICE NO",
        "ADDRESS",
        "PAN:",
        "DL:",
        "FSSAI",
    ]

    for line in lines[:20]:
        upper = line.upper()

        if any(term in upper for term in ignored_terms):
            continue

        if any(term in upper for term in business_terms):
            line = re.sub(r"\s+", " ", line).strip()

            if len(line) >= 4:
                return line[:255].title()

    # In many invoices, seller name is the first meaningful line.
    for line in lines[:5]:
        upper = line.upper()

        if (
            len(line) >= 4
            and not re.search(r"\d{4,}", line)
            and not any(term in upper for term in [
                "TAX INVOICE",
                "OFFICE NO",
                "GST",
                "PHONE",
                "EMAIL",
            ])
        ):
            return line[:255].title()

    return ""


def extract_buyer_name(text):
    lines = [
        line.strip()
        for line in normalize_text(text).splitlines()
        if line.strip()
    ]

    buyer_terms = [
        "SUYOG MEDICAL",
        "MEDICAL STORES",
        "MEDICAL STORE",
    ]

    for line in lines[:30]:
        upper = line.upper()

        if any(term in upper for term in buyer_terms):
            line = re.split(
                r"\b(?:SHOP NO|NEAR|PH\s*:|GST\s*:|DL\s*:)\b",
                line,
                maxsplit=1,
                flags=re.I
            )[0]

            line = re.sub(r"\s+", " ", line).strip()
            line = re.sub(r"[0O]+$", "", line) if line.upper().endswith("STOREO") else line

            if len(line) >= 4:
                return line[:255].title()

    return ""


# ==========================================================
# HEADER EXTRACTION
# ==========================================================

def find_date_after_label(text, label_pattern):
    """
    Supports both:
        Inv Dt: 16/07/2026
    and:
        Inv Dt
        16/07/2026
    """

    date_pattern = r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})"

    match = re.search(
        label_pattern + r"\s*[:.]?\s*" + date_pattern,
        text,
        flags=re.I
    )

    if match:
        return parse_date(match.group(1))

    # Look on the next few lines if date is on a separate OCR line.
    match = re.search(
        label_pattern + r"\s*[:.]?\s*(?:\n|\s){1,30}" + date_pattern,
        text,
        flags=re.I
    )

    if match:
        return parse_date(match.group(1))

    return None


def extract_header_fields(text, result):
    text = normalize_text(text)

    supplier = extract_supplier_name(text)
    buyer = extract_buyer_name(text)

    if supplier:
        result["supplier_name"] = supplier

    if buyer:
        result["buyer_name"] = buyer

    gstin, _ = extract_gstin(text)

    if gstin:
        result["supplier_gstin"] = gstin

    upper = text.upper()

    invoice_patterns = [
        r"\bINVOICE\s*NO\.?\s*[:#]?\s*([A-Z0-9/$-]{2,30})",
        r"\bINV\s*NO\.?\s*[:#]?\s*([A-Z0-9/$-]{2,30})",
        r"\bBILL\s*NO\.?\s*[:#]?\s*([A-Z0-9/$-]{2,30})",
    ]

    for pattern in invoice_patterns:
        match = re.search(pattern, upper)

        if match:
            result["invoice_number"] = clean_invoice_number(
                match.group(1)
            )
            break

    result["invoice_date"] = find_date_after_label(
        upper,
        r"\b(?:INV(?:OICE)?\s*DATE|INV\s*DT|BILL\s*DATE|INVOICE\s*DT)\b"
    )

    result["due_date"] = find_date_after_label(
        upper,
        r"\b(?:DUE\s*DATE|DUE\s*DT)\b"
    )

    return result


# ==========================================================
# FINANCIAL EXTRACTION
# ==========================================================

def extract_label_amount(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)

        if match:
            return parse_money(match.group(1))

    return None


def extract_footer_aligned_amounts(text, result):
    """
    Handles pharmacy invoices where labels are printed on one
    line and their numeric values are printed on the next line.

    Example:
      AMOUNT SCH AMT DISC AMT TAXABLE GCESS CGST CGST AMT
      275.55 0.00 19.29 256.26 0.00 2.5% 6.41 ...
    """

    lines = [
        re.sub(r"\s+", " ", line.strip().upper())
        for line in normalize_text(text).splitlines()
        if line.strip()
    ]

    number_re = re.compile(
        r"(?<![A-Z])[-+]?\d+(?:,\d{3})*(?:\.\d{1,2})?%?"
    )

    for index, line in enumerate(lines):
        compact = normalize_token(line)

        if not (
            "SCHAMT" in compact
            and "DISCAMT" in compact
            and "TAXABLE" in compact
        ):
            continue

        if index + 1 >= len(lines):
            continue

        values_line = lines[index + 1]
        tokens = number_re.findall(values_line)

        if len(tokens) < 9:
            continue

        values = [
            parse_money(token.replace("%", ""))
            for token in tokens
        ]

        # The visible invoice footer layout:
        # AMOUNT, SCH AMT, DISC AMT, TAXABLE, GCESS,
        # CGST %, CGST AMT, SGST %, SGST AMT, TOTAL AMT
        if values[0] is not None:
            result["subtotal"] = values[0]

        if values[1] is not None:
            result["scheme_amount"] = values[1]

        if values[2] is not None:
            result["discount_amount"] = values[2]

        if len(values) > 6 and values[6] is not None:
            result["cgst_amount"] = values[6]

        if len(values) > 8 and values[8] is not None:
            result["sgst_amount"] = values[8]

        if len(values) > 9 and values[9] is not None:
            result["total_amount"] = values[9]

        # If a tax amount is missing, don't guess it.
        return result

    return result


def extract_financial_fields(text, result):
    upper = re.sub(r"[ \t]+", " ", normalize_text(text).upper())
    number = money_pattern()

    patterns = {
        "subtotal": [
            rf"\b(?:SUB\s*TOTAL|SUBTOTAL|ITEM\s*AMOUNT|GROSS\s*AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "scheme_amount": [
            rf"\b(?:SCH(?:EME)?\.?\s*AMT|SCHEME\s*AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "discount_amount": [
            rf"\b(?:DISC(?:OUNT)?\.?\s*AMT|DISCOUNT\s*AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "cgst_amount": [
            rf"\bCGST\s*(?:AMT|AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "sgst_amount": [
            rf"\bSGST\s*(?:AMT|AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "igst_amount": [
            rf"\bIGST\s*(?:AMT|AMOUNT)\s*[:=]?\s*₹?\s*{number}",
        ],
        "total_amount": [
            rf"\bTOTAL\s*(?:AMT|AMOUNT)\s*[:=]?\s*₹?\s*{number}",
            rf"\bINVOICE\s*TOTAL\s*[:=]?\s*₹?\s*{number}",
        ],
        "round_off": [
            rf"\bROUND\s*OFF\s*[:=]?\s*₹?\s*([-+]?\s*\d+(?:\.\d{1,2})?)",
            rf"\bROUNDOFF\s*[:=]?\s*₹?\s*([-+]?\s*\d+(?:\.\d{1,2})?)",
        ],
        "amount_payable": [
            rf"\bAMOUNT\s*PAYABLE\s*[:=]?\s*₹?\s*{number}",
            rf"\bNET\s*PAYABLE\s*[:=]?\s*₹?\s*{number}",
            rf"\bTO\s*PAY\s*[:=]?\s*₹?\s*{number}",
            rf"\bGRAND\s*TOTAL\s*[:=]?\s*₹?\s*{number}",
        ],
    }

    for field, field_patterns in patterns.items():
        value = extract_label_amount(upper, field_patterns)

        if value is not None:
            result[field] = value

    # Use the aligned footer parser for separated label/value rows.
    result = extract_footer_aligned_amounts(upper, result)

    return result


# ==========================================================
# PRODUCT TABLE - ROW GROUPING
# ==========================================================

def group_words_into_rows(words):
    """
    Group words by vertical position.

    The previous tolerance was too wide and could combine
    adjacent product rows. This uses a narrower tolerance.
    """

    if not words:
        return []

    heights = [
        word["height"] for word in words
        if word["height"] > 0
    ]

    typical_height = median(heights) if heights else 15

    tolerance = max(6, typical_height * 0.72)

    sorted_words = sorted(words, key=lambda item: item["cy"])
    rows = []

    for word in sorted_words:
        best_row = None
        best_distance = None

        for row in rows[-3:]:
            row_center = sum(
                w["cy"] for w in row
            ) / len(row)

            distance = abs(word["cy"] - row_center)

            if distance <= tolerance:
                if best_distance is None or distance < best_distance:
                    best_row = row
                    best_distance = distance

        if best_row is None:
            rows.append([word])
        else:
            best_row.append(word)

    final_rows = []

    for row_words in rows:
        row_words.sort(key=lambda item: item["x"])

        final_rows.append({
            "y": min(word["y"] for word in row_words),
            "bottom": max(word["bottom"] for word in row_words),
            "cy": sum(
                word["cy"] for word in row_words
            ) / len(row_words),
            "text": " ".join(
                word["text"] for word in row_words
            ),
            "words": row_words,
        })

    return sorted(final_rows, key=lambda item: item["cy"])


# ==========================================================
# PRODUCT TABLE - HEADER DETECTION
# ==========================================================

HEADER_ALIASES = {
    "hsn": {"HSN", "HSNSAC", "SAC"},
    "loc": {"LOC", "LOCATION"},
    "mfg": {"MFG", "MANUFACTURER"},
    "pack": {"PACK", "PACKING"},
    "description": {
        "DESCRIPTION",
        "PRODUCT",
        "ITEM",
        "PARTICULARS",
    },
    "qty": {"QTY", "QUANTITY"},
    "free": {"FREE", "FR"},
    "batch": {"BATCH", "BATCHNO"},
    "exp": {"EXP", "EXPIRY", "EXPIRE"},
    "discount": {"DIS", "DISC", "DISCOUNT", "DISPERCENT"},
    "gst": {"GST", "GSTPERCENT", "TAX"},
    "mrp": {"MRP"},
    "rate": {"RATE"},
    "amount": {"AMOUNT", "AMT", "VALUE"},
}


def detect_header_row(rows):
    best = None

    for row in rows:
        found = {}

        for word in row["words"]:
            token = word["token"]

            for column, aliases in HEADER_ALIASES.items():
                if token in aliases:
                    found.setdefault(column, []).append(word)

        required = {"description", "qty", "amount"}

        if not required.issubset(found):
            continue

        score = len(found)

        if score < 5:
            continue

        candidate = {
            "row": row,
            "found": found,
            "score": score,
        }

        if best is None or score > best["score"]:
            best = candidate

    return best


def get_header_columns(header):
    columns = {}

    for name, words in header["found"].items():
        if name == "description":
            description_words = [
                word for word in words
                if word["token"] == "DESCRIPTION"
            ]
            selected = description_words or words
        else:
            selected = words

        columns[name] = sum(
            word["cx"] for word in selected
        ) / len(selected)

    return columns


def make_column_boundaries(columns):
    ordered = sorted(
        (x, name) for name, x in columns.items()
    )

    boundaries = {}

    for index, (x, name) in enumerate(ordered):
        left = (
            (ordered[index - 1][0] + x) / 2
            if index > 0 else float("-inf")
        )

        right = (
            (x + ordered[index + 1][0]) / 2
            if index < len(ordered) - 1
            else float("inf")
        )

        boundaries[name] = (left, right)

    return boundaries


def find_column_for_x(x, boundaries):
    for name, (left, right) in boundaries.items():
        if left <= x < right:
            return name

    return None


# ==========================================================
# PRODUCT TABLE - VALUE HELPERS
# ==========================================================

def token_is_number(token):
    token = clean(token).replace(",", "")

    return bool(
        re.fullmatch(
            r"[+-]?\d+(?:\.\d+)?",
            token
        )
    )


def is_hsn(token):
    return bool(
        re.fullmatch(r"\d{4,8}", clean(token))
    )


def extract_expected_product_count(text):
    match = re.search(
        r"\bTOTAL\s+PROD(?:UCTS?)?\s*[:.]?\s*(\d+)",
        text,
        flags=re.I
    )

    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None

    return None


def clean_product_description(value):
    value = clean(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" |:;,-_")


# ==========================================================
# PRODUCT TABLE - MAIN EXTRACTION
# ==========================================================

def extract_items_from_coordinates(ocr_words):
    words = prepare_ocr_words(ocr_words)

    if not words:
        print("PRODUCT EXTRACTION: No OCR coordinate words.")
        return []

    rows = group_words_into_rows(words)

    if not rows:
        print("PRODUCT EXTRACTION: No OCR rows.")
        return []

    header = detect_header_row(rows)

    if not header:
        print("PRODUCT EXTRACTION: Table header not detected.")
        return []

    columns = get_header_columns(header)
    boundaries = make_column_boundaries(columns)
    header_y = header["row"]["cy"]

    print("PRODUCT TABLE HEADER:", columns)

    stop_markers = [
        "TAXABLE",
        "TOTALAMT",
        "TOTALAMOUNT",
        "TOPAY",
        "ROUNDOFF",
        "ORDERNO",
        "ORIGINALFOR",
        "CERTIFIED",
        "TOTALPROD",
        "TOTALQTY",
        "COMPETENTSIGNATORY",
        "DELIVERTOSTORE",
    ]

    items = []
    current_item = None

    def save_current():
        nonlocal current_item

        if not current_item:
            return

        description = clean_product_description(
            current_item.get("description")
        )

        if len(description) < 3:
            current_item = None
            return

        compact = normalize_token(description)

        if any(marker in compact for marker in [
            "PRODUCTDESCRIPTION",
            "INVOICE",
            "TOTAL",
            "TAXABLE",
            "DISCOUNT",
            "ORIGINALFOR",
        ]):
            current_item = None
            return

        supporting_values = [
            current_item.get("hsn_sac"),
            current_item.get("quantity"),
            current_item.get("mrp"),
            current_item.get("rate"),
            current_item.get("amount"),
        ]

        if not any(
            value not in (None, "")
            for value in supporting_values
        ):
            current_item = None
            return

        items.append({
            "description": description[:500],
            "hsn_sac": clean(
                current_item.get("hsn_sac")
            )[:30],
            "quantity": parse_quantity(
                current_item.get("quantity")
            ),
            "unit": clean(
                current_item.get("unit")
            )[:30],
            "mrp": parse_money(
                current_item.get("mrp")
            ),
            "rate": parse_money(
                current_item.get("rate")
            ),
            "tax_percent": parse_money(
                current_item.get("tax_percent")
            ),
            "amount": parse_money(
                current_item.get("amount")
            ),
        })

        current_item = None

    for row in rows:
        if row["cy"] <= header_y:
            continue

        row_text_compact = normalize_token(row["text"])

        if any(
            marker in row_text_compact
            for marker in stop_markers
        ):
            save_current()
            break

        values = {
            "hsn_sac": "",
            "quantity": None,
            "mrp": None,
            "rate": None,
            "amount": None,
            "tax_percent": None,
        }

        description_words = []

        for word in row["words"]:
            token = word["text"]
            column = find_column_for_x(
                word["cx"],
                boundaries
            )

            if not token or not column:
                continue

            if column == "hsn":
                if is_hsn(token):
                    values["hsn_sac"] = token
                continue

            if column == "description":
                description_words.append(token)
                continue

            if column == "qty":
                if token_is_number(token):
                    values["quantity"] = parse_quantity(token)
                continue

            if column == "mrp":
                if token_is_number(token):
                    values["mrp"] = parse_money(token)
                continue

            if column == "rate":
                if token_is_number(token):
                    values["rate"] = parse_money(token)
                continue

            if column == "amount":
                if token_is_number(token):
                    values["amount"] = parse_money(token)
                continue

            if column == "gst":
                if token_is_number(token):
                    values["tax_percent"] = parse_money(token)
                continue

        description = clean_product_description(
            " ".join(description_words)
        )

        has_row_data = any([
            values["hsn_sac"],
            values["quantity"],
            values["mrp"],
            values["rate"],
            values["amount"],
        ])

        if description and has_row_data:
            save_current()

            current_item = {
                "description": description,
                **values,
            }

        elif description and current_item:
            current_item["description"] += " " + description

        elif has_row_data and current_item:
            for key, value in values.items():
                if value not in (None, ""):
                    current_item[key] = value

    save_current()

    print(
        "PRODUCT EXTRACTION:",
        len(items),
        "rows detected"
    )

    return items[:100]


# ==========================================================
# ITEM NORMALIZATION
# ==========================================================

def normalize_item(item):
    if not isinstance(item, dict):
        return None

    description = clean(
        item.get("description")
        or item.get("product_name")
        or item.get("name")
    )

    if not description:
        return None

    quantity_value = (
        item.get("quantity")
        if item.get("quantity") not in (None, "")
        else item.get("qty")
    )

    rate_value = (
        item.get("rate")
        if item.get("rate") not in (None, "")
        else item.get("unit_price")
    )

    amount_value = item.get("amount")

    if amount_value in (None, ""):
        amount_value = item.get("line_total")

    if amount_value in (None, ""):
        amount_value = item.get("total")

    tax_value = item.get("tax_percent")

    if tax_value in (None, ""):
        tax_value = item.get("gst_percent")

    if tax_value in (None, ""):
        tax_value = item.get("gst_rate")

    return {
        "description": description[:500],
        "hsn_sac": clean(
            item.get("hsn_sac")
            or item.get("hsn")
            or item.get("sac")
        )[:30],
        "quantity": parse_quantity(quantity_value),
        "unit": clean(item.get("unit"))[:30],
        "mrp": parse_money(item.get("mrp")),
        "rate": parse_money(rate_value),
        "tax_percent": parse_money(tax_value),
        "amount": parse_money(amount_value),
    }


# ==========================================================
# NORMALIZE GEMINI RESULT
# ==========================================================

def normalize_result(data, raw_text):
    result = empty_result(raw_text)

    if not isinstance(data, dict):
        return result

    result["supplier_name"] = clean(
        data.get("supplier_name")
        or data.get("seller_name")
    )[:255]

    raw_gstin = clean(
        data.get("supplier_gstin")
        or data.get("seller_gstin")
    ).upper()

    compact_gstin = re.sub(
        r"[^A-Z0-9]",
        "",
        raw_gstin
    )

    if GSTIN_PATTERN.fullmatch(compact_gstin):
        result["supplier_gstin"] = compact_gstin

    result["buyer_name"] = clean(
        data.get("buyer_name")
        or data.get("customer_name")
    )[:255]

    result["invoice_number"] = clean_invoice_number(
        data.get("invoice_number")
        or data.get("invoice_no")
    )

    result["invoice_date"] = parse_date(
        data.get("invoice_date")
    )

    result["due_date"] = parse_date(
        data.get("due_date")
    )

    result["currency"] = (
        clean(data.get("currency")) or "INR"
    ).upper()[:3]

    money_fields = [
        "subtotal",
        "scheme_amount",
        "discount_amount",
        "cgst_amount",
        "sgst_amount",
        "igst_amount",
        "total_amount",
        "round_off",
        "amount_payable",
    ]

    for field in money_fields:
        result[field] = parse_money(data.get(field))

    items = data.get("items") or data.get("line_items") or []

    if isinstance(items, list):
        for item in items[:100]:
            normalized = normalize_item(item)

            if normalized:
                result["items"].append(normalized)

    return result


# ==========================================================
# REGEX FALLBACK
# ==========================================================

def extract_with_regex(text, ocr_words=None):
    text = normalize_text(text)
    result = empty_result(text)

    if not text:
        return result

    result = extract_header_fields(text, result)
    result = extract_financial_fields(text, result)

    result["expected_item_count"] = (
        extract_expected_product_count(text)
    )

    if ocr_words:
        result["items"] = extract_items_from_coordinates(
            ocr_words
        )

    expected = result["expected_item_count"]
    actual = len(result["items"])

    if expected is not None and actual != expected:
        result["extraction_warnings"].append(
            f"Invoice indicates {expected} products, "
            f"but OCR extracted {actual}. Verify manually."
        )

    if not result["items"]:
        result["extraction_warnings"].append(
            "No product rows could be reliably extracted."
        )

    return result


# ==========================================================
# MERGE AI AND REGEX RESULTS
# ==========================================================

def fill_missing_fields(ai_result, regex_result):
    fields = [
        "supplier_name",
        "supplier_gstin",
        "buyer_name",
        "invoice_number",
        "invoice_date",
        "due_date",
        "subtotal",
        "scheme_amount",
        "discount_amount",
        "cgst_amount",
        "sgst_amount",
        "igst_amount",
        "total_amount",
        "round_off",
        "amount_payable",
    ]

    for field in fields:
        if ai_result.get(field) in (None, ""):
            fallback = regex_result.get(field)

            if fallback not in (None, ""):
                ai_result[field] = fallback

    if not ai_result.get("items") and regex_result.get("items"):
        ai_result["items"] = regex_result["items"]

    ai_result["expected_item_count"] = (
        regex_result.get("expected_item_count")
    )

    if not ai_result.get("extraction_warnings"):
        ai_result["extraction_warnings"] = []

    for warning in regex_result.get("extraction_warnings", []):
        unique_append(
            ai_result["extraction_warnings"],
            warning
        )

    return ai_result


# ==========================================================
# GEMINI VISION
# ==========================================================

def extract_with_gemini(image_path, ocr_text):
    api_key = (
        getattr(settings, "GEMINI_API_KEY", "")
        or os.getenv("GEMINI_API_KEY", "")
    )

    if not api_key:
        raise ValueError("GEMINI_API_KEY missing.")

    model = (
        getattr(settings, "GEMINI_MODEL", "")
        or os.getenv(
            "GEMINI_MODEL",
            "gemini-3-flash-preview"
        )
    )

    image_path = Path(image_path)

    if not image_path.exists():
        raise FileNotFoundError("Invoice image not found.")

    mime_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }

    mime_type = mime_types.get(image_path.suffix.lower())

    if not mime_type:
        raise ValueError("Unsupported image format.")

    image_bytes = image_path.read_bytes()

    prompt = """
You are an expert Indian GST invoice extraction system.

The invoice image is the source of truth.
Read the image carefully. OCR text is only a secondary reference.

Extract:
supplier_name, supplier_gstin, buyer_name, invoice_number,
invoice_date, due_date, currency.

Extract financial fields separately:
subtotal, scheme_amount, discount_amount, cgst_amount,
sgst_amount, igst_amount, total_amount, round_off,
amount_payable.

IMPORTANT FINANCIAL RULES:
- AMOUNT and TOTAL AMT can be different fields.
- TAXABLE is not the same as gross AMOUNT.
- TO PAY can be different from TOTAL AMT because of round off.
- Do not put TO PAY into total_amount if TOTAL AMT is visible.
- Do not confuse discount amount with discount percentage.

This may be a pharmacy distributor invoice.
Possible columns:
HSN, LOC, MFG, PACK, PRODUCT DESCRIPTION, QTY, FREE,
BATCH, EXP, DIS%, GST%, MRP, RATE, AMOUNT.

For each product extract:
description, hsn_sac, quantity, unit, mrp, rate,
tax_percent, amount.

Rules:
- Supplier is seller/distributor.
- Buyer is customer/medical store.
- Never assign buyer GSTIN to supplier.
- GSTIN must contain exactly 15 characters.
- Never use PAN as GSTIN.
- Do not invent unreadable values.
- Do not assume quantity is 1.
- Do not use FREE quantity as paid quantity.
- Do not use MRP as RATE.
- RATE is per-unit selling rate.
- AMOUNT is product line amount.
- Do not use discount percentage as GST percentage.
- Do not merge product rows.
- Return null for missing or unreadable values.
- Dates must be YYYY-MM-DD.
- Currency is INR unless clearly different.
- Return only valid JSON.

JSON structure:
{
  "supplier_name": null,
  "supplier_gstin": null,
  "buyer_name": null,
  "invoice_number": null,
  "invoice_date": null,
  "due_date": null,
  "currency": "INR",
  "subtotal": null,
  "scheme_amount": null,
  "discount_amount": null,
  "cgst_amount": null,
  "sgst_amount": null,
  "igst_amount": null,
  "total_amount": null,
  "round_off": null,
  "amount_payable": null,
  "items": [
    {
      "description": null,
      "hsn_sac": null,
      "quantity": null,
      "unit": null,
      "mrp": null,
      "rate": null,
      "tax_percent": null,
      "amount": null
    }
  ]
}

OCR REFERENCE:
""" + (ocr_text or "")[:18000]

    client = genai.Client(api_key=api_key)

    image_part = types.Part.from_bytes(
        data=image_bytes,
        mime_type=mime_type
    )

    last_error = None

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=model,
                contents=[prompt, image_part],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )

            response_text = response.text

            if not response_text:
                raise ValueError(
                    "Gemini returned empty response."
                )

            try:
                parsed = json.loads(response_text)
            except json.JSONDecodeError:
                cleaned_response = re.sub(
                    r"^```(?:json)?\s*|\s*```$",
                    "",
                    response_text.strip(),
                    flags=re.I
                )
                parsed = json.loads(cleaned_response)

            result = normalize_result(parsed, ocr_text)
            result["extraction_method"] = "gemini_vision"

            print("GEMINI EXTRACTION SUCCESS")
            print("GEMINI ITEMS:", len(result["items"]))

            return result

        except Exception as exc:
            last_error = exc
            error_text = str(exc).upper()

            print(
                f"GEMINI ATTEMPT {attempt + 1} FAILED:",
                repr(exc)
            )

            if any(term in error_text for term in [
                "429",
                "RESOURCE_EXHAUSTED",
                "QUOTA",
                "401",
                "403",
                "UNAUTHENTICATED",
                "PERMISSION_DENIED",
            ]):
                break

            if attempt < 2:
                time.sleep(2 ** (attempt + 1))

    raise RuntimeError(f"Gemini failed: {last_error}")


# ==========================================================
# MAIN EXTRACTION ENTRY
# ==========================================================

def extract_invoice_fields(
    text,
    image_path=None,
    ocr_words=None
):
    regex_result = extract_with_regex(
        text,
        ocr_words=ocr_words
    )

    if not image_path:
        return regex_result

    try:
        ai_result = extract_with_gemini(
            image_path,
            text
        )

        result = fill_missing_fields(
            ai_result,
            regex_result
        )

        return result

    except Exception as exc:
        print("GEMINI EXTRACTION ERROR:", repr(exc))

        regex_result["ai_error"] = str(exc)[:500]
        regex_result["extraction_method"] = "regex_fallback"

        return regex_result
