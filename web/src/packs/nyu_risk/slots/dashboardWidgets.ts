import { BriefcaseBusiness } from 'lucide-react';
import type { DashboardWidgetsPart } from '@/packs/slots/dashboardWidgets';
import { PortfolioWidget } from '../PortfolioWidget';

const dashboardWidgets: DashboardWidgetsPart = {
  widgets: [
    {
      type: 'nyu_risk.portfolio',
      titleKey: 'nyuRisk:portfolio.title',
      descriptionKey: 'nyuRisk:portfolio.description',
      icon: BriefcaseBusiness,
      component: PortfolioWidget,
      defaultSize: { w: 4, h: 18 },
      minSize: { w: 3, h: 10 },
      maxSize: { w: 12, h: 36 },
      replacesHoldings: true,
    },
  ],
};

export default dashboardWidgets;
