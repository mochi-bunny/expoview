/** Show cents as a price. */
export function formatMoney(cents) {
  return `$${(cents / 100).toFixed(2)}`;
}
