"""Demos for each finished layer.

    python -m rankersim.demo            # Layer 1: forecasts and honest odds
    python -m rankersim.demo skills     # Layer 2: unlocks, XP, attributes
"""

import random

from .forecast import Forecast, uncertainty
from .resolution import Check, Resolver


def main(trials: int = 100_000, seed: int = 1) -> None:
    r = Resolver.from_config()
    rng = random.Random(seed)

    a = r.assess(Check(power=48.8, difficulty=40, skill_level=20))
    print(Forecast("Lockpick", a, target="[placeholder chest]",
                   on_fail=["pick breaks", "noise"]).render())

    power = r.power(skill_level=45, attribute=120)
    check = Check(power=power, difficulty=40, skill_level=45, proficiency=100)
    a = r.assess(check)
    print(Forecast("Brew", a, target="[placeholder potion]", graded=True,
                   show_crit=True, on_fail=["ingredients lost"]).render())
    print("Same brew seen with Analysis 20:")
    print(Forecast("Brew", a, target="[placeholder potion]",
                   uncertainty=uncertainty(20)).render())

    outs = [r.resolve(check, rng) for _ in range(trials)]
    pct = lambda n: f"{n / trials * 100:.3f}%"
    print(f"\n{trials:,} simulated brews (forecast vs rolled):")
    print(f"  success  {a.true_chance:.3f}%  vs {pct(sum(o.success for o in outs))}")
    print(f"  critical {a.true_chance * a.crit_success_rate / 100:.3f}%  "
          f"vs {pct(sum(o.critical for o in outs))}")
    print(f"  botch    {a.botch_chance:.4f}%  vs {pct(sum(o.botch for o in outs))}")


def skills_demo(seed: int = 1) -> None:
    from .actions import default_actions, forecast, perform
    from .character import Character

    rng, acts, ch = random.Random(seed), default_actions(), Character()

    def show(use):
        for s in use.unlocked:
            print(f"  ** unlocked {ch.definition(s).name}")
        for s, old, new in use.level_ups:
            print(f"  {ch.definition(s).name} {old} -> {new}")
        for s, m, opts in use.evolutions:
            print(f"  {ch.definition(s).name} can evolve at {m}: {', '.join(opts)}")

    print("Forage x30 at difficulty 10:")
    for _ in range(30):
        show(perform(ch, acts["forage"], 10, rng=rng)[1])
    ch.give_item("lockpicks")
    print("Got lockpicks. First look at a lock:")
    print(forecast(ch, acts["pick_lock"], 15, "[placeholder chest]").render())
    for _ in range(10):
        show(perform(ch, acts["pick_lock"], 15, rng=rng)[1])
    ch.give_item("sword")
    print("Got a sword. Strike x60 at difficulty 20:")
    for _ in range(60):
        show(perform(ch, acts["sword_strike"], 20, rng=rng)[1])
    print("Attributes:", {k: round(v, 1) for k, v in ch.attributes().items()})


if __name__ == "__main__":
    import sys
    skills_demo() if sys.argv[1:] == ["skills"] else main()
