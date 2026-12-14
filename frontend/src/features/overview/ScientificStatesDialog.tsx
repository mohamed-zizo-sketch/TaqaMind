import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocale } from '@/app/providers/I18nProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Dialog } from '@/components/ui/Dialog';
import { StatePanel } from '@/components/ui/StatePanel';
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';
import type { PredictionSampleViewModel } from '@/contracts/viewModels';

export interface ScientificStatesDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly predictionSamples: readonly PredictionSampleViewModel[];
}

export function ScientificStatesDialog({
  open,
  onOpenChange,
  predictionSamples,
}: ScientificStatesDialogProps) {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const [activeTab, setActiveTab] = useState('abstention');

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={t('states.dialogTitle')}
      description={t('states.dialogSubtitle')}
    >
      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={t('states.dialogTitle')}>
          <TabsTrigger value="abstention">{t('states.tabAbstention')}</TabsTrigger>
          <TabsTrigger value="unavailable">{t('states.tabUnavailable')}</TabsTrigger>
          <TabsTrigger value="denied">{t('states.tabDenied')}</TabsTrigger>
          <TabsTrigger value="empty">{t('states.tabEmpty')}</TabsTrigger>
          <TabsTrigger value="error">{t('states.tabError')}</TabsTrigger>
          <TabsTrigger value="loading">{t('states.tabLoading')}</TabsTrigger>
        </TabsList>

        <TabsContent value="abstention" className="space-y-4">
          <StatePanel kind="abstention" />
          <TableContainer>
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>Observation ID</TableHeaderCell>
                  <TableHeaderCell>Row</TableHeaderCell>
                  <TableHeaderCell>Predicted Value</TableHeaderCell>
                  <TableHeaderCell>{t('overview.recent.colStatus')}</TableHeaderCell>
                  <TableHeaderCell>Note</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {predictionSamples.map((sample) => (
                  <TableRow key={sample.observationId}>
                    <TableCell>
                      <BidiValue mono>{sample.observationId}</BidiValue>
                    </TableCell>
                    <TableCell>
                      <BidiValue>{sample.rowPosition}</BidiValue>
                    </TableCell>
                    <TableCell>
                      {sample.predictedValue === null ? (
                        <BidiValue mono className="font-semibold">
                          null
                        </BidiValue>
                      ) : (
                        <BidiValue>
                          {sample.predictedValue} {sample.unit}
                        </BidiValue>
                      )}
                    </TableCell>
                    <TableCell>
                      {sample.status === 'abstained' ? (
                        <AbstentionBadge label={t('status.abstained')} />
                      ) : sample.status === 'flagged_drift' ? (
                        <StatusBadge tone="warning" label={t('status.flagged_drift')} />
                      ) : (
                        <StatusBadge tone="success" label={t('status.issued')} />
                      )}
                    </TableCell>
                    <TableCell>
                      <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                        {locale === 'ar'
                          ? (sample.rejectionReasonAr ?? '—')
                          : (sample.rejectionReasonEn ?? '—')}
                      </span>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </TabsContent>

        <TabsContent value="unavailable">
          <StatePanel kind="unavailable" />
        </TabsContent>

        <TabsContent value="denied">
          <StatePanel kind="permission_denied" />
        </TabsContent>

        <TabsContent value="empty">
          <StatePanel kind="empty" />
        </TabsContent>

        <TabsContent value="error">
          <StatePanel
            kind="error"
            actionLabel={t('common.retry')}
            onAction={() => setActiveTab('loading')}
          />
        </TabsContent>

        <TabsContent value="loading">
          <StatePanel kind="loading" />
        </TabsContent>
      </Tabs>
    </Dialog>
  );
}
