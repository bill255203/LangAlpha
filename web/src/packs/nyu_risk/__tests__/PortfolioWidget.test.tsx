import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import i18n from '@/i18n';
import { api } from '@/api/client';
import { renderWithProviders } from '@/test/utils';
import copy from '../locales/nyuRisk/en-US.json';
import type { Portfolio, PortfolioDetail } from '../api';
import { PortfolioWidget } from '../PortfolioWidget';

/** The widget against the routes: the menu holds what the server lists, and a figure it left out is worded, not drawn as 0. */

vi.mock('@/hooks/useServerPacks', async (original) => ({
  ...(await original<object>()),
  useSettledServerPacks: () => ({ has: () => true }),
}));

const EQUITY: Portfolio = { name: 'pm_equity', fund: 'Stern', pm: 'Alice', aggregate: false };
const TOTAL: Portfolio = { name: 'stern-aggregate', fund: 'Stern', pm: '', aggregate: true };
const OWN: Portfolio = { name: 'mine', fund: null, pm: '', aggregate: false };

const DETAIL: PortfolioDetail = {
  portfolio: EQUITY,
  prices_as_of: '2026-12-28',
  computed_at: '2026-12-29T10:00:00Z',
  market_value: 1500,
  n_holdings: 2,
  n_priced: 2,
  unrealized: -250,
  n_unrealized: 2,
  n_unrealized_of: 2,
  has_trades: true,
  expired: [],
  holdings: [
    { key: 'AAA', instrument_type: 'equity', quantity: 100, price: 10, price_source: 'yfinance', market_value: 1000, exposure: 1000, unrealized: -300, unrealized_missing: null },
    { key: 'BBB', instrument_type: 'equity', quantity: 5, price: 100, price_source: 'yfinance', market_value: 500, exposure: 500, unrealized: 50, unrealized_missing: null },
  ],
  limits: {
    status: 'ok', nav: 10_000, estimated: false, left_out: [],
    rows: [{ limit: 'net', value: 0.15, warn: 0.4, block: 0.5, status: 'ok', on: null }],
  },
};

function serve(portfolios: Portfolio[], detail: Partial<PortfolioDetail> | Error = {}) {
  return vi.spyOn(api, 'get').mockImplementation(async (url: string) => {
    if (url.endsWith('/portfolios')) return { data: { portfolios }, status: 200, statusText: '', headers: {} } as never;
    if (detail instanceof Error) throw detail;
    const portfolio = portfolios.find((p) => url.endsWith(`/${p.name}`));
    return { data: { ...DETAIL, portfolio, ...detail }, status: 200, statusText: '', headers: {} } as never;
  });
}

const draw = (config: Record<string, unknown> = {}, updateConfig = vi.fn()) => {
  renderWithProviders(<PortfolioWidget instance={{ id: 'w', config }} updateConfig={updateConfig} />);
  return updateConfig;
};

beforeAll(() => {
  // The suite loads finance's copy; the pack's namespace is added here.
  i18n.addResourceBundle('en-US', 'nyuRisk', copy, true, true);
});
afterEach(() => vi.restoreAllMocks());

describe('the portfolio widget', () => {
  it('lists what the server lists and stores the one picked', async () => {
    serve([EQUITY, OWN]);
    const updateConfig = draw();
    const menu = await screen.findByRole('combobox', { name: copy.portfolio.choose });
    expect(within(menu).getAllByRole('option').map((o) => o.textContent)).toEqual(['pm_equity · Alice', 'mine']);
    await userEvent.selectOptions(menu, 'mine');
    expect(updateConfig).toHaveBeenCalledWith({ portfolio: 'mine' });
  });

  it('shows the worth, the unrealised P&L, the holdings and the limits', async () => {
    serve([EQUITY]);
    draw();
    expect(await screen.findByText('$1,500')).toBeInTheDocument();
    expect(screen.getByText('-$250')).toBeInTheDocument();
    expect(screen.getByText('-$300')).toBeInTheDocument();
    expect(screen.getByText('BBB')).toBeInTheDocument();
    expect(screen.getByText(copy.limits.says.ok)).toBeInTheDocument();
  });

  it('falls back to the first portfolio when the stored one is no longer the user’s', async () => {
    const get = serve([EQUITY]);
    draw({ portfolio: 'gone' });
    await screen.findByText('$1,500');
    expect(get.mock.calls.map(([url]) => url)).not.toContain('/api/v1/nyu-risk/portfolios/gone');
  });

  it('says the prices are missing rather than show 0', async () => {
    serve([EQUITY], {
      market_value: null, prices_as_of: null, n_priced: 0, unrealized: null, n_unrealized: 0,
      holdings: DETAIL.holdings.map((h) => ({ ...h, price: null, market_value: null, exposure: null, unrealized: null, unrealized_missing: 'no_price' as const })),
      limits: { ...DETAIL.limits, status: 'no_prices', rows: [] },
    });
    draw();
    expect(await screen.findByText(copy.portfolio.noPrices)).toBeInTheDocument();
    expect(screen.getAllByText(copy.portfolio.noPrice, { selector: 'td > span' }).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(copy.portfolio.pnlUnknown)).toBeInTheDocument();
    expect(screen.getByText(copy.limits.says.no_prices)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\$0/);
  });

  it('shows a future by its exposure, not a worth of 0', async () => {
    serve([EQUITY], { holdings: [{ ...DETAIL.holdings[0], instrument_type: 'future', market_value: 0, exposure: -7000 }] });
    draw();
    expect(await screen.findByText('-$7,000')).toBeInTheDocument();
    expect(screen.getByText(copy.portfolio.futureExposure)).toBeInTheDocument();
  });

  it('says how much a partly priced total leaves out', async () => {
    serve([EQUITY], { n_priced: 1, n_unrealized: 1 });
    draw();
    expect(await screen.findByText('1 holding has no price and is not counted.')).toBeInTheDocument();
    expect(screen.getByText('1 holding has no usable cost or price and is not counted.')).toBeInTheDocument();
  });

  it('says a missing NAV leaves the limits unconfirmed', async () => {
    serve([EQUITY], { limits: { ...DETAIL.limits, status: 'no_nav', nav: null, estimated: true } });
    draw();
    expect(await screen.findByText(new RegExp(copy.limits.says.no_nav))).toBeInTheDocument();
    expect(screen.getByText(copy.limits.colEstimate)).toBeInTheDocument();
    expect(screen.queryByText(copy.limits.status.ok)).not.toBeInTheDocument();
    expect(screen.queryByText(copy.limits.row.ok)).not.toBeInTheDocument();
    expect(screen.getByText(copy.limits.row.unconfirmed)).toBeInTheDocument();
  });

  it('gives management the fund’s total with no P&L a holding', async () => {
    serve([TOTAL]);
    draw();
    expect(await screen.findByRole('option', { name: 'Stern: fund total' })).toBeInTheDocument();
    await screen.findByText('$1,500');
    expect(screen.queryByRole('columnheader', { name: copy.portfolio.colPnl })).not.toBeInTheDocument();
  });

  it('says so when there is no portfolio, and when a read fails', async () => {
    serve([]);
    draw();
    expect(await screen.findByText(copy.portfolio.none)).toBeInTheDocument();
    vi.restoreAllMocks();
    serve([EQUITY], new Error('Network Error'));
    draw();
    expect(await screen.findByText(copy.portfolio.detailFailed)).toBeInTheDocument();
  });
});
