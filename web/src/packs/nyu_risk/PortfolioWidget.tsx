import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SkeletonBar } from '@/components/ui/skeleton';
import { useLocale } from '@/hooks/useLocale';
import { useSettledServerPacks } from '@/hooks/useServerPacks';
import { createFormatter, DASH, formatCalendarDay, formatList, grouped } from '@/lib/format';
import type { DashboardWidgetProps } from '@/packs/slots/dashboardWidgets';
import type { Holding, LimitRow, Limits, Portfolio, PortfolioDetail } from './api';
import { usePortfolio, usePortfolios } from './usePortfolios';

/** Rows shown before "show all": the largest exposures. */
const SHORT_LIST = 8;

const usd = createFormatter({ style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
const signedUsd = createFormatter({ style: 'currency', currency: 'USD', maximumFractionDigits: 0, signDisplay: 'exceptZero' });
const share = createFormatter({ style: 'percent', maximumFractionDigits: 1 });

const STATUS_TONE: Record<Limits['status'], string> = {
  ok: 'success',
  warn: 'warning',
  block: 'danger',
  incomplete: 'warning',
  no_nav: 'warning',
  no_prices: 'warning',
};
const ROW_TONE: Record<LimitRow['status'], string> = { ok: 'faint', warn: 'warning', block: 'danger', unknown: 'faint' };

function Pnl({ value }: { value: number }) {
  const locale = useLocale();
  const dir = Math.round(value) === 0 ? 'flat' : value > 0 ? 'up' : 'down';
  return <span className="term-chg" data-dir={dir}>{signedUsd(value, locale)}</span>;
}

/**
 * One portfolio of those the user's role lets them see: what it holds, its
 * worth, its unrealised P&L and where it stands against its risk limits. What
 * the server could not work out is said in words, never drawn as 0.
 */
export function PortfolioWidget({ instance, updateConfig }: DashboardWidgetProps) {
  const { t } = useTranslation();
  const packs = useSettledServerPacks();
  const list = usePortfolios();
  const stored = instance.config.portfolio;
  // A stored one the user may no longer see gives way to the first.
  const chosen = list.data?.find((p) => p.name === stored) ?? list.data?.[0];
  const detail = usePortfolio(chosen?.name);

  if (packs && !packs.has('nyu_risk')) {
    return <Note>{t('nyuRisk:portfolio.notRunning')}</Note>;
  }
  if (list.isError) {
    return <Failed text={t('nyuRisk:portfolio.listFailed')} onRetry={() => void list.refetch()} />;
  }
  if (!list.data) return <Loading />;
  if (!chosen) return <Note>{t('nyuRisk:portfolio.none')}</Note>;

  return (
    <div className="widget-term dash-fill">
      <PortfolioMenu portfolios={list.data} value={chosen.name} onChange={(portfolio) => updateConfig({ portfolio })} />
      <div className="dash-scroll mt-2">
        {detail.data ? (
          <Detail key={chosen.name} detail={detail.data} />
        ) : detail.isError ? (
          <Failed text={t('nyuRisk:portfolio.detailFailed')} onRetry={() => void detail.refetch()} />
        ) : (
          <Loading text={t('nyuRisk:portfolio.pricing')} />
        )}
      </div>
    </div>
  );
}

function PortfolioMenu({ portfolios, value, onChange }: { portfolios: readonly Portfolio[]; value: string; onChange: (name: string) => void }) {
  const { t } = useTranslation();
  const groups = new Map<string, Portfolio[]>();
  for (const p of portfolios) {
    const fund = p.fund ?? t('nyuRisk:portfolio.personal');
    groups.set(fund, [...(groups.get(fund) ?? []), p]);
  }
  return (
    <select
      className="dash-field widget-drag-cancel w-full"
      style={{ maxWidth: 'none' }}
      aria-label={t('nyuRisk:portfolio.choose')}
      value={value}
      data-set=""
      onChange={(e) => onChange(e.target.value)}
    >
      {[...groups].map(([fund, entries]) => (
        <optgroup key={fund} label={fund}>
          {entries.map((p) => (
            <option key={p.name} value={p.name}>
              {p.aggregate ? t('nyuRisk:portfolio.fundTotal', { fund }) : p.pm ? `${p.name} · ${p.pm}` : p.name}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

function Detail({ detail }: { detail: PortfolioDetail }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const [all, setAll] = useState(false);
  const { holdings } = detail;
  const unpriced = detail.n_holdings - detail.n_priced;
  const unknownPnl = detail.n_unrealized_of - detail.n_unrealized;

  if (holdings.length === 0) return <p className="term-word term-t3">{t('nyuRisk:portfolio.empty')}</p>;
  return (
    <>
      <div className="term-line">
        <span className="term-label term-t3">{t('nyuRisk:portfolio.marketValue')}</span>
        {detail.prices_as_of && (
          <span className="term-push term-word term-t3">
            {t('nyuRisk:portfolio.asOf', { date: formatCalendarDay(detail.prices_as_of, locale) })}
          </span>
        )}
      </div>
      <div className="term-line">
        {detail.market_value === null ? (
          <span className="term-big">{t('nyuRisk:portfolio.noPrices')}</span>
        ) : (
          <span className="term-big term-hero">{usd(detail.market_value, locale)}</span>
        )}
      </div>
      {detail.market_value !== null && unpriced > 0 && (
        <p className="term-word" style={{ color: 'var(--color-warning)' }}>{t('nyuRisk:portfolio.unpriced', { count: unpriced })}</p>
      )}

      <div className="term-line mt-2">
        <span className="term-label term-t3">{t('nyuRisk:portfolio.unrealized')}</span>
        {detail.unrealized !== null ? (
          <Pnl value={detail.unrealized} />
        ) : (
          <span className="term-word">
            {t(detail.has_trades ? 'nyuRisk:portfolio.pnlUnknown' : 'nyuRisk:portfolio.noTrades')}
          </span>
        )}
      </div>
      {detail.unrealized !== null && unknownPnl > 0 && (
        <p className="term-word term-t3">{t('nyuRisk:portfolio.pnlPartial', { count: unknownPnl })}</p>
      )}

      <LimitsBlock limits={detail.limits} />

      <div className="term-scroll mt-3">
        <table className="term-table dash-table">
          <thead>
            <tr>
              <th>{t('nyuRisk:portfolio.colHolding')}</th>
              <th className="term-num">{t('nyuRisk:portfolio.colValue')}</th>
              {!detail.portfolio.aggregate && <th className="term-num">{t('nyuRisk:portfolio.colPnl')}</th>}
            </tr>
          </thead>
          <tbody>
            {(all ? holdings : holdings.slice(0, SHORT_LIST)).map((h) => (
              <HoldingRow key={h.key} holding={h} withPnl={!detail.portfolio.aggregate} />
            ))}
          </tbody>
        </table>
      </div>
      {holdings.length > SHORT_LIST && (
        <button type="button" className="term-more widget-drag-cancel" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? t('nyuRisk:portfolio.showFewer') : t('nyuRisk:portfolio.showAll', { count: holdings.length })}
        </button>
      )}
      {detail.expired.length > 0 && (
        <p className="term-word term-t3 mt-1">{t('nyuRisk:portfolio.expired', { names: formatList(detail.expired, locale) })}</p>
      )}
    </>
  );
}

function HoldingRow({ holding: h, withPnl }: { holding: Holding; withPnl: boolean }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const quantity = grouped(h.quantity, locale);
  return (
    <tr>
      <td className="term-fill term-code" title={`${h.key} · ${quantity}`}>
        <span className="term-strong">{h.key}</span>
        <span className="block term-t3">{quantity}</span>
      </td>
      <td className="term-num">
        {h.market_value === null ? (
          <span className="term-word" style={{ color: 'var(--color-warning)' }}>{t('nyuRisk:portfolio.noPrice')}</span>
        ) : h.instrument_type === 'future' && h.exposure !== null ? (
          // Margined: worth nothing itself, so 0 in the total, but not a holding of 0.
          <>
            {usd(h.exposure, locale)}
            <span className="block term-word term-t3">{t('nyuRisk:portfolio.futureExposure')}</span>
          </>
        ) : (
          usd(h.market_value, locale)
        )}
      </td>
      {withPnl && (
        <td className="term-num">
          {h.unrealized !== null ? (
            <Pnl value={h.unrealized} />
          ) : (
            <span className="term-t3" title={h.unrealized_missing ? t(`nyuRisk:missing.${h.unrealized_missing}`) : undefined}>
              {DASH}
              {h.unrealized_missing && <span className="sr-only">{t(`nyuRisk:missing.${h.unrealized_missing}`)}</span>}
            </span>
          )}
        </td>
      )}
    </tr>
  );
}

function LimitsBlock({ limits }: { limits: Limits }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const over = limits.rows.filter((r) => r.status === 'block').length;
  const near = limits.rows.filter((r) => r.status === 'warn').length;
  return (
    <section className="mt-3" aria-label={t('nyuRisk:limits.title')}>
      <div className="term-line">
        <span className="term-label term-t3">{t('nyuRisk:limits.title')}</span>
        <span className="term-status" data-tone={STATUS_TONE[limits.status]}>{t(`nyuRisk:limits.status.${limits.status}`)}</span>
      </div>
      <p className="term-word">
        {t(`nyuRisk:limits.says.${limits.status}`, { over, near })}
        {limits.estimated && ` ${t('nyuRisk:limits.estimated', { over, near })}`}
      </p>
      {limits.left_out.length > 0 && limits.status !== 'no_prices' && (
        <p className="term-word" style={{ color: 'var(--color-warning)' }}>{t('nyuRisk:limits.leftOut', { names: formatList(limits.left_out, locale) })}</p>
      )}
      {limits.status !== 'no_prices' && (
        <table className="term-table dash-table mt-1">
          <thead>
            <tr>
              <th>{t('nyuRisk:limits.colLimit')}</th>
              <th className="term-num">{t(limits.estimated ? 'nyuRisk:limits.colEstimate' : 'nyuRisk:limits.colNow')}</th>
              <th className="term-num">{t('nyuRisk:limits.colMax')}</th>
              <th className="term-num">{t('nyuRisk:limits.colState')}</th>
            </tr>
          </thead>
          <tbody>
            {limits.rows.map((r) => (
              <tr key={r.limit}>
                <td className="term-fill" title={r.on ?? undefined}>
                  {t(`nyuRisk:limits.name.${r.limit}`)}
                  {r.on && <span className="term-t3"> {r.on}</span>}
                </td>
                <td className="term-num">{r.value === null ? DASH : share(r.value, locale)}</td>
                <td className="term-num term-t3">{share(r.block, locale)}</td>
                <td className="term-num">
                  <span className="term-status" data-tone={ROW_TONE[r.status]}>
                    {/* An estimate can't clear a limit. */}
                    {t(`nyuRisk:limits.row.${limits.estimated && r.status === 'ok' ? 'unconfirmed' : r.status}`)}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function Note({ children }: { children: React.ReactNode }) {
  return <p className="widget-term term-word term-t3">{children}</p>;
}

function Failed({ text, onRetry }: { text: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="widget-term" role="alert" data-fit-error="">
      <p className="term-word">{text}</p>
      <button type="button" className="term-more widget-drag-cancel" onClick={onRetry}>{t('nyuRisk:portfolio.retry')}</button>
    </div>
  );
}

function Loading({ text }: { text?: string }) {
  return (
    <div className="widget-term" data-fit-hold="" aria-busy="true">
      {text && <p className="term-word term-t3" role="status">{text}</p>}
      {[70, 45, 90, 80, 85].map((w) => (
        <div key={w}><SkeletonBar style={{ width: `${w}%` }} /></div>
      ))}
    </div>
  );
}
