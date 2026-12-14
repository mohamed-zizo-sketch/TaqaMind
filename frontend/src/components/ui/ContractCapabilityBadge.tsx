import { Eye, FileCode2, Lock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { CapabilityClassification } from '@/contracts/viewModels';
import { StatusBadge } from '@/components/ui/StatusBadge';

export interface ContractCapabilityBadgeProps {
  readonly classification: CapabilityClassification;
}

export function ContractCapabilityBadge({ classification }: ContractCapabilityBadgeProps) {
  const { t } = useTranslation();

  switch (classification) {
    case 'preview_only':
      return (
        <StatusBadge
          tone="info"
          label={t('common.capability.preview_only')}
          icon={<Eye className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
        />
      );
    case 'contract_supported_provisional':
      return (
        <StatusBadge
          tone="warning"
          label={t('common.capability.contract_supported_provisional')}
          icon={<FileCode2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
        />
      );
    case 'unavailable':
      return (
        <StatusBadge
          tone="error"
          label={t('common.capability.unavailable')}
          icon={<Lock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
        />
      );
  }
}
