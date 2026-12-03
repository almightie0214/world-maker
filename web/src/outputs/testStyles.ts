import astryxCSS from '@astryxdesign/core/astryx.css?raw';

/** jsdom 배치 선언 검사: 실제 CSS에서 측정할 요소에 일치하는 규칙만 적용한다. */
export function applyAstryxStyles(elements: Element[]) {
  const stylesheet = document.createElement('style');
  stylesheet.textContent = astryxCSS;
  document.head.append(stylesheet);
  // @layer를 펼치되 선택자·선언은 바꾸지 않는다. 전체 스타일을 유지하면
  // 이후 역할 조회마다 수천 규칙을 계산하므로 관계없는 규칙은 미리 제외한다.
  const rules = [...stylesheet.sheet!.cssRules].flatMap(rule =>
    rule.cssText.startsWith('@layer') && 'cssRules' in rule
      ? [...(rule as CSSGroupingRule).cssRules] : [rule]);
  stylesheet.textContent = rules.filter(rule => rule instanceof CSSStyleRule
    && elements.some(element => element.matches(rule.selectorText))).map(rule => rule.cssText).join('\n');
  return stylesheet;
}
