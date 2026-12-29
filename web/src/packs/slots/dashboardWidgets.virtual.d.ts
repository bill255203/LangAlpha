// A script file, not a module, like shell.virtual.d.ts beside it.
declare module 'virtual:packs/dashboardWidgets' {
  import type { PackEntry } from '@/packs/types';
  import type { DashboardWidgetsPart } from '@/packs/slots/dashboardWidgets';

  const parts: readonly PackEntry<DashboardWidgetsPart>[];
  export default parts;
}
