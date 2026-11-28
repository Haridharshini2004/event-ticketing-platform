import uuid

from pydantic import BaseModel, Field


class RazorpayOrderResponseSchema(BaseModel):
    """Everything the frontend passes to Razorpay Checkout."""
    reservation_id: uuid.UUID
    order_id: str
    amount: int = Field(description="In the currency's smallest unit (paise).")
    currency: str
    key_id: str


class RazorpayVerifySchema(BaseModel):
    """The three fields Checkout's success handler receives."""
    razorpay_order_id: str = Field(max_length=64)
    razorpay_payment_id: str = Field(max_length=64)
    razorpay_signature: str = Field(max_length=128)
