import { afterEach, describe, expect, it } from 'vitest';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';

const script = resolve('scripts/astryx-check.mjs');
const roots = [];
function fixture(files) {
  const root = mkdtempSync(join(tmpdir(), 'astryx-check-'));
  roots.push(root);
  for (const [file, content] of Object.entries(files)) {
    const path = join(root, file);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, content);
  }
  return root;
}
function check(root, targets = ['web/src']) {
  return spawnSync(process.execPath, [script, ...targets], { cwd: root, encoding: 'utf8' });
}
afterEach(() => { for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true }); });

describe('Astryx 검사', () => {
  it('폴더를 재귀 검사하고 금지 태그마다 파일과 줄을 보고한다', () => {
    const tags = 'div span p strong em br h1 h2 h3 h4 h5 h6 pre code table thead tbody tfoot tr th td details summary a time ul ol li dl dt dd fieldset legend button input select textarea label'.split(' ');
    const root = fixture({ 'web/src/deep/View.tsx': tags.map((tag) => `<${tag} />`).join('\n') });
    const result = check(root);
    expect(result.status).toBe(1);
    tags.forEach((tag, index) => expect(result.stderr).toContain(`View.tsx:${index + 1}: 금지 태그 <${tag}>`));
  });

  it('공백·닫힘·자기닫힘 경계만 태그로 보고 허용 태그와 부품은 통과시킨다', () => {
    const root = fixture({ 'web/src/View.tsx': '<paragraph/><divided/><inputBox/><Heading/><Text/><form/><section/><article/><aside/><nav/><header/><figure/><figcaption/><img/><video/><svg/><path/><></>' });
    expect(check(root).status).toBe(0);
    writeFileSync(join(root, 'web/src/View.tsx'), '<p>\n<p/>\n<p\trole="alert">');
    const result = check(root, ['web/src/View.tsx']);
    expect(result.status).toBe(1);
    expect(result.stderr.match(/금지 태그/g)).toHaveLength(3);
  });

  it.each([
    ['shell/Shell.tsx', ['span']],
    ['outputs/ZoomImage.tsx', ['div']],
    ['outputs/OutputViewer.tsx', ['div']],
    ['outputs/OutputTile.tsx', ['div', 'button', 'label', 'input', 'span']],
    ['pages/results/PendingTile.tsx', ['div', 'button']],
    ['outputs/Compare.tsx', ['button']],
  ])('%s의 정확한 태그 예외만 허용한다', (file, tags) => {
    const markup = tags.map((tag) => `<${tag}/>`).join('\n');
    const root = fixture({ [`web/src/${file}`]: markup });
    expect(check(root).status).toBe(0);
    writeFileSync(join(root, `web/src/${file}`), `${markup}\n<p/>`);
    expect(check(root).status).toBe(1);
    const other = fixture({ [`web/src/other/${file}`]: markup });
    expect(check(other).status).toBe(1);
  });

  it('공용 결과 칸을 쓰는 휴지통 화면에는 금지 태그 예외가 없다', () => {
    const tags = ['div', 'button', 'label', 'input', 'span'];
    const root = fixture({ 'web/src/pages/results/Trash.tsx': tags.map(tag => `<${tag}/>`).join('\n') });
    const result = check(root);
    expect(result.status).toBe(1);
    tags.forEach((tag, index) => expect(result.stderr).toContain(`Trash.tsx:${index + 1}: 금지 태그 <${tag}>`));
  });

  it('시험 파일과 TS·JS 등 검사 대상이 아닌 파일은 건너뛴다', () => {
    const root = fixture({
      'web/src/View.test.tsx': '<div/>', 'web/src/View.spec.tsx': '<p/>',
      'web/src/style.test.css': 'p {color: black}', 'web/src/helper.ts': '<div/>',
      'web/src/helper.js': '<div/>', 'web/src/Good.tsx': '<Text/>',
    });
    expect(check(root).status).toBe(0);
  });

  it('CSS는 정해진 네 경로만 허용하고 색 값은 테마 변수를 쓴다', () => {
    const css = '/* white black #abc rgb( */\n.white { white-space: pre; background-color: var(--color-black); color: var(--color-text-primary); }';
    const paths = ['shell/shell.css', 'ui/danger/danger.css', 'outputs/outputs.css', 'core/core.css'];
    const root = fixture(Object.fromEntries(paths.map((path) => [`web/src/${path}`, css])));
    expect(check(root).status).toBe(0);
    const wrong = fixture({ 'web/src/other/shell/shell.css': css });
    const result = check(wrong);
    expect(result.status).toBe(1);
    expect(result.stderr).toContain('shell.css:1: 허용되지 않은 CSS 파일');
  });

  it.each(['white', 'BLACK', '#fff', '#abcd', '#123456', '#12345678', 'rgb(0, 0, 0)', 'RGB(0 0 0)'])('CSS 색 값 %s를 거부하고 원래 줄 번호를 보존한다', (value) => {
    const root = fixture({ 'web/src/core/core.css': `/* comment\ncomment */\n.x {\n color: ${value};\n}` });
    const result = check(root);
    expect(result.status).toBe(1);
    expect(result.stderr).toContain('core.css:4: 테마 변수가 아닌 색 값');
  });

  it('여러 대상을 모두 검사한다', () => {
    const root = fixture({ 'good.tsx': '<Text/>', 'bad.tsx': '<p/>' });
    const result = check(root, ['good.tsx', 'bad.tsx']);
    expect(result.status).toBe(1);
    expect(result.stderr).toContain('bad.tsx:1:');
  });

  it('없는 경로나 인자 누락은 성공으로 취급하지 않는다', () => {
    const root = fixture({});
    const missing = check(root, ['missing']);
    expect(missing.status).toBe(1);
    expect(missing.stderr).toContain('missing:1:');
    const noArgs = check(root, []);
    expect(noArgs.status).toBe(1);
    expect(noArgs.stderr).toContain('검사할 파일이나 폴더가 필요합니다');
  });
});
