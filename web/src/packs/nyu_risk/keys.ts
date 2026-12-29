export const portfolioKeys = {
  all: ['nyu_risk', 'portfolios'] as const,
  list: () => [...portfolioKeys.all, 'list'] as const,
  detail: (name: string) => [...portfolioKeys.all, 'detail', name] as const,
};
