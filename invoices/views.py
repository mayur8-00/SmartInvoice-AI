
import csv

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Sum, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date

from .forms import InvoiceUploadForm
from .models import Invoice, InvoiceItem

from .services.invoice_validator import validate_invoice_data
from .services.ocr_engine import run_ocr_detailed
from .services.extractor import extract_invoice_fields


# ==========================================================
# SAFE VALUE HELPERS
# ==========================================================

def safe_decimal(value, default="0.00", places=2):

    if value is None or str(value).strip() == "":
        return Decimal(default)

    try:
        result = Decimal(
            str(value).replace(",", "").strip()
        )

        if not result.is_finite():
            return Decimal(default)

        return result.quantize(
            Decimal("1").scaleb(-places)
        )

    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def safe_date(value):

    if not value:
        return None

    if hasattr(value, "isoformat"):
        return value

    return parse_date(
        str(value).strip()
    )


# ==========================================================
# SAVE INVOICE ITEMS
# ==========================================================

def save_invoice_items(invoice, extracted_items):

    if not isinstance(extracted_items, list):
        return 0

    saved_count = 0

    for item in extracted_items[:100]:

        if not isinstance(item, dict):
            continue

        description = str(
            item.get("description") or ""
        ).strip()

        if not description:
            continue

        quantity = item.get("quantity")

        InvoiceItem.objects.create(
            invoice=invoice,

            description=description[:500],

            hsn_sac=str(
                item.get("hsn_sac") or ""
            )[:30],

            quantity=safe_decimal(
                quantity,
                "0.000",
                places=3
            ),

            unit=str(
                item.get("unit") or ""
            )[:30],

            mrp=(
                safe_decimal(item.get("mrp"))
                if item.get("mrp") is not None
                else None
            ),

            rate=safe_decimal(
                item.get("rate")
            ),

            tax_percent=safe_decimal(
                item.get("tax_percent")
            ),

            amount=safe_decimal(
                item.get("amount")
            ),
        )

        saved_count += 1

    return saved_count


# ==========================================================
# ASSIGN EXTRACTED FIELDS
# ==========================================================

def assign_extracted_fields(invoice, extracted):

    text_fields = [
        "supplier_name",
        "supplier_gstin",
        "buyer_name",
        "invoice_number",
        "currency",
    ]

    for field in text_fields:

        value = extracted.get(field)

        if value is not None:
            setattr(
                invoice,
                field,
                str(value).strip()
            )

    invoice.supplier_gstin = (
        invoice.supplier_gstin.upper()[:15]
    )

    invoice.invoice_number = (
        invoice.invoice_number[:100]
    )

    invoice.supplier_name = (
        invoice.supplier_name[:255]
    )

    invoice.buyer_name = (
        invoice.buyer_name[:255]
    )

    invoice.invoice_date = safe_date(
        extracted.get("invoice_date")
    )

    invoice.due_date = safe_date(
        extracted.get("due_date")
    )

    money_fields = [
        "subtotal",
        "discount_amount",
        "cgst_amount",
        "sgst_amount",
        "igst_amount",
        "total_amount",
        "round_off",
        "amount_payable",
    ]

    for field in money_fields:

        value = extracted.get(field)

        if value is not None:
            setattr(
                invoice,
                field,
                safe_decimal(value)
            )


# ==========================================================
# VALIDATION DATA
# ==========================================================

def get_invoice_validation(invoice):

    validation_data = {
        "supplier_name": invoice.supplier_name,
        "supplier_gstin": invoice.supplier_gstin,
        "buyer_name": invoice.buyer_name,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date,
        "due_date": invoice.due_date,

        "subtotal": invoice.subtotal,
        "discount_amount": invoice.discount_amount,
        "cgst_amount": invoice.cgst_amount,
        "sgst_amount": invoice.sgst_amount,
        "igst_amount": invoice.igst_amount,
        "total_amount": invoice.total_amount,
        "round_off": invoice.round_off,
        "amount_payable": invoice.amount_payable,

        "items": [
            {
                "description": item.description,
                "quantity": item.quantity,
                "rate": item.rate,
                "amount": item.amount,
            }
            for item in invoice.items.all()
        ],
    }

    return validate_invoice_data(
        validation_data
    )


# ==========================================================
# DASHBOARD
# ==========================================================

@login_required
def dashboard(request):

    invoices = Invoice.objects.filter(
        owner=request.user
    )

    context = {
        "invoice_count": invoices.count(),

        "review_count": invoices.filter(
            status="review"
        ).count(),

        "approved_count": invoices.filter(
            status="approved"
        ).count(),

        "total_spend": (
            invoices.filter(
                status="approved"
            ).aggregate(
                total=Sum("amount_payable")
            )["total"] or Decimal("0.00")
        ),

        "recent_invoices": invoices[:6],
    }

    return render(
        request,
        "invoices/dashboard.html",
        context
    )


