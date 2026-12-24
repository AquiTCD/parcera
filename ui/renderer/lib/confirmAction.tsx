/**
 * Asks before something is lost. `window.confirm` cannot be used: under Tauri the
 * dialog plugin replaces it with an async one, so a plain `if` always goes ahead.
 */
import React, { useEffect, useId, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { Button } from '../components/ui/button';

interface Options {
  /** What the button that goes ahead says. */
  confirmLabel: string;
}

const ConfirmDialog: React.FC<Options & { message: string; onAnswer: (yes: boolean) => void }> = ({
  message,
  confirmLabel,
  onAnswer,
}) => {
  const messageId = useId();

  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onAnswer(false);
      if (e.key !== 'Tab') return;
      // Keep the focus on the two answers; the page behind must not be reachable.
      e.preventDefault();
      const answers = Array.from(boxRef.current?.querySelectorAll('button') ?? []);
      const at = answers.indexOf(document.activeElement as HTMLButtonElement);
      answers[(at + 1) % answers.length]?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onAnswer]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6">
      <div
        ref={boxRef}
        role="alertdialog"
        aria-modal="true"
        aria-describedby={messageId}
        className="w-full max-w-sm space-y-5 rounded-lg border border-border bg-card p-5 text-foreground shadow-lg"
      >
        <p id={messageId} className="whitespace-pre-line text-sm">{message}</p>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" size="sm" autoFocus onClick={() => onAnswer(false)}>
            やめる
          </Button>
          <Button type="button" variant="destructive" size="sm" onClick={() => onAnswer(true)}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
};

export function confirmAction(message: string, options: Options): Promise<boolean> {
  return new Promise((resolve) => {
    const asker = document.activeElement as HTMLElement | null;
    const host = document.body.appendChild(document.createElement('div'));
    const root = createRoot(host);
    const onAnswer = (yes: boolean) => {
      root.unmount();
      host.remove();
      asker?.focus();
      resolve(yes);
    };
    root.render(<ConfirmDialog message={message} {...options} onAnswer={onAnswer} />);
  });
}
