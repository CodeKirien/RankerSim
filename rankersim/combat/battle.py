"""The battle engine: an FFX-style turn queue with honest forecasts.

Flow:   battle = Battle(party, ["goblin", "goblin"], inventory, rng=...)
        while (actor := battle.advance()) is not None:   # runs enemy turns
            action = <choose from battle.options(actor)>
            battle.act(action)
        battle.outcome  ->  "victory" | "defeat" | "fled"

Every number shown in a forecast comes from the same `profile()` used to
resolve the action, so the odds shown are the odds rolled.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Iterable, Sequence

from ..character import Character
from ..forecast import RangeOffsets, uncertainty
from ..resolution import Check, Resolver, true_chance
from ..skills import Progression
from .data import EnemyDef, Item, Move, enemies, enemy_character, items, moves, resolve_item
from .rules import CombatRules

PARTY, ENEMY = "party", "enemy"


@dataclass(eq=False)  # compare by identity: two goblins are not the same goblin
class Combatant:
    ch: Character
    side: str
    max_hp: float
    hp: float
    max_stamina: float
    stamina: float
    max_mana: float
    mana: float
    enemy: EnemyDef | None = None
    down: bool = False
    fled: bool = False
    timer: float = 0.0
    statuses: dict[str, int] = field(default_factory=dict)
    taunted_by: "Combatant | None" = None
    # Enemies only
    stagger: float = 0.0
    stagger_max: float = 0.0
    staggered: bool = False
    pressured: bool = False
    phase: int = 0
    planned: str | None = None  # next move id ("basic" or a move)
    offsets: RangeOffsets | None = None  # where truth sits in forecast ranges
    label: str = ""
    lone_wolf: float = 1.0  # Lone Wolf multiplier (see combat.lone_wolf.share)
    # Counters for the balance simulator
    hits_taken: int = 0
    first_stagger_hit: int | None = None  # hits taken when first Staggered

    @property
    def name(self) -> str:
        return self.label or self.ch.name

    @property
    def active(self) -> bool:
        return not self.down and not self.fled

    @property
    def weapon(self) -> Item | None:
        return resolve_item(self.ch.equipment.get("weapon"))

    @property
    def armor(self) -> Item | None:
        return resolve_item(self.ch.equipment.get("armor"))

    @property
    def offhand(self) -> Item | None:
        return resolve_item(self.ch.equipment.get("offhand"))

    @property
    def shield(self) -> Item | None:
        o = self.offhand
        return o if o and o.slot == "shield" else None

    @property
    def second_weapon(self) -> Item | None:
        """The off-hand weapon when dual wielding."""
        o = self.offhand
        return o if o and o.slot == "weapon" else None

    def level(self, skill: str | None) -> int:
        return self.ch.level(skill) if skill else 0

    @property
    def hp_fraction(self) -> float:
        return self.hp / self.max_hp if self.max_hp else 0.0


def lone_wolf_for(ch: Character, party_size: int, rules: CombatRules) -> float:
    """Lone Wolf multiplier for the protagonist: scales with empty party slots
    and its own level. It boosts combat results only, never attributes."""
    if not (ch.protagonist and ch.has("lone_wolf")):
        return 1.0
    empty = max(0, rules.cfg["lone_wolf"]["party_size"] - party_size)
    return rules.lone_wolf_multiplier(empty, ch.level("lone_wolf"))


def party_pools(ch: Character, party_size: int,
                rules: CombatRules | None = None) -> tuple[float, float]:
    """(max HP, max Mana) for a party member, Lone Wolf included."""
    r = rules or CombatRules.from_config()
    a = ch.attributes()
    wolf = lone_wolf_for(ch, party_size, r)
    max_hp = r.cap(r.max_hp(a["END"]) * r.lone_wolf_part(wolf, "hp"), "player_max_hp")
    max_mana = r.cap(r.max_mana(a["INT"], a["WIS"]) * r.lone_wolf_part(wolf, "mana"), "max_mana")
    return max_hp, max_mana


@dataclass(frozen=True)
class Action:
    kind: str  # attack | move | item | throw | bash | scan | flee | taunt | intimidate
    target: Combatant | None = None
    move: str | None = None
    item: str | None = None

    def label(self) -> str:
        what = {"attack": "Attack", "scan": "Scan", "flee": "Flee", "taunt": "Taunt",
                "intimidate": "Intimidate", "bash": "Shield Bash"}.get(self.kind)
        if self.kind == "move":
            what = moves()[self.move].name
        if self.kind == "item":
            what = items()[self.item].name
        if self.kind == "throw":
            what = f"Throw {items()[self.item].name}"
        return f"{what} → {self.target.name}" if self.target else what


@dataclass(frozen=True)
class Profile:
    """Everything an attack, heal, or utility action will do, before rolling."""

    name: str
    kind: str  # physical | spell | heal | revive | cure | item | scan | check
    power: int = 3
    stagger: int = 3
    weight: float = 1.0
    cost_stamina: float = 0.0
    cost_mana: float = 0.0
    hit: float = 0.0
    avoid: float = 0.0
    hit_raw: float = 100.0
    hit_chance: float = 100.0
    crit: float = 0.0
    damage: float = 0.0  # expected display damage (no crit, no variance)
    pre_defense: float = 0.0  # internal damage before Defense/Resistance
    element: str | None = None
    element_mult: float = 1.0
    stagger_amount: float = 0.0
    status: str | None = None
    status_chance: float = 0.0
    melee: bool = False
    skill: str | None = None  # skill trained / source of stagger and status
    tags: tuple[str, ...] = ()
    heal: float = 0.0
    check: Check | None = None  # for scan / flee / taunt / intimidate
    block_chance: float = 0.0  # the target's shield
    cures: tuple[str, ...] = ()
    follow: "Profile | None" = None  # the off-hand attack that comes after


class Battle:
    def __init__(self, party: Sequence[Character], foes: Iterable[str | EnemyDef],
                 inventory: dict[str, int] | None = None, rng: random.Random | None = None,
                 bestiary: set | None = None, rules: CombatRules | None = None,
                 ambush: str | None = None, config: dict | None = None,
                 scan_depth: dict | None = None):
        self.rng = rng or random.Random()
        self.rules = rules or CombatRules.from_config(config)
        self.resolver = Resolver.from_config(config)
        self.prog = Progression.from_config(config)
        self.inventory = inventory if inventory is not None else {}
        self.bestiary = bestiary if bestiary is not None else set()
        # Scan level of the deepest scan of each type (older scans count as level 1).
        self.scan_depth = scan_depth if scan_depth is not None else {}
        self.log: list[str] = []
        self.outcome: str | None = None
        self.current: Combatant | None = None
        self.insight: str | None = None  # last revealed enemy move
        self.party_chars = list(party)
        self.thrown: list[tuple[Combatant, str]] = []  # recoverable items thrown
        self.recovered: Counter[str] = Counter()
        self.party = [self._make(ch, PARTY) for ch in party]
        defs = [enemies()[f] if isinstance(f, str) else f for f in foes]
        self.enemies = [self._make(enemy_character(d), ENEMY, d) for d in defs]
        self._label_enemies()
        for c in self.combatants:
            c.timer = self._delay(c, 1.0)
            if c.weapon and c.weapon.ranged:  # first strike
                c.timer *= 1 - self.rules.first_strike(c.level("marksmanship"))
        self.boss = any(e.enemy.boss for e in self.enemies)
        self._ambush(ambush)
        for e in self.enemies:
            self._plan(e)
        self._check_outcome()

    # --- setup -------------------------------------------------------------------------
    def _make(self, ch: Character, side: str, enemy: EnemyDef | None = None) -> Combatant:
        a = ch.attributes()
        r = self.rules
        party_size = len(self.party_chars)
        wolf = lone_wolf_for(ch, party_size, r) if side == PARTY else 1.0
        if side == PARTY:
            max_hp, max_mana = party_pools(ch, party_size, r)
        else:
            max_hp = r.cap(r.max_hp(a["END"], enemy=True) * enemy.hp_mult, "enemy_max_hp")
            max_mana = r.max_mana(a["INT"], a["WIS"])
        c = Combatant(ch, side, max_hp=max_hp, hp=max_hp,
                      max_stamina=r.max_stamina(a["END"], a["STR"]), stamina=0.0,
                      max_mana=max_mana, mana=max_mana, enemy=enemy,
                      offsets=RangeOffsets(self.rng), lone_wolf=wolf)
        c.stamina = c.max_stamina
        if side == PARTY:  # HP and Mana carry over; no regeneration in dungeons
            c.hp = max_hp if ch.hp is None else min(ch.hp, max_hp)
            c.mana = max_mana if ch.mana is None else min(ch.mana, max_mana)
            c.down = ch.down or c.hp <= 0
            c.statuses = dict(ch.conditions)
        else:
            c.stagger_max = r.stagger_bar(enemy.rank, enemy.stagger_bar)
        return c

    def _label_enemies(self) -> None:
        counts: dict[str, int] = {}
        for e in self.enemies:
            counts[e.ch.name] = counts.get(e.ch.name, 0) + 1
        seen: dict[str, int] = {}
        for e in self.enemies:
            if counts[e.ch.name] > 1:
                seen[e.ch.name] = seen.get(e.ch.name, 0) + 1
                e.label = f"{e.ch.name} {chr(64 + seen[e.ch.name])}"

    def _ambush(self, mode: str | None) -> None:
        """Party's best Stealth vs enemies' best Perception; winners start at 0."""
        if mode == "roll":
            sneak = max(self.party, key=lambda c: c.ch.power("stealth"))
            watch = max(self.enemies, key=lambda c: c.ch.power("perception"))
            out = self.resolver.resolve(sneak.ch.check("stealth", watch.ch.power("perception")),
                                        self.rng)
            sneak.ch.record(["stealth"], watch.ch.power("perception"),
                            out.assessment.raw_chance, out.success)
            mode = PARTY if out.success else ENEMY if out.botch else None
        if mode in (PARTY, ENEMY):
            for c in (self.party if mode == PARTY else self.enemies):
                c.timer = 0.0
            self.log.append("Ambush! " + ("Your party strikes first." if mode == PARTY
                                          else "The enemy strikes first."))

    @property
    def combatants(self) -> list[Combatant]:
        return self.party + self.enemies

    # --- derived stats -------------------------------------------------------------------
    def b(self, c: Combatant, attr: str) -> float:
        return self.resolver.attribute_bonus(c.ch.attributes()[attr])

    def speed(self, c: Combatant) -> float:
        r = self.rules
        w, a, o = c.weapon, c.armor, c.offhand
        held = (w.weight if w else 0) + (o.weight if o else 0)
        wb = r.weapon_burden(held, self.b(c, "STR"))
        ab = r.armor_burden(a.weight, c.level(a.skill)) if a else 0.0
        bonus = sum(r.status(s).get("speed", 0) for s in c.statuses)
        return r.speed(self.b(c, "DEX"), wb, ab) + bonus

    def _wolf(self, c: Combatant, what: str) -> float:
        return self.rules.lone_wolf_part(c.lone_wolf, what)

    def _delay(self, c: Combatant, weight: float) -> float:
        return self.rules.delay(weight, self.speed(c), self._wolf(c, "turns"))

    def avoid(self, c: Combatant) -> float:
        if c.staggered:
            return 0.0
        return c.level("evasion") + self.b(c, "DEX")

    def defense(self, c: Combatant) -> float:
        a = c.armor
        eff = self.rules.effective_armor(a.rating, c.level(a.skill)) if a else 0.0
        return self.rules.defense(eff, c.level("toughness"))

    def resistance(self, c: Combatant, element: str | None) -> float:
        skill = f"{element}_resistance" if element else None
        lvl = c.level(skill) if skill in c.ch.book else 0
        return self.rules.resistance(self.b(c, "WIS"), lvl)

    def _hit_mods(self, c: Combatant) -> float:
        return sum(self.rules.status(s).get("hit", 0) for s in c.statuses)

    def _weapon_skill(self, c: Combatant, weapon: Item | None = None) -> str:
        w = weapon or c.weapon
        return w.skill if w and w.skill else "brawling"

    def _best_school(self, c: Combatant) -> str | None:
        schools = [s for s in c.ch.skills if s.endswith("_magic")]
        return max(schools, key=c.level) if schools else None

    def scanned(self, e: Combatant) -> bool:
        return self._scan_key(e) in self.bestiary

    def scan_level(self, e: Combatant) -> int:
        """How deep this enemy's type has been scanned (0 = not at all)."""
        key = self._scan_key(e)
        return self.scan_depth.get(key, 1) if key in self.bestiary else 0

    def reveals(self, e: Combatant, layer: str) -> bool:
        """Whether a scan has opened this layer (stats, affinities, moves, drops)."""
        level = self.scan_level(e)
        return level > 0 and level >= self.rules.cfg["scan_reveal"][layer]

    def _scan_key(self, e: Combatant) -> tuple[str, int]:
        return (e.enemy.id, e.phase if e.enemy.boss else 0)

    def _rarity(self, c: Combatant, skill: str | None) -> float:
        """Rarity makes results bigger, never odds better."""
        if not skill or skill not in c.ch.book:
            return 1.0
        return self.prog.effect_multiplier(c.ch.definition(skill).tier)

    # --- turn queue ----------------------------------------------------------------------
    def _order_key(self, c: Combatant):
        return (c.timer, -self.speed(c), 0 if c.side == PARTY else 1, self.combatants.index(c))

    def next_actor(self) -> Combatant | None:
        live = [c for c in self.combatants if c.active]
        return min(live, key=self._order_key) if live else None

    def queue_preview(self, n: int = 6) -> list[Combatant]:
        """NEXT: You -> Goblin -> ... (assuming standard 1.0-weight actions)."""
        timers = {id(c): c.timer for c in self.combatants if c.active}
        live = [c for c in self.combatants if c.active]
        order = []
        for _ in range(n if live else 0):
            c = min(live, key=lambda x: (timers[id(x)], *self._order_key(x)[1:]))
            order.append(c)
            timers[id(c)] += self._delay(c, 1.0)
        return order

    # --- options ---------------------------------------------------------------------------
    def foes_of(self, c: Combatant) -> list[Combatant]:
        return [e for e in (self.enemies if c.side == PARTY else self.party) if e.active]

    def allies_of(self, c: Combatant) -> list[Combatant]:
        return self.party if c.side == PARTY else self.enemies

    def move_cost(self, c: Combatant, m: Move) -> tuple[float, float]:
        prof = c.level(m.subskill)
        if m.uses_mana:
            return 0.0, self.rules.spell_cost(m.power, m.stagger, prof)
        return self.rules.technique_cost(m.power, m.stagger, prof), 0.0

    def can_use(self, c: Combatant, m: Move, target: Combatant | None = None) -> bool:
        if m.subskill and not c.ch.has(m.subskill):
            return False
        if m.kind == "technique":
            if "fear" in c.statuses:
                return False
            if m.style:  # style techniques work with any weapon of that style
                w = c.weapon
                if not (w and w.style == m.style and c.ch.has(m.style)):
                    return False
            elif m.skill not in ("grappling", "brawling") and m.skill != self._weapon_skill(c):
                return False
        if m.uses_mana and ("silence" in c.statuses or ("fear" in c.statuses and m.offensive)):
            return False
        if m.finisher.get("requires_staggered") and target is not None and not target.staggered:
            return False
        sp, mp = self.move_cost(c, m)
        return c.stamina >= sp and c.mana >= mp

    def options(self, c: Combatant) -> list[Action]:
        foes, allies = self.foes_of(c), self.allies_of(c)
        out = [Action("attack", t) for t in foes]
        for m in moves().values():
            if m.kind in ("technique", "spell"):
                out += [Action("move", t, m.id) for t in foes if self.can_use(c, m, t)]
            elif m.kind == "heal":
                out += [Action("move", t, m.id) for t in allies if t.active and self.can_use(c, m)]
            elif m.kind == "revive":
                out += [Action("move", t, m.id) for t in allies if t.down and self.can_use(c, m)]
            elif m.kind == "cure":
                out += [Action("move", t, m.id) for t in allies
                        if t.active and set(m.cures) & set(t.statuses) and self.can_use(c, m)]
        if c.shield is not None and "fear" not in c.statuses:
            out += [Action("bash", t) for t in foes]
        if c.side == PARTY:
            if c.ch.has("scan") and c.mana >= self.rules.cfg["scan_mana"]:
                out += [Action("scan", t) for t in foes]
            for item_id, n in self.inventory.items():
                if n <= 0:
                    continue
                if items()[item_id].slot == "thrown":
                    out += [Action("throw", t, item=item_id) for t in foes]
                else:
                    out += [Action("item", t, item=item_id) for t in allies
                            if self._item_useful(items()[item_id], t)]
            if c.ch.has("taunt"):
                out += [Action("taunt", t) for t in foes]
            if c.ch.has("intimidation"):
                out += [Action("intimidate", t) for t in foes if self._routable(t)]
            if not self.boss:
                out.append(Action("flee"))
        return out

    def _item_useful(self, it: Item, t: Combatant) -> bool:
        if it.revive:
            return t.down
        if t.down:
            return False
        if it.cure:
            return any(s in t.statuses for s in it.cure)
        return bool(it.heal or it.mana)

    def _routable(self, t: Combatant) -> bool:
        return (t.side == ENEMY and not t.enemy.boss
                and t.hp_fraction < self.rules.cfg["intimidate_hp_below"])

    # --- profiles (shared by forecast and resolution) ----------------------------------------
    def profile(self, c: Combatant, action: Action) -> Profile:
        r, t = self.rules, action.target
        if action.kind in ("attack", "move"):
            m = moves()[action.move] if action.kind == "move" else None
            w = c.weapon
            if m is None and w is not None and w.implement:
                return self._spell_profile(c, t, None)
            if m is None or m.kind == "technique":
                p = self._physical_profile(c, t, m)
                if p.melee and c.second_weapon is not None:
                    p = replace(p, follow=self._offhand_profile(c, t))
                return p
            if m.kind == "spell":
                return self._spell_profile(c, t, m)
            if m.kind == "cure":
                return Profile(m.name, "cure", m.power, m.stagger,
                               r.action_weight("normal", m.power, m.stagger),
                               cost_mana=self.move_cost(c, m)[1], skill=m.school,
                               cures=m.cures, tags=(m.school, m.subskill))
            return self._heal_profile(c, t, m)
        if action.kind == "bash":
            return self._physical_profile(c, t, None, weapon=c.shield, basic="shield_bash")
        if action.kind == "throw":
            return self._thrown_profile(c, t, items()[action.item])
        if action.kind == "item":
            return Profile(items()[action.item].name, "item", weight=r.cfg["weights"]["item"])
        if action.kind == "scan":
            chk = c.ch.check("scan", t.enemy.concealment)
            return Profile("Scan", "scan", cost_mana=r.cfg["scan_mana"], check=chk,
                           hit_chance=100.0, skill="scan")
        if action.kind == "flee":
            best = max(self.speed(e) for e in self.foes_of(c))
            chk = c.ch.check("running", best)
            return Profile("Flee", "check", check=chk, skill="running",
                           hit_chance=self.resolver.assess(chk).true_chance)
        skill = action.kind if action.kind == "taunt" else "intimidation"
        chk = c.ch.check(skill, t.ch.power("resolve"))
        return Profile(action.kind.title(), "check", check=chk, skill=skill,
                       hit_chance=self.resolver.assess(chk).true_chance)

    def _physical_profile(self, c: Combatant, t: Combatant, m: Move | None,
                          weapon: Item | None = None, basic: str | None = None,
                          offhand: bool = False) -> Profile:
        """Weapon attacks and techniques. `weapon` swaps in the off-hand weapon
        or the shield; `basic` names the basic-attack notches to use."""
        r = self.rules
        w = weapon or c.weapon
        skill = (m.skill if m and m.skill in ("grappling", "brawling")
                 else self._weapon_skill(c, w))
        if m is None:
            two = bool(w and w.style == "two_handed")
            power, stag = r.basic_notches(basic or (w.skill if w and w.skill else "brawling"), two)
            wclass = w.weight_class if w else "normal"
            name = "Off-hand" if offhand else "Shield Bash" if basic == "shield_bash" else "Attack"
        else:
            power, stag = m.power, m.stagger
            wclass = m.weight if m.weight != "normal" else (w.weight_class if w else "normal")
            name = m.name
        weight = r.action_weight(wclass, power, stag)
        sp = self.move_cost(c, m)[0] if m else 0.0
        acc = w.accuracy if (w and w.skill == skill) else r.cfg["unarmed_accuracy"]
        might = w.might if (w and w.skill == skill) else 0.0
        ranged = bool(w and w.skill == skill and w.ranged)
        hit = acc + c.level(skill) + self.b(c, "DEX") + self._hit_mods(c)
        hit += m.hit_bonus if m else 0.0
        if offhand:
            hit -= r.offhand_hit_penalty(c.level("dual_wielding"))
        avoid = self.avoid(t)
        pre = r.physical_raw(might, c.level(skill), self.b(c, "STR"), power)
        crit = r.crit_chance(w.crit if w else 0, c.level("precision"),
                             bonus=m.crit_bonus if m else 0.0)
        element = m.element if m else None
        dmg_internal = max(0.0, pre - self.defense(t))
        if offhand:
            dmg_internal *= r.offhand_damage(c.level("dual_wielding"))
        style = w.style if w and w.skill == skill else None
        extra = ("dual_wielding",) if offhand else ("ranged",) if ranged else ("melee",)
        return self._finish(c, t, Profile(
            name, "physical", power, stag, weight, cost_stamina=sp, hit=hit, avoid=avoid,
            crit=crit, pre_defense=pre, element=element, melee=not ranged, skill=skill,
            status=m.status if m else None,
            tags=tuple(x for x in (skill, style, m.subskill if m else None, "attack", *extra)
                       if x)),
            dmg_internal, m)

    def _offhand_profile(self, c: Combatant, t: Combatant) -> Profile:
        """The free off-hand attack that follows a melee weapon action."""
        return self._physical_profile(c, t, None, weapon=c.second_weapon, offhand=True)

    def _thrown_profile(self, c: Combatant, t: Combatant, it: Item) -> Profile:
        """Throwing an item: the item's weapon skill aims it, Throwing adds damage."""
        r = self.rules
        skill = it.skill or "throwing"
        power, stag = r.basic_notches(skill) if skill in r.cfg["basic_attacks"] else (2, 2)
        weight = r.action_weight(it.weight_class, power, stag)
        hit = it.accuracy + c.level(skill) + self.b(c, "DEX") + self._hit_mods(c)
        pre = r.physical_raw(it.might, c.level(skill), self.b(c, "STR"), power)
        pre *= r.thrown_damage(c.level("throwing"))
        dmg_internal = max(0.0, pre - self.defense(t))
        return self._finish(c, t, Profile(
            f"Thrown {it.name}", "physical", power, stag, weight, hit=hit, avoid=self.avoid(t),
            crit=r.crit_chance(it.crit, c.level("precision")), pre_defense=pre,
            element=it.element, skill=skill,
            tags=(skill, "throwing", "attack", "ranged")), dmg_internal, None)

    def _spell_profile(self, c: Combatant, t: Combatant, m: Move | None) -> Profile:
        r, w = self.rules, c.weapon
        if m is None:  # an implement's free magic bolt
            school = self._best_school(c)
            power, stag = r.basic_notches("implement_bolt")
            base, acc, name, element, cost = r.cfg["bolt_base"], r.cfg["bolt_accuracy"], "Bolt", None, 0.0
        else:
            school, power, stag = m.school, m.power, m.stagger
            base, acc, name, element = m.base, m.accuracy, m.name, m.element
            cost = self.move_cost(c, m)[1]
        weight = r.action_weight("big" if m and m.weight == "big" else "normal", power, stag)
        hit = acc + c.level(school) + self.b(c, "INT") + self._hit_mods(c)
        avoid = self.avoid(t)
        pre = r.spell_raw(base, c.level(school), self.b(c, "INT"), power)
        dmg_internal = max(0.0, pre - self.resistance(t, element))
        style = w.style if w and w.implement else None
        return self._finish(c, t, Profile(
            name, "spell", power, stag, weight, cost_mana=cost, hit=hit, avoid=avoid,
            crit=r.crit_chance(w.crit if w else 0, c.level("precision")), pre_defense=pre,
            element=element, skill=school, status=m.status if m else None,
            tags=tuple(x for x in (school, style, m.subskill if m else None, "spell", element)
                       if x)),
            dmg_internal, m)

    def _finish(self, c: Combatant, t: Combatant, p: Profile, dmg_internal: float,
                m: Move | None) -> Profile:
        """Apply multipliers common to all attacks and fill in the chances."""
        r = self.rules
        e = t.enemy
        mult = r.element_multiplier(p.element, *(
            (e.weak, e.resist, e.immune) if e else ((), (), ())))
        dmg = dmg_internal * mult * self._rarity(c, p.skill) * self._wolf(c, "damage")
        if t.staggered:
            dmg *= r.cfg["staggered_damage"]
            if m and m.finisher.get("damage"):
                dmg *= m.finisher["damage"]
        raw = r.hit_raw(p.hit, p.avoid)
        weak = mult > 1.0
        stag = (r.stagger_amount(p.stagger, c.level(p.skill), weakness=weak,
                                 pressured=t.pressured) if t.side == ENEMY else 0.0)
        status_chance = 0.0
        if p.status:
            status_chance = self.resolver.assess(self._status_check(c, t, p)).true_chance
        block = 0.0
        if p.kind == "physical" and t.shield is not None:
            block = r.block_chance(t.shield.block, t.level("shields"))
        return replace(p, hit_raw=raw, hit_chance=true_chance(raw), damage=r.display(dmg),
                       element_mult=mult, stagger_amount=stag, status_chance=status_chance,
                       block_chance=block)

    def _status_check(self, c: Combatant, t: Combatant, p: Profile) -> Check:
        """Power: the source skill. Difficulty: the resisting skill + its attribute bonus."""
        resist = self.rules.status(p.status)["resisted_by"]
        return Check(power=c.ch.power(p.skill), difficulty=t.ch.power(resist),
                     skill_level=c.level(p.skill))

    def _heal_profile(self, c: Combatant, t: Combatant, m: Move) -> Profile:
        r = self.rules
        cost = self.move_cost(c, m)[1]
        if m.kind == "revive":
            return Profile(m.name, "revive", m.power, m.stagger, r.action_weight("normal", m.power,
                           m.stagger), cost_mana=cost, skill=m.school,
                           heal=m.revive * t.max_hp, tags=(m.school, m.subskill))
        amount = r.spell_raw(m.base, c.level(m.school), self.b(c, "WIS"), m.power)
        amount *= self._rarity(c, m.school) * self._wolf(c, "damage") * r.cfg["display_scale"]
        return Profile(m.name, "heal", m.power, m.stagger,
                       r.action_weight("normal", m.power, m.stagger), cost_mana=cost,
                       skill=m.school, heal=amount, tags=(m.school, m.subskill))

    # --- flow ------------------------------------------------------------------------------------
    def advance(self) -> Combatant | None:
        """Run turns until a party member must choose an action, or the battle ends."""
        while self.outcome is None:
            actor = self.next_actor()
            lost = self._start_turn(actor)
            if self.outcome is not None:
                break
            if lost or not actor.active:
                self._end_turn(actor, 1.0)
                continue
            if actor.side == ENEMY:
                self._enemy_turn(actor)
                continue
            self.current = actor
            return actor
        self.current = None
        return None

    def act(self, action: Action) -> None:
        actor = self.current
        if actor is None:
            raise RuntimeError("no party member is waiting to act")
        if action not in self.options(actor):
            raise ValueError(f"{action.label()} is not available")
        weight = self._execute(actor, action)
        self.current = None
        if self.outcome is None:
            self._end_turn(actor, weight)

    def _start_turn(self, c: Combatant) -> bool:
        """Start-of-turn effects. Returns True if the turn is lost."""
        r = self.rules
        self.insight = None
        if c.side == PARTY:
            c.stamina = min(c.max_stamina, c.stamina + r.cfg["stamina_regen"] * c.max_stamina)
        for s in list(c.statuses):
            dot = r.status(s).get("dot", 0)
            if dot and c.active:
                self.log.append(f"{c.name} suffers {s}.")
                self._damage(c, dot * c.max_hp)
        if not c.active:
            return True
        if c.side == ENEMY:
            if c.staggered:
                self.log.append(f"{c.name} is staggered and loses its turn.")
                c.staggered = False
                c.stagger = 0.0
                c.stagger_max *= r.cfg["stagger"]["growth"]
                return True
            c.stagger = max(0.0, c.stagger - r.cfg["stagger"]["drain"] * c.stagger_max)
        if "stun" in c.statuses:
            del c.statuses["stun"]
            self.log.append(f"{c.name} is stunned and loses the turn.")
            return True
        if c.side == PARTY:
            self._insight(c)
        return False

    def _end_turn(self, c: Combatant, weight: float) -> None:
        c.timer += self._delay(c, weight)
        for s in list(c.statuses):
            dur = c.statuses[s]
            if dur <= 0:  # lasts until cured
                continue
            c.statuses[s] = dur - 1
            if c.statuses[s] == 0:
                del c.statuses[s]
                if s == "taunted":
                    c.taunted_by = None
                if c.side == PARTY and c.active:
                    c.ch.record([f"survived_{s}"], 0, 50, True)
        if c.side == ENEMY:
            c.pressured = False
            self._plan(c)
        self._check_outcome()

    def _insight(self, c: Combatant) -> None:
        """Insight + b(WIS) vs the next enemy's cunning to see its next move."""
        if not c.ch.has("insight"):
            return
        nxt = next((x for x in self.queue_preview(8) if x.side == ENEMY), None)
        if nxt is None:
            return
        out = self.resolver.resolve(c.ch.check("insight", nxt.enemy.cunning), self.rng)
        c.ch.record(["insight"], nxt.enemy.cunning, out.assessment.raw_chance, out.success)
        if out.success:
            move = "Attack" if nxt.planned == "basic" else moves()[nxt.planned].name
            self.insight = f"{nxt.name} will use {move}"
            self.log.append(f"INSIGHT: {self.insight}.")

    # --- execution ----------------------------------------------------------------------------
    def _execute(self, c: Combatant, action: Action) -> float:
        p = self.profile(c, action)
        c.stamina -= p.cost_stamina
        c.mana -= p.cost_mana
        t = action.target
        if action.kind == "throw":
            self.inventory[action.item] -= 1
            if items()[action.item].recoverable:
                self.thrown.append((c, action.item))
        if p.kind in ("physical", "spell"):
            self._attack(c, t, p)
            if p.follow is not None and t.active and c.active and self.outcome is None:
                self._attack(c, t, self._offhand_profile(c, t))  # re-read: t may be staggered
        elif p.kind == "heal":
            before = t.hp
            t.hp = min(t.max_hp, t.hp + p.heal)
            self.log.append(f"{c.name} casts {p.name}: {t.name} +{round(t.hp - before)} HP.")
            self._train_heal(c, p, t.hp - before)
        elif p.kind == "revive":
            self._revive(t, p.heal)
            self.log.append(f"{c.name} casts {p.name}: {t.name} is back up.")
            self._train_heal(c, p, t.hp)
        elif p.kind == "cure":
            gone = [s for s in p.cures if t.statuses.pop(s, None) is not None]
            self.log.append(f"{c.name} casts {p.name}: {t.name} is cured of {', '.join(gone)}.")
            self._train_heal(c, p, 0.0)
        elif p.kind == "item":
            self._use_item(c, items()[action.item], t)
        elif p.kind == "scan":
            self._scan(c, t, p)
        else:
            self._skill_check(c, action, p)
        return p.weight

    def _train_heal(self, c: Combatant, p: Profile, restored: float) -> None:
        """Healing trains like an even match, scaled by the HP actually restored
        (in damage units). Cures, which restore no HP, count as one even task
        at the caster's own level."""
        if c.side != PARTY:
            return
        r = self.rules
        difficulty = restored / r.cfg["display_scale"] if p.kind != "cure" else c.level(p.skill)
        c.ch.record([x for x in p.tags if x], difficulty, r.cfg["heal_xp_raw"], True)

    def _roll(self, raw: float) -> bool:
        """Two-roll averaging, exactly as in the resolution core."""
        if raw >= 100:
            return True
        return (self.rng.random() * 100 + self.rng.random() * 100) / 2 < raw

    def _states(self, c: Combatant) -> list[str]:
        return ["hp_below_25"] if c.hp_fraction < 0.25 else []

    def _attack(self, c: Combatant, t: Combatant, p: Profile, counter: bool = False) -> None:
        r = self.rules
        hit = self._roll(p.hit_raw)
        if c.side == PARTY:
            diff = p.avoid if p.kind == "physical" else self.resistance(t, p.element) + p.avoid / 2
            tags = p.tags + (("solo_combat",) if self._solo(c) else ())
            c.ch.record(tags, diff, p.hit_raw, hit, states=self._states(c))
        if not hit:
            self.log.append(f"{c.name}'s {p.name} misses {t.name}.")
            if t.side == PARTY:
                t.ch.record(["evasion", "dodge"], p.hit, 100 - p.hit_raw, True,
                            states=self._states(t))
            return
        if p.melee and not counter and self._parry(t):
            self.log.append(f"{t.name} parries {c.name}'s {p.name}!")
            if t.level("one_handed") >= r.cfg["parry"]["counter_at"] and c.active:
                self._attack(t, c, self.profile(t, Action("attack", c)), counter=True)
            return
        crit = self.rng.random() * 100 < p.crit
        variance = 1 + self.rng.uniform(-1, 1) * r.cfg["damage_variance"]
        dmg = p.damage * variance * (r.cfg["crit_multiplier"] if crit else 1.0)
        blocked = p.block_chance > 0 and self.rng.random() * 100 < p.block_chance
        if blocked:
            dmg *= 1 - r.block_reduction(t.level("shields"))
        dmg = r.cap(dmg, "damage")
        tag = " CRITICAL!" if crit else ""
        weak = " WEAK!" if p.element_mult > 1 else ""
        guard = " (blocked)" if blocked else ""
        self.log.append(f"{c.name}'s {p.name} hits {t.name} for {round(dmg)}{guard}.{tag}{weak}")
        if crit and c.side == PARTY:  # crits train Precision
            c.ch.record(["critical_hit"], p.avoid, p.hit_raw, True)
        if t.side == PARTY:
            armor = t.armor.skill if t.armor else None
            shield = "shields" if t.shield is not None else None
            defense = self.defense(t) if p.kind == "physical" else self.resistance(t, p.element)
            t.ch.record([x for x in ("toughness", armor, shield) if x], p.pre_defense,
                        max(0.0, min(100.0, 50 + defense - p.pre_defense)), True,
                        states=self._states(t))
        t.hits_taken += 1
        if t.side == ENEMY:
            self._build_stagger(t, p, crit)
        self._damage(t, dmg)
        if p.status and t.active:
            self._apply_status(c, t, p)

    def _solo(self, c: Combatant) -> bool:
        """The protagonist fighting alone: this is what unlocks and trains
        Lone Wolf (it levels only by fighting alone)."""
        return c.ch.protagonist and len(self.party) == 1

    def _parry(self, t: Combatant) -> bool:
        w = t.weapon
        if not w or w.style != "one_handed" or not t.ch.has("one_handed"):
            return False
        return self.rng.random() * 100 < self.rules.parry_chance(t.level("one_handed"))

    def _build_stagger(self, t: Combatant, p: Profile, crit: bool) -> None:
        amount = p.stagger_amount * (self.rules.cfg["stagger"]["crit"] if crit else 1.0)
        if p.element_mult > 1.0:
            t.pressured = True
        if t.staggered:
            return
        t.stagger += amount
        if t.stagger >= t.stagger_max:
            t.stagger = t.stagger_max
            t.staggered = True
            if t.first_stagger_hit is None:
                t.first_stagger_hit = t.hits_taken
            self.log.append(f"{t.name} is STAGGERED!")

    def _apply_status(self, c: Combatant, t: Combatant, p: Profile) -> None:
        chk = self._status_check(c, t, p)
        out = self.resolver.resolve(chk, self.rng)
        resist = self.rules.status(p.status)["resisted_by"]
        if out.success:
            t.statuses[p.status] = self.rules.status(p.status)["duration"]
            if p.status == "taunted":
                t.taunted_by = c
            self.log.append(f"{t.name} is afflicted with {p.status}.")
            if c.side == PARTY:
                c.ch.record([p.skill], chk.difficulty, out.assessment.raw_chance, True)
        else:
            self.log.append(f"{t.name} resists {p.status}.")
            if t.side == PARTY:
                t.ch.record([resist], chk.power, 100 - out.assessment.raw_chance, True)

    def _damage(self, t: Combatant, amount: float) -> None:
        t.hp = max(0.0, t.hp - amount)
        if t.side == ENEMY:
            self._phase_check(t)
        if t.hp <= 0 and not t.down:
            t.down = True
            t.staggered = False
            t.statuses = {k: v for k, v in t.statuses.items()
                          if self.rules.status(k).get("persists")}
            if t.side == PARTY:
                t.ch.deaths += 1  # going down counts as a death
                t.ch.record(["death"], 0, 50, True)
                self.log.append(f"{t.name} falls!")
            else:
                self.log.append(f"{t.name} is defeated.")
        self._check_outcome()

    def _phase_check(self, e: Combatant) -> None:
        """Bosses change phase at 66% and 33% HP, with an announcement."""
        phases = e.enemy.phases
        while e.phase < len(phases) and e.hp > 0 and e.hp_fraction <= phases[e.phase]["at"]:
            self.log.append(phases[e.phase]["announce"])
            e.phase += 1
            self._plan(e)

    def _revive(self, t: Combatant, hp: float) -> None:
        t.down = False
        t.hp = max(1.0, min(t.max_hp, hp))

    def _use_item(self, c: Combatant, it: Item, t: Combatant) -> None:
        self.inventory[it.id] -= 1
        if it.revive:
            self._revive(t, it.revive * t.max_hp)
        t.hp = min(t.max_hp, t.hp + it.heal) if t.active else t.hp
        t.mana = min(t.max_mana, t.mana + it.mana)
        for s in it.cure:
            t.statuses.pop(s, None)
        self.log.append(f"{c.name} uses {it.name} on {t.name}.")

    def _scan(self, c: Combatant, t: Combatant, p: Profile) -> None:
        """Scan never fails. It trains like any check against the enemy's
        concealment, and the scanner's level sets how much it reveals."""
        level = max(1, c.level("scan"))  # the level it was cast at, before it trains
        chance = self.resolver.assess(p.check).raw_chance
        c.ch.record(["scan"], t.enemy.concealment, chance, True)
        key = self._scan_key(t)
        self.bestiary.add(key)
        self.scan_depth[key] = max(self.scan_depth.get(key, 0), level)
        self.log.append(f"Scan: {t.name} analysed.")

    def _skill_check(self, c: Combatant, action: Action, p: Profile) -> None:
        out = self.resolver.resolve(p.check, self.rng)
        c.ch.record([p.skill], p.check.difficulty, out.assessment.raw_chance, out.success)
        t = action.target
        if action.kind == "flee":
            self.log.append("The party escapes!" if out.success else "Couldn't escape!")
            if out.success:
                self.outcome = "fled"
                self._finish_battle()
        elif action.kind == "taunt":
            if out.success:
                t.statuses["taunted"] = self.rules.status("taunted")["duration"]
                t.taunted_by = c
                self.log.append(f"{t.name} is taunted by {c.name}.")
            else:
                self.log.append(f"{t.name} ignores the taunt.")
        else:
            if out.success:
                t.fled = True
                self.log.append(f"{t.name} flees in fear!")
                self._check_outcome()
            else:
                self.log.append(f"{t.name} stands its ground.")

    # --- enemies -------------------------------------------------------------------------------
    def _moveset(self, e: Combatant) -> dict[str, float]:
        if e.phase and e.enemy.phases:
            return dict(e.enemy.phases[e.phase - 1]["moves"])
        return dict(e.enemy.moves) or {"basic": 1.0}

    def _plan(self, e: Combatant) -> None:
        if not e.active:
            return
        ms = self._moveset(e)
        ids = list(ms)
        e.planned = self.rng.choices(ids, weights=[ms[i] for i in ids])[0]

    def choose_target(self, e: Combatant) -> Combatant:
        foes = self.foes_of(e)
        if e.taunted_by is not None and e.taunted_by.active:
            return e.taunted_by
        profile = e.enemy.profile
        if profile == "brute":
            return max(foes, key=lambda c: (c.hp, -self.party.index(c)))
        if profile == "predator":
            return min(foes, key=lambda c: (c.hp, self.party.index(c)))
        if profile == "hunter":
            casters = [c for c in foes if self._best_school(c) or (c.weapon and c.weapon.implement)]
            if casters:
                return self.rng.choice(casters)
        return self.rng.choice(foes)

    def _enemy_turn(self, e: Combatant) -> None:
        target = self.choose_target(e)
        planned = e.planned or "basic"
        action = Action("attack", target)
        if planned != "basic":
            m = moves()[planned]
            if self.can_use(e, m, target):
                action = Action("move", target, planned)
        if action.kind == "move" and moves()[planned].kind in ("heal", "revive", "cure"):
            action = Action("attack", target)
        self._end_turn(e, self._execute(e, action))

    # --- end of battle -------------------------------------------------------------------------
    def _check_outcome(self) -> None:
        if self.outcome is not None:
            return
        if not any(e.active for e in self.enemies):
            self.outcome = "victory"
        elif not any(p.active for p in self.party):
            self.outcome = "defeat"
        if self.outcome:
            self.log.append({"victory": "Victory!", "defeat": "The party has fallen."}[self.outcome])
            self._finish_battle()

    def _finish_battle(self) -> None:
        """HP and Mana carry over; Stamina refills; downed members stay down.
        After a win, thrown weapons may be picked up again."""
        if self.outcome == "victory":
            for thrower, item_id in self.thrown:
                if self.rng.random() < self.rules.recover_chance(thrower.level("throwing")):
                    self.inventory[item_id] = self.inventory.get(item_id, 0) + 1
                    self.recovered[item_id] += 1
            if self.recovered:
                self.log.append("Recovered: " + ", ".join(
                    f"{items()[i].name} x{n}" for i, n in self.recovered.items()))
        self.thrown = []
        for c in self.party:
            c.ch.hp, c.ch.mana, c.ch.down = c.hp, c.mana, c.down
            c.ch.conditions = {k: v for k, v in c.statuses.items()
                               if self.rules.status(k).get("persists")}
