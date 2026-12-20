// What a purchase really costs (Issue #237). Pure, no DOM: the listing page's "Costo total" card.
//
// The buyer's side of a CABA purchase, as a range (the defaults are editable on the card and kept per viewer):
// - Stamp tax (Impuesto de Sellos, Código Fiscal CABA): 2.7% of the price up to the Ley Tarifaria threshold and
//   3.5% above it, usually split in halves between buyer and seller. A buyer's single family home (vivienda única,
//   familiar y de ocupación permanente) is exempt up to the threshold and pays only on the excess.
//   2026 threshold: ARS 226,100,000.
// - Agency commission: CABA caps the buyer's side at 4% (Ley 2340, art. 57); 3-4% plus 21% IVA is what is charged.
// - Notary (escribano) fees, certificates and registration: typically 1.5-3% of the price, IVA included.
// A UVA mortgage is a French-system loan whose capital is counted in UVA: the instalment is constant in UVA and
// its pesos follow the index. At today's UVA and dollar the first instalment is the same French payment, so it is
// computed in USD and shown in pesos at the MEP rate, and in UVA at the BCRA's newest value, when the laptop has
// pushed them.

export const COST_DEFAULTS = Object.freeze({
  stampLowPct: 2.7, // Sellos CABA up to the threshold
  stampHighPct: 3.5, // above it
  stampThresholdArs: 226100000,
  stampBuyerShare: 0.5,
  singleHome: false, // vivienda única: exempt up to the threshold
  commissionLowPct: 3,
  commissionHighPct: 4, // Ley 2340 cap for the buyer
  ivaPct: 21,
  notaryLowPct: 1.5,
  notaryHighPct: 3,
  loanPct: 75, // share of the price a bank lends (Banco Nación: up to 75%)
  years: 20,
  tnaPct: 4.5,
  incomeRatioPct: 25, // banks ask the instalment to be at most 25% of the household income
});

const round2 = (v) => Math.round(v * 100) / 100;

// The buyer's stamp tax in USD. Without a dollar rate the threshold cannot be placed: null.
export function stampTax(priceUsd, arsPerUsd, p = COST_DEFAULTS) {
  if (!(priceUsd > 0) || !(arsPerUsd > 0)) return null;
  const ars = priceUsd * arsPerUsd;
  const over = Math.max(0, ars - p.stampThresholdArs);
  const taxArs = p.singleHome
    ? (over * p.stampHighPct) / 100
    : ars > p.stampThresholdArs
      ? (ars * p.stampHighPct) / 100
      : (ars * p.stampLowPct) / 100;
  return round2((taxArs * p.stampBuyerShare) / arsPerUsd);
}

// The all-in purchase cost: { items: [{ key, low, high }], low, high } in USD. Without a dollar rate the stamp tax
// spans from exempt to the higher rate, so the range still holds.
export function closingCosts(priceUsd, arsPerUsd, p = COST_DEFAULTS) {
  const price = Number(priceUsd);
  if (!(price > 0)) return null;
  const iva = 1 + p.ivaPct / 100;
  const stamp = stampTax(price, arsPerUsd, p);
  const items = [
    {
      key: "stamp",
      low: stamp ?? 0,
      high: stamp ?? round2((price * p.stampHighPct * p.stampBuyerShare) / 100),
    },
    {
      key: "commission",
      low: round2((price * p.commissionLowPct * iva) / 100),
      high: round2((price * p.commissionHighPct * iva) / 100),
    },
    {
      key: "notary",
      low: round2((price * p.notaryLowPct) / 100),
      high: round2((price * p.notaryHighPct) / 100),
    },
  ];
  const sum = (k) => round2(items.reduce((s, it) => s + it[k], 0));
  return {
    items,
    costsLow: sum("low"),
    costsHigh: sum("high"),
    low: round2(price + sum("low")),
    high: round2(price + sum("high")),
  };
}

