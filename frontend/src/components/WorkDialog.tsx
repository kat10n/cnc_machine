import { useEffect, useRef, type ReactNode } from 'react';
import { IconClose } from './Icons';
export function WorkDialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return (
    <dialog
      className="work-dialog"
      aria-label={title}
      ref={ref}
      onCancel={onClose}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="dialog-inner">
        <header className="dialog-head">
          <h2>{title}</h2>
          <button className="square-button" aria-label="Закрыть" onClick={onClose}>
            <IconClose size={18} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