# ==========================================================
# INVOICE LIST
# ==========================================================

@login_required
def invoice_list(request):

    invoices = Invoice.objects.filter(
        owner=request.user
    )

    query = request.GET.get(
        "q", ""
    ).strip()

    if query:

        invoices = invoices.filter(
            Q(supplier_name__icontains=query)
            | Q(buyer_name__icontains=query)
            | Q(invoice_number__icontains=query)
            | Q(supplier_gstin__icontains=query)
        )

    return render(
        request,
        "invoices/list.html",
        {
            "invoices": invoices,
            "query": query,
        }
    )


# ==========================================================
# UPLOAD INVOICE + OCR + AI EXTRACTION
# ==========================================================

@login_required
def upload_invoice(request):

    if request.method == "POST":

        form = InvoiceUploadForm(
            request.POST,
            request.FILES
        )

        if form.is_valid():

            invoice = form.save(commit=False)

            invoice.owner = request.user
            invoice.status = "processing"

            invoice.save()

            try:

                # --------------------------------------
                # STEP 1: OCR WITH WORD COORDINATES
                # --------------------------------------

                ocr_result = run_ocr_detailed(
                    invoice.source_file.path
                )

                text = ocr_result["text"]

                confidence = ocr_result["confidence"]

                ocr_words = ocr_result["words"]

                # --------------------------------------
                # STEP 2: GEMINI + REGEX EXTRACTION
                # --------------------------------------

                extracted = extract_invoice_fields(
                    text,
                    image_path=invoice.source_file.path,
                    ocr_words=ocr_words
                )

                if not isinstance(extracted, dict):

                    raise ValueError(
                        "Invalid extraction response."
                    )

                # --------------------------------------
                # STEP 3: DATABASE SAVE
                # --------------------------------------

                with transaction.atomic():

                    assign_extracted_fields(
                        invoice,
                        extracted
                    )

                    invoice.raw_text = text

                    invoice.ocr_confidence = confidence

                    invoice.status = "review"

                    invoice.save()

                    saved_items = save_invoice_items(
                        invoice,
                        extracted.get("items", [])
                    )

                # --------------------------------------
                # STEP 4: EXTRACTION MESSAGES
                # --------------------------------------

                if (
                    extracted.get("extraction_method")
                    != "gemini_vision"
                ):

                    messages.warning(
                        request,
                        "Gemini extraction unavailable. "
                        "Regex fallback used. "
                        "Please verify all fields."
                    )

                    if extracted.get("ai_error"):

                        print(
                            "GEMINI ERROR:",
                            extracted["ai_error"]
                        )

                else:

                    messages.success(
                        request,
                        "Gemini AI extraction completed."
                    )

                # --------------------------------------
                # STEP 5: FIELD WARNINGS
                # --------------------------------------

                if not invoice.supplier_name:

                    messages.warning(
                        request,
                        "Supplier name needs verification."
                    )

                if not invoice.buyer_name:

                    messages.warning(
                        request,
                        "Buyer name needs verification."
                    )

                if not invoice.supplier_gstin:

                    messages.warning(
                        request,
                        "Supplier GSTIN was not confidently detected."
                    )

                if confidence < 60:

                    messages.warning(
                        request,
                        f"OCR confidence is {confidence}%. "
                        "Please verify the original invoice."
                    )

                if saved_items == 0:

                    messages.warning(
                        request,
                        "No invoice line items were extracted. "
                        "Please add or verify items manually."
                    )

                messages.info(
                    request,
                    f"{saved_items} invoice line items extracted."
                )

            except IntegrityError:

                invoice.status = "failed"

                invoice.save(
                    update_fields=[
                        "status",
                        "updated_at"
                    ]
                )

                messages.error(
                    request,
                    "Database integrity error."
                )

            except Exception as exc:

                invoice.status = "failed"

                invoice.save(
                    update_fields=[
                        "status",
                        "updated_at"
                    ]
                )

                messages.error(
                    request,
                    f"Invoice processing failed: {str(exc)[:300]}"
                )

                print(
                    "INVOICE PROCESSING ERROR:",
                    repr(exc)
                )

            return redirect(
                "invoice_detail",
                pk=invoice.pk
            )

    else:

        form = InvoiceUploadForm()

    return render(
        request,
        "invoices/upload.html",
        {
            "form": form
        }
    )


# ==========================================================
# INVOICE DETAIL + REVIEW + APPROVAL
# ==========================================================

