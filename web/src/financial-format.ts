// Author: benoitmarsot

const digits = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
const decimal = new Intl.NumberFormat(undefined, { ...digits, useGrouping: false });
const percent = new Intl.NumberFormat(undefined, { ...digits, style: "percent" });

type Decimal = string | number | null;

// Pass API decimal strings straight to Intl to avoid binary floating-point conversion.
export const formatDecimal = (value: Decimal) =>
  value === null ? null : decimal.format(value as number | `${number}`);
export const formatPercent = (value: Decimal) =>
  value === null ? null : percent.format(value as number | `${number}`);
export const usd = (value: Decimal) => value === null ? null : `${formatDecimal(value)} USD`;
