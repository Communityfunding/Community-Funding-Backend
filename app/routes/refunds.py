"""
Refund routes — refunds recorded in the `refunds` table
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from decimal import Decimal
from datetime import datetime, timezone
from typing import List
import stripe
import os

from app.database import get_db
from app.auth import get_current_user, require_admin
from app.models.models import (
    Donation, Refund, User,
    DonationStatus, RefundStatus,
)
from app.models.schemas import RefundRequestCreate, RefundRequestResponse

router = APIRouter(prefix="/api/refunds", tags=["refunds"])

stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")


@router.post("", response_model=RefundRequestResponse, status_code=201)
async def request_refund(
    data: RefundRequestCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Admin records a refund for a donation."""
    result = await db.execute(select(Donation).where(Donation.id == data.donation_id))
    donation = result.scalar_one_or_none()
    if not donation:
        raise HTTPException(status_code=404, detail="Donation not found")
    if donation.status not in (DonationStatus.SUCCEEDED,):
        raise HTTPException(status_code=400, detail=f"Cannot refund a {donation.status.value} donation")

    if not donation.stripe_payment_intent_id:
        raise HTTPException(status_code=400, detail="No payment to refund")

    refund_params = {"payment_intent": donation.stripe_payment_intent_id}
    if data.amount:
        refund_params["amount"] = int(data.amount)

    try:
        stripe_refund = stripe.Refund.create(**refund_params)
    except stripe.error.StripeError as e:
        raise HTTPException(status_code=400, detail=f"Stripe error: {str(e)}")

    refund = Refund(
        donation_id=donation.id,
        payment_id=0,
        amount=stripe_refund.amount / 100,
        status=RefundStatus.PROCESSED.value,
    )
    db.add(refund)
    await db.flush()

    return RefundRequestResponse(
        id=refund.refund_id, donation_id=refund.donation_id,
        payment_id=refund.payment_id,
        amount=float(refund.amount) if refund.amount else None,
        status=refund.status, time_initiated=refund.time_initiated,
    )


@router.get("/my", response_model=List[RefundRequestResponse])
async def my_refund_requests(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get all refunds for donations made by the authenticated user."""
    result = await db.execute(
        select(Refund)
        .join(Donation, Refund.donation_id == Donation.id)
        .where(Donation.donor_id == user.id)
        .order_by(Refund.time_initiated.desc())
    )
    return [
        RefundRequestResponse(
            id=r.refund_id, donation_id=r.donation_id, payment_id=r.payment_id,
            amount=float(r.amount) if r.amount else None,
            status=r.status, time_initiated=r.time_initiated, time_paid=r.time_paid,
        )
        for r in result.scalars().all()
    ]
