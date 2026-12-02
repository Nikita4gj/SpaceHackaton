import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';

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

export function ChatMarkdown({ text }: { text: string }) {
  return (
    <div className="chat-markdown">
      <Markdown remarkPlugins={REMARK_PLUGINS} components={components}>
        {text}
      </Markdown>
    </div>
  );
}
