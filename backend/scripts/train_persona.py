"""Test the model behind the quiz on made-up people, then teach it from the real answers.

The made-up people don't behave the way the starting estimates say, so this shows whether the
model can learn. It says nothing about how well real people are understood: nobody knows their
true kind, so that can't be measured.

Usage (from the backend/ folder):
    python -m scripts.train_persona
"""

import random
import sys

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import persona
from app.db import DatabaseNotConfigured, get_engine

COMMON = [k for k, q in persona.BANK.items() if not q.personal or q.needs == "amount"]  # what anyone can be asked


def made_up_world(rnd: random.Random) -> dict:
    """Answers that differ from the starting estimates: some questions tell a lot, others nothing."""
    world = persona.start()
    tables = {}
    for k, table in world["tables"].items():
        trust = rnd.choice([0.0, 0.5, 1.0, 1.3])  # 0: every kind answers the same
        rows = [[max(0.02, 1 / 3 + (v - 1 / 3) * trust) for v in row] for row in table]
        tables[k] = [[v / sum(row) for v in row] for row in rows]
    return {"classes": world["classes"], "tables": tables}


def person(world: dict, rnd: random.Random) -> tuple[int, dict[str, int]]:
    kind = rnd.choices(range(3), world["classes"])[0]
    return kind, {k: rnd.choices(range(3), world["tables"][k][kind])[0] for k in COMMON}


def interview(model: dict, answers: dict[str, int], questions: int, adapt: bool) -> list[float]:
    """Ask so many questions and return what the model thinks of this person."""
    told = {}
    for k in COMMON[:questions]:
        if adapt:
            now = persona.posterior(model, told)
            k = max((x for x in COMMON if x not in told), key=lambda x: persona.gain(model, now, x))
        told[k] = answers[k]
    return persona.posterior(model, told)


def right(model: dict, people: list[tuple[int, dict]], questions: int, adapt: bool) -> float:
    """How often the most likely kind is the true one."""
    guesses = [interview(model, a, questions, adapt) for _, a in people]
    return sum(p.index(max(p)) == kind for p, (kind, _) in zip(guesses, people)) / len(people)


def compare(seed: int, learn_from: int = 1000, test_on: int = 1500, questions: int = 4) -> tuple[float, float, float]:
    """Right guesses for the same questions for all, for adapting ones, and for adapting ones after learning."""
    rnd = random.Random(seed)
    world, first = made_up_world(rnd), persona.start()
    learned = persona.fit([person(world, rnd)[1] for _ in range(learn_from)])
    people = [person(world, rnd) for _ in range(test_on)]
    return right(first, people, questions, False), right(first, people, questions, True), right(learned, people, questions, True)


def main() -> None:
    runs = [compare(seed) for seed in range(10)]
    fixed, adapting, learned = (sum(r[n] for r in runs) / len(runs) * 100 for n in range(3))
    print("Made-up people whose kind was guessed right after 4 questions:")
    print(f"  the same questions for everyone  {fixed:.0f}%")
    print(f"  questions that adapt             {adapting:.0f}%")
    print(f"  adapting, after learning         {learned:.0f}%")
    try:
        with Session(get_engine()) as db:
            people = persona.learn(db)
    except DatabaseNotConfigured as e:
        sys.exit(str(e))
    except OperationalError as e:
        sys.exit(f"Cannot use the database: {e.orig}")
    print(f"Learned from the answers of {people} people." if people >= persona.MIN_PEOPLE
          else f"{people} people have taken the quiz. Learning starts at {persona.MIN_PEOPLE}, so the starting estimates stay in use.")


if __name__ == "__main__":
    main()
