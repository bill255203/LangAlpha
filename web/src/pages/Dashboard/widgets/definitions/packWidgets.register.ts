import { registerWidget } from '../framework/WidgetRegistry';
import { PACK_WIDGETS } from '../packWidgets';

for (const { replacesHoldings: _, ...widget } of Object.values(PACK_WIDGETS)) {
  registerWidget<Record<string, unknown>>({
    ...widget,
    category: 'personal',
    defaultConfig: {},
    fitToContent: true,
    rememberHeight: true,
  });
}
