import { useEffect, type ReactNode } from 'react';
import { X } from 'lucide-react';

interface ModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  widthClass?: string;
  onClose: () => void;
  footer?: ReactNode;
  children: ReactNode;
}

export function Modal({
  open,
  title,
  subtitle,
  widthClass = 'max-w-2xl',
  onClose,
  footer,
  children,
}: ModalProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/32 p-6 backdrop-blur-[3px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className={`apple-sheet flex max-h-[86vh] w-full ${widthClass} flex-col overflow-hidden`}
      >
        <div className="flex items-start justify-between border-b border-black/[0.08] bg-[#FBFBFD] px-6 py-4">
          <div>
            <h2 className="text-[17px] font-semibold tracking-tight text-[#1D1D1F]">{title}</h2>
            {subtitle && <p className="mt-0.5 text-[12.5px] text-[rgba(60,60,67,0.75)]">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.06] text-[rgba(60,60,67,0.75)] transition hover:bg-black/[0.12] hover:text-[#1D1D1F]"
            aria-label="关闭"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>

        {footer && (
          <div className="flex items-center justify-end gap-2.5 border-t border-black/[0.08] bg-[#F5F5F7]/85 px-6 py-3.5">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
