"""What the browser's panels and pop-up screens show, built from the game state.

Every function returns plain JSON-ready data. The browser draws it; nothing
here changes the game.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..combat.battle import ENEMY, Battle, Combatant, party_pools
from ..combat.data import items, moves, resolve_item
from ..combat.rules import CombatRules
from ..game import bonds, clock, gear, town
from ..game.expedition import loot_tables
from ..game.state import WORLD

if TYPE_CHECKING:
    from .server import WebGame

CATEGORY_ORDER = ("weapons", "armor", "consumables", "materials", "key")


def _pool(cur: float | None, top: float) -> dict[str, int]:
    return {"cur": round(top if cur is None else cur), "max": round(top)}


def _pools(state, ch) -> dict[str, Any]:
    """HP, Mana and Stamina outside a fight (Stamina is always full then)."""
    max_hp, max_mana = party_pools(ch, len(state.party))
    a = ch.attributes()
    return {"hp": _pool(ch.hp, max_hp), "mp": _pool(ch.mana, max_mana),
            "sp": _pool(None, CombatRules.from_config().max_stamina(a["END"], a["STR"]))}


# --- items --------------------------------------------------------------------------------------------
def item_card(item_id: str, count: int | None = None) -> dict[str, Any]:
    it = items()[item_id]
    usable = it.slot == "consumable" and bool(it.heal or it.mana or it.revive or it.cure)
    return {"id": it.id, "name": it.name, "cat": gear.category(it), "slot": it.slot,
            "tier": it.tier, "value": it.value, "sell": town.sell_price(it.id),
            "lines": gear.describe(it), "equip": list(gear.slots_for(it)),
            "usable": usable, "count": count}


def _equipment(ch) -> dict[str, Any]:
    out = {}
    for slot in gear.SLOTS:
        it = resolve_item(ch.equipment.get(slot))
        out[slot] = item_card(it.id) if it else None
    return out


def inventory_data(game: "WebGame", notice: dict | None = None) -> dict[str, Any]:
    s = game.state
    members = [{"index": i, "name": ch.name, "down": ch.down, **_pools(s, ch),
                "conditions": sorted(ch.conditions), "equipment": _equipment(ch)}
               for i, ch in enumerate(s.party)]
    bag = [item_card(i, n) for i, n in sorted(s.inventory.items()) if n > 0]
    return {"money": s.money, "members": members, "bag": bag,
            "categories": list(CATEGORY_ORDER),
            "slot_names": gear.SLOT_NAMES, "notice": notice}


def shop_data(game: "WebGame", notice: dict | None = None) -> dict[str, Any]:
    s = game.state
    is_open = clock.open_now(s, "shop_slots")
    stock = [{**item_card(i, s.inventory[i]), "price": town.buy_price(i)}
             for i in town.shop_stock()]
    sellable = [{**item_card(i, n), "price": town.sell_price(i)}
                for i, n in sorted(s.inventory.items()) if n > 0 and town.sell_price(i) > 0]
    return {"money": s.money, "open": is_open,
            "closed": None if is_open else f"The shop is closed in the {clock.slot_name(s)}.",
            "stock": stock, "sellable": sellable, "notice": notice,
            "keeper": "[Placeholder shopkeeper]", "blurb": "[placeholder shop description]"}


# --- party ---------------------------------------------------------------------------------------
def _skills(ch) -> list[dict[str, Any]]:
    out = []
    for st in sorted(ch.skills.values(), key=lambda x: (-x.level, x.id)):
        d = ch.definition(st.id)
        need = ch.xp_needed(st.id)
        out.append({"id": st.id, "name": d.name, "level": st.level, "kind": d.kind,
                    "parent": ch.definition(d.parent).name if d.parent else None,
                    "progress": min(1.0, st.xp / need) if need else 0.0})
    return out


def _member_card(s, ch, in_party: bool) -> dict[str, Any]:
    attrs = ch.attributes()
    cid = ch.companion_id
    card = {"name": ch.name, "protagonist": ch.protagonist, "companion": cid,
            "in_party": in_party, "down": ch.down, "conditions": sorted(ch.conditions),
            "tactic": ch.tactic, "attributes": {k: round(v) for k, v in attrs.items()},
            "attribute_total": round(sum(attrs.values())), "equipment": _equipment(ch),
            "skills": _skills(ch), **_pools(s, ch), "bond": None}
    if cid and cid in s.bonds:
        b = s.bonds[cid]
        r = bonds.rank(b)
        need = bonds._cfg()["bonds"]["rank_points"]
        card["bond"] = {"rank": r, "ceiling": b.ceiling, "points": b.points,
                        "next": need[r] if r < min(b.ceiling, len(need)) else None}
    return card


def party_data(game: "WebGame", notice: dict | None = None) -> dict[str, Any]:
    s = game.state
    roster = [_member_card(s, ch, True) for ch in s.party]
    roster += [_member_card(s, ch, False) for ch in s.bench]
    return {"roster": roster, "tactics": list(bonds.TACTICS),
            "max_size": bonds._cfg()["party"]["max_size"],
            "in_town": s.location["where"] == WORLD, "money": s.money, "notice": notice}


# --- battle ----------------------------------------------------------------------------------------
BANDS = (("Critical", "Wounded", "Healthy"), ("Low", "Mid", "High"))


def _gauge(b: Battle, e: Combatant, cur: float, top: float, words: tuple[str, ...]) -> dict:
    """An enemy's bar: exact once scanned, otherwise only a rough band."""
    frac = max(0.0, min(1.0, cur / top)) if top else 0.0
    if b.scanned(e):
        return {"cur": round(cur), "max": round(top), "frac": frac, "exact": True}
    band = 0 if frac < 1 / 3 else 1 if frac < 2 / 3 else 2
    return {"band": words[band], "frac": (band + 1) / 3, "exact": False}


