import { CheckCircle2, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/DataDisplay';
import type { SectorId } from '@/contracts/viewModels';

const SECTOR_THUMB: Record<SectorId, string> = {
  textile: '/media/posters/textile.webp',
  iron: '/media/posters/iron.webp',
  food_beverage: '/media/posters/food-beverage.webp',
};

export function ExecutiveHighlightsCard({ sector = 'textile' }: { readonly sector?: SectorId }) {
  const { t } = useTranslation();
  const rawItems = t('overview.highlights.items', { returnObjects: true });
  const items: readonly string[] = Array.isArray(rawItems)
    ? rawItems.filter((item): item is string => typeof item === 'string')
    : [];

  return (
    <Card className="flex h-full flex-col overflow-hidden">
      {/* Subtle industrial thumbnail header matching 15-light-mode.jpg & 16-arabic-rtl.jpg */}
      <div className="relative h-24 w-full overflow-hidden border-b" style={{ borderColor: 'var(--border)' }}>
        <img
          src={SECTOR_THUMB[sector]}
          alt=""
          aria-hidden="true"
          className="h-full w-full object-cover object-center brightness-[1.08] contrast-[1.08] saturate-[1.12]"
        />
        <div
          aria-hidden="true"
          className="absolute inset-0"
          style={{
            background:
              'linear-gradient(180deg, rgba(10,12,16,0.18) 0%, rgba(10,12,16,0.82) 100%)',
          }}
        />
        <div className="absolute bottom-2.5 inset-x-4 flex items-center gap-2 text-white">
          <Sparkles className="h-3.5 w-3.5 text-[#fb7185]" aria-hidden="true" />
          <span className="text-xs font-semibold tracking-wide">
            {t('overview.highlights.title')}
          </span>
        </div>
      </div>

      <CardHeader className="pb-2">
        <div className="space-y-0.5">
          <CardTitle className="sr-only">{t('overview.highlights.title')}</CardTitle>
          <CardDescription>{t('overview.highlights.subtitle')}</CardDescription>
        </div>
      </CardHeader>
      <CardContent>
        <ul className="space-y-2.5">
          {items.map((text, idx) => (
            <li
              key={idx}
              className="flex items-start gap-2.5 rounded-[var(--radius-btn)] border p-2.5 text-xs leading-relaxed"
              style={{
                backgroundColor: 'var(--surface-subtle)',
                borderColor: 'var(--border)',
                color: 'var(--text-primary)',
              }}
            >
              <CheckCircle2
                className="mt-0.5 h-3.5 w-3.5 shrink-0"
                style={{ color: 'var(--brand-text)' }}
                aria-hidden="true"
              />
              <span>{text}</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
