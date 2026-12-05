import type { ReactNode } from 'react';
import { IconAlert, IconInfo } from './Icons';

export function EmptyState({
  title,
  text,
  action,
}: {
  title: string;
  text?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <IconInfo size={22} />
      <div className="empty__title">{title}</div>
      {text ? <p className="empty__text">{text}</p> : null}
      {action}
    </div>
  );
}

/** Отдельный блок причины: код API остаётся видимым, трассировка — на сервере. */
export function StateBlock({
  tone = 'neutral',
  title,
  code,
  text,
  actions,
}: {
  tone?: 'neutral' | 'warn' | 'danger';
  title: string;
  code?: string | null;
  text?: string | null;
  actions?: ReactNode;
}) {
  return (
    <div className={`state-block${tone === 'neutral' ? '' : ` state-block--${tone}`}`}>
      <div className="state-block__title">
        <IconAlert size={16} />
        {title}
        {code ? <span className="chip">{code}</span> : null}
      </div>
      {text ? <p className="state-block__text">{text}</p> : null}
      {actions ? <div className="state-block__actions">{actions}</div> : null}
    </div>
  );
}

export function OfflineBar({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="offline-bar" role="alert">
      <IconAlert size={15} />
      <span>{message}</span>
      <span className="spacer" />
      <button type="button" className="btn btn--quiet" onClick={onRetry}>
        Проверить снова
      </button>
    </div>
  );
}
