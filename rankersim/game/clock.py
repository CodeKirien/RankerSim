"""The calendar: four slots a day, sleeping, one portal a day, and rent.

Time is the town's scarce resource. Each day has Morning, Afternoon, Evening,
and Night. A job shift, a crafting session, or a portal trip (or rank trial)
uses a slot; shopping and Association business take no time. Sleeping
starts the next day, restores everyone, and is when the calendar moves.

Rent (config [economy]): charged on the 1st and paid automatically if the
money is there, in full only. Otherwise there is a notice and time until the
5th; after that a 5% late fee is added. Two unpaid months bring an eviction
notice, and 30 days later the party is forced to move out.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Mapping

from ..config import default_config
from .state import BASE, PORTAL, GameState

LATE = "Late"  # every slot used; only sleep is left


def _cfg(config: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    return config or default_config()


def today(state: GameState) -> date:
    return date.fromisoformat(state.date)


def slot_name(state: GameState, config: Mapping[str, Any] | None = None) -> str:
    slots = _cfg(config)["calendar"]["slots"]
    return slots[state.slot] if state.slot < len(slots) else LATE


def describe(state: GameState, config: Mapping[str, Any] | None = None) -> str:
    """e.g. "Mon 6 Apr 2026, Morning"."""
    d = today(state)
    return f"{d:%a} {d.day} {d:%b %Y}, {slot_name(state, config)}"


def slots_left(state: GameState, config: Mapping[str, Any] | None = None) -> int:
    return max(0, len(_cfg(config)["calendar"]["slots"]) - state.slot)


def open_now(state: GameState, hours_key: str, config: Mapping[str, Any] | None = None) -> bool:
    """Is a place keeping `hours_key` hours (e.g. "shop_slots") open right now?"""
    return slot_name(state, config) in _cfg(config)["calendar"][hours_key]


def spend_slot(state: GameState, what: str = "that",
               config: Mapping[str, Any] | None = None) -> None:
    """Use up the current slot. Raises if the day has none left."""
    if slots_left(state, config) <= 0:
        raise ValueError(f"it's too late for {what}; sleep first")
    state.slot += 1


def authorize_portal(state: GameState, config: Mapping[str, Any] | None = None) -> None:
    """One portal entry (or rank trial) per day, while the Association is
    open. Entering uses the current slot; leaving ends the day's expedition."""
    if state.portal_today:
        raise ValueError("you've already used today's portal entry")
    if not open_now(state, "association_slots", config):
        raise ValueError(f"the Association doesn't authorize entries in the "
                         f"{slot_name(state, config)}")
    spend_slot(state, "a portal", config)
    state.portal_today = True


# --- sleeping and the next day -------------------------------------------------------------
def sleep(state: GameState, config: Mapping[str, Any] | None = None) -> list[str]:
    """End the day: everyone is restored (HP, Mana, downed members revived,
    conditions cured), base biomes regrow, then the calendar moves to the next
    Morning and rent and rank notices come due. Sleeping early skips the day's other slots."""
    if state.location["where"] in (PORTAL, BASE):
        raise ValueError("you can't sleep inside a portal or the base")
    for ch in state.roster:
        ch.hp = ch.mana = None  # None = full
        ch.down = False
        ch.conditions.clear()
    state.date = (today(state) + timedelta(days=1)).isoformat()
    state.slot = 0
    state.portal_today = False
    from . import base  # the base imports this module

    base.regrow(state, config=config)  # biomes grow back overnight
    log = ["You sleep. HP and Mana restored. [placeholder]"]
    log += rent_events(state, config)
    log += rank_notice(state, config)
    return log


def pass_days(state: GameState, days: int, config: Mapping[str, Any] | None = None) -> list[str]:
    """Sleep `days` times (handy for tests and skipping ahead)."""
    log = []
    for _ in range(days):
        log += sleep(state, config)
    return log


# --- rent ------------------------------------------------------------------------------------------
def rent_events(state: GameState, config: Mapping[str, Any] | None = None) -> list[str]:
    """What the new day brings for rent."""
    e = _cfg(config)["economy"]
    r = state.rent
    d = today(state)
    log: list[str] = []
    if not r.housed:
        return log
    if d.day == e["rent_day"]:
        r.owed += e["rent"]
        r.unpaid_months += 1
        if state.money >= r.owed:
            log.append(f"Rent paid automatically: {r.owed}.")
            pay(state)
        else:
            log.append(f"Rent of {e['rent']} is due (owed: {r.owed}). "
                       f"Pay by the {_ordinal(e['grace_until_day'])} to avoid a late fee.")
            if r.unpaid_months >= e["eviction_after_months"] and r.eviction_on is None:
                r.eviction_on = (d + timedelta(days=e["eviction_notice_days"])).isoformat()
                log.append(f"EVICTION NOTICE: pay everything you owe by {r.eviction_on} "
                           "or you must move out. [placeholder]")
    month = f"{d:%Y-%m}"
    if (d.day == e["grace_until_day"] + 1 and r.owed > 0 and r.late_fee_month != month
            and r.unpaid_months > 0):
        fee = round(e["late_fee"] * e["rent"])
        r.owed += fee
        r.late_fee_month = month
        log.append(f"Rent is late: a fee of {fee} was added (owed: {r.owed}).")
    if r.eviction_on is not None and d >= date.fromisoformat(r.eviction_on):
        r.housed = False
        r.owed, r.unpaid_months, r.eviction_on = 0, 0, None
        log.append("You are forced to move out. [placeholder]")
    return log


def pay(state: GameState) -> int:
    """Pay everything owed, or nothing: rent can't be partly paid."""
    r = state.rent
    if r.owed <= 0:
        raise ValueError("you don't owe any rent")
    if state.money < r.owed:
        raise ValueError(f"you need {r.owed} to pay the rent in full")
    paid = r.owed
    state.money -= paid
    r.owed, r.unpaid_months, r.eviction_on = 0, 0, None
    return paid


def rent_home(state: GameState, config: Mapping[str, Any] | None = None) -> int:
    """After an eviction: rent a new place, paying the first month up front."""
    e = _cfg(config)["economy"]
    if state.rent.housed:
        raise ValueError("you already have a home")
    if state.money < e["rent"]:
        raise ValueError(f"you need {e['rent']} for the first month")
    state.money -= e["rent"]
    state.rent.housed = True
    return e["rent"]


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


# --- rank ---------------------------------------------------------------------------------------
def next_rank(state: GameState, config: Mapping[str, Any] | None = None) -> str | None:
    order = _cfg(config)["ranks"]["order"]
    i = order.index(state.rank)
    return order[i + 1] if i + 1 < len(order) else None


def attribute_total(state: GameState) -> float:
    return sum(state.protagonist.attributes().values())


def eligible(state: GameState, config: Mapping[str, Any] | None = None) -> bool:
    """Eligibility for the next rank's trial: total attributes (all six)."""
    nxt = next_rank(state, config)
    return nxt is not None and attribute_total(state) >= _cfg(config)["ranks"]["eligible"][nxt]


def rank_notice(state: GameState, config: Mapping[str, Any] | None = None) -> list[str]:
    """The game says once when the protagonist becomes eligible for a trial."""
    nxt = next_rank(state, config)
    flag = f"eligible:{nxt}"
    if nxt and eligible(state, config) and flag not in state.flags:
        state.flags.add(flag)
        return [f"The Association: you are eligible for the {nxt}-rank trial."]
    return []
