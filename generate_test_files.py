"""Generate local ranking examples. Rerunning refreshes their modification dates."""

import os
import re
import time
from datetime import datetime
from pathlib import Path

from src.chunker import chunk_text

OUTPUT = Path(__file__).resolve().parent / "test_files" / "ranking"
DAY_NS = 86_400_000_000_000


def project_report(count):
    sentences = [
        "Cedarbrook will reopen the riverside trail this spring.",
        "The Cedarbrook council approved the construction budget in January.",
        "Engineers surveyed the Cedarbrook footbridge after the thaw.",
        "Several Cedarbrook residents requested better lighting near the entrance.",
        "The Cedarbrook garden club volunteered to plant native shrubs.",
        "The Cedarbrook school will provide space for public meetings.",
        "A Cedarbrook contractor will install benches along the path.",
        "The Cedarbrook library will display maps of the proposed route.",
        "The Cedarbrook cycling group plans to inspect the new crossings.",
        "The Cedarbrook newsletter will announce the final opening date.",
    ]
    return " ".join(s if i < count else s.replace("Cedarbrook", "local")
                    for i, s in enumerate(sentences))


def development_report(count):
    # Each 150-word chunk has a 90-word core between two neutral 30-word sections.
    bridge = (
        "The committee reviewed the latest figures and recorded its decisions in the minutes. "
        "Staff will circulate updated drawings and collect written comments before the next "
        "meeting at the town hall."
    )
    topics = [
        "The first phase includes twelve affordable homes close to the bus stop.",
        "The drainage plan directs roof runoff into gardens beside the shared courtyard.",
        "The pedestrian entrance will connect the new apartments to the public park.",
        "The final inspection will cover accessible entrances and lighting along the walkways.",
    ]
    sections = [bridge]
    for i, topic in enumerate(topics):
        name = "Pinehaven" if i < count else "Oakridge"
        core = (
            f"Construction update for {name}. {topic} "
            f"The {name} housing association has requested a detailed estimate for this stage "
            "of the work. The contractor expects deliveries to begin in May and will keep "
            "the main road open throughout construction. Residents can visit the planning "
            f"office to see a model of {name} and discuss the proposed schedule with the "
            "site manager. A public notice will list any changes affecting access to nearby "
            "homes during the summer months. Work will pause on weekends."
        )
        sections.extend([core, bridge])
    return "\n\n".join(sections)


def examples():
    lease = (
        "The Maplecrest apartment lease expires in June. Tenants may renew for another "
        "year by signing the agreement before May. Rent includes water and parking."
    )
    for title in ("Maplecrest", "Maplecrest Lease", "Maplecrest Apartment Lease Renewal Notes", "Rental Summary"):
        yield title, lease, "maplecrest", [1], 0

    for title, count in zip(("Project Overview", "Project Report", "Project Analysis"), (1, 4, 10)):
        yield title, project_report(count), "cedarbrook", [count], 0

    notes = (
        "The Birchwood neighborhood association met to discuss repairs to the playground. "
        "Members voted to replace the swings and ask the parks department for a cost estimate."
    )
    for letter, days in zip("ABC", (0, 180, 360)):
        yield f"Meeting Notes {letter}", notes, "birchwood", [1], days

    for title, count in zip(("Development Brief", "Development Report", "Development Review"), (1, 2, 4)):
        yield title, development_report(count), "pinehaven", [3] * count + [0] * (4 - count), 0


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    now = time.time_ns()
    for title, text, term, expected, days in examples():
        path = OUTPUT / f"{title}.txt"
        chunks = chunk_text(text)
        hits = [len(re.findall(rf"\b{term}\b", chunk.lower())) for chunk in chunks]
        if hits != expected or (len(chunks) > 1 and any(len(c.split()) != 150 for c in chunks)):
            raise ValueError(f"Unexpected chunk layout for {title}: {hits}, {len(text.split())} words")

        path.write_text(text + "\n", encoding="utf-8")
        os.utime(path, ns=(now, now - days * DAY_NS))
        modified = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
        print(f"{path.name}: {len(text.split())} words, {term} per chunk {hits}, modified {modified}")


if __name__ == "__main__":
    main()
