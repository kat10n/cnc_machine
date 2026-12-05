import type { DocumentKind } from '../api/types';

export const DOCUMENT_TITLES: Record<DocumentKind, string> = {
  route_card: 'Маршрутная карта',
  operation_card: 'Операционная карта',
  inspection_card: 'ОК-ТК · карта контроля',
  input_summary: 'Сводка по детали',
  risk_summary: 'Сводка рисков',
  questions: 'Вопросы технологу',
  sketch: 'Эскиз',
};

export const DOCUMENT_SHORT: Record<DocumentKind, string> = {
  route_card: 'МК',
  operation_card: 'ОК',
  inspection_card: 'ОК-ТК',
  input_summary: 'ВС',
  risk_summary: 'РСК',
  questions: 'ВОП',
  sketch: 'ЭСК',
};

export function documentTitle(kind: DocumentKind, section: string | null): string {
  const base = DOCUMENT_TITLES[kind] ?? kind;
  return section ? `${base} · ${section}` : base;
}
