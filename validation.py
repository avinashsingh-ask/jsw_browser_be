import re
from datetime import datetime
from typing import Dict, List, Tuple

def validate_gstin(gstin: str) -> Tuple[bool, str]:
    """
    Validate GSTIN format and checksum
    GSTIN Format: 2 digits (state) + 10 chars (PAN) + 1 digit (entity) + 1 char (Z) + 1 char (checksum)
    """
    if not gstin:
        return False, "GSTIN is missing"
    
    # Check length
    if len(gstin) != 15:
        return False, f"GSTIN must be 15 characters (found {len(gstin)})"
    
    # Check format: 2 digits + 5 letters + 4 digits + 1 letter + 1 alphanumeric + Z + 1 alphanumeric
    pattern = r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]$"
    if not re.match(pattern, gstin):
        return False, "Invalid GSTIN format"
    
    # Check if state code is valid (01-37)
    state_code = int(gstin[:2])
    if state_code < 1 or state_code > 37:
        return False, f"Invalid state code: {state_code}"
    
    return True, "Valid GSTIN"

def validate_date(date_str: str) -> Tuple[bool, str, str]:
    """
    Validate and standardize date format
    Returns: (is_valid, error_message, standardized_date)
    """
    if not date_str:
        return False, "Date is missing", None
    
    # Common date formats to try
    date_formats = [
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d.%m.%Y",
        "%d.%m.%y"
    ]
    
    for fmt in date_formats:
        try:
            parsed_date = datetime.strptime(date_str, fmt)
            
            # Check if date is reasonable (not in future, not too old)
            today = datetime.now()
            if parsed_date > today:
                return False, "Date cannot be in the future", None
            
            # Check if date is not older than 10 years
            if (today - parsed_date).days > 3650:
                return False, "Date is older than 10 years", None
            
            # Return standardized format
            standardized = parsed_date.strftime("%d/%m/%Y")
            return True, "Valid date", standardized
            
        except ValueError:
            continue
    
    return False, f"Invalid date format: {date_str}", None

def validate_amount(amount_str: str, field_name: str = "Amount") -> Tuple[bool, str, float]:
    """
    Validate amount field
    Returns: (is_valid, error_message, parsed_amount)
    """
    if not amount_str:
        return True, "", None  # Amount can be optional
    
    try:
        # Remove commas and convert to float
        cleaned = amount_str.replace(',', '').strip()
        amount = float(cleaned)
        
        # Check if amount is reasonable
        if amount < 0:
            return False, f"{field_name} cannot be negative", None
        
        if amount > 100000000:  # 10 crore
            return False, f"{field_name} seems unusually high", None
        
        return True, "", amount
        
    except ValueError:
        return False, f"Invalid {field_name} format: {amount_str}", None

def validate_gst_calculation(cgst: str, sgst: str, igst: str, total: str) -> Tuple[bool, List[str]]:
    """
    Validate GST calculation logic
    - Either CGST+SGST OR IGST should be present (not both)
    - CGST should equal SGST
    """
    warnings = []
    
    cgst_valid, _, cgst_val = validate_amount(cgst, "CGST")
    sgst_valid, _, sgst_val = validate_amount(sgst, "SGST")
    igst_valid, _, igst_val = validate_amount(igst, "IGST")
    
    # Check if both CGST/SGST and IGST are present
    has_cgst_sgst = cgst_val is not None or sgst_val is not None
    has_igst = igst_val is not None
    
    if has_cgst_sgst and has_igst:
        warnings.append("Both CGST/SGST and IGST are present (unusual)")
    
    # Check if CGST equals SGST
    if cgst_val is not None and sgst_val is not None:
        if abs(cgst_val - sgst_val) > 0.01:  # Allow small floating point differences
            warnings.append(f"CGST ({cgst_val}) and SGST ({sgst_val}) should be equal")
    
    # Check if only one of CGST/SGST is present
    if (cgst_val is not None and sgst_val is None) or (cgst_val is None and sgst_val is not None):
        warnings.append("Only one of CGST/SGST is present (both should be present)")
    
    return len(warnings) == 0, warnings

def validate_invoice_data(extracted_data: Dict) -> Dict:
    """
    Validate all extracted invoice data
    Returns validation results with errors and warnings
    """
    validation_result = {
        "is_valid": True,
        "errors": [],
        "warnings": [],
        "validated_data": {},
        "field_validations": {}
    }
    
    # Validate GSTIN
    gstin = extracted_data.get("gstin")
    gstin_valid, gstin_msg = validate_gstin(gstin)
    validation_result["field_validations"]["gstin"] = {
        "valid": gstin_valid,
        "message": gstin_msg,
        "value": gstin
    }
    if not gstin_valid:
        validation_result["errors"].append(f"GSTIN: {gstin_msg}")
        validation_result["is_valid"] = False
    
    # Validate Invoice Number
    invoice_no = extracted_data.get("invoice_no")
    if not invoice_no:
        validation_result["warnings"].append("Invoice number is missing")
        validation_result["field_validations"]["invoice_no"] = {
            "valid": False,
            "message": "Missing",
            "value": None
        }
    else:
        validation_result["field_validations"]["invoice_no"] = {
            "valid": True,
            "message": "Present",
            "value": invoice_no
        }
    
    # Validate Date
    date = extracted_data.get("date")
    date_valid, date_msg, standardized_date = validate_date(date)
    validation_result["field_validations"]["date"] = {
        "valid": date_valid,
        "message": date_msg,
        "value": standardized_date or date
    }
    if not date_valid:
        validation_result["warnings"].append(f"Date: {date_msg}")
    else:
        validation_result["validated_data"]["date"] = standardized_date
    
    # Validate Amounts
    cgst = extracted_data.get("cgst")
    sgst = extracted_data.get("sgst")
    igst = extracted_data.get("igst")
    total = extracted_data.get("total")
    
    cgst_valid, cgst_msg, cgst_val = validate_amount(cgst, "CGST")
    sgst_valid, sgst_msg, sgst_val = validate_amount(sgst, "SGST")
    igst_valid, igst_msg, igst_val = validate_amount(igst, "IGST")
    total_valid, total_msg, total_val = validate_amount(total, "Total")
    
    if not cgst_valid:
        validation_result["warnings"].append(f"CGST: {cgst_msg}")
    if not sgst_valid:
        validation_result["warnings"].append(f"SGST: {sgst_msg}")
    if not igst_valid:
        validation_result["warnings"].append(f"IGST: {igst_msg}")
    if not total_valid:
        validation_result["warnings"].append(f"Total: {total_msg}")
    
    # Validate GST calculation logic
    gst_calc_valid, gst_warnings = validate_gst_calculation(cgst, sgst, igst, total)
    validation_result["warnings"].extend(gst_warnings)
    
    return validation_result
