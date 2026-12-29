import type { FunctionComponent } from 'react';
import type { LucideIcon } from 'lucide-react';

export interface DashboardWidgetProps<C = Readonly<Record<string, unknown>>> {
  /** The widget on the person's dashboard. `config` is what it stored last: read each field as if any value could be there. */
  instance: { id: string; config: C };
  /** Stores the given fields with the dashboard's layout. */
  updateConfig: (patch: Partial<C>) => void;
}

/** Columns (of 12) and rows of the dashboard's grid. */
export interface DashboardWidgetSize {
  w: number;
  h: number;
}

/** A widget a pack adds to the dashboard's gallery. The card's height follows what the widget draws, up to `maxSize`. */
export interface DashboardWidget {
  /** Stored in people's layouts, so it never changes: `<pack>.<name>`. */
  type: string;
  titleKey: string;
  descriptionKey: string;
  icon: LucideIcon;
  component: FunctionComponent<DashboardWidgetProps>;
  defaultSize: DashboardWidgetSize;
  minSize: DashboardWidgetSize;
  maxSize: DashboardWidgetSize;
  /** In the default layout, takes the place of the user's own holdings, with the watchlist under it. The first pack that says so has it. */
  replacesHoldings?: boolean;
}

/** What a pack adds to the dashboard, from `src/packs/<name>/slots/dashboardWidgets.ts(x)`. Drawn where a pack brings the dashboard page. */
export interface DashboardWidgetsPart {
  widgets: readonly DashboardWidget[];
}
