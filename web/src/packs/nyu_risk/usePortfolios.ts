import { useQuery } from '@tanstack/react-query';
import { useSettledServerPacks } from '@/hooks/useServerPacks';
import { getPortfolio, getPortfolios } from './api';
import { portfolioKeys } from './keys';

export function usePortfolios() {
  const enabled = useSettledServerPacks()?.has('nyu_risk') === true;
  return useQuery({ queryKey: portfolioKeys.list(), queryFn: getPortfolios, staleTime: 60_000, enabled });
}

export function usePortfolio(name: string | undefined) {
  return useQuery({
    queryKey: portfolioKeys.detail(name ?? ''),
    queryFn: ({ signal }) => getPortfolio(name ?? '', signal),
    enabled: name !== undefined,
    staleTime: 5 * 60_000,
  });
}
