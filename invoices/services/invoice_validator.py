
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import date, datetime


ZERO = Decimal("0.00")
CENT = Decimal("0.01")

STRICT_TOLERANCE = Decimal("0.05")
ROUNDING_TOLERANCE = Decimal("0.50")


# ==========================================================
# SAFE DECIMAL CONVERSION
# ==========================================================

def to_decimal(value):
    if value is None or str(value).strip() == "":
        return None

    try:
        cleaned = (
            str(value)
            .replace(",", "")
            .replace("₹", "")
            .replace("INR", "")
            .strip()
        )

        number = Decimal(cleaned)

        if not number.is_finite():
            return None

        return number.quantize(
            CENT,
            rounding=ROUND_HALF_UP
        )

    except (InvalidOperation, ValueError, TypeError):
        return None


def money(value):
    return Decimal(str(value)).quantize(
        CENT,
        rounding=ROUND_HALF_UP
    )


# ==========================================================
# DATE VALIDATION
# ==========================================================

def parse_date(value):
    if not value:
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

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
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue

    return None


# ==========================================================
# GSTIN VALIDATION
# ==========================================================

def validate_gstin(gstin):
    if not gstin:
        return False

    gstin = re.sub(
        r"\s+",
        "",
        str(gstin).upper()
    )

    pattern = (
        r"[0-9]{2}[A-Z]{5}[0-9]{4}"
        r"[A-Z][1-9A-Z]Z[0-9A-Z]"
    )

    return bool(re.fullmatch(pattern, gstin))


# ==========================================================
# ITEM VALIDATION
# ==========================================================

def validate_items(items, warnings, errors):

    if not isinstance(items, list) or not items:
        errors.append(
            "No invoice line items were extracted. "
            "Add or verify invoice items before approval."
        )
        return

    for index, item in enumerate(items, start=1):

        if not isinstance(item, dict):
            errors.append(
                f"Item {index}: Invalid item data."
            )
            continue

        description = str(
            item.get("description") or ""
        ).strip()

        if not description:
            errors.append(
                f"Item {index}: Description is missing."
            )

        quantity = to_decimal(
            item.get("quantity")
        )

        rate = to_decimal(
            item.get("rate")
        )

        amount = to_decimal(
            item.get("amount")
        )

        if quantity is None or quantity <= ZERO:
            warnings.append(
                f"Item {index}: Quantity is missing or invalid."
            )

        if rate is None or rate < ZERO:
            warnings.append(
                f"Item {index}: Rate is missing or invalid."
            )

        if amount is None or amount < ZERO:
            errors.append(
                f"Item {index}: Amount is missing or invalid."
            )

        # Quantity × Rate check is advisory only.
        # Discounts, free quantities and tax can affect amount.
        if (
            quantity is not None
            and rate is not None
            and amount is not None
            and quantity > ZERO
            and rate >= ZERO
        ):

            expected = money(quantity * rate)

            if abs(expected - amount) > STRICT_TOLERANCE:
                warnings.append(
                    f"Item {index}: Quantity x Rate differs "
                    f"from extracted amount. "
                    f"Calculated {expected:.2f}, "
                    f"extracted {amount:.2f}. "
                    "Verify discount/free quantity."
                )


# ==========================================================
# FINANCIAL VALIDATION
# ==========================================================

def validate_financials(data, warnings, errors, checks):

    required_fields = [
        "subtotal",
        "total_amount",
        "amount_payable",
    ]

    optional_fields = [
        "scheme_amount",
        "discount_amount",
        "cgst_amount",
        "sgst_amount",
        "igst_amount",
        "round_off",
    ]

    amounts = {}

    # Required fields
    for field in required_fields:

        amount = to_decimal(
            data.get(field)
        )

        if amount is None:
            errors.append(
                f"{field.replace('_', ' ').title()} "
                "is missing or invalid."
            )
            continue

        amounts[field] = amount

        if amount <= ZERO:
            errors.append(
                f"{field.replace('_', ' ').title()} "
                "must be greater than zero."
            )

    # Optional fields
    for field in optional_fields:

        raw_value = data.get(field)

        if raw_value in (None, ""):
            amounts[field] = ZERO

            warnings.append(
                f"{field.replace('_', ' ').title()} "
                "was not extracted. Zero assumed for calculation; "
                "please verify the original invoice."
            )

            continue

        amount = to_decimal(raw_value)

        if amount is None:
            errors.append(
                f"{field.replace('_', ' ').title()} is invalid."
            )
            continue

        amounts[field] = amount

    # Negative amount checks
    for field, amount in amounts.items():

        if field != "round_off" and amount < ZERO:
            errors.append(
                f"{field.replace('_', ' ').title()} "
                "cannot be negative."
            )

    # Stop calculation if required amounts are missing.
    if not all(
        field in amounts
        for field in required_fields
    ):
        return amounts

    subtotal = amounts["subtotal"]
    total = amounts["total_amount"]
    payable = amounts["amount_payable"]

    scheme = amounts.get("scheme_amount", ZERO)
    discount = amounts.get("discount_amount", ZERO)

    cgst = amounts.get("cgst_amount", ZERO)
    sgst = amounts.get("sgst_amount", ZERO)
    igst = amounts.get("igst_amount", ZERO)

    round_off = amounts.get("round_off", ZERO)

    if any(
        amounts[field] < ZERO
        for field in required_fields
    ):
        return amounts

    # Discount validation
    combined_discount = money(
        scheme + discount
    )

    checks["combined_discount"] = (
        f"{combined_discount:.2f}"
    )

    if combined_discount > subtotal:
        errors.append(
            "Combined scheme and discount exceed subtotal."
        )
        return amounts

    # Tax scheme validation
    if cgst > ZERO and igst > ZERO:
        warnings.append(
            "Both CGST and IGST are present. "
            "Verify tax treatment."
        )

    if sgst > ZERO and igst > ZERO:
        warnings.append(
            "Both SGST and IGST are present. "
            "Verify tax treatment."
        )

    # Possible invoice calculation
    taxable_amount = money(
        subtotal - combined_discount
    )

    calculated_total = money(
        taxable_amount + cgst + sgst + igst
    )

    checks["calculated_taxable_amount"] = (
        f"{taxable_amount:.2f}"
    )

    checks["calculated_total"] = (
        f"{calculated_total:.2f}"
    )

    difference = abs(
        calculated_total - total
    )

    if difference <= STRICT_TOLERANCE:

        checks["invoice_total"] = "Passed"

    elif difference <= ROUNDING_TOLERANCE:

        checks["invoice_total"] = (
            "Possible rounding difference"
        )

        warnings.append(
            f"Invoice total differs slightly. "
            f"Calculated {calculated_total:.2f}, "
            f"extracted {total:.2f}."
        )

    else:

        checks["invoice_total"] = "Failed"

        errors.append(
            f"Invoice total mismatch. "
            f"Calculated {calculated_total:.2f}, "
            f"extracted {total:.2f}."
        )

    # Amount payable
    expected_payable = money(
        calculated_total + round_off
    )

    payable_difference = abs(
        expected_payable - payable
    )

    if payable_difference <= STRICT_TOLERANCE:

        checks["amount_payable"] = "Passed"

    elif payable_difference <= ROUNDING_TOLERANCE:

        checks["amount_payable"] = (
            "Possible rounding difference"
        )

        warnings.append(
            f"Amount payable differs slightly. "
            f"Calculated {expected_payable:.2f}, "
            f"extracted {payable:.2f}."
        )

    else:

        checks["amount_payable"] = "Failed"

        errors.append(
            f"Amount payable mismatch. "
            f"Calculated {expected_payable:.2f}, "
            f"extracted {payable:.2f}."
        )

    return amounts