// The constant instalment of a French-system loan (capital, nominal annual rate in %, months).
export function frenchPayment(capital, tnaPct, months) {
  if (!(capital > 0) || !(months > 0)) return null;
  const i = tnaPct / 100 / 12;
  if (i === 0) return capital / months;
  return (capital * i) / (1 - (1 + i) ** -months);
}

// The first months of the schedule: [{ month, payment, interest, principal, balance }].
export function frenchSchedule(capital, tnaPct, months, upTo = months) {
  const payment = frenchPayment(capital, tnaPct, months);
  if (payment === null) return [];
  const i = tnaPct / 100 / 12;
  const out = [];
  let balance = capital;
  for (let month = 1; month <= Math.min(upTo, months); month++) {
    const interest = balance * i;
    const principal = payment - interest;
    balance = Math.max(0, balance - principal);
    out.push({ month, payment, interest, principal, balance });
  }
  return out;
}

// The mortgage simulation for one listing: the loan, the first instalment (USD and, with a rate, ARS), the cash
// needed up front (price minus the loan plus the closing costs) and, with expensas, the monthly outlay.
// `incomeArs` (optional) gives the instalment-to-income check against the bank's ratio.
export function mortgage(priceUsd, arsPerUsd, opts = {}) {
  const p = { ...COST_DEFAULTS, ...opts };
  const price = Number(priceUsd);
  if (!(price > 0)) return null;
  const rate = Number(arsPerUsd) > 0 ? Number(arsPerUsd) : null;
  const loanUsd = round2((price * p.loanPct) / 100);
  const months = Math.round(p.years * 12);
  const paymentUsd = frenchPayment(loanUsd, p.tnaPct, months);
  const costs = closingCosts(price, rate, p);
  // In whole pesos, as a bank's simulator shows it; the income figures follow from that rounded instalment.
  const paymentArs =
    rate && paymentUsd !== null ? Math.round(paymentUsd * rate) : null;
  // In UVA (the unit the loan is actually counted in), with the newest UVA value; null without one.
  const uva = rate && Number(opts.uvaArs) > 0 ? Number(opts.uvaArs) : null;
  const expensas =
    Number(opts.expensasArs) > 0 ? Number(opts.expensasArs) : null;
  const income = Number(opts.incomeArs) > 0 ? Number(opts.incomeArs) : null;
  return {
    loanUsd,
    months,
    paymentUsd: paymentUsd === null ? null : round2(paymentUsd),
    paymentArs,
    loanUva: uva ? Math.round((loanUsd * rate) / uva) : null,
    paymentUva:
      uva && paymentUsd !== null ? round2((paymentUsd * rate) / uva) : null,
    monthlyArs:
      paymentArs === null ? null : Math.round(paymentArs + (expensas || 0)),
    cashLowUsd: round2(price - loanUsd + costs.costsLow),
    cashHighUsd: round2(price - loanUsd + costs.costsHigh),
    // The income a bank asks for this instalment, and whether the given income reaches it.
    minIncomeArs:
      paymentArs === null
        ? null
        : Math.round(paymentArs / (p.incomeRatioPct / 100)),
    incomeShare: paymentArs !== null && income ? paymentArs / income : null,
    affordable:
      paymentArs !== null && income
        ? paymentArs <= (income * p.incomeRatioPct) / 100
        : null,
  };
}

// For the Matches cost filters (Issue #375): a listing's monthly outlay in pesos (first instalment + expensas) and
// its all-in cost in USD (price + the high end of the closing costs). null when it cannot be told (no USD price,
// or no dollar rate for pesos).
export function monthlyOutlayArs(
  listing,
  arsPerUsd,
  uvaArs,
  params = COST_DEFAULTS,
) {
  const sim = mortgage(listing && listing.usd_price, arsPerUsd, {
    ...params,
    uvaArs,
    expensasArs: listing && listing.expensas_ars,
  });
  return sim ? sim.monthlyArs : null;
}

export function allInHighUsd(listing, arsPerUsd, params = COST_DEFAULTS) {
  const costs = closingCosts(listing && listing.usd_price, arsPerUsd, params);
  return costs ? costs.high : null;
}
