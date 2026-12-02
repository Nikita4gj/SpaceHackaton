import { useCallback, useEffect, useState } from 'react';

const STORAGE_KEY = 'spacehackaton.assistant-width';

export const ASSISTANT_MIN_WIDTH = 320;
export const ASSISTANT_DEFAULT_WIDTH = 380;
// Левая навигация (196px) + минимум для основной области, чтобы таблицы документов не схлопывались.
const RESERVED_FOR_REST = 196 + 480;

export function assistantMaxWidth(): number {
  return Math.max(ASSISTANT_MIN_WIDTH, window.innerWidth - RESERVED_FOR_REST);
}

function clamp(px: number): number {
  return Math.round(Math.min(Math.max(px, ASSISTANT_MIN_WIDTH), assistantMaxWidth()));
}

function readStoredWidth(): number {
  try {
    const stored = Number(window.localStorage.getItem(STORAGE_KEY));
    return stored > 0 ? clamp(stored) : ASSISTANT_DEFAULT_WIDTH;
  } catch {
    return ASSISTANT_DEFAULT_WIDTH;
  }
}

function storeWidth(px: number): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(px));
  } catch {
    // Приватный режим или запрет хранилища: ширина просто не запомнится между сессиями.
  }
}

/**
 * Ширина правой панели ассистента.
 * preview — во время перетаскивания (без записи), commit — по отпусканию / с клавиатуры.
 */
export function useAssistantWidth() {
  const [width, setWidth] = useState<number>(readStoredWidth);

  // При сужении окна панель не должна съедать основную область.
  useEffect(() => {
    const onResize = () => setWidth((current) => clamp(current));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const preview = useCallback((px: number) => setWidth(clamp(px)), []);

  const commit = useCallback((px: number) => {
    const next = clamp(px);
    setWidth(next);
    storeWidth(next);
  }, []);

  return { width, preview, commit };
}
