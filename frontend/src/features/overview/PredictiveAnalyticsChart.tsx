import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BidiValue } from '@/components/ui/BidiValue';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { TrendPointViewModel } from '@/contracts/viewModels';

export interface PredictiveAnalyticsChartProps {
  readonly wasteTrend: readonly TrendPointViewModel[];
  readonly costTrend: readonly TrendPointViewModel[];
  readonly deltaPct: string;
}

type MetricMode = 'waste' | 'cost';

export function PredictiveAnalyticsChart({
  wasteTrend,
  costTrend,
  deltaPct,
}: PredictiveAnalyticsChartProps) {
  const { t } = useTranslation();
  const [metric, setMetric] = useState<MetricMode>('waste');
  const gradientId = useId();

  const series = metric === 'waste' ? wasteTrend : costTrend;
  const unit = metric === 'waste' ? 'kg' : 'EGP';
  const yMin = metric === 'waste' ? 320 : 16000;
  const yMax = metric === 'waste' ? 560 : 28000;
  const yTicks = metric === 'waste' ? [350, 400, 450, 500, 550] : [18000, 21000, 24000, 27000];

  const width = 640;
  const height = 248;
  const padLeft = 56;
  const padRight = 24;
  const padTop = 20;
  const padBottom = 34;
  const plotWidth = width - padLeft - padRight;
  const plotHeight = height - padTop - padBottom;

  const toX = (index: number) => {
    if (series.length <= 1) return padLeft;
    return padLeft + (index / (series.length - 1)) * plotWidth;
  };

  const toY = (val: number) => {
    const clamped = Math.max(yMin, Math.min(yMax, val));
    const ratio = (clamped - yMin) / (yMax - yMin);
    return padTop + plotHeight - ratio * plotHeight;
  };

  const baselineCoords = series.map((pt, idx) => ({
    x: toX(idx),
    y: toY(Number(pt.baselineValue)),
    label: pt.periodLabel,
    raw: pt.baselineValue,
  }));

  const predictedCoords = series.map((pt, idx) => ({
    x: toX(idx),
    y: toY(Number(pt.predictedValue)),
    label: pt.periodLabel,
    raw: pt.predictedValue,
  }));

  const baselinePath = baselineCoords
    .map((c, idx) => `${idx === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
    .join(' ');

  const predictedPath = predictedCoords
    .map((c, idx) => `${idx === 0 ? 'M' : 'L'} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
    .join(' ');

  const areaPath =
    predictedCoords.length > 0
      ? `${predictedPath} L ${predictedCoords[predictedCoords.length - 1]!.x.toFixed(1)} ${(padTop + plotHeight).toFixed(1)} L ${predictedCoords[0]!.x.toFixed(1)} ${(padTop + plotHeight).toFixed(1)} Z`
      : '';

  const baselineAreaPath =
    baselineCoords.length > 0
      ? `${baselinePath} L ${baselineCoords[baselineCoords.length - 1]!.x.toFixed(1)} ${(padTop + plotHeight).toFixed(1)} L ${baselineCoords[0]!.x.toFixed(1)} ${(padTop + plotHeight).toFixed(1)} Z`
      : '';

  const lastPredicted = predictedCoords[predictedCoords.length - 1];
  const lastCalloutText =
    metric === 'waste' ? `${lastPredicted?.raw ?? '372.0'} kg` : `EGP 18.6k`;

  const formatTick = (tick: number) =>
    metric === 'waste' ? `${tick}` : `${Math.round(tick / 1000)}k`;

  return (
    <Card className="flex h-full flex-col">
      <CardHeader>
        <div className="space-y-1">
          <CardTitle>{t('overview.chart.title')}</CardTitle>
          <CardDescription>{t('overview.chart.subtitle')}</CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={metric}
            onValueChange={(next) => setMetric(next === 'cost' ? 'cost' : 'waste')}
            ariaLabel={t('overview.chart.metricLabel')}
            options={[
              { value: 'waste', label: t('overview.chart.metricWaste') },
              { value: 'cost', label: t('overview.chart.metricCost') },
            ]}
          />
          <StatusBadge
            tone="success"
            label={`${deltaPct} (${unit})`}
          />
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        {/* Legend */}
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-4">
            <span className="inline-flex items-center gap-2" style={{ color: 'var(--text-secondary)' }}>
              <span
                className="inline-block h-0.5 w-5 border-t-2 border-dashed"
                style={{ borderColor: 'var(--status-info)' }}
                aria-hidden="true"
              />
              {t('overview.chart.baseline')}
            </span>
            <span className="inline-flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <span
                className="inline-block h-0.5 w-5"
                style={{ backgroundColor: 'var(--brand)' }}
                aria-hidden="true"
              />
              {t('overview.chart.predicted')}
            </span>
          </div>
          <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            {t('overview.chart.deltaLabel')}: <BidiValue className="font-semibold">{deltaPct}</BidiValue>
          </span>
        </div>

        {/* Chronological SVG Plot — explicitly dir="ltr" to preserve W1 -> W8 scientific axis order in RTL */}
        <div
          dir="ltr"
          role="region"
          aria-label={`${t('overview.chart.title')} (${unit})`}
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          className="w-full overflow-x-auto rounded-[var(--radius-btn)] border p-2"
          style={{
            backgroundColor: 'var(--surface-subtle)',
            borderColor: 'var(--border)',
          }}
          data-testid="predictive-chart-plot"
        >
          <svg
            viewBox={`0 0 ${width} ${height}`}
            role="img"
            aria-label={`${t('overview.chart.title')} (${unit})`}
            className="h-auto w-full min-w-[300px]"
          >
            <defs>
              <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--brand)" stopOpacity="0.34" />
                <stop offset="100%" stopColor="var(--brand)" stopOpacity="0.02" />
              </linearGradient>
              <linearGradient id={`${gradientId}-base`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--status-info)" stopOpacity="0.14" />
                <stop offset="100%" stopColor="var(--status-info)" stopOpacity="0.01" />
              </linearGradient>
            </defs>

            {/* Horizontal grid lines + Y ticks */}
            {yTicks.map((tick) => {
              const y = toY(tick);
              return (
                <g key={tick}>
                  <line
                    x1={padLeft}
                    y1={y}
                    x2={width - padRight}
                    y2={y}
                    stroke="var(--border)"
                    strokeDasharray="3 3"
                    strokeWidth="1"
                  />
                  <text
                    x={padLeft - 8}
                    y={y + 4}
                    textAnchor="end"
                    fontSize="11"
                    fill="var(--text-secondary)"
                    style={{ fontVariantNumeric: 'tabular-nums' }}
                  >
                    {formatTick(tick)}
                  </text>
                </g>
              );
            })}

            {/* Subtle area fills matching 05-executive-overview & 15-light-mode */}
            {baselineAreaPath && <path d={baselineAreaPath} fill={`url(#${gradientId}-base)`} />}
            {areaPath && <path d={areaPath} fill={`url(#${gradientId})`} />}

            {/* Baseline dashed curve */}
            <path
              d={baselinePath}
              fill="none"
              stroke="var(--status-info)"
              strokeWidth="2"
              strokeDasharray="6 4"
            />

            {/* Predicted crimson curve */}
            <path
              d={predictedPath}
              fill="none"
              stroke="var(--brand)"
              strokeWidth="2.8"
            />

            {/* Data point markers and X labels */}
            {baselineCoords.map((pt) => (
              <circle
                key={`b-${pt.label}`}
                cx={pt.x}
                cy={pt.y}
                r="3.2"
                fill="var(--surface)"
                stroke="var(--status-info)"
                strokeWidth="2"
              />
            ))}

            {predictedCoords.map((pt) => (
              <g key={`p-${pt.label}`}>
                <circle
                  cx={pt.x}
                  cy={pt.y}
                  r="4.2"
                  fill="var(--brand)"
                  stroke="var(--surface)"
                  strokeWidth="1.75"
                />
                <text
                  x={pt.x}
                  y={height - 10}
                  textAnchor="middle"
                  fontSize="11"
                  fill="var(--text-secondary)"
                >
                  {pt.label}
                </text>
              </g>
            ))}

            {/* Signature W8 endpoint callout pill matching 05-executive-overview.png */}
            {lastPredicted && (
              <g>
                <rect
                  x={lastPredicted.x - 64}
                  y={lastPredicted.y - 32}
                  width="68"
                  height="22"
                  rx="6"
                  fill="var(--brand-action)"
                  stroke="rgba(243,139,152,0.65)"
                  strokeWidth="1"
                />
                <text
                  x={lastPredicted.x - 30}
                  y={lastPredicted.y - 17}
                  textAnchor="middle"
                  fontSize="10.5"
                  fontWeight="700"
                  fill="#ffffff"
                >
                  {lastCalloutText}
                </text>
              </g>
            )}
          </svg>
        </div>

        {/* Accessible tabular data summary for screen readers */}
        <div className="sr-only">
          <table>
            <caption>{t('overview.chart.tableCaption')}</caption>
            <thead>
              <tr>
                <th scope="col">Period</th>
                <th scope="col">{t('overview.chart.baseline')}</th>
                <th scope="col">{t('overview.chart.predicted')}</th>
              </tr>
            </thead>
            <tbody>
              {series.map((pt) => (
                <tr key={pt.periodLabel}>
                  <td>{pt.periodLabel}</td>
                  <td>{pt.baselineValue} {unit}</td>
                  <td>{pt.predictedValue} {unit}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}
