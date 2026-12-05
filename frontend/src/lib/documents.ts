import type { DocumentKind, DocumentRef } from '../api/types';

export const DOCUMENT_TITLES: Record<DocumentKind, string> = {
  route_card: 'Маршрутная карта',
  operation_card: 'Операционная карта',
  inspection_card: 'ОК-ТК · карта контроля',
  input_summary: 'Сводка по детали',
  risk_summary: 'Прогноз отказов станков на 24 часа',
  questions: 'Вопросы технологу',
  sketch: 'Карта эскизов',
  vibration_summary: 'Измерения из файлов .dat',
};

export const DOCUMENT_SHORT: Record<DocumentKind, string> = {
  route_card: 'МК',
  operation_card: 'ОК',
  inspection_card: 'ОК-ТК',
  input_summary: 'ВС',
  risk_summary: 'РСК',
  questions: 'ВОП',
  sketch: 'КЭ',
  vibration_summary: 'DAT',
};

export function documentTitle(kind: DocumentKind, section: string | null): string {
  const base = DOCUMENT_TITLES[kind] ?? kind;
  return section ? `${base} · ${section}` : base;
}


export function sharedDocument(doc: DocumentRef): boolean {
  return doc.kind === 'route_card' || doc.operation_numbers.length === 0;
}
