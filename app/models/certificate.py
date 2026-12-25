"""
models/certificate.py — CertificateBatch & Certificate models
===============================================================
A batch moves through these states:

    draft ──(generate)──▶ queued ──▶ processing ──▶ done
                                         │
                                         └──────▶ failed (retryable)

All workflow state lives in the database (never in the session), so
several tabs, a crashed worker or a restarted server never lose work.

Files live under STORAGE_DIR/<user_id>/<batch_id>/:
    _template.png    normalised template (RGB PNG)
    _source.xlsx|csv participant data, deleted after generation
    <cert_id>.png    one image per certificate
    <cert_id>.pdf    only when the batch output format is PDF
"""

import uuid

from app.models.database import db, UUIDType, JSONType, utcnow

BATCH_STATUSES = ("draft", "queued", "processing", "done", "failed")
EMAIL_STATUSES = ("none", "queued", "sent", "failed")
OUTPUT_FORMATS = ("png", "pdf")


class CertificateBatch(db.Model):
    __tablename__ = "certificate_batches"

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    user_id = db.Column(
        UUIDType,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(120), nullable=True)
    # Original (sanitised) filename of the uploaded template, for display.
    template_filename = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="draft", server_default="done", index=True)
    layout = db.Column(JSONType, nullable=True)
    output_format = db.Column(db.String(8), nullable=False, default="png", server_default="png")
    # Paths relative to STORAGE_DIR.
    template_path = db.Column(db.String(500), nullable=True)
    source_path = db.Column(db.String(500), nullable=True)
    source_headers = db.Column(JSONType, nullable=True)
    source_row_count = db.Column(db.Integer, nullable=True)
    progress_done = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    progress_total = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=True)
    is_deleted = db.Column(db.Boolean, default=False, server_default="false", nullable=False)

    certificates = db.relationship(
        "Certificate",
        backref="batch",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )

    @property
    def display_name(self) -> str:
        return self.name or "Untitled batch"

    @property
    def is_active(self) -> bool:
        return self.status in ("queued", "processing")

    def __repr__(self) -> str:
        return f"<CertificateBatch {self.id} {self.status}>"


class Certificate(db.Model):
    __tablename__ = "certificates"

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    batch_id = db.Column(
        UUIDType,
        db.ForeignKey("certificate_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        UUIDType,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Data row this certificate came from; makes generation resumable.
    row_index = db.Column(db.Integer, nullable=True)
    participant_name = db.Column(db.String(200), nullable=False)
    # Values of every text field, in layout order.
    fields = db.Column(JSONType, nullable=True)
    # Relative path of the PNG under STORAGE_DIR.
    file_path = db.Column(db.String(500), nullable=False)
    verification_code = db.Column(UUIDType, default=uuid.uuid4, unique=True, nullable=False, index=True)
    recipient_email = db.Column(db.String(254), nullable=True)
    email_status = db.Column(db.String(16), nullable=False, default="none", server_default="none")
    email_error = db.Column(db.String(300), nullable=True)
    emailed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_reason = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def pdf_path(self) -> str:
        """Relative path of the PDF twin (exists only for PDF batches)."""
        base, _ = self.file_path.rsplit(".", 1)
        return base + ".pdf"

    def __repr__(self) -> str:
        return f"<Certificate {self.verification_code}>"


db.Index("uq_certificates_batch_row", Certificate.batch_id, Certificate.row_index, unique=True)
