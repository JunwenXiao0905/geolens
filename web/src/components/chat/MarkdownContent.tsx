
import { useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';

interface MarkdownContentProps {
  content: string;
  className?: string;
}

/**
 * Markdown 内容渲染组件
 * 强制限制宽度，防止代码块超出屏幕
 * 适合侧边栏使用的紧凑样式
 */
export function MarkdownContent({ content, className }: MarkdownContentProps) {
  const rendered = useMemo(() => (
    <div className="overflow-hidden max-w-full">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeHighlight]}
        components={{
          // 标题 - 紧凑版本
          h1: ({ children }) => (
            <h1 className="text-base font-bold mt-3 mb-2 text-primary">{children}</h1>
          ),
          h2: ({ children }) => (
            <h2 className="text-sm font-semibold mt-2 mb-1.5 text-primary">{children}</h2>
          ),
          h3: ({ children }) => (
            <h3 className="text-sm font-semibold mt-1.5 mb-1 text-primary">{children}</h3>
          ),

          // 段落 - 紧凑版本
          p: ({ children }) => (
            <p className="my-1.5 leading-6 text-sm text-primary break-words">{children}</p>
          ),

          // 列表 - 紧凑版本
          ul: ({ children }) => (
            <ul className="list-disc list-inside my-1.5 space-y-0.5 pl-2 text-sm">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal list-inside my-1.5 space-y-0.5 pl-2 text-sm">{children}</ol>
          ),
          li: ({ children }) => (
            <li className="leading-6 text-sm text-primary">{children}</li>
          ),

          // 代码块 - 关键：强制限制宽度，防止撑开
          pre: ({ children }) => (
            <pre className="my-3 p-3 bg-base rounded-lg overflow-x-auto text-xs text-primary w-full max-w-full">
              {children}
            </pre>
          ),
          code: ({ className, children, ...props }) => {
            const isInline = !className;

            if (isInline) {
              return (
                <code
                  className="px-1 py-0.5 bg-base/80 rounded text-xs font-mono text-primary"
                  {...props}
                >
                  {children}
                </code>
              );
            }

            return (
              <code className={`${className || ''} font-mono text-primary block w-full max-w-full overflow-x-auto`} {...props}>
                {children}
              </code>
            );
          },

          // 链接
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent hover:underline break-all"
            >
              {children}
            </a>
          ),

          // 引用块
          blockquote: ({ children }) => (
            <blockquote className="my-2 pl-3 border-l-2 border-accent/50 text-muted text-sm">
              {children}
            </blockquote>
          ),

          // 表格
          table: ({ children }) => (
            <div className="my-2 overflow-x-auto max-w-full">
              <table className="min-w-full border-collapse text-xs">{children}</table>
            </div>
          ),
          th: ({ children }) => (
            <th className="px-2 py-1 bg-elevated border border-border text-left font-medium text-primary">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="px-2 py-1 border border-border text-primary">{children}</td>
          ),

          hr: () => <hr className="my-4 border-border" />,

          img: ({ src, alt }) => (
            <img src={src} alt={alt} className="my-2 rounded-lg max-w-full" />
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  ), [content]);

  return (
    <div className={`overflow-hidden max-w-full ${className}`}>
      {rendered}
    </div>
  );
}