from __future__ import annotations

from dataclasses import dataclass

import streamlit as st


@dataclass(slots=True)
class ProgressData:
	"""Job totals for one campaign plus the derived progress fraction.

	Progress is the share of jobs no longer pending work:
	``(total - pending_work) / total``, 0.0 when there are no jobs yet.
	"""

	total: int
	pending: int
	sent: int
	failed: int
	skipped: int = 0
	cancelled: int = 0

	@property
	def completed(self) -> int:
		"""Jobs that reached a terminal state during sending."""
		return self.sent + self.failed

	@property
	def pending_work(self) -> int:
		"""Jobs still waiting to be processed."""
		return self.pending

	@property
	def fraction(self) -> float:
		if self.total <= 0:
			return 0.0
		return round((self.total - self.pending_work) / self.total, 4)


def compute_progress(
	total: int,
	sent: int,
	failed: int,
	pending: int,
	*,
	skipped: int = 0,
	cancelled: int = 0,
) -> ProgressData:
	"""Build ProgressData from raw job counts (pure helper, unit-testable)."""
	return ProgressData(
		total=total,
		pending=pending,
		sent=sent,
		failed=failed,
		skipped=skipped,
		cancelled=cancelled,
	)


def render_progress(data: ProgressData, *, label: str | None = None) -> None:
	"""Render a progress bar plus a compact caption for a campaign."""
	fraction = min(1.0, max(0.0, data.fraction))
	st.progress(fraction, text=label or f"{data.completed} of {data.total} jobs completed")
	st.caption(
		f"{data.sent} sent • {data.failed} failed • {data.pending_work} pending • "
		f"{data.completed}/{data.total} completed ({int(round(fraction * 100))}%)"
	)
