import { useEffect, useRef, type ReactNode } from 'react';
import { IconClose } from './Icons';
export function WorkDialog({
  title,
  className = '',
  onClose,
  children,
}: {
  title: string;
  className?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    const opener = document.activeElement;
    el?.showModal();
    return () => {
      el?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog
      className={`work-dialog ${className}`.trim()}
      aria-label={title}
      ref={ref}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="dialog-inner">
        <header className="dialog-head">
          <h2>{title}</h2>
          <button type="button" className="dialog-close" title="Закрыть" aria-label="Закрыть" onClick={onClose}>
            <IconClose size={22} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
