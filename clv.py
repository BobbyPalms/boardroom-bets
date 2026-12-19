"""Live bet ledger with closing-line value (CLV): the fastest honest read on whether you have an edge.

  python clv.py add  "WAS@MIN over 43.5" -110          # log a bet at the price you got
  python clv.py close 3 -125 +105                       # bet id, closing price on your side, other side
  python clv.py result 3 win|loss|push
  python clv.py report

CLV = your decimal price / the no-vig closing decimal price - 1. Positive average CLV over a few
hundred bets is strong evidence of skill long before win/loss results are.
"""
import csv
import os
import sys
from datetime import date

from model import american_to_decimal, devig

LEDGER = "bets.csv"
# Same columns as the site tracker's CSV export, so one ledger works in both.
FIELDS = ["id", "date", "sport", "event", "bet", "market", "odds_taken", "stake_units", "model_p",
          "model_ev", "close_this", "close_other", "result", "notes"]


def load():
    if not os.path.exists(LEDGER):
        return []
    with open(LEDGER, newline="") as fh:
        return list(csv.DictReader(fh))


def save(rows):
    with open(LEDGER, "w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS, restval="")
        w.writeheader()
        w.writerows(rows)


def clv(odds_taken, close_this, close_other):
    fair = devig(american_to_decimal(close_this), american_to_decimal(close_other))
    return american_to_decimal(odds_taken) * fair - 1


def find(rows, bet_id):
    for r in rows:
        if r["id"] == bet_id:
            return r
    sys.exit(f"no bet with id {bet_id}")


def report(rows):
    closed = [r for r in rows if r["close_this"]]
    vals = [clv(float(r["odds_taken"]), float(r["close_this"]), float(r["close_other"])) for r in closed]
    graded = [r for r in rows if r["result"]]
    profit = sum(american_to_decimal(float(r["odds_taken"])) - 1 if r["result"] == "win"
                 else -1 if r["result"] == "loss" else 0 for r in graded)
    print(f"bets {len(rows)}  with closing line {len(closed)}  graded {len(graded)}")
    if vals:
        print(f"avg CLV {sum(vals) / len(vals):+.2%}   beat close {sum(v > 0 for v in vals) / len(vals):.0%}")
    if graded:
        print(f"units {profit:+.2f}   ROI {profit / len(graded):+.2%}")


if __name__ == "__main__":
    rows, cmd, args = load(), sys.argv[1], sys.argv[2:]
    if cmd == "add":
        rows.append(dict(dict.fromkeys(FIELDS, ""), id=str(len(rows) + 1), date=date.today().isoformat(),
                         bet=args[0], odds_taken=float(args[1]), stake_units=1))
    elif cmd == "close":
        r = find(rows, args[0])
        r["close_this"], r["close_other"] = float(args[1]), float(args[2])
    elif cmd == "result":
        if args[1] not in ("win", "loss", "push"):
            sys.exit("result must be win, loss or push")
        find(rows, args[0])["result"] = args[1]
    report(rows) if cmd == "report" else save(rows)
