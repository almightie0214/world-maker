import { readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve } from 'node:path';

const banned = /<(div|span|p|strong|em|br|h[1-6]|pre|code|table|thead|tbody|tfoot|tr|th|td|details|summary|a|time|ul|ol|li|dl|dt|dd|fieldset|legend|button|input|select|textarea|label)(?=[\s>/])/g;
const exceptions = {
  'shell/Shell.tsx': ['span'],
  'outputs/ZoomImage.tsx': ['div'],
  'outputs/OutputViewer.tsx': ['div'],
  'outputs/OutputTile.tsx': ['div', 'button', 'label', 'input', 'span'],
  'pages/results/PendingTile.tsx': ['div', 'button'],
  'outputs/Compare.tsx': ['button'],
};
const cssFiles = ['shell/shell.css', 'ui/danger/danger.css', 'outputs/outputs.css', 'core/core.css'];
const color = /(?<![\w-])(?:white|black)(?![\w-])|#[\da-f]{3,8}\b|\brgb\s*\(/gi;
let failed = false;
function report(file, source, index, reason) {
  console.error(`${file}:${source.slice(0, index).split('\n').length}: ${reason}`);
  failed = true;
}
function check(file) {
  try {
    if (statSync(file).isDirectory()) {
      for (const child of readdirSync(file)) check(resolve(file, child));
      return;
    }
    if (!/\.(tsx|css)$/.test(file) || /\.(test|spec)\.(tsx|css)$/.test(file)) return;
    const source = readFileSync(file, 'utf8');
    const path = file.replaceAll('\\', '/');
    const matchesPath = (suffix) => path.endsWith(`/web/src/${suffix}`);
    if (file.endsWith('.tsx')) {
      const allowed = Object.entries(exceptions).find(([suffix]) => matchesPath(suffix))?.[1] ?? [];
      for (const match of source.matchAll(banned)) {
        if (!allowed.includes(match[1])) report(file, source, match.index, `금지 태그 <${match[1]}>`);
      }
    } else {
      if (!cssFiles.some(matchesPath)) report(file, source, 0, '허용되지 않은 CSS 파일');
      const css = source.replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ' '));
      for (const declaration of css.matchAll(/:([^;{}]+)(?=[;}])/g)) {
        for (const match of declaration[1].matchAll(color)) {
          report(file, source, declaration.index + 1 + match.index, `테마 변수가 아닌 색 값 ${match[0]}`);
        }
      }
    }
  } catch (error) { report(file, '', 0, error.message); }
}
const targets = process.argv.slice(2);
if (!targets.length) report('astryx-check', '', 0, '검사할 파일이나 폴더가 필요합니다');
for (const target of targets) check(resolve(target));
process.exitCode = failed ? 1 : 0;
