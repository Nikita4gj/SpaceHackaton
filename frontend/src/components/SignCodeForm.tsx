import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ShieldCheck } from 'lucide-react';

export const SIGN_CODE_LENGTH = 4;

interface SignCodeFormProps {
  busy: boolean;
  onSubmit: (code: string) => Promise<void>;
  onBack: () => void;
}

/**
 * Код подтверждения перед подписью. Подпись уходит в банк только с кодом, который ввёл человек:
 * ни API, ни ассистент не подставляют его сами.
 */
export function SignCodeForm({ busy, onSubmit, onBack }: SignCodeFormProps) {
  const [code, setCode] = useState('');
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const complete = code.length === SIGN_CODE_LENGTH;

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (complete && !busy) void onSubmit(code);
  }

  return (
    <form className="sign-code-form" onSubmit={handleSubmit}>
      <label className="sign-code-label" htmlFor={inputId}>
        <ShieldCheck size={16} strokeWidth={2} aria-hidden="true" />
        Код подтверждения из SMS
      </label>
      <input
        ref={inputRef}
        id={inputId}
        className="sign-code-input"
        inputMode="numeric"
        autoComplete="one-time-code"
        pattern={`\\d{${SIGN_CODE_LENGTH}}`}
        maxLength={SIGN_CODE_LENGTH}
        placeholder={'•'.repeat(SIGN_CODE_LENGTH)}
        value={code}
        disabled={busy}
        onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, SIGN_CODE_LENGTH))}
      />
      <div className="chat-actions-row">
        <button type="submit" className="btn-primary" disabled={!complete || busy}>
          {busy ? 'Подписание…' : 'Подписать'}
        </button>
        <button type="button" className="btn-secondary" disabled={busy} onClick={onBack}>
          Назад
        </button>
      </div>
    </form>
  );
}