@login_required
def invoice_detail(request, pk):

    invoice = get_object_or_404(
        Invoice,
        pk=pk,
        owner=request.user
    )

    # ----------------------------------------------
    # SAVE REVIEWED DATA
    # ----------------------------------------------

    if request.method == "POST":

        invoice.supplier_name = request.POST.get(
            "supplier_name", ""
        ).strip()

        invoice.supplier_gstin = request.POST.get(
            "supplier_gstin", ""
        ).strip().upper()

        invoice.buyer_name = request.POST.get(
            "buyer_name", ""
        ).strip()

        invoice.invoice_number = request.POST.get(
            "invoice_number", ""
        ).strip()

        invoice.invoice_date = safe_date(
            request.POST.get("invoice_date")
        )

        invoice.due_date = safe_date(
            request.POST.get("due_date")
        )

        # ------------------------------------------
        # FINANCIAL FIELDS
        # ------------------------------------------

        monetary_fields = [
            "subtotal",
            "discount_amount",
            "cgst_amount",
            "sgst_amount",
            "igst_amount",
            "total_amount",
            "round_off",
            "amount_payable",
        ]

        for field in monetary_fields:

            raw_value = request.POST.get(field)

            if raw_value is None:
                continue

            try:

                value = Decimal(
                    raw_value.replace(",", "").strip() or "0"
                )

                if not value.is_finite():
                    raise InvalidOperation

                setattr(
                    invoice,
                    field,
                    value
                )

            except (
                InvalidOperation,
                ValueError,
                TypeError
            ):

                messages.error(
                    request,
                    f"Invalid monetary value: {field}"
                )

                return redirect(
                    "invoice_detail",
                    pk=pk
                )

        approve = (
            request.POST.get("approve") == "1"
        )

        # ------------------------------------------
        # SAVE INVOICE
        # ------------------------------------------

        try:

            invoice.save()

        except IntegrityError:

            messages.error(
                request,
                "This invoice may already exist."
            )

            return redirect(
                "invoice_detail",
                pk=pk
            )

        # ------------------------------------------
        # VALIDATE SAVED DATA
        # ------------------------------------------

        result = get_invoice_validation(
            invoice
        )

        # ------------------------------------------
        # APPROVE INVOICE
        # ------------------------------------------

        if approve:

            if result["errors"]:

                invoice.status = "review"

                invoice.save(
                    update_fields=[
                        "status",
                        "updated_at"
                    ]
                )

                for error in result["errors"]:

                    messages.error(
                        request,
                        error
                    )

                for warning in result["warnings"]:

                    messages.warning(
                        request,
                        warning
                    )

                messages.error(
                    request,
                    "Invoice approval blocked. "
                    "Please correct the errors."
                )

                return redirect(
                    "invoice_detail",
                    pk=pk
                )

            invoice.status = "approved"

            invoice.save(
                update_fields=[
                    "status",
                    "updated_at"
                ]
            )

            messages.success(
                request,
                "Invoice validated and approved successfully!"
            )

            for warning in result["warnings"]:

                messages.warning(
                    request,
                    warning
                )

        # ------------------------------------------
        # SAVE WITHOUT APPROVAL
        # ------------------------------------------

        else:

            invoice.status = "review"

            invoice.save(
                update_fields=[
                    "status",
                    "updated_at"
                ]
            )

            messages.success(
                request,
                "Invoice details saved successfully."
            )

        return redirect(
            "invoice_detail",
            pk=pk
        )

    # ----------------------------------------------
    # VALIDATION FOR DISPLAY
    # ----------------------------------------------

    validation = get_invoice_validation(
        invoice
    )

    return render(
        request,
        "invoices/detail.html",
        {
            "invoice": invoice,
            "validation": validation,
        }
    )


# ==========================================================
# CSV EXPORT
# ==========================================================

@login_required
def export_csv(request):

    response = HttpResponse(
        content_type="text/csv; charset=utf-8"
    )

    response["Content-Disposition"] = (
        'attachment; filename="smartinvoice_export.csv"'
    )

    response.write("\ufeff")

    writer = csv.writer(response)

    writer.writerow([
        "Invoice No",
        "Supplier",
        "Supplier GSTIN",
        "Buyer",
        "Invoice Date",
        "Due Date",
        "Subtotal",
        "Discount",
        "CGST",
        "SGST",
        "IGST",
        "Invoice Total",
        "Round Off",
        "Amount Payable",
        "Status",
    ])

    invoices = Invoice.objects.filter(
        owner=request.user
    )

    for inv in invoices:

        writer.writerow([
            inv.invoice_number,
            inv.supplier_name,
            inv.supplier_gstin,
            inv.buyer_name,
            inv.invoice_date,
            inv.due_date,
            inv.subtotal,
            inv.discount_amount,
            inv.cgst_amount,
            inv.sgst_amount,
            inv.igst_amount,
            inv.total_amount,
            inv.round_off,
            inv.amount_payable,
            inv.status,
        ])

    return response
