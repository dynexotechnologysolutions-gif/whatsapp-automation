from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm import selectinload

from app.database.connection import get_session_factory
from app.models import MessageStatus
from app.models.message_job import MessageJob


class MessageRepository:
    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._session_factory = session_factory or get_session_factory()

    @property
    def session_factory(self) -> sessionmaker[Session]:
        return self._session_factory

    def create(self, message_job: MessageJob) -> MessageJob:
        with self._session_factory() as session:
            session.add(message_job)
            session.commit()
            session.refresh(message_job)
            return message_job

    def create_many(self, message_jobs: Sequence[MessageJob], *, session: Session | None = None) -> list[MessageJob]:
        job_list = list(message_jobs)
        if session is not None:
            session.add_all(job_list)
            return job_list
        with self._session_factory() as session:
            session.add_all(job_list)
            session.commit()
            for message_job in job_list:
                session.refresh(message_job)
            return job_list

    def get_by_id(self, message_job_id: int) -> MessageJob | None:
        with self._session_factory() as session:
            statement = (
                select(MessageJob)
                .options(
                    selectinload(MessageJob.campaign),
                    selectinload(MessageJob.contact),
                    selectinload(MessageJob.template),
                )
                .where(MessageJob.id == message_job_id)
            )
            return session.scalars(statement).first()

    def get_by_campaign_and_contact(self, campaign_id: int, contact_id: int) -> MessageJob | None:
        with self._session_factory() as session:
            statement = (
                select(MessageJob)
                .where(MessageJob.campaign_id == campaign_id, MessageJob.contact_id == contact_id)
            )
            return session.scalars(statement).first()

    def existing_contact_ids_by_campaign(self, campaign_id: int, *, session: Session | None = None) -> set[int]:
        """Return the contact ids that already have a MessageJob in a campaign.

        Used for duplicate protection when queueing: contacts that already hold a
        job must not receive another one.
        """
        statement = select(MessageJob.contact_id).where(MessageJob.campaign_id == campaign_id)
        if session is not None:
            return set(session.scalars(statement).all())
        with self._session_factory() as session:
            return set(session.scalars(statement).all())

    def list_by_campaign(
        self,
        campaign_id: int,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[MessageJob]:
        with self._session_factory() as session:
            statement: Select[tuple[MessageJob]] = (
                select(MessageJob)
                .options(
                    selectinload(MessageJob.campaign),
                    selectinload(MessageJob.contact),
                    selectinload(MessageJob.template),
                )
                .where(MessageJob.campaign_id == campaign_id)
                .order_by(MessageJob.created_at.asc(), MessageJob.id.asc())
            )
            if offset is not None:
                statement = statement.offset(offset)
            if limit is not None:
                statement = statement.limit(limit)
            return list(session.scalars(statement).all())

    def update(self, message_job_id: int, *, session: Session | None = None, **changes: object) -> MessageJob | None:
        if session is not None:
            message_job = session.get(MessageJob, message_job_id)
            if message_job is None:
                return None

            for field_name, value in changes.items():
                setattr(message_job, field_name, value)
            return message_job

        with self._session_factory() as session:
            message_job = session.get(MessageJob, message_job_id)
            if message_job is None:
                return None

            for field_name, value in changes.items():
                setattr(message_job, field_name, value)

            session.commit()
            session.refresh(message_job)
            return message_job

    def list_by_status(self, campaign_id: int, *statuses: MessageStatus) -> list[MessageJob]:
        """List a campaign's jobs that currently hold one of the given statuses."""
        if not statuses:
            return []
        with self._session_factory() as session:
            statement: Select[tuple[MessageJob]] = (
                select(MessageJob)
                .options(
                    selectinload(MessageJob.campaign),
                    selectinload(MessageJob.contact),
                    selectinload(MessageJob.template),
                )
                .where(MessageJob.campaign_id == campaign_id, MessageJob.status.in_(statuses))
                .order_by(MessageJob.created_at.asc())
            )
            return list(session.scalars(statement).all())

    def count_pending_work(self, campaign_id: int) -> int:
        """Count jobs still awaiting delivery (PENDING, QUEUED or SENDING)."""
        with self._session_factory() as session:
            statement = (
                select(func.count(MessageJob.id))
                .where(
                    MessageJob.campaign_id == campaign_id,
                    MessageJob.status.in_(
                        [MessageStatus.PENDING, MessageStatus.QUEUED, MessageStatus.SENDING]
                    ),
                )
            )
            return int(session.scalar(statement) or 0)

    def count_by_status(self, status: MessageStatus, campaign_id: int | None = None) -> int:
        with self._session_factory() as session:
            statement = select(func.count(MessageJob.id)).where(MessageJob.status == status)
            if campaign_id is not None:
                statement = statement.where(MessageJob.campaign_id == campaign_id)
            return int(session.scalar(statement) or 0)

    def count_by_campaign(self, campaign_id: int) -> int:
        with self._session_factory() as session:
            statement = select(func.count(MessageJob.id)).where(MessageJob.campaign_id == campaign_id)
            return int(session.scalar(statement) or 0)

    def count_total(self) -> int:
        with self._session_factory() as session:
            return int(session.scalar(select(func.count(MessageJob.id))) or 0)

    def count_by_template(self, template_id: int) -> int:
        with self._session_factory() as session:
            statement = select(func.count(MessageJob.id)).where(MessageJob.template_id == template_id)
            return int(session.scalar(statement) or 0)

    def reset_sending_to_pending(self, campaign_id: int) -> None:
        """Recover SENDING jobs in a campaign to PENDING."""
        with self._session_factory() as session:
            statement = (
                select(MessageJob)
                .where(MessageJob.campaign_id == campaign_id, MessageJob.status == MessageStatus.SENDING)
            )
            jobs = session.scalars(statement).all()
            for job in jobs:
                job.status = MessageStatus.PENDING
            session.commit()

    def counts_by_status(
        self, campaign_id: int | None = None
    ) -> dict[int, dict[MessageStatus, int]] | dict[MessageStatus, int]:
        """Return job counts grouped by status.

        With ``campaign_id`` set, the result is a flat ``{status: count}``
        map for that campaign; otherwise it is ``{campaign_id: {status:
        count}}`` for every campaign with jobs. A single grouped query
        avoids one count round-trip per status.
        """
        statement = select(
            MessageJob.campaign_id,
            MessageJob.status,
            func.count(MessageJob.id),
        ).group_by(MessageJob.campaign_id, MessageJob.status)
        if campaign_id is not None:
            statement = statement.where(MessageJob.campaign_id == campaign_id)

        grouped: dict[int, dict[MessageStatus, int]] = {}
        with self._session_factory() as session:
            for row in session.execute(statement):
                grouped.setdefault(row[0], {})[row[1]] = int(row[2])

        if campaign_id is not None:
            return grouped.get(campaign_id, {})
        return grouped
