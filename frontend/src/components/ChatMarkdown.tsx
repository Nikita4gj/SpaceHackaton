import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Database } from 'lucide-react';

// Ответ LLM — недоверенный текст. react-markdown не исполняет сырой HTML
// (он выводится как текст) и вычищает опасные схемы ссылок вроде javascript:.
const components: Components = {
  // Узкая панель: таблица прокручивается по горизонтали, а не ломает карточку.
  table: ({ children }) => (
    <div className="md-table-wrap">
      <table>{children}</table>
    </div>
  ),
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
};

const REMARK_PLUGINS = [remarkGfm];

// Промпт просит заканчивать фактический ответ строкой «Источник: …». Допускаем жирный/курсив
// вокруг метки и множественное число; хвост после метки — не длиннее двух строк.
const SOURCE_LABEL = /^[*_\s]*Источник(?:и)?[*_\s]*:[*_\s]*/i;

function splitSource(text: string): { body: string; source: string | null } {
  const lines = text.trimEnd().split('\n');
  for (let i = lines.length - 1; i >= Math.max(0, lines.length - 3); i -= 1) {
    if (SOURCE_LABEL.test(lines[i])) {
      const source = lines
        .slice(i)
        .join(' ')
        .replace(SOURCE_LABEL, '')
        .replace(/[*_]{1,2}/g, '')
        .trim();
      return source ? { body: lines.slice(0, i).join('\n').trimEnd(), source } : { body: text, source: null };
    }
  }
  return { body: text, source: null };
}

export function ChatMarkdown({ text }: { text: string }) {
  const { body, source } = splitSource(text);
  return (
    <>
      {body && (
        <div className="chat-markdown">
          <Markdown remarkPlugins={REMARK_PLUGINS} components={components}>
            {body}
          </Markdown>
        </div>
      )}
      {source && (
        <p className="chat-source">
          <Database size={14} strokeWidth={2} aria-hidden="true" />
          <span>
            <strong>Источник:</strong> {source}
          </span>
        </p>
      )}
    </>
  );
}
