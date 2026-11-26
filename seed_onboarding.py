from __future__ import annotations

"""Seed script for Dealer Onboarding PowerPoint Suite (14 Documents + 1 Upload Candidate).

Generates authentic, structure-compliant PPTX archives and indexes them into
tenant-enterprise storage for Document Library validation.
"""

import io
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import zipfile

# Ensure paths
STUDIO_DIR = Path(__file__).resolve().parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from config import STORAGE_DIR, UPLOAD_DIR
from services.document_service import document_service


def build_pptx_bytes(slides_data: list[tuple[str, list[str]]]) -> bytes:
    """Builds a valid OpenXML PowerPoint presentation archive (.pptx) in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # 1. [Content_Types].xml
        types_elem = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        ET.SubElement(types_elem, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
        ET.SubElement(types_elem, "Default", Extension="xml", ContentType="application/xml")
        ET.SubElement(types_elem, "Override", PartName="/ppt/presentation.xml", ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml")

        for idx in range(1, len(slides_data) + 1):
            ET.SubElement(
                types_elem,
                "Override",
                PartName=f"/ppt/slides/slide{idx}.xml",
                ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
            )
        zf.writestr("[Content_Types].xml", ET.tostring(types_elem, encoding="utf-8"))

        # 2. _rels/.rels
        rels_elem = ET.Element("Relationships", xmlns="http://schemas.openxmlformats.org/package/2006/relationships")
        ET.SubElement(
            rels_elem,
            "Relationship",
            Id="rId1",
            Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
            Target="ppt/presentation.xml",
        )
        zf.writestr("_rels/.rels", ET.tostring(rels_elem, encoding="utf-8"))

        # 3. ppt/presentation.xml
        pres_elem = ET.Element("p:presentation", xmlns_p="http://schemas.openxmlformats.org/presentationml/2006/main")
        zf.writestr("ppt/presentation.xml", ET.tostring(pres_elem, encoding="utf-8"))

        # 4. ppt/slides/slide{N}.xml
        for idx, (title, bullets) in enumerate(slides_data, start=1):
            sld = ET.Element(
                "p:sld",
                {
                    "xmlns:p": "http://schemas.openxmlformats.org/presentationml/2006/main",
                    "xmlns:a": "http://schemas.openxmlformats.org/drawingml/2006/main",
                },
            )
            csld = ET.SubElement(sld, "p:cSld")
            sptree = ET.SubElement(csld, "p:spTree")
            sp = ET.SubElement(sptree, "p:sp")
            txbody = ET.SubElement(sp, "p:txBody")

            # Title paragraph
            p_title = ET.SubElement(txbody, "a:p")
            r_title = ET.SubElement(p_title, "a:r")
            t_title = ET.SubElement(r_title, "a:t")
            t_title.text = title

            # Bullet paragraphs
            for b in bullets:
                p_bullet = ET.SubElement(txbody, "a:p")
                r_bullet = ET.SubElement(p_bullet, "a:r")
                t_bullet = ET.SubElement(r_bullet, "a:t")
                t_bullet.text = b

            zf.writestr(f"ppt/slides/slide{idx}.xml", ET.tostring(sld, encoding="utf-8"))

    return buf.getvalue()


ONBOARDING_PRESENTATIONS = [
    (
        "01_Dealer_Onboarding_Overview.pptx",
        [
            ("Dealer Onboarding Program Overview", ["Welcome to the Enterprise Automotive Dealer Onboarding Program.", "This system coordinates multi-tier dealer network expansions across regional operations."]),
            ("End-to-End Onboarding Stages", ["The dealer onboarding process consists of 5 mandatory stages: Stage 1 involves basic profile registration and dealer code assignment.", "Stage 2 requires KYC document submission including PAN and GSTIN certificates.", "Stage 3 conducts automated penny-drop bank account validation.", "Stage 4 performs automated credit underwriting and risk tiering.", "Stage 5 concludes with digital agreement signing via Aadhaar e-Sign."]),
            ("Regional Sales SLAs and Approval Matrix", ["Regional Sales Managers review tier-1 applications within 4 business hours.", "Credit risk officers verify audited balance sheets for limits exceeding 5 million INR."]),
        ],
    ),
    (
        "02_Dealer_KYC_Compliance.pptx",
        [
            ("Dealer KYC & Regulatory Compliance Guidelines", ["Regulatory requirements mandate complete background verification of all authorized dealership entities."]),
            ("Identity Verification Requirements", ["All authorized dealership principals must submit verified government identity documents.", "Mandatory identifiers include Individual PAN, Corporate PAN, Certificate of Incorporation, and board resolution."]),
            ("Address & Site Inspection Proofs", ["Geo-tagged showroom and service facility photographs must accompany municipal property tax receipts or registered commercial lease deeds."]),
        ],
    ),
    (
        "03_PAN_Verification_Workflow.pptx",
        [
            ("PAN Verification & NSDL Architecture", ["Centralized tax identification validation service for dealer onboarding."]),
            ("PAN Verification Changes & Direct API Integration", ["Document 03_PAN_Verification_Workflow.pptx details the updated PAN verification changes.", "Slide 2 establishes the direct NSDL API integration for instant name and status matching."]),
            ("Verification Logic & Validation Matrix", ["The system queries the central tax repository in real time.", "Active PAN cards return operating status code 'OPERATIVE' and name match scores."]),
            ("Real-Time Fuzzy Name Matching", ["Slide 4 introduces real-time fuzzy name matching with a minimum 85% Jaro-Winkler confidence threshold."]),
            ("Visual PAN Card Sample & Image OCR", ["The uploaded PAN card image undergoes optical character recognition verification:", "![pan_card_sample](/uploads/pan_card_sample.png)", "### OCR Extracted Text:\n> INCOME TAX DEPARTMENT GOVT OF INDIA PERMANENT ACCOUNT NUMBER ABCDE1234F"]),
            ("OCR Anti-Tampering Cross-Checks", ["Slide 6 adds optical character recognition (OCR) cross-checks against the uploaded PAN card image to prevent document tampering."]),
        ],
    ),
    (
        "04_Bank_Account_Validation_Penny_Drop.pptx",
        [
            ("Automated Penny Drop Account Verification", ["Automated payment clearing and escrow verification flow."]),
            ("Instant NPCI IMPS Validation", ["To verify bank credentials, an automated 1 INR penny drop is routed through NPCI IMPS gateway.", "Account holder name returned by beneficiary bank must match dealership name."]),
            ("Bank Validation Exceptions & Fallbacks", ["If penny drop fails due to bank timeout, bank statement PDF with IFSC branch confirmation is routed to human operations queue."]),
        ],
    ),
    (
        "05_GSTIN_Authentication_Rules.pptx",
        [
            ("GSTIN Portal Integration and State Rules", ["Tax compliance verification across territorial jurisdictions."]),
            ("State-wise Tax Jurisdiction Matching", ["Every dealership location must hold a valid 15-digit GSTIN corresponding to the showroom's operating state.", "Active registration status is validated via GST portal API."]),
        ],
    ),
    (
        "06_Digital_Agreement_Signing.pptx",
        [
            ("Digital Dealership Agreement & Aadhaar e-Sign", ["Legally binding paperless contract execution for dealerships."]),
            ("Electronic Stamp Duty & Legal Enforceability", ["Dealer master agreements are dynamically stamped using state-specific digital e-stamping.", "Principals execute binding execution via UIDAI Aadhaar e-Sign OTP."]),
        ],
    ),
    (
        "07_Credit_Assessment_Limits.pptx",
        [
            ("Automated Credit Scoring & Inventory Limits", ["Underwriting engine calculating inventory financing quotas."]),
            ("Credit Underwriting Model", ["Dealership inventory financing limits are determined by automated scoring model analyzing 3 years audited financials, CIBIL commercial rank, and projected monthly car unit volume."]),
        ],
    ),
    (
        "08_ERP_Integration_Architecture.pptx",
        [
            ("SAP & Oracle ERP Synchronization", ["Enterprise resource planning back-office dispatch architecture."]),
            ("Master Data Synchronization Flow", ["Upon final approval, the dealer master profile is dispatched via Kafka event stream to central SAP S/4HANA ERP for vendor code generation."]),
        ],
    ),
    (
        "09_Legacy_vs_New_Journey_Comparison.pptx",
        [
            ("Onboarding Journey Modernization: Legacy vs New", ["Quantitative and operational comparison between manual paper processes and digital workflows."]),
            ("Comparative Analysis of Onboarding Journeys", ["In the old onboarding journey, dealer registration required physical paperwork, branch visits, manual signature verification, and took 7 to 10 business days.", "In the new onboarding journey, the entire workflow is 100% digital, utilizing automated PAN OCR verification, instant penny-drop bank checks, and real-time Aadhaar e-Sign, reducing the complete turnaround time from 7 days to under 15 minutes."]),
            ("Performance & Drop-off Metric Reductions", ["Turnaround time reduced by 98% from 7 days to 15 minutes.", "Applicant drop-off decreased from 42% in legacy flow to less than 4% under the digital mobile-first responsive portal."]),
        ],
    ),
    (
        "10_API_Gateway_Specification.pptx",
        [
            ("Enterprise API Gateway v2 Specifications", ["Architectural specifications for developer integration endpoints."]),
            ("Core API Changes & Asynchronous Endpoints", ["The required API changes migrate legacy v1 REST endpoints to v2 OpenAPI 3.1 specifications.", "Specifically, POST /api/v2/dealers/onboard replaces the synchronous monolith endpoint with an asynchronous event-driven workflow."]),
            ("Security, HMAC Signatures & Rate Limiting", ["Webhook notification payloads now require HMAC-SHA256 signature verification in the X-Dealer-Signature header.", "Rate limiting thresholds are updated to 500 requests per minute per tenant."]),
        ],
    ),
    (
        "11_Webhook_Notification_Service.pptx",
        [
            ("Real-Time Event Webhook Notification Architecture", ["Asynchronous event delivery to third-party dealer management systems."]),
            ("Event Subscriptions & Retries", ["Dealership partner ERPs receive instant status events for KYC_APPROVED, CREDIT_LINE_GRANTED, and CONTRACT_EXECUTED with exponential backoff retries."]),
        ],
    ),
    (
        "12_Field_Audit_Inspection_Flow.pptx",
        [
            ("Mobile Field Audit & Physical Showroom Inspection", ["On-ground physical showroom inspection guidelines."]),
            ("Inspector App Geofencing & Photo Capture", ["Field engineers complete mandatory showroom physical verification using GPS-geofenced mobile checklists verifying spare parts inventory and workshop bays."]),
        ],
    ),
    (
        "13_Dealer_Portal_UI_Components.pptx",
        [
            ("Dealer Self-Service Portal & Design System", ["Frontend architecture and client components."]),
            ("Responsive Document Upload Dropzone", ["The dealer self-service portal provides drag-and-drop document upload with real-time validation, optical character recognition preview, and instant error feedback."]),
        ],
    ),
    (
        "14_Security_Token_Lifecycle.pptx",
        [
            ("Cryptographic Authentication & Role-Based Access", ["Identity management and token security standards."]),
            ("Token Scoping & Revocation Policies", ["Dealer portal sessions authenticate via cryptographically random Bearer tokens with 24-hour TTL, immediate rotation upon privilege escalation, and zero plaintext token logging."]),
        ],
    ),
]

UPLOAD_CANDIDATE_15 = (
    "15_Dealer_Settlement_and_Payouts.pptx",
    [
        ("Dealer Settlement & Daily Payout Architecture", ["Financial disbursement, escrow management, and automated daily clearing."]),
        ("Settlement Cycle & Cutoff Windows", ["Daily settlement cutoff occurs at 18:00 IST.", "Transactions processed before the cutoff window are disbursed via automated NACH and NEFT clearing."]),
        ("Fraud Detection & Anomaly Rules", ["The automated payout engine cross-references transaction volume against 90-day moving averages to prevent anomalous disbursements.", "What are the fraud prevention thresholds for dealer disbursements? Moving average threshold is set to 2.5 sigma."]),
        ("Reconciliation Dashboard & Accounting Ledger", ["Every disbursed payout generates an immutable double-entry transaction record in the general ledger.", "Reconciliation dashboard provides drill-down by settlement batch and dealer ID."]),
        ("Regulatory Compliance & Escrow Mandates", ["All nodal escrow accounts strictly adhere to central bank reserve guidelines.", "![payout_diagram](/uploads/payout_diagram.png)", "### OCR Extracted Text:\n> SETTLEMENT NODE DIRECT ESCROW DISBURSEMENT"]),
    ],
)


def seed_tenant(tenant_id: str = "tenant-enterprise") -> None:
    """Seeds the 14 PowerPoint documents into tenant storage."""
    print(f"[SEED] Initializing 14 PowerPoint documents for tenant '{tenant_id}'...")
    document_service._ensure_tenant_resources(tenant_id)

    # Clear previous documents for a clean, deterministic 14-document state
    lock_file = STORAGE_DIR / tenant_id / ".documents.lock"
    if lock_file.exists():
        try:
            lock_file.unlink()
        except Exception:
            pass

    doc_file = STORAGE_DIR / tenant_id / "documents.json"
    if doc_file.exists():
        doc_file.unlink()

    with document_service._lock:
        document_service._documents[tenant_id].clear()
        document_service._chunks[tenant_id].clear()
        document_service._tables[tenant_id].clear()
        if tenant_id in document_service.vector_stores:
            document_service.vector_stores[tenant_id]._records.clear()
        if tenant_id in document_service.bm25_indices:
            document_service.bm25_indices[tenant_id] = document_service.bm25_indices[tenant_id].__class__()

    # Ingest the 14 presentations
    for filename, slides in ONBOARDING_PRESENTATIONS:
        pptx_bytes = build_pptx_bytes(slides)
        # Also stage file in uploads
        upload_path = UPLOAD_DIR / filename
        upload_path.write_bytes(pptx_bytes)

        doc = document_service.ingest_document(
            filename=filename,
            content="",
            tenant_id=tenant_id,
            file_bytes=pptx_bytes,
        )
        print(f"  ✓ Indexed: {filename} ({doc.chunks_count} chunks)")

    # Generate the 15th document in data/uploads ready for test upload
    filename_15, slides_15 = UPLOAD_CANDIDATE_15
    pptx_bytes_15 = build_pptx_bytes(slides_15)
    candidate_path = UPLOAD_DIR / filename_15
    candidate_path.write_bytes(pptx_bytes_15)
    print(f"[SEED] Staged 15th document for upload testing at: {candidate_path}")

    # Verify count
    docs = document_service.list_documents(tenant_id)
    print(f"[SEED] Verification: Tenant '{tenant_id}' now contains exactly {len(docs)} documents.")


if __name__ == "__main__":
    seed_tenant("tenant-enterprise")
