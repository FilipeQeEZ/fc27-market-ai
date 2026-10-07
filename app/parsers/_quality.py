"""Small reporting contract for tolerant row-level HTML parsing."""

from dataclasses import dataclass
from collections.abc import Sequence
from typing import Generic, TypeVar


T = TypeVar("T")
MINIMUM_ACCEPTANCE_RATE = 0.5


@dataclass(frozen=True)
class RowRejection:
    row_number: int
    reason: str


@dataclass(frozen=True)
class ParseQuality:
    total_rows: int
    accepted_rows: int
    rejected_rows: int
    rejections: tuple[RowRejection, ...]
    is_valid: bool


@dataclass(frozen=True)
class ParseReport(Sequence[T], Generic[T]):
    """Accepted records plus row-level metrics; iteration stays tuple-like."""

    records: tuple[T, ...]
    quality: ParseQuality

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, index: int | slice) -> T | tuple[T, ...]:
        return self.records[index]


def make_parse_report(
    records: list[T] | tuple[T, ...],
    *,
    total_rows: int,
    rejections: list[RowRejection],
) -> ParseReport[T]:
    accepted = total_rows - len(rejections)
    valid = total_rows > 0 and accepted / total_rows >= MINIMUM_ACCEPTANCE_RATE
    return ParseReport(
        records=tuple(records),
        quality=ParseQuality(
            total_rows=total_rows,
            accepted_rows=accepted,
            rejected_rows=len(rejections),
            rejections=tuple(rejections),
            is_valid=valid,
        ),
    )
