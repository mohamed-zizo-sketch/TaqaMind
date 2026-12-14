import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useLocale } from '@/app/providers/I18nProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { AbstentionBadge, StatusBadge } from '@/components/ui/StatusBadge';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import type { RecentExecutionViewModel } from '@/contracts/viewModels';

export interface RecentScientificResultsCardProps {
  readonly executions: readonly RecentExecutionViewModel[];
}

export function RecentScientificResultsCard({ executions }: RecentScientificResultsCardProps) {
  const { t } = useTranslation();
  const { locale } = useLocale();

  return (
    <Card className="flex h-full flex-col">
      <CardHeader>
        <div className="space-y-1">
          <CardTitle>{t('overview.recent.title')}</CardTitle>
          <CardDescription>{t('overview.recent.subtitle')}</CardDescription>
        </div>
        <Link
          to="/workspace/jobs"
          className="text-xs font-semibold hover:underline"
          style={{ color: 'var(--brand-text)' }}
        >
          {t('common.viewAll')}
        </Link>
      </CardHeader>

      <CardContent className="flex-1 space-y-3">
        <TableContainer ariaLabel={t('overview.recent.title')}>
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell className="px-2.5">{t('overview.recent.colTime')}</TableHeaderCell>
                <TableHeaderCell className="px-2.5">{t('overview.recent.colTask')}</TableHeaderCell>
                <TableHeaderCell className="px-2.5">{t('overview.recent.colEngine')}</TableHeaderCell>
                <TableHeaderCell className="px-2.5">{t('overview.recent.colOutput')}</TableHeaderCell>
                <TableHeaderCell className="px-2.5">{t('overview.recent.colStatus')}</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {executions.map((row) => (
                <TableRow key={row.opaqueJobId}>
                  <TableCell className="px-2.5 py-2.5 whitespace-nowrap">
                    <BidiValue className="text-[11px]" mono>
                      {row.timestampLabel.replace(' UTC', '')}
                    </BidiValue>
                  </TableCell>
                  <TableCell className="px-2.5 py-2.5">
                    <div className="font-medium leading-snug">
                      {locale === 'ar' ? row.taskAr : row.taskEn}
                    </div>
                    <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      <BidiValue mono>{row.opaqueJobId}</BidiValue>
                    </div>
                  </TableCell>
                  <TableCell className="px-2.5 py-2.5">
                    <span
                      className="inline-flex rounded-[var(--radius-sm)] border px-2 py-0.5 font-mono text-[11px] font-semibold"
                      style={{
                        backgroundColor: 'var(--surface-elevated)',
                        borderColor: 'var(--border)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      <BidiValue mono>{row.engine}</BidiValue>
                    </span>
                  </TableCell>
                  <TableCell className="px-2.5 py-2.5">
                    <span className="text-xs leading-snug" style={{ color: 'var(--text-primary)' }}>
                      {locale === 'ar' ? row.outputSummaryAr : row.outputSummaryEn}
                    </span>
                  </TableCell>
                  <TableCell className="px-2.5 py-2.5">
                    {row.status === 'abstained' ? (
                      <AbstentionBadge label={t('status.abstained')} />
                    ) : row.status === 'recommended' ? (
                      <StatusBadge tone="brand" label={t('status.recommended')} />
                    ) : row.status === 'pending_linkage' ? (
                      <StatusBadge tone="info" label={t('status.pending_linkage')} />
                    ) : (
                      <StatusBadge tone="success" label={t('status.completed')} />
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>

        <p className="text-[11px] break-words leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          {t('overview.recent.resultIdNullNote')}
        </p>
      </CardContent>
    </Card>
  );
}
