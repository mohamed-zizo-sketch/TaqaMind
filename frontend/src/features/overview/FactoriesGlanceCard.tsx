import { useTranslation } from 'react-i18next';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { StatusBadge } from '@/components/ui/StatusBadge';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import type { FactorySummaryViewModel } from '@/contracts/viewModels';

export interface FactoriesGlanceCardProps {
  readonly factories: readonly FactorySummaryViewModel[];
}

export function FactoriesGlanceCard({ factories }: FactoriesGlanceCardProps) {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory, setActiveFactoryId } = useDemoContext();

  return (
    <Card className="flex h-full flex-col">
      <CardHeader>
        <div className="space-y-1">
          <CardTitle>{t('overview.factories.title')}</CardTitle>
          <CardDescription>{t('overview.factories.subtitle')}</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="flex-1">
        <TableContainer ariaLabel={t('overview.factories.title')}>
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell className="px-2">{t('overview.factories.colFactory')}</TableHeaderCell>
                <TableHeaderCell className="px-2">{t('overview.factories.colWaste')}</TableHeaderCell>
                <TableHeaderCell className="px-2">{t('overview.factories.colUtilization')}</TableHeaderCell>
                <TableHeaderCell className="px-2">{t('overview.factories.colStatus')}</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {factories.map((factory) => {
                const isSelected = factory.factoryId === activeFactory.factoryId;
                const name = locale === 'ar' ? factory.nameAr : factory.nameEn;
                const process = locale === 'ar' ? factory.processLabelAr : factory.processLabelEn;

                return (
                  <TableRow
                    key={factory.factoryId}
                    style={
                      isSelected
                        ? { backgroundColor: 'var(--brand-tint)' }
                        : undefined
                    }
                  >
                    <TableCell className="px-2 py-2.5">
                      <button
                        type="button"
                        onClick={() => setActiveFactoryId(factory.factoryId)}
                        aria-pressed={isSelected}
                        className="text-start cursor-pointer hover:underline focus-visible:rounded-[4px]"
                      >
                        <div className="font-semibold leading-snug" style={{ color: 'var(--text-primary)' }}>
                          {name}
                        </div>
                        <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                          {process} · <BidiValue>{factory.outputTonnes} t</BidiValue> ·{' '}
                          <BidiValue>{factory.readinessRatio}</BidiValue>
                        </div>
                      </button>
                    </TableCell>
                    <TableCell className="px-2 py-2.5 whitespace-nowrap">
                      <BidiValue className="font-medium">{factory.predictedWasteKg} kg</BidiValue>
                    </TableCell>
                    <TableCell className="px-2 py-2.5">
                      <div className="flex items-center gap-1.5 min-w-[52px]">
                        <div
                          className="h-1.5 flex-1 overflow-hidden rounded-full"
                          style={{ backgroundColor: 'var(--surface-elevated)' }}
                          aria-hidden="true"
                        >
                          <div
                            className="h-full rounded-full"
                            style={{
                              width: `${factory.utilizationPct}%`,
                              backgroundColor:
                                factory.utilizationPct >= 90 ? 'var(--brand)' : 'var(--status-info)',
                            }}
                          />
                        </div>
                        <BidiValue className="text-[11px]">{factory.utilizationPct}%</BidiValue>
                      </div>
                    </TableCell>
                    <TableCell className="px-2 py-2.5">
                      <StatusBadge
                        tone={factory.status === 'active' ? 'success' : 'warning'}
                        label={t(`status.${factory.status}`)}
                      />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      </CardContent>
    </Card>
  );
}
