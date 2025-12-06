from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Boolean, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime
import hashlib

# Database setup
DATABASE_URL = "sqlite:///./invoices.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Invoice Model
class Invoice(Base):
    __tablename__ = "invoices"
    
    id = Column(Integer, primary_key=True, index=True)
    
    # Extracted fields
    gstin = Column(String(15), index=True)
    invoice_no = Column(String(100), index=True)
    date = Column(String(20))
    cgst = Column(String(20))
    sgst = Column(String(20))
    igst = Column(String(20))
    total = Column(String(20))
    
    # Metadata
    confidence_score = Column(Float)
    processing_method = Column(String(50))
    raw_text = Column(Text)
    
    # Validation flags
    is_gstin_valid = Column(Boolean, default=False)
    is_duplicate = Column(Boolean, default=False)
    validation_errors = Column(Text)
    
    # Audit fields
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Hash for duplicate detection
    invoice_hash = Column(String(64), unique=True, index=True)

# Create tables
Base.metadata.create_all(bind=engine)

# Database helper functions
def get_db():
    """Get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def generate_invoice_hash(gstin: str, invoice_no: str) -> str:
    """Generate unique hash for duplicate detection"""
    if not gstin or not invoice_no:
        return None
    
    hash_string = f"{gstin}_{invoice_no}".lower()
    return hashlib.sha256(hash_string.encode()).hexdigest()

def check_duplicate(db, gstin: str, invoice_no: str) -> bool:
    """Check if invoice already exists"""
    if not gstin or not invoice_no:
        return False
    
    invoice_hash = generate_invoice_hash(gstin, invoice_no)
    existing = db.query(Invoice).filter(Invoice.invoice_hash == invoice_hash).first()
    return existing is not None

def get_duplicate_invoice(db, gstin: str, invoice_no: str):
    """Get existing duplicate invoice"""
    if not gstin or not invoice_no:
        return None
    
    invoice_hash = generate_invoice_hash(gstin, invoice_no)
    return db.query(Invoice).filter(Invoice.invoice_hash == invoice_hash).first()
