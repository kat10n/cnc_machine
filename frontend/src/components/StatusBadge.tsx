import type { RunStatus } from '../api/types';

interface StatusMeta {
  label: string;
  tone: 'ok' | 'warn' | 'danger' | 'info' | 'neutral';
  pulse?: boolean;
}

const STATUS: Record<RunStatus, StatusMeta> = {
  queued: { label: 'В очереди', tone: 'neutral' },
  running: { label: 'Идёт расчёт', tone: 'info', pulse: true },
  completed: { label: 'Расчёт завершён', tone: 'ok' },
  blocked: { label: 'Заблокировано', tone: 'danger' },
  needs_engineer: { label: 'Нужен инженер', tone: 'warn' },
  failed: { label: 'Техническая ошибка', tone: 'danger' },
};

export function statusLabel(status: RunStatus): string {
  return STATUS[status].label;
}

export function StatusBadge({ status }: { status: RunStatus }) {
  const meta = STATUS[status];
  return (
    <span
      className={`badge badge--${meta.tone}${meta.pulse ? ' badge--pulse' : ''}`}
      role="status"
    >
      <span className="badge__dot" aria-hidden="true" />
      {meta.label}
    </span>
  );
}

export function ModeBadge({ mode }: { mode: 'live' | 'fixture' }) {
  if (mode === 'live') {
    return <span className="badge badge--neutral">Рабочий расчёт</span>;
  }
  return <span className="badge badge--warn">Учебный расчёт</span>;
}
