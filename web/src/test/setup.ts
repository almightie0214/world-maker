import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

afterEach(() => cleanup());

// jsdom은 레이아웃을 계산하지 않는다. 부품의 관찰 등록/해제만 허용하며
// 크기나 실제 화면 위치를 검사했다는 근거로 쓰지 않는다.
if (!globalThis.ResizeObserver) {
  globalThis.ResizeObserver = class implements ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

// jsdom에 없는 native dialog의 열림/닫힘 수명만 재현한다.
// top layer·inert·실제 포커스 가두기/배치는 이 대역의 검증 대상이 아니다.
if (!HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function () {
    if (!this.isConnected) throw new DOMException('Dialog is not connected', 'InvalidStateError');
    this.setAttribute('open', '');
    const target = this.querySelector<HTMLElement>('[autofocus]:not(:disabled)')
      ?? this.querySelector<HTMLElement>('button:not(:disabled), [href], input:not(:disabled), [tabindex="0"]');
    target?.focus();
  };
  HTMLDialogElement.prototype.close = function (returnValue?: string) {
    if (!this.open) return;
    if (returnValue !== undefined) this.returnValue = returnValue;
    this.removeAttribute('open');
    queueMicrotask(() => this.dispatchEvent(new Event('close')));
  };
}
