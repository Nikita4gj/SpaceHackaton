import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import {
  ASSISTANT_DEFAULT_WIDTH,
  ASSISTANT_MIN_WIDTH,
  assistantMaxWidth,
} from '../hooks/useAssistantWidth';

interface PanelResizeHandleProps {
  width: number;
  onPreview: (px: number) => void;
  onCommit: (px: number) => void;
}

// Панель прижата к правому краю окна, поэтому её ширина = правый край - позиция курсора.
function widthAtPointer(clientX: number): number {
  return document.documentElement.clientWidth - clientX;
}

/** Вертикальный разделитель на левой кромке панели ассистента: мышь, тач и клавиатура. */
export function PanelResizeHandle({ width, onPreview, onCommit }: PanelResizeHandleProps) {
  const [dragging, setDragging] = useState(false);
  const frame = useRef<number | null>(null);

  function handlePointerDown(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    e.preventDefault(); // не выделять текст при перетаскивании
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
  }

  function handlePointerMove(e: PointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    const clientX = e.clientX;
    // Не чаще одного пересчёта раскладки за кадр.
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => {
      frame.current = null;
      onPreview(widthAtPointer(clientX));
    });
  }

  function handlePointerEnd(e: PointerEvent<HTMLDivElement>) {
    if (!dragging) return;
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    setDragging(false);
    onCommit(widthAtPointer(e.clientX));
  }

  function handleKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const step = e.shiftKey ? 64 : 16;
    const next: Record<string, number> = {
      ArrowLeft: width + step,
      ArrowRight: width - step,
      Home: ASSISTANT_MIN_WIDTH,
      End: assistantMaxWidth(),
    };
    if (e.key in next) {
      e.preventDefault();
      onCommit(next[e.key]);
    }
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Ширина панели ассистента"
      aria-valuenow={width}
      aria-valuemin={ASSISTANT_MIN_WIDTH}
      aria-valuemax={assistantMaxWidth()}
      tabIndex={0}
      title="Потяните, чтобы изменить ширину. Двойной клик — исходная ширина"
      className={`assistant-resize-handle${dragging ? ' is-dragging' : ''}`}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerEnd}
      onPointerCancel={handlePointerEnd}
      onDoubleClick={() => onCommit(ASSISTANT_DEFAULT_WIDTH)}
      onKeyDown={handleKeyDown}
    />
  );
}