# ==========================================================
# MAIN VALIDATION
# ==========================================================

def validate_invoice_data(data):

    errors = []
    warnings = []
    checks = {}

    if not isinstance(data, dict):

        return {
            "is_valid": False,
            "errors": [
                "Invoice data must be a dictionary."
            ],
            "warnings": [],
            "checks": {},
        }

    # ------------------------------------------------------
    # REQUIRED HEADER FIELDS
    # ------------------------------------------------------

    required_fields = {
        "supplier_name": "Supplier name",
        "buyer_name": "Buyer name",
        "invoice_number": "Invoice number",
        "invoice_date": "Invoice date",
    }

    for field, label in required_fields.items():

        if not str(
            data.get(field) or ""
        ).strip():

            errors.append(
                f"{label} is missing."
            )

    # ------------------------------------------------------
    # GSTIN
    # ------------------------------------------------------

    gstin = str(
        data.get("supplier_gstin") or ""
    ).strip()

    if gstin:

        if validate_gstin(gstin):
            checks["supplier_gstin"] = "Valid format"

        else:
            checks["supplier_gstin"] = "Invalid"

            errors.append(
                "Supplier GSTIN format is invalid."
            )

    else:

        warnings.append(
            "Supplier GSTIN is missing. Please verify."
        )

    # ------------------------------------------------------
    # DATE VALIDATION
    # ------------------------------------------------------

    invoice_date = parse_date(
        data.get("invoice_date")
    )

    due_date = parse_date(
        data.get("due_date")
    )

    if (
        data.get("invoice_date")
        and not invoice_date
    ):

        errors.append(
            "Invoice date format is invalid."
        )

    if (
        data.get("due_date")
        and not due_date
    ):

        errors.append(
            "Due date format is invalid."
        )

    if invoice_date and due_date:

        if due_date < invoice_date:

            errors.append(
                "Due date cannot be earlier than invoice date."
            )

        else:

            checks["date_sequence"] = "Passed"

    if invoice_date and invoice_date > date.today():

        warnings.append(
            "Invoice date is in the future. Please verify."
        )

    # ------------------------------------------------------
    # FINANCIAL VALIDATION
    # ------------------------------------------------------

    amounts = validate_financials(
        data,
        warnings,
        errors,
        checks
    )

    # ------------------------------------------------------
    # ITEM VALIDATION
    # ------------------------------------------------------

    items = data.get("items", [])

    validate_items(
        items,
        warnings,
        errors
    )

    # ------------------------------------------------------
    # ITEM TOTAL VS SUBTOTAL
    # ------------------------------------------------------

    subtotal = amounts.get("subtotal")

    if (
        isinstance(items, list)
        and items
        and subtotal is not None
    ):

        item_total = ZERO
        valid_item_amounts = True

        for item in items:

            if not isinstance(item, dict):
                valid_item_amounts = False
                continue

            amount = to_decimal(
                item.get("amount")
            )

            if amount is None or amount < ZERO:

                valid_item_amounts = False
                continue

            item_total += amount

        if valid_item_amounts:

            item_total = money(item_total)

            difference = abs(
                item_total - subtotal
            )

            if difference <= Decimal("0.10"):

                checks["items_total"] = "Passed"

            else:

                checks["items_total"] = "Needs review"

                warnings.append(
                    f"Item total ({item_total:.2f}) "
                    f"does not match subtotal ({subtotal:.2f}). "
                    "Verify discounts, free items and taxable amount."
                )

    # ------------------------------------------------------
    # FINAL RESULT
    # ------------------------------------------------------

    return {
        "is_valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }
