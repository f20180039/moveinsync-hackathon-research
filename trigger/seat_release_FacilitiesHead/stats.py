"""Next week's no-shows, projected per day and slice, turned into a SEAT
RELEASE -- how many seats to release, where, for when.

WHY THIS IS WORTH MORE THAN THE SCORE THAT SITS BESIDE IT. Booking reliability
REPORTS a cost after it has been paid. This PREVENTS it: a seat released before
the roster locks is a seat the company never books, and the vendor never bills.
Same underlying waste, one week earlier.

THE CHAIN, end to end, all of it in Python and none of it new:
    measure no-shows   registry.no_show_rate -- the metric that already exists
    project it         forecast.project -- the SAME seasonal baseline the
                       demand work uses: same weekday four weeks back,
                       recency-weighted 4/3/2/1, anomalous basis days screened,
                       thin evidence WIDENED rather than withheld
    price it in seats  forecast.projected_planned_seats / seats_at_risk over
                       registry.planned_seats, on the same basis days and the
                       same weights as the rate
    name the vehicles  fleet_planning_FacilitiesHead.stats.vehicles_for -- the
                       shift planner's own arithmetic, imported, not re-typed

NOTHING HERE IS A SECOND PROJECTOR, A SECOND METRIC OR A SECOND ALLOCATOR.
`no_show_rate` already existed; `forecast.project` already screened anomalous
days and widened thin intervals; `registry.planned_seats` already turned a rate
into a headcount; `vehicles_for` already turned a headcount into vehicles with
the shared TRIGGER_CAPACITY_BUFFER_PCT standby buffer. This module is the join,
and it owns exactly one decision of its own: whether a projected release is big
enough to call out (cfg.min_seats_to_release).

WHY THE SEASONAL BASELINE AND NOT A FLAT AVERAGE. The same reason the demand
work needed it, and it bites here too: no-shows are strongly weekday-shaped.
MEASURED on data/real over the sweep week, no-show legs by band: DAY 4,502 of
63,708 legs (7.07%), EVENING 4.51%, NIGHT 3.51%, EARLY 2.00%. A Friday's
no-shows projected off a whole-week average would over-release on a light day
and under-release on a heavy one, and an over-release strands people, which is
the expensive direction to be wrong in.

WHAT TRAVELS WITH EVERY NUMBER. Each row carries the projection's interval, its
basis-day count, and any basis day the anomaly screen threw out -- and the seat
figure carries BOTH edges of the interval, because that is the preparation: the
low edge is what is safe to release, the high edge is the exposure if nobody
confirms. A number without that context is a guess wearing a suit.

WHO IS NAMED. Nobody. Every row is a SITE or a SHIFT BAND. The individual
riders behind a no-show are the subject of signaldesk.reliability, which
aggregates before anything a manager reads and never broadcasts an id -- the
same rule delay_management_TransportManager set. A seat is released from a
roster, not from a person.

The model never computes any of this -- it is handed the finished table and
asked for prose. See chain.py.
"""
from __future__ import annotations

import datetime as dt

import duckdb

from ..common import config as _cfg          # noqa: F401  -- puts service/ on sys.path
# The vehicle arithmetic is the fleet planner's, imported rather than copied:
# one implementation of "riders -> vehicles, plus the shared standby buffer",
# so a seat-release plan and the fleet plan it argues against cannot disagree
# about what a vehicle or a buffer is.
from ..fleet_planning_FacilitiesHead.stats import vehicles_for
from signaldesk import forecast, ingest, registry, reliability
from signaldesk.schemas import Dimension, Slice, Window

DAY_MS = 86_400_000
NO_SHOW_METRIC = "no_show_rate"


def _date_label(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d")


def _weekday(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%A")


def load(data_dir: str) -> tuple[duckdb.DuckDBPyConnection, dict]:
    """The repository's own tolerant loader, exactly as every other agent uses
    it. No second ingest."""
    con = duckdb.connect()
    health = ingest.load_all(con, ingest.source_for(data_dir))
    return con, {feed: {"rows": h.rows_loaded, "confidence": round(h.confidence, 2)}
                 for feed, h in health.items()}


def week_start(con, run=None) -> int:
    """The first day of the week being planned.

    Reconciled with the sweep when a run context is available (the day after
    the run's own window), self-derived from the data otherwise -- the same
    rule, and the same reasoning, as the fleet planner's own week_start.
    """
    if run is not None and run.reconciled and run.window_end_ms is not None:
        anchor = run.window_end_ms - 1
    else:
        anchor = ingest.latest_scheduled_ms(con)
    return (anchor // DAY_MS + 1) * DAY_MS


def _release_row(con, slc: Slice, target_ms: int, cfg, metric) -> dict:
    """One slice on one day: the projected no-show rate, the seats it accounts
    for, and the vehicles those seats free."""
    p = forecast.project(con, metric, slc, target_ms)
    screened = [{"date": b.date, "value": b.value, "reason": b.anomaly}
                for b in p.basis if b.excluded]
    flagged = [{"date": b.date, "value": b.value, "reason": b.anomaly}
               for b in p.basis if b.anomaly and not b.excluded]

    # The planned headcount for the target day, projected the SAME WAY the rate
    # is -- forecast's own helper, over the very same basis days and weights.
    # A slice whose planned seats cannot be read gets None, never 0: "release
    # no seats" and "we cannot tell" are different answers.
    planned = forecast.projected_planned_seats(con, slc, p.basis)
    release = forecast.seats_at_risk(planned, p.projected)
    # Both edges, because that IS the preparation. The LOW edge is what is safe
    # to release (release fewer than expected and the cost of being wrong is a
    # seat that went unused anyway); the HIGH edge is the exposure if nobody
    # confirms. Named separately, never averaged into one confident figure.
    release_low = forecast.seats_at_risk(planned, p.interval_low)
    release_high = forecast.seats_at_risk(planned, p.interval_high)

    # Seats per vehicle for THIS slice, measured over the week before the
    # target -- so a BUS site is not sized with a CAB site's seat count.
    ref_window = Window(target_ms - 7 * DAY_MS, target_ms)
    seats_per_vehicle = registry.avg_cab_capacity(con, slc, ref_window)

    # VEHICLES FREED, and the reasoning matters because the naive answer is
    # wrong. It is NOT release_seats / seats_per_vehicle: no-shows are spread
    # across cabs, so freeing 30 seats at 4 seats a cab does not empty 7.5
    # cabs. It is the difference between the fleet the FULL roster needs and
    # the fleet the roster minus the projected no-shows needs -- computed by
    # the fleet planner's own vehicles_for, twice, under the same standby
    # buffer. That is a floor on what is releasable, which is the honest
    # direction to be wrong in when the instruction is "give a cab back".
    full = vehicles_for(planned, seats_per_vehicle, cfg.capacity_buffer_pct)
    trimmed = vehicles_for(None if planned is None or release is None
                           else max(planned - release, 0.0),
                           seats_per_vehicle, cfg.capacity_buffer_pct)
    vehicles_freed = None
    if full["vehiclesWithBuffer"] is not None and trimmed["vehiclesWithBuffer"] is not None:
        vehicles_freed = full["vehiclesWithBuffer"] - trimmed["vehiclesWithBuffer"]

    if p.withheld or release is None:
        # NOT "release nothing" -- NOT KNOWN. Reporting an unprojectable slice
        # as a zero release would read as a decision that was never made.
        action = "NO_PROJECTION"
    elif release >= cfg.min_seats_to_release:
        action = "RELEASE"
    else:
        action = "HOLD"

    return {
        "date": _date_label(target_ms),
        "weekday": _weekday(target_ms),
        "dim": "OVERALL" if slc.dim is Dimension.NONE else slc.dim.name,
        "slice": slc.value or "ALL",
        "sliceLabel": slc.label,
        "projectedNoShowPct": None if p.projected is None else round(p.projected, 2),
        "intervalLowPct": None if p.interval_low is None else round(p.interval_low, 2),
        "intervalHighPct": None if p.interval_high is None else round(p.interval_high, 2),
        "plannedSeats": None if planned is None else round(planned),
        "seatsToRelease": release,
        "seatsToReleaseLow": release_low,
        "seatsToReleaseHigh": release_high,
        "seatsPerVehicle": full["seatsPerVehicle"],
        "vehiclesForFullRoster": full["vehiclesWithBuffer"],
        "vehiclesIfReleased": trimmed["vehiclesWithBuffer"],
        "vehiclesFreed": vehicles_freed,
        "action": action,
        "basisDaysUsed": p.basis_days_used,
        "basisDaysWanted": forecast.BASIS_WEEKS,
        "thinEvidence": p.basis_days_used < cfg.thin_basis_days,
        "withheld": p.withheld,
        "degraded": p.degraded,
        "readiness": p.readiness,
        "screenedBasisDays": screened,
        "flaggedBasisDays": flagged,
        "note": p.note,
        # Every projected figure carries the queries that produced it -- the
        # same "paste it and get the same number" contract every metric has.
        "basisSql": [b.sql for b in p.basis],
    }


def build(cfg, run=None) -> dict:
    """Next week's no-shows and the seats they free, as one JSON-serialisable
    dict. No rider identifier appears anywhere in the return value."""
    con, health = load(cfg.data_dir)
    try:
        metric = registry.by_id(NO_SHOW_METRIC)
        start = week_start(con, run)
        ref_window = Window(start - 7 * DAY_MS, start)

        # The slices the DATA carries, through the registry's own helper --
        # never a hardcoded list. A dimension the metric does not declare is
        # reported as unsupported rather than silently dropped.
        dims, unsupported = [], []
        for name in cfg.dims:
            try:
                dim = Dimension.parse(name)
            except ValueError:
                unsupported.append(f"{name} (not a dimension)")
                continue
            if dim not in metric.dims:
                unsupported.append(f"{name} (not sliced by {metric.id})")
                continue
            dims.append(dim)

        slices_by_dim = {dim.name: registry.distinct_values(con, dim, ref_window)
                         for dim in dims}

        days = []
        for i in range(cfg.days_ahead):
            target = start + i * DAY_MS
            overall = _release_row(con, Slice.all(), target, cfg, metric)
            rows = [_release_row(con, Slice(dim, v), target, cfg, metric)
                    for dim in dims for v in slices_by_dim[dim.name]]
            days.append({
                "date": _date_label(target),
                "weekday": _weekday(target),
                "overall": overall,
                "bySlice": rows,
            })

        # The week's totals, summed from the per-day OVERALL rows rather than
        # projected separately -- one method, so the total and the days cannot
        # disagree. The per-slice rows are deliberately NOT summed into the
        # headline: a rider counts once under SITE and once under SHIFT, so
        # adding both dimensions would double-count every seat.
        projected_days = [d["overall"] for d in days
                          if d["overall"]["seatsToRelease"] is not None]
        releases = [r for d in days for r in d["bySlice"] if r["action"] == "RELEASE"]

        return {
            "weekStart": _date_label(start),
            "weekEnd": _date_label(start + (cfg.days_ahead - 1) * DAY_MS),
            "weekStartMs": start,
            "daysAhead": cfg.days_ahead,
            "bufferPct": cfg.capacity_buffer_pct,
            "minSeatsToRelease": cfg.min_seats_to_release,
            "metric": NO_SHOW_METRIC,
            "method": forecast.METHOD,
            "dims": [d.name for d in dims],
            "unsupportedDims": unsupported,
            "referenceWindowLabel": ref_window.label,
            "slices": slices_by_dim,
            "days": days,
            "feedHealth": health,
            "totals": {
                "seatsToRelease": sum(d["seatsToRelease"] for d in projected_days),
                "seatsToReleaseLow": sum(d["seatsToReleaseLow"] or 0
                                         for d in projected_days),
                "seatsToReleaseHigh": sum(d["seatsToReleaseHigh"] or 0
                                          for d in projected_days),
                "plannedSeats": sum(d["plannedSeats"] or 0 for d in projected_days),
                "vehiclesFreed": sum(d["vehiclesFreed"] or 0 for d in projected_days),
                "daysProjected": len(projected_days),
                "daysWithheld": sum(1 for d in days if d["overall"]["withheld"]),
                "releaseRecommendations": len(releases),
                "screenedBasisDays": sorted({s["date"] for d in days
                                             for r in [d["overall"]] + d["bySlice"]
                                             for s in r["screenedBasisDays"]}),
            },
            # WHO the unused seats belong to, in AGGREGATE only -- cohort
            # counts and slice rollups, never a rider id. This is what makes
            # the release actionable ("2,656 riders hold 4,704 of them") rather
            # than a rate nobody can chase, and it is computed over the week
            # that has ALREADY happened, not projected.
            "reliability": reliability.summary(con, ref_window),
            "run": (run.as_json() if run is not None else None),
            "provenance": (run.provenance_line() if run is not None else None),
        }
    finally:
        con.close()
