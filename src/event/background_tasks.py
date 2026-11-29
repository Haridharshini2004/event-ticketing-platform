from uuid import UUID

from fastapi import UploadFile
from fastapi_mail import ConnectionConfig, FastMail, MessageSchema, MessageType
from pydantic import EmailStr

from src.account.repositories import UserRepository
from src.core.config import settings
from src.core.db import SessionLocal
from src.core.exceptions import NotFoundException
from src.core.logger import logger
from src.event.models.reservation import Reservation
from src.event.services.ticket_pass import pass_code
from src.event.utils import generate_qr_code

conf = ConnectionConfig(
    MAIL_USERNAME=settings.MAIL_USERNAME,
    MAIL_PASSWORD=settings.MAIL_PASSWORD,
    MAIL_FROM=settings.MAIL_FROM,
    MAIL_PORT=settings.MAIL_PORT,
    MAIL_SERVER=settings.MAIL_SERVER,
    MAIL_FROM_NAME=settings.MAIL_FROM_NAME,
    MAIL_STARTTLS=settings.MAIL_STARTTLS,
    MAIL_SSL_TLS=settings.MAIL_SSL_TLS,
    USE_CREDENTIALS=settings.USE_CREDENTIALS,
    VALIDATE_CERTS=settings.VALIDATE_CERTS
)


def create_attachments(reservation_id) -> list[UploadFile]:
    """The same signed entry pass the app shows, so the emailed QR works at
    the door. One pass per reservation: check-in admits the whole booking."""
    with SessionLocal() as db:
        version = db.get(Reservation, reservation_id).pass_version
    qr_image = generate_qr_code(pass_code(reservation_id, version))
    return [UploadFile(file=qr_image, filename="ticket.png")]


def get_user_email(user_id: UUID) -> str:
    with SessionLocal() as db:
        user = UserRepository.get_user_by_id(db, user_id)
        if not user:
            raise NotFoundException("User with a given id not found.")

        return user.email


async def send_email(user_id: UUID, reservation_id) -> dict[str, str]:
    attachements = create_attachments(reservation_id)
    recipient: EmailStr = get_user_email(user_id)
    message = MessageSchema(
        subject="Your tickets",
        recipients=[recipient],
        attachments=attachements,
        body=("Thanks for your booking! Your entry pass is attached.\n"
              "Show the QR code at the door; it admits your whole booking once.\n"
              "You can also open it any time from My tickets."),
        subtype=MessageType.plain,
    )

    fm = FastMail(conf)

    await fm.send_message(message)
    logger.info(f"email has been sent to {recipient}")
    return {"message": "email has been sent"}
