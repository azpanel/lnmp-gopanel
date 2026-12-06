import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { ReleaseNotes } from "./release-notes";

const sourceUrl =
  "https://github.com/azpanel/lnmp-gopanel/releases/tag/v0.1.32";
const render = (content: string) =>
  renderToStaticMarkup(
    <ReleaseNotes content={content} sourceUrl={sourceUrl} />,
  );

it("renders Markdown headings, lists, code and GitHub-flavored formatting", () => {
  const html = render(
    "## 更新内容\n\n- **修复**更新\n- 使用 `--update`\n\n" +
      "> 保留配置\n\n```bash\nlnmp-gopanel --version\n```\n\n" +
      "| 架构 | 状态 |\n| --- | --- |\n| amd64 | 支持 |\n\n" +
      "- [x] 已验证\n\n~~旧行为~~",
  );
  expect(html).toContain("<h2>更新内容</h2>");
  expect(html).toContain("<strong>修复</strong>");
  expect(html).toContain("<code>--update</code>");
  expect(html).toContain("<blockquote>");
  expect(html).toContain('<pre><code class="language-bash">');
  expect(html).toContain("<table>");
  expect(html).toContain("<td>amd64</td>");
  expect(html).toContain('type="checkbox" disabled="" checked=""');
  expect(html).toContain("<del>旧行为</del>");
});

it("resolves relative links against the release and opens links separately", () => {
  const html = render(
    "[完整变更](https://github.com/azpanel/lnmp-gopanel/compare/v0.1.31...v0.1.32)\n\n" +
      "[上一版本](v0.1.31)",
  );
  expect(html).toContain(
    'href="https://github.com/azpanel/lnmp-gopanel/compare/v0.1.31...v0.1.32"',
  );
  expect(html).toContain(
    'href="https://github.com/azpanel/lnmp-gopanel/releases/tag/v0.1.31"',
  );
  expect(html).toContain('target="_blank" rel="noopener noreferrer"');
});

it("ignores raw HTML and refuses executable links and image URLs", () => {
  const html = render(
    "<script>window.updateInjected = true</script>\n\n" +
      '<img src="x" onerror="alert(1)">\n\n' +
      "[危险链接](javascript:alert%281%29)\n\n" +
      "![危险图片](data:image/svg+xml;base64,PHN2Zz4=)\n\n" +
      "安全正文",
  );
  expect(html).not.toMatch(
    /<script|<img|javascript:|data:|onerror|updateInjected/,
  );
  expect(html).toContain("<span>危险链接</span>");
  expect(html).toContain("<span>危险图片</span>");
  expect(html).toContain("安全正文");
});
