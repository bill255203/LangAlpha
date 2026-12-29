import { api } from '@/api/client';

/** `src/packs/nyu_risk/routes.py` holds each field's meaning. */
export interface Portfolio {
  name: string;
  fund: string | null;
  pm: string;
  aggregate: boolean;
}

export interface Holding {
  key: string;
  instrument_type: string;
  quantity: number;
  price: number | null;
  price_source: string | null;
  market_value: number | null;
  exposure: number | null;
  unrealized: number | null;
  unrealized_missing: 'no_price' | 'no_cost' | 'trades_differ' | 'not_comparable' | 'cash' | null;
}

export interface LimitRow {
  limit: string;
  value: number | null;
  warn: number;
  block: number;
  status: 'ok' | 'warn' | 'block' | 'unknown';
  on: string | null;
}

export interface Limits {
  status: 'ok' | 'warn' | 'block' | 'incomplete' | 'no_nav' | 'no_prices';
  nav: number | null;
  estimated: boolean;
  left_out: string[];
  rows: LimitRow[];
}

export interface PortfolioDetail {
  portfolio: Portfolio;
  prices_as_of: string | null;
  computed_at: string;
  market_value: number | null;
  n_holdings: number;
  n_priced: number;
  unrealized: number | null;
  n_unrealized: number;
  n_unrealized_of: number;
  has_trades: boolean;
  expired: string[];
  holdings: Holding[];
  limits: Limits;
}

export async function getPortfolios(): Promise<Portfolio[]> {
  const { data } = await api.get<{ portfolios: Portfolio[] }>('/api/v1/nyu-risk/portfolios');
  return data.portfolios;
}

/** Prices the portfolio where nobody has in the last quarter of an hour, which takes 10 to 20 seconds. */
export async function getPortfolio(name: string, signal?: AbortSignal): Promise<PortfolioDetail> {
  const { data } = await api.get<PortfolioDetail>(`/api/v1/nyu-risk/portfolios/${encodeURIComponent(name)}`, { signal });
  return data;
}
