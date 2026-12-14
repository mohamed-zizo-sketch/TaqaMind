import { useEffect, useState } from 'react';
import type { BakeryReport } from '@/api/bakery';
import { taqamindApi } from '@/api/client';
import { science } from '@/api/csv';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { useBakerySession } from './useBakerySession';

export function useBakeryReport(selectModel: (model: string) => void) {
  const { activeOrgId, activeFactoryId, session, handleUnauthorized } = useLiveApi();
  const draft = useBakerySession();
  const [query, setQuery] = useState({
    model: draft?.selection.model ?? '',
    run: draft?.selection.run ?? '',
    seq: 0,
  });
  const [report, setReport] = useState<BakeryReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [reportError, setReportError] = useState(false);

  function refreshReport(model: string, run: string) {
    setLoading(true);
    setQuery(prev => ({ model, run, seq: prev.seq + 1 }));
  }

  useEffect(() => {
    if (!science || !activeOrgId || !activeFactoryId || !session) return;
    let ignore = false;
    taqamindApi.bakeryReport(activeOrgId, activeFactoryId, query.model, query.run, handleUnauthorized)
      .then(next => {
        if (ignore) return;
        setReport(next);
        setReportError(false);
        selectModel(next.selected ?? '');
      })
      .catch(() => {
        if (!ignore) {
          setReport(null);
          setReportError(true);
        }
      })
      .finally(() => { if (!ignore) setLoading(false); });
    return () => { ignore = true; };
  }, [query, activeOrgId, activeFactoryId, session, handleUnauthorized, selectModel]);

  useEffect(() => {
    if (science && report && !loading && !reportError && draft) {
      draft.choose(report.selected ?? '', report.prediction ?? '');
    }
  }, [draft, loading, report, reportError]);

  return { query, report, loading, reportError, refreshReport };
}
