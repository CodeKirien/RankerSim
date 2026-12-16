"""Phase 1 demo: forecasts and honest odds.  Run: python -m rankersim.demo"""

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


if __name__ == "__main__":
    main()
