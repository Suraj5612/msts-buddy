from __future__ import annotations
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.support_desk import (
    CLOSED, MAX_SUBJECT, OPEN, RESOLVED, Conversation, Message, SupportError, Ticket,
    TicketList,
)
from services.settings_service import SettingsService
from ui import theme
from ui.widgets import BusyOverlay, Card, InfoBar, SectionTitle, Worker, make_table

_STATUS_COLORS = {OPEN: theme.WARNING, RESOLVED: theme.SUCCESS, CLOSED: theme.TEXT_MUTED}
_FILTERS = [("All tickets", None), (OPEN, OPEN), (RESOLVED, RESOLVED), (CLOSED, CLOSED)]


def _when(value: datetime | None) -> str:
    return value.strftime("%d %b %Y, %H:%M") if value else ""


def _muted(text: str = "", size: int = 11) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: {size}px;")
    label.setWordWrap(True)
    return label


class _Bubble(QFrame):
    """One message of a ticket. The viewer's own messages sit on the right."""

    def __init__(self, message: Message, author: str, own: bool) -> None:
        super().__init__()
        self.setObjectName("bubble")
        background = theme.SELECTION if own else theme.SURFACE2
        self.setStyleSheet(f"""
            QFrame#bubble {{ background-color: {background}; border-radius: 10px;
                             border: 1px solid {theme.BORDER}; }}
            QLabel {{ background: transparent; }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(4)
        head = _muted(f"{author}  ·  {_when(message.at)}")
        body = QLabel(message.text)
        body.setTextFormat(Qt.TextFormat.PlainText)   # never render a message as HTML
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(head)
        lay.addWidget(body)


class SupportPage(QWidget):
    """Support tickets. Users raise one ticket at a time and chat on it; the
    admin sees every ticket, replies, and marks it resolved or closed."""

    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._desk = None
        self._worker: Worker | None = None
        self._busy = False
        self._listing: TicketList | None = None
        self._conversation: Conversation | None = None
        self._selected_id = ""
        self._build_ui()
        self._show_placeholder("Select a ticket to read it.")
        self._update_controls()

    def set_support_desk(self, desk) -> None:
        self._desk = desk
        self._update_controls()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not event.spontaneous():
            self.refresh()          # pick up new replies each time it is opened

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(SectionTitle(
            "Support", "Raise a ticket for a bug or question and follow the replies here"), 1)
        self._role_lbl = QLabel("Admin")
        self._role_lbl.setObjectName("badge_warning")
        self._role_lbl.hide()
        header.addWidget(self._role_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._refresh_btn = QPushButton("⟳  Refresh")
        self._refresh_btn.clicked.connect(self.refresh)
        header.addWidget(self._refresh_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._new_btn = QPushButton("＋  New Ticket")
        self._new_btn.setObjectName("primary")
        self._new_btn.clicked.connect(self._show_new_form)
        header.addWidget(self._new_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        self._banner = InfoBar("")
        self._banner.hide()
        root.addWidget(self._banner)

        body = QWidget()
        columns = QHBoxLayout(body)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(16)
        columns.addWidget(self._build_list_card(), 2)
        columns.addWidget(self._build_detail_card(), 3)
        root.addWidget(body, 1)
        # Covers both cards while the ticket list loads from the server.
        self._page_overlay = BusyOverlay(body)

        contact = QLabel(
            "Urgent? WhatsApp (DM only, please do not call): <b>8596050740</b>"
            "  ·  Email: <a href='mailto:surajkumarjena.222@gmail.com' "
            f"style='color:{theme.ACCENT_HOVER};'>surajkumarjena.222@gmail.com</a>")
        contact.setTextFormat(Qt.TextFormat.RichText)
        contact.setOpenExternalLinks(True)
        contact.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        contact.setAlignment(Qt.AlignmentFlag.AlignCenter)
        contact.setWordWrap(True)
        contact.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        root.addWidget(contact)

    def _build_list_card(self) -> Card:
        card = Card("Tickets")
        self._count_lbl = _muted()
        card.header.addWidget(self._count_lbl)

        filters = QHBoxLayout()
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search tickets…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._fill_list)
        self._filter_cb = QComboBox()
        for label, status in _FILTERS:
            self._filter_cb.addItem(label, status)
        self._filter_cb.currentIndexChanged.connect(self._fill_list)
        filters.addWidget(self._search, 1)
        filters.addWidget(self._filter_cb)
        card.body.addLayout(filters)

        table = make_table(["Ticket", "Subject", "Status"])
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().setDefaultSectionSize(50)
        table.setWordWrap(True)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = table.horizontalHeader()
        for column, width in ((0, 70), (2, 100)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        table.itemSelectionChanged.connect(self._on_row_selected)
        self._table = table
        card.body.addWidget(table, 1)

        self._list_empty = _muted(size=13)
        self._list_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card.body.addWidget(self._list_empty, 1)
        return card

    def _build_detail_card(self) -> Card:
        card = Card("Conversation")
        self._resolve_btn = QPushButton("✓  Mark Resolved")
        self._resolve_btn.clicked.connect(lambda: self._change_status(RESOLVED))
        self._close_btn = QPushButton("Close Ticket")
        self._close_btn.clicked.connect(lambda: self._change_status(CLOSED))
        card.header.addWidget(self._resolve_btn)
        card.header.addWidget(self._close_btn)

        self._detail = QStackedWidget()
        # Panes inside the card take its colour rather than the window's.
        self._detail.setStyleSheet(
            "QStackedWidget, QScrollArea, QWidget#pane { background: transparent; }")
        self._placeholder = _muted(size=13)
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._detail.addWidget(self._placeholder)
        self._detail.addWidget(self._build_conversation_view())
        self._detail.addWidget(self._build_new_form())
        card.body.addWidget(self._detail, 1)
        # Shown over the conversation while a reply / ticket / status change saves.
        self._overlay = BusyOverlay(card)
        return card

    def _build_conversation_view(self) -> QWidget:
        view = QWidget()
        view.setObjectName("pane")
        lay = QVBoxLayout(view)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self._subject_lbl = QLabel()
        self._subject_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._subject_lbl.setWordWrap(True)
        self._subject_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        self._meta_lbl = _muted()
        self._meta_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._meta_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._subject_lbl)
        lay.addWidget(self._meta_lbl)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setObjectName("pane")
        lay.addWidget(self._scroll, 1)

        self._reply_box = QPlainTextEdit()
        self._reply_box.setPlaceholderText("Write a reply…")
        self._reply_box.setFixedHeight(80)
        self._reply_box.textChanged.connect(self._update_controls)
        lay.addWidget(self._reply_box)

        row = QHBoxLayout()
        self._reply_hint = _muted()
        self._send_btn = QPushButton("Send Reply")
        self._send_btn.setObjectName("primary")
        self._send_btn.clicked.connect(self._send_reply)
        row.addWidget(self._reply_hint, 1)
        row.addWidget(self._send_btn)
        lay.addLayout(row)
        return view

    def _build_new_form(self) -> QWidget:
        form = QWidget()
        form.setObjectName("pane")
        lay = QVBoxLayout(form)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(_muted("Subject"))
        self._new_subject = QLineEdit()
        self._new_subject.setMaxLength(MAX_SUBJECT)
        self._new_subject.setPlaceholderText("A short summary of the problem")
        self._new_subject.setMinimumHeight(34)
        self._new_subject.textChanged.connect(self._update_controls)
        lay.addWidget(self._new_subject)
        lay.addWidget(_muted("Message"))
        self._new_message = QPlainTextEdit()
        self._new_message.setPlaceholderText(
            "What happened, what you expected, and the route / activity / consist involved.")
        self._new_message.textChanged.connect(self._update_controls)
        lay.addWidget(self._new_message, 1)
        lay.addWidget(_muted(
            "You can have one open ticket at a time. Another can be raised once this one "
            "is resolved or closed."))
        row = QHBoxLayout()
        row.addStretch()
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.clicked.connect(self._cancel_new)
        self._create_btn = QPushButton("Submit Ticket")
        self._create_btn.setObjectName("primary")
        self._create_btn.clicked.connect(self._create_ticket)
        row.addWidget(self._cancel_btn)
        row.addWidget(self._create_btn)
        lay.addLayout(row)
        return form

    # ── State ─────────────────────────────────────────────────────────────

    @property
    def _is_admin(self) -> bool:
        return bool(self._listing and self._listing.is_admin)

    def _known_role(self) -> bool | None:
        """Admin or not: from the server once tickets are listed, before that
        from the last visit (None on the very first one)."""
        if self._listing is not None:
            return self._listing.is_admin
        return SettingsService.instance().get("support_is_admin")

    def _view(self) -> int:
        return self._detail.currentIndex()      # 0 placeholder, 1 ticket, 2 new form

    def _update_controls(self) -> None:
        ready = self._desk is not None and not self._busy
        listing = self._listing
        admin = self._is_admin
        ticket = self._conversation.ticket if self._conversation and self._view() == 1 else None
        is_open = bool(ticket and ticket.status == OPEN)

        role = self._known_role()
        self._role_lbl.setVisible(role is True)
        self._refresh_btn.setEnabled(ready)
        self._table.setEnabled(not self._busy)

        # Users raise tickets; the admin answers them. Hidden until it is known
        # which one this is, so the admin never sees it flash up.
        self._new_btn.setVisible(role is False)
        blocking = listing.open_ticket if listing else None
        self._new_btn.setEnabled(ready and listing is not None and blocking is None
                                 and self._view() != 2)
        if listing is None:
            tip = "Loading your tickets…"
        elif blocking:
            tip = (f"Ticket {blocking.id} is still open. A new one can be raised once it "
                   "is resolved or closed.")
        else:
            tip = "Raise a new support ticket"
        self._new_btn.setToolTip(tip)

        for button in (self._resolve_btn, self._close_btn):
            button.setVisible(admin and is_open)
            button.setEnabled(ready)

        for widget in (self._reply_box, self._send_btn):
            widget.setVisible(is_open)
        self._reply_box.setEnabled(ready)
        self._send_btn.setEnabled(ready and bool(self._reply_box.toPlainText().strip()))
        if ticket and not is_open:
            hint = f"This ticket is {ticket.status.lower()}."
            if not admin:
                hint += " Use New Ticket if you need more help."
        else:
            hint = ""
        self._reply_hint.setText(hint)

        for widget in (self._new_subject, self._new_message, self._cancel_btn):
            widget.setEnabled(ready)
        self._create_btn.setEnabled(
            ready and bool(self._new_subject.text().strip())
            and bool(self._new_message.toPlainText().strip()))

    def _show_message(self, message: str, level: str) -> None:
        self._banner.set_message(message, level)
        self._banner.show()

    def _show_placeholder(self, text: str) -> None:
        self._conversation = None
        self._placeholder.setText(text)
        self._detail.setCurrentIndex(0)

    def _run(self, work, on_done, busy_text: str, loader: str = "detail") -> None:
        """Run one server request in the background; only one at a time, with
        a loader until the server answers: over the conversation ("detail"),
        or over both cards ("page", while the ticket list loads)."""
        if self._busy or not self._desk:
            return
        self._busy = True
        # The page loader already says it; the small header text would repeat it.
        self._count_lbl.setText("" if loader == "page" else busy_text)
        self._update_controls()
        overlay = self._page_overlay if loader == "page" else self._overlay
        overlay.start(busy_text)

        def guarded(progress=None):
            try:
                return True, work()
            except SupportError as e:
                return False, str(e)

        def finished(outcome):
            self._busy = False
            overlay.stop()
            ok, value = outcome
            if ok:
                on_done(value)
            else:
                self._show_message(value, "error")
                self._fill_list()
                self._update_controls()

        def crashed(message):
            finished((False, f"Something went wrong: {message}"))

        self._worker = Worker(guarded)
        self._worker.succeeded.connect(finished)
        self._worker.error.connect(crashed)
        self._worker.start()

    # ── Ticket list ───────────────────────────────────────────────────────

    def refresh(self) -> None:
        if not self._desk:
            return
        self._banner.hide()
        self._run(self._desk.list_tickets, self._on_listed, "Loading your tickets…", loader="page")

    def _on_listed(self, listing: TicketList) -> None:
        self._listing = listing
        # Remembered so the header shows the right buttons at once next time.
        SettingsService.instance().set("support_is_admin", listing.is_admin)
        self._fill_list()
        self._update_controls()
        if self._view() == 2:
            return                      # keep the half-written ticket
        wanted = self._selected_id
        if not any(t.id == wanted for t in listing.tickets):
            wanted = ""
        if not wanted and listing.open_ticket:
            wanted = listing.open_ticket.id
        if wanted:
            # Deferred: the list request has only just finished.
            QTimer.singleShot(0, lambda: self._open_ticket(wanted))
        elif not listing.tickets:
            self._show_placeholder(
                "No tickets yet." if listing.is_admin else
                "No tickets yet.\nClick New Ticket to ask for help.")
        else:
            self._show_placeholder("Select a ticket to read it.")
        self._update_controls()

    def _visible_tickets(self) -> list[Ticket]:
        if not self._listing:
            return []
        status = self._filter_cb.currentData()
        words = self._search.text().casefold().split()
        found = [
            t for t in self._listing.tickets
            if (status is None or t.status == status)
            and all(w in f"{t.id} {t.subject} {t.email}".casefold() for w in words)
        ]
        # Tickets waiting for this viewer come first; newest first within each.
        return sorted(found, key=lambda t: not t.needs_attention(self._is_admin))

    def _fill_list(self, *_args) -> None:
        tickets = self._visible_tickets()
        admin = self._is_admin
        table = self._table
        table.blockSignals(True)
        table.clearSelection()
        table.setCurrentCell(-1, -1)
        table.setRowCount(len(tickets))
        for row, ticket in enumerate(tickets):
            attention = ticket.needs_attention(admin)
            status = ticket.status
            if attention:
                status = "Needs reply" if admin else "New reply"
            second_line = ticket.email if admin else f"Updated {_when(ticket.updated_at)}"
            cells = (ticket.id, f"{ticket.subject}\n{second_line}", status)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, ticket.id)
                item.setToolTip(
                    f"{ticket.subject}\n{ticket.email}\nRaised {_when(ticket.created_at)}")
                if column == 2:
                    item.setForeground(QColor(
                        theme.ACCENT_HOVER if attention else
                        _STATUS_COLORS.get(ticket.status, theme.TEXT)))
                if attention:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                table.setItem(row, column, item)
            if ticket.id == self._selected_id and self._view() == 1:
                table.selectRow(row)
        table.blockSignals(False)

        table.setVisible(bool(tickets))
        self._list_empty.setVisible(not tickets)
        if self._listing is None:
            self._list_empty.setText("Tickets will appear here.\nThey need an internet connection.")
            self._count_lbl.setText("")
        else:
            self._list_empty.setText(
                "No tickets match." if self._listing.tickets else "No tickets yet.")
            open_count = sum(t.status == OPEN for t in self._listing.tickets)
            self._count_lbl.setText(f"{open_count} open · {len(self._listing.tickets)} total")

    def _on_row_selected(self) -> None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return
        ticket_id = self._table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if ticket_id != self._selected_id or self._view() != 1:
            self._open_ticket(ticket_id)

    # ── Conversation ──────────────────────────────────────────────────────

    def _open_ticket(self, ticket_id: str) -> None:
        self._banner.hide()
        self._run(lambda: self._desk.open(ticket_id), self._show_conversation, "Opening ticket…")

    def _show_conversation(self, conversation: Conversation) -> None:
        self._conversation = conversation
        ticket = conversation.ticket
        if ticket.id != self._selected_id:
            self._reply_box.clear()     # a draft belongs to the ticket it was typed on
        self._selected_id = ticket.id
        self._store(ticket)
        self._subject_lbl.setText(ticket.subject)
        who = f"  ·  {ticket.email}" if conversation.is_admin else ""
        self._meta_lbl.setText(
            f"{ticket.id}  ·  {ticket.status}{who}  ·  raised {_when(ticket.created_at)}")

        thread = QWidget()
        thread.setObjectName("pane")
        lay = QVBoxLayout(thread)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(8)
        for message in conversation.messages:
            own = (message.sender == "admin") == conversation.is_admin
            if own:
                author = "You"
            else:
                author = "Support" if message.sender == "admin" else ticket.email
            row = QHBoxLayout()
            bubble = _Bubble(message, author, own)
            if own:
                row.addSpacing(60)
                row.addWidget(bubble, 1)
            else:
                row.addWidget(bubble, 1)
                row.addSpacing(60)
            lay.addLayout(row)
        lay.addStretch()
        self._scroll.setWidget(thread)

        self._detail.setCurrentIndex(1)
        self._fill_list()
        self._update_controls()
        # Show the newest message once the layout has a size.
        bar = self._scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def _store(self, ticket: Ticket) -> None:
        """Update the list's copy of a ticket after the server returns it."""
        if not self._listing:
            return
        tickets = self._listing.tickets
        for index, existing in enumerate(tickets):
            if existing.id == ticket.id:
                tickets[index] = ticket
                return
        tickets.insert(0, ticket)

    def _send_reply(self) -> None:
        if not self._conversation:
            return
        ticket_id, text = self._conversation.ticket.id, self._reply_box.toPlainText()
        self._banner.hide()
        self._run(lambda: self._desk.reply(ticket_id, text), self._on_replied,
                  "Sending your reply…")

    def _on_replied(self, conversation: Conversation) -> None:
        self._reply_box.clear()
        self._show_conversation(conversation)
        self.status_message.emit(conversation.notice)

    def _change_status(self, status: str) -> None:
        if not self._conversation:
            return
        if self._reply_box.toPlainText().strip():
            self._show_message("Send or clear your unsent reply first.", "warning")
            return
        ticket_id = self._conversation.ticket.id
        reply = QMessageBox.question(
            self, f"Mark {status}",
            f"Mark ticket {ticket_id} as {status.lower()}?\n\n"
            "No more replies can be added, and the user will be able to raise a new ticket.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._banner.hide()
        self._run(lambda: self._desk.set_status(ticket_id, status), self._on_status_changed,
                  f"Marking ticket {status.lower()}…")

    def _on_status_changed(self, conversation: Conversation) -> None:
        self._show_conversation(conversation)
        self._show_message(conversation.notice, "success")
        self.status_message.emit(conversation.notice)

    # ── New ticket ────────────────────────────────────────────────────────

    def _show_new_form(self) -> None:
        self._banner.hide()
        self._table.clearSelection()
        self._conversation = None
        self._detail.setCurrentIndex(2)
        self._update_controls()
        self._new_subject.setFocus()

    def _cancel_new(self) -> None:
        self._new_subject.clear()
        self._new_message.clear()
        self._selected_id = ""
        self._show_placeholder("Select a ticket to read it.")
        self._update_controls()

    def _create_ticket(self) -> None:
        subject, message = self._new_subject.text(), self._new_message.toPlainText()
        self._banner.hide()
        self._run(lambda: self._desk.create(subject, message), self._on_created,
                  "Submitting your ticket…")

    def _on_created(self, conversation: Conversation) -> None:
        self._new_subject.clear()
        self._new_message.clear()
        self._search.clear()
        self._filter_cb.setCurrentIndex(0)
        self._show_conversation(conversation)
        self._show_message(
            f"{conversation.notice} Replies will appear here.", "success")
        self.status_message.emit(conversation.notice)
