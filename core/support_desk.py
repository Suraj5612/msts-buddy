"""Support tickets, stored by the license server (license_backend/Tickets.gs).

The server decides who the caller is from their activation; the admin sees all
tickets, everyone else only their own, and a user can have one open ticket at a
time. The checks here only give quicker feedback — the server enforces them."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime

from services.license_service import LicenseError, LicenseService

MAX_SUBJECT = 120
MAX_MESSAGE = 4000

OPEN, RESOLVED, CLOSED = "Open", "Resolved", "Closed"


class SupportError(Exception):
    """Raised with a message that can be shown to the user."""


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return None


@dataclass
class Ticket:
    id: str
    email: str
    subject: str
    status: str
    created_at: datetime | None
    updated_at: datetime | None
    last_reply_by: str                 # "user" or "admin"

    def needs_attention(self, viewer_is_admin: bool) -> bool:
        """Open, and the other side wrote last."""
        other = "user" if viewer_is_admin else "admin"
        return self.status == OPEN and self.last_reply_by == other


@dataclass
class Message:
    at: datetime | None
    sender: str                        # "user" or "admin"
    text: str


@dataclass
class TicketList:
    is_admin: bool
    tickets: list[Ticket] = field(default_factory=list)

    @property
    def open_ticket(self) -> Ticket | None:
        """A user's current open ticket, which blocks raising another."""
        if self.is_admin:
            return None
        return next((t for t in self.tickets if t.status == OPEN), None)


@dataclass
class Conversation:
    is_admin: bool
    ticket: Ticket
    messages: list[Message]
    notice: str                        # the server's confirmation text


def _ticket(data: dict) -> Ticket:
    return Ticket(
        id=str(data["id"]), email=str(data["email"]), subject=str(data["subject"]),
        status=str(data["status"]), created_at=_parse_time(data.get("createdAt", "")),
        updated_at=_parse_time(data.get("updatedAt", "")),
        last_reply_by=str(data.get("lastReplyBy", "")),
    )


class SupportDesk:
    def __init__(self, license_service: LicenseService) -> None:
        self._license = license_service

    def list_tickets(self) -> TicketList:
        result = self._request("support_list")
        return TicketList(bool(result.get("isAdmin")),
                          [_ticket(t) for t in result.get("tickets", [])])

    def open(self, ticket_id: str) -> Conversation:
        return self._conversation(self._request("support_get", ticketId=ticket_id))

    def create(self, subject: str, message: str) -> Conversation:
        subject, message = subject.strip(), message.strip()
        if not subject:
            raise SupportError("Enter a subject.")
        if len(subject) > MAX_SUBJECT:
            raise SupportError(f"Keep the subject under {MAX_SUBJECT} characters.")
        self._check_message(message)
        return self._conversation(
            self._request("support_create", subject=subject, message=message))

    def reply(self, ticket_id: str, message: str) -> Conversation:
        message = message.strip()
        self._check_message(message)
        return self._conversation(
            self._request("support_reply", ticketId=ticket_id, message=message))

    def set_status(self, ticket_id: str, status: str) -> Conversation:
        """Admin only: mark a ticket Resolved or Closed."""
        return self._conversation(
            self._request("support_status", ticketId=ticket_id, newStatus=status))

    @staticmethod
    def _check_message(message: str) -> None:
        if not message:
            raise SupportError("Write a message first.")
        if len(message) > MAX_MESSAGE:
            raise SupportError(f"Keep the message under {MAX_MESSAGE:,} characters.")

    def _request(self, action: str, **fields) -> dict:
        activation = self._license.load_activation()
        if activation is None:
            raise SupportError("Activate the app to use support tickets.")
        payload = {
            "action": action, "email": activation.email, "key": activation.key,
            "deviceId": activation.device_id, "signature": activation.signature, **fields,
        }
        try:
            result = self._license.post(payload)
        except LicenseError as e:
            raise SupportError(str(e))
        if result.get("status") == "outdated":
            raise SupportError("The support server has not been updated yet.")
        if not result.get("ok"):
            raise SupportError(result.get("message") or "The request was refused.")
        return result

    @staticmethod
    def _conversation(result: dict) -> Conversation:
        try:
            return Conversation(
                bool(result.get("isAdmin")), _ticket(result["ticket"]),
                [Message(_parse_time(m.get("at", "")), str(m.get("from", "")),
                         str(m.get("message", ""))) for m in result.get("messages", [])],
                str(result.get("message", "")),
            )
        except (KeyError, TypeError, AttributeError):
            raise SupportError("The support server sent an unexpected reply.")
