import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";

export function ReleaseNotes({
  content,
  sourceUrl,
}: {
  content: string;
  sourceUrl: string;
}) {
  return (
    <Markdown
      remarkPlugins={[remarkGfm]}
      skipHtml
      urlTransform={(url) => {
        const safe = defaultUrlTransform(url);
        if (!safe) return undefined;
        try {
          return (
            defaultUrlTransform(new URL(safe, sourceUrl).href) || undefined
          );
        } catch {
          return undefined;
        }
      }}
      components={{
        a: ({ href, children, title }) =>
          href ? (
            <a
              href={href}
              title={title}
              target="_blank"
              rel="noopener noreferrer"
            >
              {children}
            </a>
          ) : (
            <span>{children}</span>
          ),
        img: ({ src, alt, title }) =>
          src ? (
            <img
              src={src}
              alt={alt}
              title={title}
              loading="lazy"
              decoding="async"
              referrerPolicy="no-referrer"
            />
          ) : (
            <span>{alt}</span>
          ),
      }}
    >
      {content}
    </Markdown>
  );
}
