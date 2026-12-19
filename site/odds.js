// Must match model.py: american_to_decimal, devig, kelly_stake.
export const americanToDecimal = a => 1 + (a > 0 ? a / 100 : 100 / -a);
export const decimalToAmerican = d => Math.round(d >= 2 ? (d - 1) * 100 : -100 / (d - 1));
export const devig = (da, db) => (1 / da) / (1 / da + 1 / db);
export const clv = (taken, closeThis, closeOther) =>
  americanToDecimal(taken) * devig(americanToDecimal(closeThis), americanToDecimal(closeOther)) - 1;
export function kellyStake(p, dec, bank, kelly, maxStake) {
  const f = (p * dec - 1) / (dec - 1);
  return bank * Math.min(Math.max(f, 0) * kelly, maxStake);
}