def _move_name(move_id: str) -> str:
    return "Basic attack" if move_id == "basic" else moves()[move_id].name \
        if move_id in moves() else move_id.replace("_", " ").title()


def scan_info(b: Battle, e: Combatant) -> dict[str, Any]:
    """What a scan of this enemy's type has revealed, layer by layer. Layers the
    scanner's level hasn't reached come back locked, with the level they need."""
    d = e.enemy
    need = b.rules.cfg["scan_reveal"]
    level = b.scan_level(e)
    layers: dict[str, Any] = {}

    def layer(name: str, content: Any) -> None:
        layers[name] = ({"open": True, **content} if b.reveals(e, name)
                        else {"open": False, "needs": need[name]})

    layer("stats", {"hp": [round(e.hp), round(e.max_hp)],
                    "stagger": [round(e.stagger), round(e.stagger_max)],
                    "rank": d.rank.title(), "kind": d.profile.title(),
                    "weapon": getattr(resolve_item(d.weapon), "name", None),
                    "armor": getattr(resolve_item(d.armor), "name", None)})
    layer("affinities", {"weak": list(d.weak), "resist": list(d.resist), "immune": list(d.immune)})
    total = sum(d.moves.values()) or 1
    layer("moves", {"list": [{"name": _move_name(m), "share": round(100 * w / total)}
                             for m, w in d.moves.items()]})
    table = loot_tables().get(d.id, {})
    layer("drops", {"money": table.get("money"),
                    "list": [{"name": items()[x["item"]].name, "chance": round(100 * x["chance"])}
                             for x in table.get("drops", ())]})
    return {"name": e.name, "type": d.name, "level": level, "scanned": level > 0,
            "layers": layers, "text": "[placeholder bestiary entry]"}


def _member(c: Combatant, current: Combatant | None) -> dict[str, Any]:
    return {"name": c.name, "hp": _pool(c.hp, c.max_hp), "mp": _pool(c.mana, c.max_mana),
            "sp": _pool(c.stamina, c.max_stamina), "down": c.down,
            "statuses": sorted(c.statuses), "acting": c is current}


def _enemy(b: Battle, e: Combatant) -> dict[str, Any]:
    state = "fled" if e.fled else "defeated" if e.down else "active"
    return {"name": e.name, "state": state, "acting": e is b.current,
            "hp": _gauge(b, e, e.hp, e.max_hp, BANDS[0]),
            "stagger": _gauge(b, e, e.stagger, e.stagger_max, BANDS[1]),
            "staggered": e.staggered, "pressured": e.pressured,
            "statuses": sorted(e.statuses), "scanned": b.scanned(e), "scan": scan_info(b, e)}


def sidebar(game: "WebGame") -> dict[str, Any] | None:
    s = game.state
    if s is None:
        return None
    me = s.protagonist
    attrs = me.attributes()
    out: dict[str, Any] = {
        "name": me.name, "rank": s.rank, "money": s.money, "when": clock.describe(s),
        "where": game.where(), "rent_owed": s.rent.owed, "housed": s.rent.housed,
        "attributes": {k: round(v) for k, v in attrs.items()},
        "attribute_total": round(sum(attrs.values())), "party": [], "battle": None,
    }
    b = game.battle
    if b is not None:
        out["party"] = [_member(c, b.current) for c in b.party]
        out["battle"] = {
            "enemies": [_enemy(b, e) for e in b.enemies],
            "queue": [{"name": c.name, "enemy": c.side == ENEMY} for c in b.queue_preview(6)],
            "insight": b.insight,
        }
    else:
        for ch in s.party:
            out["party"].append({"name": ch.name, **_pools(s, ch), "down": ch.down,
                                 "statuses": sorted(ch.conditions), "acting": False})
    return out
