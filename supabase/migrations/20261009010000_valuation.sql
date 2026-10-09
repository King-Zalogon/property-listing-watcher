-- The valuation model's estimate and 80% interval in USD (Issue #233). Set by the laptop only when
-- the model's temporal backtest passed its gate; null otherwise.
alter table public.listings
  add column estimate_usd numeric,
  add column estimate_low_usd numeric,
  add column estimate_high_usd numeric;
