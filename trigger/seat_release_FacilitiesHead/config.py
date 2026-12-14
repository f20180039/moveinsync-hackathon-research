"""Seat-release configuration -- the shared base plus the knobs only a
NEXT-WEEK no-show projection has.

capacity_buffer_pct is deliberately the SAME environment variable the daily
shift planner and the fleet planner read (TRIGGER_CAPACITY_BUFFER_PCT). There
is one standby policy in this system, not one per agent: a seat-release plan
that budgeted a different buffer from the fleet plan it argues against would be
two answers to one question, and the number a reader would act on is the
difference between them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from ..common.config import (ROOT, BaseConfig, env_float, env_int,  # noqa: F401
                             shared_env)

# Which slices the plan is cut by. SITE and SHIFT are what the request named;
# both are Dimensions registry.py already supports and forecast.slice_outlook
# already serves, so adding TENANT or MODE is a one-name change here and needs
# no new SQL and no second projection path.
DEFAULT_DIMS = ("SITE", "SHIFT")


@dataclass(frozen=True)
class Config(BaseConfig):
    capacity_buffer_pct: float   # spare vehicles on top of the projection
    days_ahead: int              # how many days of next week to project
    run_at: str                  # HH:MM local, for a scheduler
    audience: str
    dims: tuple[str, ...]        # which slices the plan is cut by
    # A projected release smaller than this is noise, not an instruction: a
    # facilities head cannot ring a vendor about half a seat, and a table full
    # of "release 1 seat" rows buries the rows that matter. It gates what is
    # CALLED OUT, never what is computed -- every row stays in the JSON.
    min_seats_to_release: int
    # Below this many basis days a row's projection is reported but flagged.
    # Not a second threshold: forecast.MIN_BASIS_DAYS already decides what is
    # projectable at all; this only decides what the message calls thin.
    thin_basis_days: int

    @classmethod
    def from_env(cls) -> "Config":
        raw = os.environ.get("TRIGGER_SEAT_RELEASE_DIMS", "").strip()
        dims = tuple(d.strip().upper() for d in raw.split(",") if d.strip()) \
            or DEFAULT_DIMS
        return cls(
            **shared_env(),
            capacity_buffer_pct=env_float("TRIGGER_CAPACITY_BUFFER_PCT", 10.0),
            days_ahead=env_int("TRIGGER_SEAT_RELEASE_DAYS_AHEAD", 7),
            run_at=os.environ.get("TRIGGER_SEAT_RELEASE_RUN_AT", "").strip() or "07:00",
            audience=os.environ.get("TRIGGER_SEAT_RELEASE_AUDIENCE", "").strip()
                     or "Facilities Head",
            dims=dims,
            min_seats_to_release=env_int("TRIGGER_SEAT_RELEASE_MIN_SEATS", 5),
            thin_basis_days=env_int("TRIGGER_SEAT_RELEASE_THIN_BASIS_DAYS", 3),
        )
