from fastapi import FastAPI, UploadFile, File, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import pytesseract
from PIL import Image, ImageEnhance
import io
import re
import cv2
import numpy as np
from pathlib import Path
from typing import List

# Import our modules
from database import get_db, Invoice, generate_invoice_hash, check_duplicate, get_duplicate_invoice
from validation import validate_invoice_data

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"]
)

def preprocess_image_advanced(image):
    """
    Advanced image preprocessing for better OCR accuracy
    Returns multiple preprocessed versions of the image
    """
    # Convert PIL Image to OpenCV format
    img_array = np.array(image)
    
    # Convert to grayscale if not already
    if len(img_array.shape) == 3:
        gray = cv2.cvtColor(img_array, cv2.COLOR_RGB2GRAY)
    else:
        gray = img_array
    
    preprocessed_images = []
    
    # Method 1: Denoising + Adaptive Threshold
    denoised = cv2.fastNlMeansDenoising(gray, None, 10, 7, 21)
    adaptive_thresh = cv2.adaptiveThreshold(
        denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
    )
    preprocessed_images.append(('adaptive_threshold', adaptive_thresh))
    
    # Method 2: Otsu's Binarization
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    preprocessed_images.append(('otsu', otsu))
    
    # Method 3: Morphological operations
    kernel = np.ones((1, 1), np.uint8)
    morph = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
    morph = cv2.threshold(morph, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    preprocessed_images.append(('morphological', morph))
    
    # Method 4: Contrast enhancement + Sharpening
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    kernel_sharp = np.array([[-1,-1,-1], [-1,9,-1], [-1,-1,-1]])
    sharpened = cv2.filter2D(enhanced, -1, kernel_sharp)
    preprocessed_images.append(('enhanced_sharp', sharpened))
    
    return preprocessed_images

def correct_image_rotation(image):
    """
    Detect and correct image rotation using OCR orientation detection
    """
    try:
        # Try to detect orientation
        osd = pytesseract.image_to_osd(image)
        rotation = int(re.search(r'Rotate: (\d+)', osd).group(1))
        
        if rotation != 0:
            # Rotate image
            img_array = np.array(image)
            if rotation == 90:
                rotated = cv2.rotate(img_array, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif rotation == 180:
                rotated = cv2.rotate(img_array, cv2.ROTATE_180)
            elif rotation == 270:
                rotated = cv2.rotate(img_array, cv2.ROTATE_90_CLOCKWISE)
            else:
                return image
            return Image.fromarray(rotated)
    except:
        pass
    
    return image

def extract_gst_fields(text):
    """
    Extract GST invoice fields with confidence scoring
    """
    # Extract GSTIN (15-character alphanumeric code)
    gstin = re.search(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b", text)
    
    # Extract Invoice Number
    invoice = re.search(r"(Invoice|Inv|Bill)\s*(No|Number|#)?[:\s]*([A-Z0-9/-]+)", text, re.I)
    
    # Extract Date (multiple formats)
    date = re.search(r"(Date|Dated)?[:\s]*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})", text, re.I)
    
    # Extract Tax Components
    cgst = re.search(r"CGST[:\s@]*(?:[\d.]+%)?[:\s]*(?:Rs\.?|₹)?\s*([\d,]+\.?\d*)", text, re.I)
    sgst = re.search(r"SGST[:\s@]*(?:[\d.]+%)?[:\s]*(?:Rs\.?|₹)?\s*([\d,]+\.?\d*)", text, re.I)
    igst = re.search(r"IGST[:\s@]*(?:[\d.]+%)?[:\s]*(?:Rs\.?|₹)?\s*([\d,]+\.?\d*)", text, re.I)
    
    # Extract Total Amount
    total = re.search(r"(Total|Grand Total|Net Amount|Amount)[:\s]*(?:Rs\.?|₹)?\s*([\d,]+\.?\d*)", text, re.I)

    return {
        "gstin": gstin.group(0) if gstin else None,
        "invoice_no": invoice.group(3) if invoice else None,
        "date": date.group(2) if date else None,
        "cgst": cgst.group(1).replace(',', '') if cgst else None,
        "sgst": sgst.group(1).replace(',', '') if sgst else None,
        "igst": igst.group(1).replace(',', '') if igst else None,
        "total": total.group(2).replace(',', '') if total else None,
    }

def calculate_confidence_score(extracted_data):
    """
    Calculate confidence score based on extracted fields
    """
    total_fields = 7
    found_fields = sum(1 for v in extracted_data.values() if v is not None)
    return round((found_fields / total_fields) * 100, 2)

def merge_extraction_results(results):
    """
    Merge multiple extraction results, preferring non-null values
    """
    merged = {
        "gstin": None,
        "invoice_no": None,
        "date": None,
        "cgst": None,
        "sgst": None,
        "igst": None,
        "total": None,
    }
    
    for result in results:
        for key, value in result.items():
            if value is not None and merged[key] is None:
                merged[key] = value
    
    return merged

@app.post("/jsw/upload")
async def upload_invoice(file: UploadFile = File(...), db: Session = Depends(get_db)):
    try:
        # Validate file type
        if not file.content_type.startswith('image/'):
            return {"status": "error", "message": "Only image files are allowed"}
        
        # Read and validate file size (max 10MB)
        img_bytes = await file.read()
        if len(img_bytes) > 10 * 1024 * 1024:
            return {"status": "error", "message": "File size exceeds 10MB limit"}
        
        # Open image
        img = Image.open(io.BytesIO(img_bytes))
        
        # Step 1: Correct rotation if needed
        img = correct_image_rotation(img)
        
        # Step 2: Get multiple preprocessed versions
        preprocessed_images = preprocess_image_advanced(img)
        
        # Step 3: Run OCR on each preprocessed version
        extraction_results = []
        ocr_texts = []
        
        for method_name, processed_img in preprocessed_images:
            try:
                # Convert numpy array back to PIL Image for pytesseract
                pil_img = Image.fromarray(processed_img)
                
                # Run OCR with custom config for better accuracy
                custom_config = r'--oem 3 --psm 6'
                text = pytesseract.image_to_string(pil_img, config=custom_config)
                
                if text.strip():
                    ocr_texts.append({
                        "method": method_name,
                        "text": text,
                        "length": len(text)
                    })
                    
                    # Extract fields from this OCR result
                    extracted = extract_gst_fields(text)
                    extraction_results.append(extracted)
            except Exception as e:
                print(f"OCR failed for method {method_name}: {str(e)}")
                continue
        
        if not extraction_results:
            return {"status": "error", "message": "No text detected in image. Please ensure the invoice is clear and well-lit."}
        
        # Step 4: Merge results from all methods (prefer non-null values)
        final_data = merge_extraction_results(extraction_results)
        
        # Step 5: Calculate confidence score
        confidence = calculate_confidence_score(final_data)
        
        # Step 6: Get the best OCR text (longest one usually has most content)
        best_ocr = max(ocr_texts, key=lambda x: x['length']) if ocr_texts else None
        
        # Step 7: Validate extracted data
        validation_result = validate_invoice_data(final_data)
        
        # Step 8: Check for duplicates
        is_duplicate = False
        duplicate_info = None
        if final_data.get("gstin") and final_data.get("invoice_no"):
            is_duplicate = check_duplicate(db, final_data["gstin"], final_data["invoice_no"])
            if is_duplicate:
                duplicate_invoice = get_duplicate_invoice(db, final_data["gstin"], final_data["invoice_no"])
                duplicate_info = {
                    "found": True,
                    "previous_submission": duplicate_invoice.created_at.strftime("%d/%m/%Y %H:%M:%S"),
                    "invoice_id": duplicate_invoice.id
                }
        
        # Step 9: Save to database (even if duplicate, for audit trail)
        invoice_hash = generate_invoice_hash(final_data.get("gstin"), final_data.get("invoice_no"))
        
        new_invoice = Invoice(
            gstin=final_data.get("gstin"),
            invoice_no=final_data.get("invoice_no"),
            date=validation_result.get("validated_data", {}).get("date") or final_data.get("date"),
            cgst=final_data.get("cgst"),
            sgst=final_data.get("sgst"),
            igst=final_data.get("igst"),
            total=final_data.get("total"),
            confidence_score=confidence,
            processing_method=best_ocr['method'] if best_ocr else None,
            raw_text=best_ocr['text'] if best_ocr else "",
            is_gstin_valid=validation_result["field_validations"].get("gstin", {}).get("valid", False),
            is_duplicate=is_duplicate,
            validation_errors="; ".join(validation_result["errors"] + validation_result["warnings"]) if validation_result["errors"] or validation_result["warnings"] else None,
            invoice_hash=invoice_hash
        )
        
        try:
            db.add(new_invoice)
            db.commit()
            db.refresh(new_invoice)
            invoice_id = new_invoice.id
        except Exception as db_error:
            db.rollback()
            print(f"Database error: {str(db_error)}")
            invoice_id = None
        
        return {
            "status": "success",
            "extracted": final_data,
            "confidence_score": confidence,
            "validation": validation_result,
            "duplicate_check": duplicate_info or {"found": False},
            "processing_info": {
                "methods_used": len(preprocessed_images),
                "successful_extractions": len(extraction_results),
                "best_method": best_ocr['method'] if best_ocr else None,
                "rotation_corrected": True
            },
            "invoice_id": invoice_id,
            "raw_text": best_ocr['text'] if best_ocr else ""
        }
    
    
    except Exception as e:
        return {"status": "error", "message": f"Processing failed: {str(e)}"}

# Get all invoices
@app.get("/jsw/invoices")
async def get_invoices(skip: int = 0, limit: int = 50, db: Session = Depends(get_db)):
    """Get all invoices with pagination"""
    invoices = db.query(Invoice).order_by(Invoice.created_at.desc()).offset(skip).limit(limit).all()
    total = db.query(Invoice).count()
    
    return {
        "status": "success",
        "total": total,
        "invoices": [{
            "id": inv.id,
            "gstin": inv.gstin,
            "invoice_no": inv.invoice_no,
            "date": inv.date,
            "total": inv.total,
            "confidence_score": inv.confidence_score,
            "is_duplicate": inv.is_duplicate,
            "is_gstin_valid": inv.is_gstin_valid,
            "created_at": inv.created_at.strftime("%d/%m/%Y %H:%M:%S")
        } for inv in invoices]
    }

# Search invoices
@app.get("/jsw/invoices/search")
async def search_invoices(
    gstin: str = None,
    invoice_no: str = None,
    db: Session = Depends(get_db)
):
    """Search invoices by GSTIN or invoice number"""
    query = db.query(Invoice)
    
    if gstin:
        query = query.filter(Invoice.gstin.contains(gstin))
    if invoice_no:
        query = query.filter(Invoice.invoice_no.contains(invoice_no))
    
    invoices = query.order_by(Invoice.created_at.desc()).limit(50).all()
    
    return {
        "status": "success",
        "count": len(invoices),
        "invoices": [{
            "id": inv.id,
            "gstin": inv.gstin,
            "invoice_no": inv.invoice_no,
            "date": inv.date,
            "cgst": inv.cgst,
            "sgst": inv.sgst,
            "igst": inv.igst,
            "total": inv.total,
            "confidence_score": inv.confidence_score,
            "is_duplicate": inv.is_duplicate,
            "is_gstin_valid": inv.is_gstin_valid,
            "validation_errors": inv.validation_errors,
            "created_at": inv.created_at.strftime("%d/%m/%Y %H:%M:%S")
        } for inv in invoices]
    }

# Get single invoice
@app.get("/jsw/invoices/{invoice_id}")
async def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    """Get detailed invoice by ID"""
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    
    if not invoice:
        return {"status": "error", "message": "Invoice not found"}
    
    return {
        "status": "success",
        "invoice": {
            "id": invoice.id,
            "gstin": invoice.gstin,
            "invoice_no": invoice.invoice_no,
            "date": invoice.date,
            "cgst": invoice.cgst,
            "sgst": invoice.sgst,
            "igst": invoice.igst,
            "total": invoice.total,
            "confidence_score": invoice.confidence_score,
            "processing_method": invoice.processing_method,
            "is_gstin_valid": invoice.is_gstin_valid,
            "is_duplicate": invoice.is_duplicate,
            "validation_errors": invoice.validation_errors,
            "raw_text": invoice.raw_text,
            "created_at": invoice.created_at.strftime("%d/%m/%Y %H:%M:%S"),
            "updated_at": invoice.updated_at.strftime("%d/%m/%Y %H:%M:%S")
        }
    }

# Get statistics
@app.get("/jsw/stats")
async def get_statistics(db: Session = Depends(get_db)):
    """Get processing statistics"""
    from sqlalchemy import func
    from datetime import datetime, timedelta
    
    total_invoices = db.query(Invoice).count()
    today = datetime.now().date()
    today_count = db.query(Invoice).filter(func.date(Invoice.created_at) == today).count()
    
    # This month
    first_day_month = today.replace(day=1)
    month_count = db.query(Invoice).filter(Invoice.created_at >= first_day_month).count()
    
    # Duplicates
    duplicate_count = db.query(Invoice).filter(Invoice.is_duplicate == True).count()
    
    # Average confidence
    avg_confidence = db.query(func.avg(Invoice.confidence_score)).scalar() or 0
    
    return {
        "status": "success",
        "stats": {
            "total_invoices": total_invoices,
            "today": today_count,
            "this_month": month_count,
            "duplicates": duplicate_count,
            "average_confidence": round(avg_confidence, 2)
        }
    }

