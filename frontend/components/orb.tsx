"use client";

/** CSS-only 3D "data core" used on the Copilot empty state. */
export function NexusOrb({ chips }: { chips: string[] }) {
  const [c1, c2, c3, c4] = chips;
  return (
    <div className="orb-scene mx-auto" aria-hidden>
      <div className="orb-core" />
      <div className="orb-ring r1">
        <span className="orb-sat" />
      </div>
      <div className="orb-ring r2">
        <span className="orb-sat gold" />
      </div>
      <div className="orb-ring r3">
        <span className="orb-sat" />
      </div>
      {c1 && <span className="orb-chip c1 tabular">{c1}</span>}
      {c2 && <span className="orb-chip c2 tabular">{c2}</span>}
      {c3 && <span className="orb-chip c3 tabular">{c3}</span>}
      {c4 && <span className="orb-chip c4 tabular">{c4}</span>}
    </div>
  );
}
