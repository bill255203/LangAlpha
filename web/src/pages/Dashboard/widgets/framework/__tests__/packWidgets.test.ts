import { afterEach, expect, it, vi } from 'vitest';

/** The default layout with a pack's portfolio widget and without one. */

afterEach(() => {
  vi.doUnmock('virtual:packs/dashboardWidgets');
  vi.resetModules();
});

const PART = {
  widgets: [{ type: 'nyu_risk.portfolio', titleKey: 't', descriptionKey: 'd', component: () => null, defaultSize: { w: 4, h: 18 }, minSize: { w: 3, h: 10 }, maxSize: { w: 12, h: 36 }, replacesHoldings: true }],
};

async function presets(parts: unknown[]) {
  vi.resetModules();
  vi.doMock('virtual:packs/dashboardWidgets', () => ({ default: parts }));
  return import('../../presets');
}

it('keeps the built-in layout when no pack replaces the holdings', async () => {
  const { defaultLayout } = await presets([]);
  expect(defaultLayout().widgets.map((w) => w.type)).toEqual([
    'markets.overview', 'insight.brief', 'personal.portfolioWatchlist', 'news.feed', 'calendar.earnings',
  ]);
});

it("puts the pack's widget in the holdings' place, the watchlist under it and nothing overlapping", async () => {
  const { defaultLayout, getPreset } = await presets([{ pack: 'nyu_risk', part: PART }]);
  const layout = defaultLayout();
  expect(layout.widgets.map((w) => w.type)).toEqual([
    'markets.overview', 'insight.brief', 'nyu_risk.portfolio', 'watchlist.list', 'news.feed', 'calendar.earnings',
  ]);
  const rail = (layout.layouts.lg ?? []).filter((l) => l.x === 8);
  expect(rail.map((l) => [l.i, l.y, l.h])).toEqual([
    ['default-nyu_risk.portfolio', 7, 18], ['default-watchlist.list', 25, 14], ['default-calendar.earnings', 39, 14],
  ]);
  // The other presets are the user's own pick and keep the built-in card.
  expect(getPreset('researcher').widgets.map((w) => w.type)).toContain('personal.portfolioWatchlist');
});
