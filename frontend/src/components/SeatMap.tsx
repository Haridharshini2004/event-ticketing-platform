import type { SeatSection } from "../types";

/** Clickable seat grid. Selection is capped at `max` (10 per booking). */
export default function SeatMap({ section, selected, onToggle, max }: {
  section: SeatSection; selected: string[]; onToggle: (id: string) => void; max: number;
}) {
  const rows = new Map<number, SeatSection["seats"]>();
  for (const seat of section.seats) rows.set(seat.row, [...(rows.get(seat.row) ?? []), seat]);
  return (
    <div className="seat-map" role="group" aria-label={`${section.section} seats`}>
      <div className="stage">STAGE</div>
      <div className="seat-rows">
        {[...rows.entries()].map(([row, seats]) => (
          <div key={row} className="seat-row">
            <span className="row-label">{seats[0].label.replace(/\d+$/, "")}</span>
            {seats.map((seat) => {
              const isSelected = selected.includes(seat.id);
              const disabled = !seat.available || (!isSelected && selected.length >= max);
              return (
                <button key={seat.id} type="button" disabled={disabled}
                  className={`seat${isSelected ? " selected" : ""}${seat.available ? "" : " taken"}`}
                  aria-pressed={isSelected} aria-label={`Seat ${seat.label}${seat.available ? "" : ", taken"}`}
                  title={seat.label} onClick={() => onToggle(seat.id)}>
                  {seat.number}
                </button>
              );
            })}
          </div>
        ))}
      </div>
      <div className="seat-legend">
        <span><i className="seat" /> Available</span>
        <span><i className="seat selected" /> Your pick</span>
        <span><i className="seat taken" /> Taken</span>
      </div>
    </div>
  );
}
