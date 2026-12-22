from django.contrib import admin
from .models import Invoice, InvoiceItem

class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0

@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("invoice_number", "supplier_name", "invoice_date", "total_amount", "status", "owner")
    list_filter = ("status", "invoice_date")
    search_fields = ("invoice_number", "supplier_name", "supplier_gstin")
    inlines = [InvoiceItemInline]
