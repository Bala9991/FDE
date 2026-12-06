# Business Rules :
# 1. If vendor name and amount are duplicated but the id is different, the invoice needs a review.
# 2. If the amount is more than 100000, GST is applicable.
# 3. If a vendor has at least three invoices of 100000 or more, the vendor is premium
#    (premium vendors are never put on the review list).

# Failure conditions handled (the invoice is REJECTED instead of crashing the program)
#   - A required field is missing or empty.
#   - The amount is not a number, or is zero or negative.
#   - The invoice id has already been seen (duplicate).

# Output: invoice_report.csv, written next to this script.

import csv
import os

invoices = [
    {"id": "INV-101", "vendor": "ABC Ltd", "amount": 120000},
    {"id": "INV-102", "vendor": "XYZ Corp", "amount": 142500},
    {"id": "INV-110", "vendor": "XYZ Corp", "amount": 142500},
    {"id": "INV-103", "vendor": "ABC Ltd", "amount": 550000},
    {"id": "INV-104", "vendor": "Delta Ltd", "amount": 125000},
    {"id": "INV-111", "vendor": "Delta Ltd", "amount": 135000},
    {"id": "INV-112", "vendor": "Delta Ltd", "amount": 145000},
    {"id": "INV-105", "vendor": "XYZ Corp", "amount": 142500},  # Needs review (duplicate vendor + amount)
    {"id": "INV-106", "vendor": "ABC Ltd", "amount": 120000},   # Needs review now (ABC Ltd disqualified from Premium!)
    {"id": "INV-101", "vendor": "ABC Ltd", "amount": 85000},    # Rejected (duplicate ID -> disqualifies ABC Ltd)
    {"id": "INV-107", "vendor": "", "amount": 50000},           # Rejected (missing vendor)
    {"id": "INV-108", "vendor": "Beta Co", "amount": -500},     # Rejected (negative amount)
]


# ==========================================
# SMALL TASK 1: Validate a single invoice
# ==========================================
def check_invoice(inv, seen_ids):
    """Return an error message if invalid, or None if the invoice is good."""
    inv_id = inv.get("id")
    vendor = inv.get("vendor")
    amount = inv.get("amount")

    if not inv_id or not vendor or amount is None or amount == "":
        return "REJECTED - Missing field"
    if type(amount) not in (int, float) or amount <= 0:
        return "REJECTED - Invalid amount"
    if inv_id in seen_ids:
        return "REJECTED - Duplicate ID"

    return None


# ==========================================
# SMALL TASK 2: Separate valid and rejected invoices
# ==========================================
def separate_invoices(invoices):
    """Split raw invoices into valid_invoices, rejected_rows, and disqualified_vendors."""
    seen_ids = []
    valid_invoices = []
    rejected_rows = []
    disqualified_vendors = []  # Vendors who submitted a duplicate ID

    for inv in invoices:
        error = check_invoice(inv, seen_ids)
        if error is not None:
            # If rejected due to duplicate ID, block this vendor from Premium status
            if error == "REJECTED - Duplicate ID" and inv.get("vendor"):
                disqualified_vendors.append(inv["vendor"])

            rejected_rows.append({
                "id": inv.get("id"),
                "vendor": inv.get("vendor"),
                "amount": inv.get("amount"),
                "gst_applicable": "N/A",
                "tier": "N/A",
                "status": error
            })
        else:
            seen_ids.append(inv["id"])
            valid_invoices.append(inv)

    return valid_invoices, rejected_rows, disqualified_vendors


# ==========================================
# SMALL TASK 3: Find which vendors are "Premium"
# ==========================================
def get_premium_vendors(valid_invoices, disqualified_vendors):
    """Return vendors with 3+ invoices >= 100,000 who have NO duplicate IDs."""
    high_value_counts = {}

    for inv in valid_invoices:
        vendor = inv["vendor"]
        if inv["amount"] >= 100000:
            if vendor in high_value_counts:
                high_value_counts[vendor] += 1
            else:
                high_value_counts[vendor] = 1

    premium_vendors = []
    for vendor, count in high_value_counts.items():
        # Must have 3+ high-value invoices AND not be in disqualified_vendors
        if count >= 3 and vendor not in disqualified_vendors:
            premium_vendors.append(vendor)

    return premium_vendors


# ==========================================
# SMALL TASK 4: Check if GST is applicable
# ==========================================
def is_gst_applicable(amount):
    """Return 'Yes' if amount > 100,000, otherwise 'No'."""
    if amount > 100000:
        return "Yes"
    else:
        return "No"


# ==========================================
# SMALL TASK 5: Get vendor tier
# ==========================================
def get_vendor_tier(vendor, premium_vendors):
    """Return 'Premium' if vendor is in premium_vendors, else 'Standard'."""
    if vendor in premium_vendors:
        return "Premium"
    else:
        return "Standard"


# ==========================================
# SMALL TASK 6: Check duplicate review status
# ==========================================
def get_invoice_status(inv_id, vendor, amount, seen_pairs, premium_vendors):
    """Return 'REVIEW NEEDED' if duplicate (vendor, amount) for non-premium vendor."""
    pair = (vendor, amount)

    if pair in seen_pairs:
        first_id = seen_pairs[pair]
        if inv_id != first_id and vendor not in premium_vendors:
            return "REVIEW NEEDED"
    else:
        seen_pairs[pair] = inv_id

    return "APPROVED"


# ==========================================
# SMALL TASK 7: Build report rows for valid invoices
# ==========================================
def process_valid_invoices(valid_invoices, premium_vendors):
    """Apply GST, tier, and review rules to each valid invoice."""
    seen_pairs = {}
    valid_rows = []

    for inv in valid_invoices:
        inv_id = inv["id"]
        vendor = inv["vendor"]
        amount = inv["amount"]

        valid_rows.append({
            "id": inv_id,
            "vendor": vendor,
            "amount": amount,
            "gst_applicable": is_gst_applicable(amount),
            "tier": get_vendor_tier(vendor, premium_vendors),
            "status": get_invoice_status(inv_id, vendor, amount, seen_pairs, premium_vendors)
        })

    return valid_rows


# ==========================================
# MAIN COORDINATOR: Calls only methods!
# ==========================================
def build_invoice_report(invoices):
    """Coordinate all steps and combine the final report rows."""
    valid_invoices, rejected_rows, disqualified_vendors = separate_invoices(invoices)
    premium_vendors = get_premium_vendors(valid_invoices, disqualified_vendors)
    valid_rows = process_valid_invoices(valid_invoices, premium_vendors)

    return valid_rows + rejected_rows


# ==========================================
# SAVE TO CSV
# ==========================================
def save_to_csv(report_rows, filename="invoice_report.csv"):
    """Write the report rows into a CSV file next to this script."""
    script_folder = os.path.dirname(os.path.abspath(__file__))
    csv_path = os.path.join(script_folder, filename)

    columns = ["id", "vendor", "amount", "gst_applicable", "tier", "status"]

    with open(csv_path, "w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(report_rows)

    print("Done! Report saved to:", csv_path)


# ==========================================
# RUN THE PROGRAM
# ==========================================
report = build_invoice_report(invoices)
save_to_csv(report)
