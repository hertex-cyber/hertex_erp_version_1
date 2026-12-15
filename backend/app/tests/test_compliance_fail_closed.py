"""Regression tests for fail-closed statutory provider boundaries."""

from uuid import uuid4

import pytest

from app.core.exceptions import ConflictError
from app.modules.finance.compliance_service import file_gst_return, generate_e_invoice


@pytest.mark.asyncio
async def test_gst_return_cannot_be_marked_filed_without_provider_acceptance():
    with pytest.raises(ConflictError, match="Live GST filing is not configured"):
        await file_gst_return(
            None, None, uuid4(), acknowledgement_number="USER-SUPPLIED-ACK"
        )


@pytest.mark.asyncio
async def test_e_invoice_cannot_claim_irn_without_live_irp_provider():
    with pytest.raises(ConflictError, match="Live GST IRP submission is not configured"):
        await generate_e_invoice(None, None, uuid4())
