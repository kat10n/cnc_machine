/** Форматирование доменных значений. Все функции чистые и безопасны к null. */

const RU = 'ru-RU';
const MSK = 'Europe/Moscow';
const UNIT_LABELS: Record<string, string> = { mm: 'мм', um: 'мкм', 'µm': 'мкм' };

/** Русское число: десятичная запятая, без экспоненты. */
export function decimal(value: number, digits: number): string {
  return value.toFixed(digits).replace('.', ',');
}

function naturalDecimals(value: number): number {
  const text = String(value);
  if (text.includes('e') || text.includes('E')) return 6;
  const dot = text.indexOf('.');
  return dot === -1 ? 0 : text.length - dot - 1;
}

/**
 * Пределы как в источнике: 10,000–10,015 мм.
 * Общая точность пары берётся по самому дробному значению, чтобы границы
 * читались в одной шкале. Односторонняя граница выводится знаком ≤ / ≥.
 * Ноль — обычное число, null — отсутствие границы.
 */
export function formatLimits(
  lower: number | null,
  upper: number | null,
  unit: string | null,
): string {
  const suffix = unit ? ` ${UNIT_LABELS[unit] ?? unit}` : '';
  if (lower === null && upper === null) return '—';

  if (lower !== null && upper !== null) {
    const digits = Math.min(6, Math.max(naturalDecimals(lower), naturalDecimals(upper)));
    if (lower === upper) return `${decimal(lower, digits)}${suffix}`;
    return `${decimal(lower, digits)}–${decimal(upper, digits)}${suffix}`;
  }

  const single = upper ?? lower;
  if (single === null) return '—';
  const digits = Math.min(6, naturalDecimals(single));
  const sign = upper === null ? '≥' : '≤';
  return `${sign} ${decimal(single, digits)}${suffix}`;
}

/** Единичное число с единицей: 1200 об/мин. Пустое значение — «—». */
export function withUnit(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined) return '—';
  return `${decimal(value, naturalDecimals(value))} ${unit}`;
}

export function text(value: string | null | undefined): string {
  const trimmed = value?.trim();
  return trimmed ? trimmed : '—';
}

/** Вероятность на шкале 0–1: малые ненулевые значения не округляются в ноль. */
const smallNumberFormatter = new Intl.NumberFormat(RU, { maximumSignificantDigits: 3, useGrouping: false });

export function probability(value: number | null): string {
  if (value === null) return '—';
  if (value === 0) return '0,00';
  if (Math.abs(value) < 0.01) {
    return smallNumberFormatter.format(value);
  }
  if (Math.abs(value) < 0.1) return decimal(value, 3);
  return decimal(value, 2);
}

export function percent(value: number | null): string {
  if (value === null) return '—';
  if (value === 0) return '0 %';
  if (Math.abs(value) < 0.01) return `${smallNumberFormatter.format(value * 100)} %`;
  return `${decimal(value * 100, 1)} %`;
}

const dateTimeFormatter = new Intl.DateTimeFormat(RU, {
  timeZone: MSK,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

const timeFormatter = new Intl.DateTimeFormat(RU, {
  timeZone: MSK,
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
});

const dateFormatter = new Intl.DateTimeFormat(RU, {
  timeZone: MSK,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
});

function parse(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Момент в МСК: 05.12.2026, 09:00 МСК. */
export function dateTimeMsk(value: string | null | undefined): string {
  const date = parse(value);
  if (!date) return '—';
  return `${dateTimeFormatter.format(date)} МСК`;
}

export function timeMsk(value: string | null | undefined): string {
  const date = parse(value);
  return date ? timeFormatter.format(date) : '—';
}

export function dateMsk(value: string | null | undefined): string {
  const date = parse(value);
  return date ? dateFormatter.format(date) : '—';
}

/** Длительность между двумя моментами: «1 мин 20 с», «3 с». */
export function duration(from: string | null | undefined, to?: string | null): string {
  const start = parse(from);
  const end = to ? parse(to) : new Date();
  if (!start || !end) return '—';
  const seconds = Math.max(0, Math.round((end.getTime() - start.getTime()) / 1000));
  if (seconds < 60) return `${seconds} с`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (minutes < 60) return rest ? `${minutes} мин ${rest} с` : `${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  return `${hours} ч ${minutes % 60} мин`;
}

export function plural(count: number, one: string, few: string, many: string): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

/** Короткий UUID для плотных таблиц; полный — в подсказке и копировании. */
export function shortId(value: string | null | undefined): string {
  if (!value) return '—';
  return value.length > 12 ? value.slice(0, 8) : value;
}

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${decimal(bytes / 1024, 1)} КБ`;
  return `${decimal(bytes / (1024 * 1024), 1)} МБ`;
}
