import parts from 'virtual:packs/dashboardWidgets';
import { mergeNamespaced } from '@/packs/merge';
import type { DashboardWidget } from '@/packs/slots/dashboardWidgets';

/** The selected packs' widgets by type, each `<pack>.<name>`. */
export const PACK_WIDGETS: Readonly<Record<string, DashboardWidget>> = mergeNamespaced(
  'dashboard widgets',
  parts.map(({ pack, part }) => ({ pack, entries: Object.fromEntries(part.widgets.map((w) => [w.type, w])) })),
);

/** The widget that stands where the default layout shows the user's own holdings. */
export const HOLDINGS_REPLACEMENT = Object.values(PACK_WIDGETS).find((w) => w.replacesHoldings);
